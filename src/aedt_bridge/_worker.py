"""One worker owns one directory. Never dispatch commands from solver messages."""
import json
import os
from pathlib import Path
import sys
import time
import traceback

from .diagnostics import diagnose
from .errors import BridgeError, require
from .jobs import load_job
from .monitor import Monitor
from .runner import _hash, execute, verify
from .supervisor import AUDIT_RECORDS, append, read, utc, write
from .script import run_script


def _replay(job, root, duration):
    write(root / "result.json", dict(status="running", origin="offline", stage="replay"))
    time.sleep(duration)
    result = verify(job, root / "evidence")
    result["stage"] = "verify"
    write(root / "result.json", result)
    return result


def _markdown(report):
    def literal(value):
        return "    " + json.dumps(value, ensure_ascii=False, allow_nan=False)

    lines = ["# AEDT job report", "", "Job " + report["job_id"], "",
             "**" + report["origin"].upper() + " · " + report["status"].upper() + "**", "",
             f"Elapsed time {report['elapsed_s']} seconds across {report['samples']} samples", "",
             "Review required" if report["review_required"] else "No review flags detected", "",
             "## Requested objective", "", literal(report["objective"]), "",
             "## Readouts and checks", ""]
    if report.get("error"):
        lines += [literal(report["error"]), ""]
    if report.get("execution"):
        receipt = report["execution"]
        lines += [f"Python script exit code {receipt['exit_code']}", "",
                  literal(receipt.get("environment")), ""]
    for step in report["checks"]:
        lines += ["### " + step["step"] + " / " + step["status"], ""]
        values = step.get("readout", {})
        if "frequencies_ghz" in values:
            lines += ["| Mode | GHz | Reference GHz | Absolute error % |", "|---|---:|---:|---:|"]
            for i, freq in enumerate(values["frequencies_ghz"]):
                ref = values["reference_ghz"][i] if "reference_ghz" in values else "—"
                err = f"{values['absolute_error_pct'][i]:.5g}" if "absolute_error_pct" in values else "—"
                lines.append(f"| {i+1} | {freq} | {ref} | {err} |")
            lines.append("")
        else:
            lines += [literal(step.get("error", values or "Unchecked")), ""]
    lines += ["## Numerical convergence", ""]
    for name, trace in report["convergence"].items():
        lines += [f"**{name}** · {trace['pass_count']} passes · converged {trace['converged']}", "",
                  f"Target {trace.get('target_pct', 'unknown')} % · required consecutive passes "
                  f"{trace.get('required_consecutive', 'unknown')}", "",
                  "| Recent pass | Tetrahedra | Maximum delta % |", "|---|---:|---:|"]
        for row in trace["last_passes"]:
            lines.append(f"| {row.get('pass', '—')} | {row.get('tetrahedra', '—')} | {row.get('delta_pct', '—')} |")
        lines.append("")
    if not report["convergence"]:
        lines += ["No adaptive convergence trace available.", ""]
    if report["peak_sampled_rss_bytes"]:
        lines += [f"Peak sampled process-tree RSS {report['peak_sampled_rss_bytes'] / 2**20:.1f} MiB", ""]
    copies = sum(len(f.get("identical_copies", [])) for f in report["mesh_files"])
    lines += [f"Logs scanned {report['logs_scanned']} · distinct mesh flag files {len(report['mesh_files'])}"
              f" · identical copies {copies}", ""]
    if report["solver_products"]:
        lines += ["Recorded solver products", "", literal(report["solver_products"]), ""]
    lines += ["## Review signals", "", literal(report["alerts"]), ""]
    for key, group in report["signals"].items():
        lines += [f"- {key} ({group['count']})", ""]
        if group["examples"]:
            lines += [literal(group["examples"][0]), ""]
    lines += ["## Continuation", "", *("- " + line for line in report["next_checks"]), "",
              "See resume.json, run/result.json and run/diagnostics.json for details.", "",
              "Numerical agreement does not prove physical validity.", ""]
    return "\n".join(lines)


