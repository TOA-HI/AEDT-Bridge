"""Local, bounded observation of an existing job. The job tree is read-only."""
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from uuid import uuid4

from .audit import _comparison_hashes, audit_job
from .errors import BridgeError, require
from .runner import _hash
from .supervisor import _launch_detached, read, status, utc, write

_ACTIVE = {"waiting", "verifying"}
_FINAL = {"complete", "timed_out", "error"}
_REPORTS = ("final.json", "final.md")


@contextmanager
def _lease(root):
    """One observer per canonical job path in this host's temp namespace.

    The OS drops the lock on process exit. Never unlink the shared lock file:
    replacing it could give two contenders different file identities.
    """
    key = sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()
    path = Path(tempfile.gettempdir()) / ("aedt-bridge-watch-" + key + ".lock")
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError) as exc:
            raise BridgeError("watch_active", "Another observer holds this job. Read its watch-status.") from exc
        yield


def _literal(value):
    return "    " + json.dumps(value, ensure_ascii=False, allow_nan=False)


def _readouts(checks):
    lines = []
    for check in checks:
        lines += [f"### {check['step']} · {check['status']}", ""]
        data = check.get("readout", {})
        if "frequencies_ghz" in data:
            lines += [f"Adaptive passes {data['passes']} · Solver converged {data['solver_converged']}", "",
                      "| Mode | GHz | Reference GHz | Absolute error % |", "|---|---:|---:|---:|"]
            refs, errors = data.get("reference_ghz"), data.get("absolute_error_pct")
            for i, freq in enumerate(data["frequencies_ghz"]):
                ref = f"{refs[i]:.12g}" if refs else "—"
                error = f"{errors[i]:.6g}" if errors else "—"
                lines.append(f"| {i+1} | {freq:.12g} | {ref} | {error} |")
            deltas = data["final_deltas_pct"]
            first = data["passes"] - len(deltas) + 1
            lines += ["", "| Adaptive pass | Maximum frequency change across modes (%) |", "|---:|---:|"]
            lines.extend(f"| {i} | {d:.6g} |" for i, d in enumerate(deltas, first))
            lines.append("")
        elif data.get("scope") == "matrix_integrity_only":
            lines += [f"Matrix integrity only · {data['net_count']} nets · {data['frequency_hz']} Hz · "
                      f"Maximum asymmetry {data['max_asymmetry_ff']:.6g} fF", ""]
        elif data.get("scope") == "report_integrity_only":
            lines += [f"Report integrity only · {data['rows']} rows", "", _literal(data["numeric_columns"]), ""]
        elif data:
            lines += [_literal(data), ""]
        if "error" in check:
            lines += [_literal(check["error"]), ""]
    return lines


def _markdown(final):
    """Keep untrusted solver messages and user objectives in indented code blocks."""
    review = "Primary review required" if final["review_required"] else "No primary review flags"
    headline = ["Primary job " + final["status"].upper()]
    if final.get("comparison_status"):
        headline.append("Comparison " + final["comparison_status"].upper())
    lines = ["# AEDT verification", "", "**" + " · ".join(headline + [review]) + "**", "",
             _literal({k: final.get(k) for k in ("job_id", "origin", "objective")}), "",
             "The observer checks existing evidence. Physical adequacy requires engineering judgment.", ""]
    if final.get("verification", {}).get("variation_labels"):
        lines += ["## HFSS variation headers", ""]
        for key, label in (("verification", "Primary"), ("comparison", "Comparison")):
            if key in final:
                lines += [_literal({label: final[key]["variation_labels"]})]
        lines.append("")
        if final.get("different_variation_labels"):
            lines += ["The variation labels differ. Confirm model and setup identity before interpreting "
                      "the comparison. The header alone cannot establish the cause.", ""]
    if final.get("history"):
        h = final["history"]
        lines += ["## Worker history", "",
                  "| Elapsed s | UTC span s | Heartbeats | Quiet | Max gap s | Stale threshold s |",
                  "|---:|---:|---:|---:|---:|---:|",
                  f"| {h['elapsed_s']} | {h['utc_span_s']} | {h['heartbeats']} | {h['quiet_samples']} "
                  f"| {h['max_gap_s']} | {h['stale_threshold_s']} |", ""]
    for key, label in (("verification", "Fresh export checks"), ("comparison", "Separate comparison")):
        if final.get(key):
            lines += [f"## {label} · {final[key]['status']}", ""] + _readouts(final[key]["checks"])
    for key in ("recorded_error", "reason", "error", "detail"):
        if final.get(key):
            lines += [_literal(final[key]), ""]
    diag = final.get("diagnostics")
    if diag:
        lines += ["## Diagnostic coverage", "",
                  f"Logs scanned {diag['logs_scanned']} · Distinct mesh files {len(diag['mesh_files'])}", "",
                  _literal(final.get("alerts", [])), ""]
        for kind, group in diag["signals"].items():
            lines += [_literal({kind: group["count"]})]
            lines.extend(_literal(example) for example in group["examples"])
            lines.append("")
        for step, trace in diag["convergence"].items():
            lines += [_literal({step: trace}), ""]
    lines += ["## Next action", "", final["next_action"], ""]
    return "\n".join(lines)


