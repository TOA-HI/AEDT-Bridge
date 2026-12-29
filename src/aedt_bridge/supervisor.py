"""File-backed, one-worker-per-job supervision on a trusted local filesystem."""
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from uuid import uuid4

from .errors import BridgeError, require
from .jobs import load_job
from .process import resolve_exe
from .runner import _hash

AUDIT_RECORDS = ("manifest.json", "owner.json", "heartbeat.json", "telemetry.jsonl",
                 "events.jsonl", "run/result.json", "run/diagnostics.json")


def utc():
    return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def write(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                   encoding="utf-8")
    for attempt in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.03)


def append(path, data):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(data, allow_nan=False) + "\n")


def _snapshot(src, dst):
    require(src.is_file() and not src.is_symlink(), f"Expected a regular file at {src}", "input_error")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    digest = _hash(dst)
    require(digest == _hash(src), f"Input changed during staging: {src}", "unstable_source")
    return digest


def _recordings(src, job):
    for step in job.steps:
        for item in (src / "evidence" / step.id).glob("*"):
            if item.is_file() and item.name in {"native.csv", "native.eig", "matrix.csv",
                                               "report.csv", "convergence.EMConvData", "mesh.profile"}:
                yield item
    for pattern in ("processes/*/process.log", "processes/*/validation*.log",
                    "model/*.batchinfo/*.log", "model/*.aedtresults/**/*.g3derr"):
        for item in src.glob(pattern):
            if item.is_file():
                yield item


def _launch_detached(root, module, log):
    """Start one package-owned entry point with the current interpreter."""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    flags = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == "nt" else {"start_new_session": True})
    with (root / log).open("xb") as stream:
        return subprocess.Popen([sys.executable, "-B", "-m", module, str(root)],
                                cwd=Path(__file__).resolve().parents[1], env=env,
                                stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                close_fds=True, **flags)


def _spawn(root):
    return _launch_detached(root, "aedt_bridge._worker", "worker.log")


