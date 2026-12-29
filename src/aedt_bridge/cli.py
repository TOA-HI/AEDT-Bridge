"""One JSON response on stdout. Logs and large arrays stay in the run directory."""
import argparse
import csv
import json
import os
from pathlib import Path
import tempfile

from . import BridgeError, diagnose, discover, execute, load_job, plan, verify
from .supervisor import list_jobs, report, status, submit
from .audit import audit_job
from .watchdog import watch, watch_status


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise BridgeError("usage", message)


def _parser():
    parser = Parser(prog="aedt-bridge")
    sub = parser.add_subparsers(dest="command", required=True)
    output = Parser(add_help=False)
    output.add_argument("--json-out", type=Path, metavar="NEW_FILE",
                        help="Also save the response to a new UTF-8 file without shell redirection")
    sub.add_parser("doctor", parents=[output], help="Discover local AEDT binaries without launching them")
    sub.add_parser("schema", parents=[output], help="Print the built-in job JSON Schema")
    diag = sub.add_parser("diagnose", parents=[output], help="Inspect local progress, warnings and convergence")
    diag.add_argument("directory", type=Path, metavar="RUN_OR_LOG")
    for action in ("list", "status", "report", "watch-status"):
        sub.add_parser(action, parents=[output]).add_argument("directory", type=Path)
    check = Parser(add_help=False)
    check.add_argument("directory", type=Path, metavar="JOB_DIR")
    check.add_argument("--job-id", help="Require this job identity")
    check.add_argument("--comparison", type=Path, metavar="EVIDENCE", help="Check another export set separately")
    sub.add_parser("audit", parents=[check, output], help="Recompute a completed job without AEDT")
    preview = Parser(add_help=False)
    preview.add_argument("directory", type=Path, metavar="JOB_DIR")
    preview.add_argument("--watch", type=Path, required=True, metavar="WATCH_DIR")
    preview.add_argument("--job-id", required=True)
    preview.add_argument("--watch-id", required=True)
    preview.add_argument("--comparison", type=Path, metavar="EVIDENCE")
    sub.add_parser("wake-check", parents=[preview], help="Preview a verified notice without contacting a client")
    receipt = sub.add_parser("wake-status", parents=[preview],
                             help="Read an existing review receipt without contacting a client")
    receipt.add_argument("--platform", type=str.lower, choices=("codex", "dsh"), required=True)
    receipt.add_argument("--ledger", type=Path, required=True, metavar="LEDGER")
    observer = sub.add_parser("watch", parents=[check, output], help="Wait for an existing job and audit it once")
    observer.add_argument("--out", type=Path, required=True, metavar="NEW_WATCH_DIR")
    observer.add_argument("--timeout-s", type=int, required=True, help="Observation budget only, 1 to 604800")
    observer.add_argument("--poll-s", type=int, default=10, help="Local poll period in seconds (default 10)")
    observer.add_argument("--detach", action="store_true", help="Return after the observer's first receipt")
    background = sub.add_parser("submit", parents=[output], help="Start an independent solve or offline replay")
    background.add_argument("job", type=Path)
    background.add_argument("--out", type=Path, required=True)
    background.add_argument("--exe")
    background.add_argument("--script", type=Path, help="Run one trusted Python script instead of native batch")
    background.add_argument("--python", type=Path, help="Python interpreter for --script")
    background.add_argument("--new-project", action="store_true", help="Script creates a fresh model")
    background.add_argument("--objective", default="")
    background.add_argument("--solve-timeout-s", type=int, help="Required for live solves. 0 disables the batch cutoff")
    background.add_argument("--interval-s", type=int, default=30)
    background.add_argument("--quiet-s", type=int, default=1800)
    background.add_argument("--replay", type=Path, metavar="RECORDED_RUN")
    background.add_argument("--replay-seconds", type=int, default=0)
    for action in ("plan", "verify", "inspect", "validate", "solve", "extract"):
        p = sub.add_parser(action, parents=[output] if action in ("plan", "verify") else [])
        p.add_argument("job", type=Path)
        if action == "verify":
            p.add_argument("evidence", type=Path)
        if action in ("inspect", "validate", "solve", "extract"):
            p.add_argument("--out", type=Path, required=True)
            p.add_argument("--exe", type=Path)
    return parser


