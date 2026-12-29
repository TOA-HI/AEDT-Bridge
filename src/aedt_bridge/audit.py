"""Read-only terminal verification. No solver, worker or agent entry points."""
from datetime import datetime
import json
import math
from pathlib import Path

from .adapters.eigenmode import variation_label
from .diagnostics import diagnose
from .errors import BridgeError, require
from .jobs import load_job
from .runner import _hash, verify
from .supervisor import AUDIT_RECORDS, read, report, utc


def _seconds(stamp):
    dt = datetime.fromisoformat(stamp)
    require(dt.tzinfo is not None, "Missing timestamp offset", "invalid_timestamp")
    return dt.timestamp()


def _records(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            require(isinstance(row, dict), "Malformed telemetry record", "invalid_history")
            yield row


def _history(root, spec, marker, owner):
    """Stream the worker record once. Native pass events are not heartbeats."""
    pid = owner["pid"]
    require(type(pid) is int and pid > 0 and marker["worker_pid"] == pid,
            "Worker ownership disagrees", "identity_mismatch")
    claim = end = None
    for event in _records(root / "events.jsonl"):
        if event["event"] == "claimed":
            require(claim is None and event["pid"] == pid, "Unexpected claim", "identity_mismatch")
            claim = event["time"]
        elif event["event"] == "finished":
            require(claim and end is None and all(event[k] == marker[k] for k in
                    ("worker_pid", "status", "finished", "samples", "elapsed_s")),
                    "Inconsistent terminal event", "invalid_history")
            end = event["finished"]
    require(claim and end, "Missing worker claim or completion", "invalid_history")
    previous = 0.0
    previous_utc = _seconds(claim)
    count = quiet = passes = legacy = 0
    max_gap = max_utc_gap = 0.0
    shifted = False
    last = None
    for row in _records(root / "telemetry.jsonl"):
        if "sequence" not in row and {"stage", "time", "pass"} <= row.keys():
            passes += 1
            continue
        count += 1
        require(row["worker_pid"] == pid and row.get("job_id", spec["job_id"]) == spec["job_id"],
                "Mixed heartbeat identities", "identity_mismatch")
        legacy += "job_id" not in row
        now = row["elapsed_s"]
        require(type(row["sequence"]) is int and row["sequence"] == count and
                type(now) in (int, float) and math.isfinite(now) and now >= previous,
                "Missing or out-of-order heartbeat", "invalid_history")
        stamp = _seconds(row["updated"])
        shifted |= stamp < previous_utc
        max_utc_gap = max(max_utc_gap, stamp - previous_utc)
        max_gap = max(max_gap, now - previous)
        previous, previous_utc, last = now, stamp, row
        quiet += row["health"] == "quiet"
    duration = marker["elapsed_s"]
    require(count and count == marker["samples"] and last == read(root / "heartbeat.json")
            and type(duration) in (int, float) and math.isfinite(duration) and duration >= previous,
            "Incomplete heartbeat history", "invalid_history")
    wall = _seconds(end) - _seconds(claim)
    max_gap = max(max_gap, duration - previous)
    max_utc_gap = max(max_utc_gap, _seconds(end) - previous_utc)
    limit = max(15, 3 * spec["interval_s"])
    alerts = []
    if max_gap > limit:
        alerts.append("heartbeat_gap")
    if shifted or _seconds(end) < previous_utc or abs(wall - duration) > 2:
        alerts.append("clock_disagreement")
    if spec["origin"] == "offline" and duration < spec.get("replay_seconds", 0):
        alerts.append("short_replay")
    return dict(heartbeats=count, quiet_samples=quiet, pass_events=passes, legacy_samples=legacy,
                claimed=claim, finished=end, elapsed_s=duration, utc_span_s=round(wall, 6),
                max_gap_s=round(max_gap, 3), max_utc_gap_s=round(max_utc_gap, 6),
                stale_threshold_s=limit, alerts=alerts)


def _inputs(root, spec):
    items = spec["sha256"]
    require("job.json" in items, "Job digest unavailable", "unverified_inputs")
    for name, digest in items.items():
        path = root / name
        require(not Path(name).is_absolute() and path.resolve().is_relative_to(root)
                and path.is_file() and not path.is_symlink() and _hash(path) == digest,
                f"Changed or unavailable input {name}", "changed_input")
    return len(items)


def _check_evidence(job, folder):
    for step in job.steps:
        path = folder / step.id
        require(path.resolve().is_relative_to(folder) and
                (not path.is_dir() or all(not p.is_symlink() for p in path.iterdir())),
                "Unexpected evidence link", "redirected_evidence")
    result = verify(job, folder)
    labels = {step.id: variation_label(folder / step.id) for step in job.steps
              if step.adapter == "hfss_eigenmode"}
    if labels:
        result["variation_labels"] = labels
    return result


def _comparison_hashes(folder):
    """Pin flat evidence sets without following a link to another tree."""
    require(folder.is_dir(), "Comparison evidence unavailable", "invalid_comparison")
    items = {}
    for step in sorted(folder.iterdir()):
        require(not step.is_symlink() and step.resolve().is_relative_to(folder),
                "Unexpected comparison link", "invalid_comparison")
        if step.is_dir():
            for item in sorted(step.iterdir()):
                require(not item.is_symlink(), "Unexpected comparison link", "invalid_comparison")
                if item.is_file():
                    items[item.relative_to(folder).as_posix()] = _hash(item)
    require(items, "No comparison exports", "invalid_comparison")
    return items


def _terminal(root, spec, published, result, comparison):
    marker = read(root / "finished.json")
    state = published["status"]
    require(marker.get("job_id") == spec["job_id"] and
            set(marker.get("reports_sha256", {})) == {"report.json", "report.md", "resume.json"}
            and all(published[k] == marker[k] for k in
                    ("worker_pid", "finished", "samples", "elapsed_s", "review_required", "stage")),
            "Missing or inconsistent publication identity or hashes", "unverified_publication")
    run = root / "run"
    stored = read(run / "result.json")
    require(stored.get("status") == state and stored.get("origin") == spec["origin"]
            and stored.get("checks", []) == published["checks"],
            "Worker result disagrees with the publication", "inconsistent_result")
    result["inputs_verified"] = _inputs(root, spec)
    result["history"] = history = _history(root, spec, marker, read(root / "owner.json"))
    result["records_verified"] = 0
    if "records_sha256" in marker:
        require(marker["records_sha256"] == {k: _hash(root / k) for k in AUDIT_RECORDS},
                "Worker records changed after publication", "changed_records")
        result["records_verified"] = len(AUDIT_RECORDS)
    job = load_job(root / "job.json")
    result["verification"] = fresh = _check_evidence(job, run / "evidence")
    if state in ("passed", "unchecked"):
        require(fresh["status"] == state and fresh["checks"] == published["checks"],
                "The fresh checks disagree with the worker", "verification_mismatch")
    # Never promote failed execution just because files happen to verify.
    result["recorded_error"] = published.get("error")
    diag = diagnose(run)
    result["diagnostics"] = {k: diag[k] for k in (
        "review_required", "logs_scanned", "mesh_files", "signals", "convergence", "solver_products", "version")}
    alerts = set(published["alerts"]) | set(diag["signals"]) | set(history["alerts"])
    if diag["signals"] != published.get("signals") or diag["convergence"] != published.get("convergence"):
        alerts.add("diagnostics_changed")
    if not diag["logs_scanned"] and not diag["mesh_files"]:
        alerts.add("no_log_or_mesh_coverage")
    if comparison is not None:
        folder = Path(comparison).resolve()
        require(folder.is_dir() and not folder.is_relative_to(root) and not root.is_relative_to(folder),
                "Provide a separate comparison evidence directory", "invalid_comparison")
        hashes = _comparison_hashes(folder)
        other = _check_evidence(job, folder)
        require(_comparison_hashes(folder) == hashes, "Comparison changed during verification",
                "comparison_changed")
        result["comparison"] = dict(other, directory=str(folder), sha256=hashes)
        result["comparison_status"] = other["status"]
        labels = fresh.get("variation_labels", {})
        result["different_variation_labels"] = [
            step for step, value in other.get("variation_labels", {}).items()
            if "label" in value and "label" in labels[step] and value["label"] != labels[step]["label"]
        ]
    require(read(root / "finished.json") == marker and read(root / "manifest.json") == spec
            and report(root) == published, "Publication changed during audit", "publication_changed")
    review = bool(alerts or published["review_required"] or diag["review_required"] or state != "passed")
    result.update(status=state, worker_pid=marker["worker_pid"], finished=marker["finished"],
                  reports_verified=len(marker["reports_sha256"]), review_required=review, alerts=sorted(alerts),
                  next_action="Inspect the findings and engineering assumptions." if review else
                              "Confirm the model and assumptions against the engineering objective.")


def audit_job(directory, *, job_id=None, comparison=None):
    """Recompute a published job locally. A comparison has its own independent verdict."""
    root = Path(directory).resolve()
    result = dict(schema=1, directory=str(root), status="unknown", status_scope="primary_job",
                  comparison_status="unknown" if comparison is not None else None, review_required=True,
                  automatic_resolve_allowed=False, physical_adequacy="not_assessed",
                  next_action="Inspect the original job and evidence. Do not resubmit.")
    try:
        spec = read(root / "manifest.json")
        result.update({k: spec[k] for k in ("job_id", "origin", "objective")})
        result["backend"] = spec.get("backend", spec["origin"])
        require(job_id is None or spec["job_id"] == job_id, "Unexpected job ID", "identity_mismatch")
        published = report(root)
        state = published["status"]
        result["recorded_status"] = published.get("recorded_status") or state
        if state in ("starting", "running", "unknown"):
            result["reason"] = published.get("reason") or "no_terminal_publication"
        else:
            _terminal(root, spec, published, result, comparison)
        json.dumps(result, allow_nan=False)
    except BridgeError as exc:
        result.update(reason=exc.code, error=exc.as_dict())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        result = dict(schema=1, directory=str(root), status="unknown", review_required=True,
                      reason="invalid_audit_record", detail=str(exc), automatic_resolve_allowed=False,
                      next_action="Inspect the original job and evidence. Do not resubmit.")
    result["checked_utc"] = utc()
    return result