def submit(job_file, directory, *, executable=None, replay=None, replay_seconds=0,
           interval_s=30, quiet_s=1800, solve_timeout_s=None, objective="",
           script=None, interpreter=None, new_project=False):
    """Reserve a unique directory, freeze inputs and wait only for worker acknowledgement."""
    root = Path(directory).resolve()
    job = load_job(job_file)
    require(job.steps, "Submission requires at least one step")
    require(type(interval_s) is int and 1 <= interval_s <= 3600 and
            type(quiet_s) is int and interval_s <= quiet_s <= 604800, "Invalid sampling or quiet period")
    require(isinstance(objective, str) and len(objective) <= 2000, "Objective exceeds 2000 characters")
    require(type(replay_seconds) is int and 0 <= replay_seconds <= 86400, "Invalid replay duration")
    require(type(new_project) is bool, "Expected boolean new_project")
    if script is not None:
        require(replay is None and executable is None, "Scripts cannot be combined with --exe or --replay")
        require(not (job.variables or job.edits or job.license_retries),
                "Configure edits and variables inside the script. Script jobs do not retry.")
        script = Path(script).absolute()
        # Resolving a Unix venv symlink would silently select the system interpreter.
        interpreter = Path(interpreter or sys.executable).absolute()
        require(script.suffix.lower() == ".py" and script.is_file() and not script.is_symlink(),
                "Select one trusted regular .py file")
        require(interpreter.is_file() and os.access(interpreter, os.X_OK), "Invalid Python interpreter")
    else:
        require(interpreter is None and not new_project, "--python and --new-project require --script")
    if replay is not None:
        require(executable is None and solve_timeout_s is None, "Replay forbids live options")
        source = Path(replay).resolve()
        require((source / "evidence").is_dir() and not root.is_relative_to(source),
                "Replay needs a run containing evidence/ and a separate destination", "input_error")
    else:
        require(not replay_seconds, "Delay is only available in offline replay")
        require(type(solve_timeout_s) is int and 0 <= solve_timeout_s <= 604800,
                "Live submission requires --solve-timeout-s (0 for no batch cutoff, up to 604800)")
        source = Path(job.project)
        if not new_project:
            require(source.is_file() and not root.is_relative_to(source.with_suffix(".aedtresults")),
                    "Check the project and output paths", "input_error")
            require(not Path(str(source) + ".lock").exists(), "Source is locked", "locked")
        if script is None:
            executable = resolve_exe(executable)
    try:
        root.mkdir(parents=True, mode=0o700)
    except FileExistsError as exc:
        raise BridgeError("destination_exists", "Check status of the existing job before doing anything else.") from exc
    spec = asdict(job)
    hashes = {}
    if replay is None:
        spec["project"] = "input/" + source.name
        if not new_project:
            hashes[spec["project"]] = _snapshot(source, root / spec["project"])
            require(not Path(str(source) + ".lock").exists(), "Project locked during staging", "locked")
        if script is not None:
            hashes["input/script.py"] = _snapshot(script, root / "input/script.py")
    else:
        for item in _recordings(source, job):
            rel = "run/" + item.relative_to(source).as_posix()
            hashes[rel] = _snapshot(item, root / rel)
    write(root / "job.json", spec)
    hashes["job.json"] = _hash(root / "job.json")
    manifest = dict(schema=1, job_id=uuid4().hex, created=utc(), source=None if new_project else str(source),
                    objective=objective, executable=executable, sha256=hashes,
                    origin="offline" if replay is not None else "live", replay_seconds=replay_seconds,
                    interval_s=interval_s, quiet_s=quiet_s, solve_timeout_s=solve_timeout_s)
    manifest["backend"] = "script" if script else ("replay" if replay else "native")
    if script:
        manifest.update(interpreter=str(interpreter), script_source=str(script), new_project=new_project)
    write(root / "manifest.json", manifest)
    proc = _spawn(root)
    # Reap the worker in long-lived Python clients without delaying CLI shutdown.
    if proc is not None:
        threading.Thread(target=proc.wait, daemon=True).start()
    if _acknowledged(root, proc):
        return status(root)
    raise BridgeError("startup_unconfirmed", f"Check {root} and worker.log. Do not submit again automatically.")


def _acknowledged(root, proc):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if (root / "heartbeat.json").exists():
            return True
        if proc is not None and proc.returncode is not None:
            return (root / "heartbeat.json").exists()
        time.sleep(.05)
    return False


def _uncertain(base, reason, recorded=None):
    return dict(base, status="unknown", review_required=True, ownership="unconfirmed",
                reason=reason, recorded_status=recorded,
                next_action="Inspect original job, worker log and ownership. Do not resubmit.")