def _publish(root, spec, monitor, result, diag):
    signals = diag.get("signals", {})
    alerts = sorted(set(signals) | monitor.alerts)
    if not diag.get("logs_scanned") and not diag.get("mesh_files"):
        alerts.append("no_log_or_mesh_coverage")
    state = result["status"]
    review = bool(alerts or diag.get("review_required", True) or state != "passed")
    pending = []
    if state != "passed":
        pending.append("Inspect failed or unchecked steps and process logs before considering any new solve.")
    if review:
        pending.append("Check diagnostic coverage and warning locations against the intended design and setup.")
    pending.append("Compare verified values and model assumptions with the requested engineering objective.")
    final = dict(status=state, stage=result.get("stage"), finished=utc(), worker_pid=os.getpid(),
                 elapsed_s=round(time.monotonic() - monitor.start, 2), samples=monitor.samples,
                 review_required=review, alerts=alerts)
    report = dict(final, job_id=spec["job_id"], origin=spec["origin"], objective=spec["objective"],
                  backend=spec.get("backend", spec["origin"]), execution=result.get("execution"),
                  checks=result.get("checks", []), error=result.get("error"), signals=signals,
                  convergence=diag.get("convergence", {}), next_checks=pending,
                  sampled_stages=monitor.stages, peak_sampled_rss_bytes=monitor.peak_rss or None,
                  desktop_version=diag.get("version"), solver_products=diag.get("solver_products", []),
                  logs_scanned=diag.get("logs_scanned"), mesh_files=diag.get("mesh_files", []))
    write(root / "report.json", report)
    temp = root / "report.md.tmp"
    temp.write_text(_markdown(report), encoding="utf-8")
    temp.replace(root / "report.md")
    write(root / "resume.json", dict(job_id=spec["job_id"], origin=spec["origin"], status=state,
          objective=spec["objective"], completed_checks=[s["step"] for s in report["checks"]
                                                        if s["status"] == "passed"],
          pending_review=pending, review_required=review, automatic_resolve_allowed=False,
          files=["job.json", "report.json", "run/result.json", "run/diagnostics.json"]))
    append(root / "events.jsonl", dict(time=utc(), event="finished", **final))
    write(root / "finished.json", dict(
        final, job_id=spec["job_id"],
        reports_sha256={name: _hash(root / name) for name in ("report.json", "report.md", "resume.json")},
        records_sha256={name: _hash(root / name) for name in AUDIT_RECORDS}))


def work(root):
    with (root / "owner.json").open("x", encoding="utf-8") as owner:
        json.dump(dict(pid=os.getpid(), started=utc()), owner)
    spec = read(root / "manifest.json")
    monitor = Monitor(root, spec)
    run = root / "run"
    append(root / "events.jsonl", dict(time=utc(), event="claimed", pid=os.getpid()))
    monitor.begin()
    try:
        try:
            for rel, digest in spec["sha256"].items():
                require(_hash(root / rel) == digest, f"Staged file changed: {rel}", "unstable_source")
            job = load_job(root / "job.json")
            if spec["origin"] == "offline":
                run.mkdir(exist_ok=True)
                result = _replay(job, run, spec["replay_seconds"])
            elif spec.get("backend") == "script":
                result = run_script(job, root, spec)
            else:
                require(spec["origin"] == "live", "Unknown execution origin")
                result = execute(job, run, action="solve", executable=spec["executable"],
                                 solve_timeout_s=spec["solve_timeout_s"])
        except (Exception, KeyboardInterrupt) as exc:
            if not isinstance(exc, BridgeError):
                traceback.print_exc()
            run.mkdir(exist_ok=True)
            result = read(run / "result.json", {})
            if result.get("status") not in {"failed", "interrupted"}:
                error = exc if isinstance(exc, BridgeError) else BridgeError("worker_error", str(exc))
                result.update(status="failed", origin=spec["origin"], error=error.as_dict())
                write(run / "result.json", result)
        try:
            diag = read(run / "diagnostics.json", {}) or diagnose(run)
            write(run / "diagnostics.json", diag)
        except Exception as exc:
            monitor.alerts.add("diagnostics_unavailable")
            diag = {"review_required": True, "error": str(exc)}
            write(run / "diagnostics.json", diag)
    finally:
        monitor.end()
    _publish(root, spec, monitor, result, diag)


if __name__ == "__main__":
    work(Path(sys.argv[1]))