def _invoke(args):
    try:
        if args.command == "doctor":
            result = discover()
        elif args.command == "submit":
            result = submit(args.job, args.out, executable=args.exe, objective=args.objective,
                            script=args.script, interpreter=args.python, new_project=args.new_project,
                            solve_timeout_s=args.solve_timeout_s, interval_s=args.interval_s,
                            quiet_s=args.quiet_s, replay=args.replay, replay_seconds=args.replay_seconds)
        elif args.command in ("status", "report", "list", "watch-status"):
            result = {"status": status, "report": report, "list": list_jobs,
                      "watch-status": watch_status}[args.command](args.directory)
        elif args.command == "audit":
            result = audit_job(args.directory, job_id=args.job_id, comparison=args.comparison)
        elif args.command in ("wake-check", "wake-status"):
            from .wakeup import WatchRef, inspect_watch, wake_status
            ref = WatchRef(args.directory, args.watch, args.job_id, args.watch_id, args.comparison)
            if args.command == "wake-check":
                result = inspect_watch(ref)
                return result, {"ready": 0, "waiting": 3, "held": 4}[result["status"]]
            result = wake_status(ref, platform=args.platform, ledger=args.ledger)
            code = {"completed": 0, "rejected": 1, "waiting": 3, "deferred": 3, "accepted": 3}
            return result, code.get(result["status"], 4)
        elif args.command == "watch":
            result = watch(args.directory, args.out, job_id=args.job_id, comparison=args.comparison,
                           timeout_s=args.timeout_s, poll_s=args.poll_s, detach=args.detach)
        elif args.command == "diagnose":
            result = diagnose(args.directory)
        elif args.command == "schema":
            result = json.loads(Path(__file__).with_name("job.schema.json").read_text("utf-8"))
        else:
            job = load_job(args.job)
            if args.command == "plan":
                result = plan(job)
            elif args.command == "verify":
                result = verify(job, args.evidence)
            else:
                result = execute(job, args.out, action=args.command, executable=args.exe)
        code = {"failed": 1, "interrupted": 1, "unchecked": 3, "unknown": 4}.get(result.get("status"), 0)
    except (BridgeError, OSError, ValueError, csv.Error) as exc:
        error = exc if isinstance(exc, BridgeError) else BridgeError("input_error", str(exc))
        result = {"status": "failed", "error": error.as_dict()}
        code = 2 if error.code in {"invalid_job", "usage", "input_error"} else 1
    return result, code


def _stage_receipt(args):
    """Check for collisions and test the parent before attempting a launch."""
    target = args.json_out
    if os.path.lexists(target):
        raise FileExistsError(f"Receipt already exists: {target}")
    if os.name == "nt":
        reserved = getattr(os.path, "isreserved", None)
        if (reserved(target) if reserved else target.is_reserved()) or any(
                c in target.name for c in '<>:"|?*') or target.name.endswith((" ", ".")):
            raise ValueError("Invalid Windows receipt name")
    path = target.resolve()
    out = args.out.resolve()
    if path.is_relative_to(out) or out.is_relative_to(path):
        raise ValueError("Keep the receipt separate from --out")
    if args.command == "watch":
        protected = (args.directory, args.comparison)
    else:
        protected = (args.job, args.script, args.replay / "evidence" if args.replay else None)
    if any(parent and path.is_relative_to(parent.resolve()) for parent in protected):
        raise ValueError("Keep the receipt separate from the job and evidence")
    # No empty public receipt during a long foreground watch.
    return tempfile.NamedTemporaryFile(dir=target.parent, prefix=".receipt-", delete=False,
                                       mode="w", encoding="utf-8", newline="\n")


def _launch_with_receipt(args):
    """Publish without replacing another writer's receipt or repeating a launch."""
    try:
        stream = _stage_receipt(args)
    except (OSError, ValueError, RuntimeError) as exc:
        error = BridgeError("output_error", str(exc),
                            f"{args.command} was not called. Choose a fresh file in an existing directory.")
        return {"status": "failed", "error": error.as_dict(), "action_attempted": False}, 2
    staged = Path(stream.name)
    result = None
    try:
        with stream:
            result, code = _invoke(args)
            stream.write(json.dumps(result, allow_nan=False) + "\n")
        # Both operations fail if another process claimed the destination.
        if os.name == "nt":
            staged.rename(args.json_out)
        else:
            os.link(staged, args.json_out)
        return result, code
    except OSError as exc:
        recover = "list and status" if args.command == "submit" else "watch-status"
        error = BridgeError("output_error", str(exc),
                            f"Check result and use {recover} on the original paths. Do not retry automatically.")
        return {"status": "failed", "error": error.as_dict(), "action_attempted": True,
                "result": result}, 2
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            # Cleanup cannot change the outcome of an already dispatched action.
            pass


def main(argv=None):
    try:
        args = _parser().parse_args(argv)
    except BridgeError as exc:
        print(json.dumps({"status": "failed", "error": exc.as_dict()}))
        return 2
    target = getattr(args, "json_out", None)
    launch_receipt = target is not None and args.command in {"submit", "watch"}
    result, code = _launch_with_receipt(args) if launch_receipt else _invoke(args)
    response = json.dumps(result, allow_nan=False)
    if target is not None and not launch_receipt:
        try:
            with target.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(response + "\n")
        except OSError as exc:
            error = BridgeError("output_error", str(exc), "Choose a new file in an existing directory.")
            response = json.dumps({"status": "failed", "error": error.as_dict(), "result": result})
            code = 2
    print(response)
    return code