def _terminal(root, base, marker, detailed, expected_job_hash):
    if not isinstance(marker, dict) or marker.get("job_id", base["job_id"]) != base["job_id"]:
        return _uncertain(base, "invalid_completion_marker")
    state = marker.get("status")
    if state not in ("failed", "interrupted", "passed", "unchecked") or not marker.get("finished"):
        return _uncertain(base, "invalid_completion_marker")
    try:
        for name in ("report.json", "resume.json", "report.md"):
            path = root / name
            if "reports_sha256" in marker and _hash(path) != marker["reports_sha256"][name]:
                return _uncertain(base, "changed_" + name, state)
        result, resume = read(root / "report.json"), read(root / "resume.json")
        for record in (result, resume):
            if not isinstance(record, dict) or any(record.get(k) != base[k] for k in
                                                   ("job_id", "objective", "origin")) or (
                    record.get("status") != state or record.get("review_required") != marker["review_required"]):
                return _uncertain(base, "inconsistent_handoff", state)
        if (result.get("finished") != marker["finished"] or
                result.get("alerts") != marker.get("alerts") or
                not isinstance(result.get("checks"), list) or
                resume.get("automatic_resolve_allowed") is not False or
                "Job " + base["job_id"] not in (root / "report.md").read_text("utf-8").splitlines()):
            return _uncertain(base, "inconsistent_reports", state)
        if state == "passed":
            if expected_job_hash and _hash(root / "job.json") != expected_job_hash:
                return _uncertain(base, "changed_job", state)
            steps = [s.id for s in load_job(root / "job.json").ordered()]
            if not steps or steps != resume["completed_checks"] or steps != [
                    c["step"] for c in result["checks"] if c["status"] == "passed"]:
                return _uncertain(base, "incomplete_checks", state)
            for check in result["checks"]:
                folder = root / "run" / "evidence" / check["step"]
                if (check["status"] != "passed" or not isinstance(check["sha256"], dict)
                        or not check["sha256"]):
                    return _uncertain(base, "incomplete_checks", state)
                for name, digest in check["sha256"].items():
                    if (Path(name).name != name or not (folder / name).is_file() or
                            (detailed and _hash(folder / name) != digest)):
                        return _uncertain(base, "missing_or_changed_export", state)
        return result if detailed else {**base, **marker}
    except (OSError, ValueError, KeyError, TypeError, BridgeError):
        return _uncertain(base, "incomplete_publication", state)


def _snapshot_status(directory, detailed):
    root = Path(directory).resolve()
    base = dict(directory=str(root))
    try:
        manifest = read(root / "manifest.json")
        if (not isinstance(manifest, dict) or
                not all(isinstance(manifest.get(k), str) for k in ("job_id", "origin", "objective", "created"))
                or not manifest["job_id"] or manifest["origin"] not in ("live", "offline")
                or type(manifest.get("interval_s")) is not int or not 1 <= manifest["interval_s"] <= 3600
                or not isinstance(manifest.get("sha256", {}), dict)):
            return _uncertain(base, "invalid_manifest")
        base.update(job_id=manifest["job_id"], origin=manifest["origin"],
                    objective=manifest["objective"], created=manifest["created"],
                    backend=manifest.get("backend", manifest["origin"]))
        if (root / "finished.json").exists():
            return _terminal(root, base, read(root / "finished.json"), detailed,
                             manifest.get("sha256", {}).get("job.json"))
        if any((root / name).exists() for name in ("report.json", "resume.json", "report.md")):
            return _uncertain(base, "publication_pending")
        beat = read(root / "heartbeat.json", {})
        if (not isinstance(beat, dict) or (beat and not beat.get("updated")) or
                beat.pop("job_id", base["job_id"]) != base["job_id"] or
                (set(base) | {"status", "ownership", "next_action", "review_required",
                              "stale", "heartbeat_age_s"}).intersection(beat)):
            return _uncertain(base, "invalid_heartbeat")
        stamp = datetime.fromisoformat(beat.get("updated", base["created"])).timestamp()
    except (OSError, TypeError, ValueError, OverflowError):
        return _uncertain(base, "unreadable_worker_record")
    age = round(time.time() - stamp, 2)
    stale = age < -5 or age > max(15, 3 * manifest["interval_s"])
    state = "unknown" if stale else ("running" if beat else "starting")
    return dict(base, **beat, status=state, heartbeat_age_s=age, stale=stale,
                next_action="Inspect ownership before any further action." if stale else
                            "Read status later. Leave the running job alone.",
                review_required=stale or bool(beat.get("alerts")),
                ownership="unconfirmed" if stale or not beat else "acknowledged")


def status(directory):
    return _snapshot_status(directory, False)


def report(directory):
    return _snapshot_status(directory, True)


def list_jobs(directory):
    folder = Path(directory)
    require(folder.is_dir(), "Jobs directory unavailable", "input_error")
    jobs = []
    for path in sorted(folder.glob("*/manifest.json")):
        try:
            jobs.append(status(path.parent))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            jobs.append(dict(directory=str(path.parent), status="unknown", error=str(exc)))
    return {"jobs": jobs}