def _publish(out, state, final, phase):
    final.update(watch_id=state["watch_id"], observer_pid=state["observer_pid"],
                 poll_count=state["poll_count"], phase=phase, terminal_seen_utc=state["terminal_seen_utc"])
    write(out / "final.json", final)
    tmp = out / "final.md.tmp"
    tmp.write_text(_markdown(final), encoding="utf-8")
    tmp.replace(out / "final.md")
    state.update(phase=phase, status=final["status"], review_required=final["review_required"],
                 reason=final.get("reason"), alerts=final.get("alerts", []),
                 comparison_status=final.get("comparison_status"),
                 reports_sha256={name: _hash(out / name) for name in _REPORTS}, updated_utc=utc())
    # This single atomic record publishes both files. No independent completion flag.
    write(out / "state.json", state)


def _unknown(request, reason, detail):
    return dict(schema=1, status="unknown", job_id=request["job_id"], origin=request["origin"],
                status_scope="primary_job", comparison_status="unknown" if request["comparison"] else None,
                objective=request["objective"], reason=reason, detail=detail, checked_utc=utc(),
                review_required=True, automatic_resolve_allowed=False,
                next_action="Inspect the original job and observer records. Do not resubmit.")


def _observe(root, out, request, state):
    deadline = time.monotonic() + request["timeout_s"]
    while True:
        if _hash(root / "manifest.json") != request["manifest_sha256"]:
            raise BridgeError("identity_mismatch", "Manifest changed after attachment")
        snap = status(root)
        state["poll_count"] += 1
        if snap.get("job_id") != request["job_id"]:
            raise BridgeError("identity_mismatch", "Job identity changed after attachment")
        pid = snap.get("worker_pid")
        if pid is not None:
            if state.get("worker_pid") not in (None, pid):
                raise BridgeError("identity_mismatch", "Worker changed after attachment")
            state["worker_pid"] = pid
        state.update(updated_utc=utc(), worker_status=snap["status"], worker_reason=snap.get("reason"),
                     worker_health=snap.get("health"), worker_review_required=snap.get("review_required"),
                     worker_stale=snap.get("stale"), worker_sequence=snap.get("sequence", snap.get("samples")),
                     worker_stage=snap.get("stage"), worker_progress=snap.get("progress", {}))
        if (root / "finished.json").is_file():
            state.update(phase="verifying", terminal_seen_utc=utc())
            write(out / "state.json", state)
            final = audit_job(root, job_id=request["job_id"], comparison=request["comparison"])
            if "comparison" in final and final["comparison"]["sha256"] != request["comparison_sha256"]:
                raise BridgeError("comparison_changed", "Comparison changed after attachment")
            if (_hash(root / "manifest.json") != request["manifest_sha256"]
                    or final.get("job_id", request["job_id"]) != request["job_id"]
                    or (state.get("worker_pid") and final.get("worker_pid", state["worker_pid"]) != state["worker_pid"])):
                raise BridgeError("identity_mismatch", "Final identity disagrees with the attachment")
            final.setdefault("job_id", request["job_id"])
            latest = status(root)
            state.update(worker_status=final.get("recorded_status", "unknown"), worker_stale=None,
                         worker_stage=latest.get("stage"), worker_progress={},
                         worker_review_required=latest.get("review_required"),
                         worker_health=None, worker_reason=final.get("reason"),
                         worker_sequence=final.get("history", {}).get("heartbeats", state["worker_sequence"]))
            _publish(out, state, final, "complete")
            return
        # A stale worker or partially published report may recover. Neither is a retry signal.
        state["status"] = "unknown" if snap["status"] == "unknown" else "running"
        state["review_required"] = True if state["status"] == "unknown" else None
        write(out / "state.json", state)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            final = _unknown(request, "watch_timeout", "No terminal marker observed by the wait deadline.")
            _publish(out, state, final, "timed_out")
            return
        time.sleep(min(request["poll_s"], remaining))


def _run(out):
    request = read(out / "request.json")
    root = Path(request["directory"])
    state = dict(schema=1, watch_id=request["watch_id"], directory=str(root), job_id=request["job_id"],
                 status_scope="primary_job",
                 request_sha256=_hash(out / "request.json"), phase="waiting", observer_pid=os.getpid(),
                 worker_pid=request["worker_pid"], poll_count=0, started_utc=utc(), terminal_seen_utc=None)
    try:
        with _lease(root):
            _observe(root, out, request, state)
    except BridgeError as exc:
        _publish(out, state, _unknown(request, exc.code, str(exc)), "error")
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        _publish(out, state, _unknown(request, "watch_error", str(exc)), "error")


def watch_status(directory):
    """Read one observer. A missing, stale or inconsistent receipt cannot pass."""
    out = Path(directory).resolve()
    unknown = dict(watch_directory=str(out), status="unknown", review_required=True,
                   next_action="Inspect the observer and original job. Do not resubmit.")
    try:
        request = read(out / "request.json")
        state = read(out / "state.json")
        require(state["phase"] in _ACTIVE | _FINAL and
                state["request_sha256"] == _hash(out / "request.json") and
                all(state[k] == request[k] for k in ("watch_id", "job_id", "directory")),
                "Observer identity differs", "invalid_watch")
        if state["phase"] in _ACTIVE:
            require(state["status"] in ("running", "unknown"), "Bad waiting state", "invalid_watch")
            age = time.time() - datetime.fromisoformat(state["updated_utc"]).timestamp()
            if age < -5 or age > max(15, 3 * request["poll_s"]):
                return dict(unknown, phase=state["phase"], job_id=state["job_id"], reason="stale_observer")
        else:
            require(all(_hash(out / name) == state["reports_sha256"][name] for name in _REPORTS),
                    "Observer reports changed", "changed_watch_report")
            final = read(out / "final.json")
            require(all(final[k] == state[k] for k in ("watch_id", "job_id", "phase", "status",
                        "review_required", "observer_pid", "poll_count", "terminal_seen_utc"))
                    and (state["phase"] != "complete" or state["terminal_seen_utc"])
                    and (state["phase"] == "complete" or state["status"] == "unknown")
                    and final.get("comparison_status", final.get("comparison", {}).get("status"))
                    == state["comparison_status"]
                    and ("comparison" not in final or final["comparison"]["status"] == state["comparison_status"])
                    and final.get("alerts", []) == state["alerts"], "Observer reports disagree", "invalid_watch")
        return dict(state, watch_directory=str(out))
    except BridgeError as exc:
        return dict(unknown, reason=exc.code)
    except (OSError, KeyError, ValueError, TypeError, OverflowError, AttributeError):
        return dict(unknown, reason="incomplete_watch")


def watch(directory, output, *, timeout_s, poll_s=10, detach=False, job_id=None, comparison=None):
    """Attach once to an existing job. A timeout limits observation only."""
    root, out = Path(directory).resolve(), Path(output).resolve()
    require(type(timeout_s) is int and 1 <= timeout_s <= 604800 and
            type(poll_s) is int and 1 <= poll_s <= 3600 and type(detach) is bool,
            "Expected a wait of 1–604800 seconds and a poll interval of 1–3600 seconds", "usage")
    require(not out.is_relative_to(root), "Keep the watch directory outside the job", "input_error")
    if comparison is not None:
        comparison = Path(comparison).resolve()
        require(comparison.is_dir() and not out.is_relative_to(comparison)
                and not comparison.is_relative_to(root) and not root.is_relative_to(comparison),
                "Keep comparison evidence separate from the job and watch", "input_error")
    digest = _hash(root / "manifest.json")
    snap = status(root)
    require(snap.get("job_id") and (job_id is None or job_id == snap["job_id"])
            and digest == _hash(root / "manifest.json"), "No matching job identity", "identity_mismatch")
    request = dict(schema=1, watch_id=uuid4().hex, directory=str(root), job_id=snap["job_id"],
                   worker_pid=snap.get("worker_pid"), origin=snap["origin"], objective=snap["objective"],
                   manifest_sha256=digest, timeout_s=timeout_s, poll_s=poll_s, created=utc(),
                   comparison=str(comparison) if comparison is not None else None,
                   comparison_sha256=_comparison_hashes(comparison) if comparison is not None else None)
    try:
        out.mkdir(mode=0o700, parents=True)
    except FileExistsError as exc:
        raise BridgeError("watch_exists", "Use watch-status on the existing watch directory.") from exc
    write(out / "request.json", request)
    if detach:
        proc = _launch_detached(out, "aedt_bridge._watch", "observer.log")
        threading.Thread(target=proc.wait, daemon=True).start()
        deadline = time.monotonic() + 15
        while not (out / "state.json").exists() and proc.returncode is None and time.monotonic() < deadline:
            time.sleep(.05)
    else:
        _run(out)
    return watch_status(out)
