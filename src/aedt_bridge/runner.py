"""Local, serial execution. A fresh working directory owns each attempt."""
import csv
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import time

from .adapters import lookup
from .diagnostics import diagnose
from .embedded import render, snapshot
from .errors import BridgeError, require
from .jobs import Job, plan
from .process import discover, launch, resolve_exe


def _save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _check(step, folder, steps):
    reader = lookup(step.adapter).read
    if not reader:
        return {"status": "unchecked", "step": step.id}
    try:
        data = reader(step, folder, steps)
        return {"status": "passed", "step": step.id, "adapter": step.adapter,
                "readout": data, "sha256": {p.name: _hash(p) for p in sorted(folder.iterdir())
                                            if p.is_file()}}
    except BridgeError:
        raise
    except (OSError, ValueError, OverflowError, csv.Error) as exc:
        raise BridgeError("invalid_evidence", f"{step.id}: {exc}") from exc


def verify(job: Job, evidence: str | Path):
    """Check pre-exported evidence. Never loads a project or executes AEDT."""
    order = job.ordered()
    require(order, "No steps to verify")
    steps = {s.id: s for s in order}
    checks = []
    for step in order:
        try:
            checks.append(_check(step, Path(evidence) / step.id, steps))
        except BridgeError as exc:
            failed = {"status": "failed", "step": step.id, "error": exc.as_dict()}
            if exc.readout is not None:
                failed.update(adapter=step.adapter, readout=exc.readout)
            checks.append(failed)
    status = ("failed" if any(c["status"] == "failed" for c in checks)
              else "unchecked" if any(c["status"] == "unchecked" for c in checks)
              else "passed")
    return {"origin": "offline", "status": status, "checks": checks}


class _Run:
    def __init__(self, job, root, exe, action):
        self.job, self.root, self.exe = job, root, exe
        self.project = root / "model" / Path(job.project).name
        self.state = {"origin": "live", "status": "running", "action": action,
                      "directory": str(root), "executable": exe, "checks": []}

    def update(self, **fields):
        self.state.update(fields, updated=datetime.now(timezone.utc).isoformat())
        _save(self.root / "result.json", self.state)
        with (self.root / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": self.state["updated"], **fields}) + "\n")

    def process(self, name, cfg=None, exporter=None, selector=None):
        for attempt in range(self.job.license_retries + 1):
            folder = self.root / "processes" / f"{name}-{attempt + 1}"
            folder.mkdir(parents=True)
            argv = [self.exe, "-ng"]
            if cfg is not None:
                journal = folder / "journal.py"
                journal.write_text(render({**cfg, "project": str(self.project)}, folder, self.scripts[exporter]),
                                   encoding="utf-8")
                argv += ["-RunScriptAndExit", str(journal)]
            else:
                argv += ["-BatchSolve", selector, "-Local", "-monitor", str(self.project)]
            self.update(stage=name, attempt=attempt + 1, argv=argv)
            try:
                timeout = self.solve_timeout if selector is not None else self.job.timeout_s
                launch(argv, self.project.parent, folder / "process.log", timeout)
            except BridgeError as exc:
                detail = folder / "exception.txt"
                if detail.is_file() and exc.code == "aedt_failed":
                    lines = detail.read_text(errors="replace").strip().splitlines()
                    if lines:
                        message = lines[-1][:500]
                        code = "missing_setup" if "Unknown setup " in message else "journal_failed"
                        raise BridgeError(code, message, "Inspect inventory and the failed stage logs.") from exc
                # No automatic re-solve: partial results must never count as a fresh run.
                if (exc.code != "license_unavailable" or selector is not None
                        or attempt >= self.job.license_retries
                        or Path(str(self.project) + ".lock").exists()):
                    raise
                self.update(retry_reason=exc.code)
                time.sleep(5 * 2 ** attempt)
                continue
            if cfg is not None:
                receipt = folder / "receipt.json"
                require(receipt.exists() and not (folder / "exception.txt").exists(),
                        f"No successful receipt for {name}", "missing_receipt")
                payload = json.loads(receipt.read_text(encoding="utf-8"))
                return folder, payload
            return folder, None

    def run(self, action):
        job = self.job
        self.scripts = {None: snapshot()}
        if action in ("solve", "extract"):
            for step in job.steps:
                exporter = lookup(step.adapter).export
                if exporter and exporter not in self.scripts:
                    self.scripts[exporter] = snapshot(exporter)
        source = Path(job.project).resolve()
        require(source.is_file(), f"Missing project {source}", "missing_project")
        require(not Path(str(source) + ".lock").exists(), "Source project is locked", "locked")
        require(not self.root.is_relative_to(source.with_suffix(".aedtresults")),
                "Keep working directory outside source results")
        self.project.parent.mkdir()
        shutil.copyfile(source, self.project)
        if action == "extract":
            results = source.with_suffix(".aedtresults")
            require(results.is_dir() and not results.is_symlink(),
                    "Expected matching .aedtresults directory", "missing_results")
            size = 0
            for path in results.rglob("*"):
                require(not path.is_symlink(), "Results must be self-contained", "linked_results")
                if path.is_file():
                    size += path.stat().st_size
            require(shutil.disk_usage(self.root).free > size, "Insufficient staging space", "disk_full")
            shutil.copytree(results, self.project.with_suffix(".aedtresults"))
        digest = _hash(self.project)
        require(digest == _hash(source) and not Path(str(source) + ".lock").exists(),
                "Source changed during staging", "unstable_source")
        self.update(project_sha256=digest)
        cfg = {"action": "inspect" if action == "inspect" else "prepare",
               "edits": [] if action == "inspect" else job.edits,
               "variables": {} if action == "inspect" else job.variables,
               "steps": [] if action == "inspect" else [asdict(s) for s in job.steps]}
        _, result = self.process("prepare", cfg)
        require(isinstance(result, dict) and "inventory" in result, "Missing inventory", "missing_receipt")
        _save(self.root / "inventory.json", result)
        if action == "inspect":
            self.update(status="inspected", inventory=result)
            return
        targets = set(job.variables) | {s.design for s in job.steps} | {e["design"] for e in job.edits}
        require(all(result["inventory"].get(k, {}).get("validated") is True for k in targets),
                "Missing design validation", "validation_failed")
        if action == "validate":
            self.update(status="validated")
            return
        steps = {s.id: s for s in job.steps}
        for step in job.ordered():
            if action == "solve":
                self.process("solve-" + step.id, selector=step.selector)
            adapter = lookup(step.adapter)
            folder = self.root / "evidence" / step.id
            folder.mkdir(parents=True)
            if adapter.export:
                out, receipt = self.process("export-" + step.id,
                                            {"action": "export", "step": asdict(step)},
                                            adapter.export)
                require(receipt == {"exported": step.id}, "Unexpected export receipt",
                        "missing_receipt")
                for path in out.iterdir():
                    if path.name not in {"receipt.json", "process.log", "process.pid.json",
                                         "journal.log", "journal.py"} and path.is_file():
                        shutil.copyfile(path, folder / path.name)
            self.update(stage="check-" + step.id)
            if adapter.collect:
                adapter.collect(step, self.project, folder)
            self.state["checks"].append(_check(step, folder, steps))
            self.update(completed_step=step.id)
        status = "unchecked" if any(c["status"] == "unchecked" for c in self.state["checks"]) else "passed"
        self.update(status=status)


def execute(job: Job, directory: str | Path, *, action: str, executable=None,
            solve_timeout_s: int | None = None):
    """Explicit live action, always on a private copy. Returns state or raises BridgeError."""
    require(action in {"inspect", "validate", "solve", "extract"}, "Unknown action")
    schedule = plan(job)
    if solve_timeout_s is not None:
        require(type(solve_timeout_s) is int and 0 <= solve_timeout_s <= 604800,
                "Use 0 for unlimited batch time or a positive number of seconds up to 604800")
        schedule["solve_timeout_s"] = solve_timeout_s
    if action == "extract":
        require(job.steps and not job.variables and not job.edits
                and all(s.adapter != "generic" for s in job.steps),
                "Extraction needs readout steps and forbids edits")
    require(action != "solve" or job.steps, "A solve requires explicit steps")
    root = Path(directory).resolve()
    require(not root.is_relative_to(Path(job.project).resolve().with_suffix(".aedtresults")),
            "Choose a destination outside the original results")
    exe = resolve_exe(executable)
    try:
        root.mkdir(parents=True)
    except FileExistsError as exc:
        raise BridgeError("destination_exists", "Choose a new run directory") from exc
    run = _Run(job, root, exe, action)
    run.solve_timeout = job.timeout_s if solve_timeout_s is None else solve_timeout_s or None
    _save(root / "plan.json", schedule)
    run.update(stage="stage")
    try:
        run.run(action)
    except Exception as exc:
        error = exc if isinstance(exc, BridgeError) else BridgeError("execution_error", str(exc))
        run.update(status="failed", error=error.as_dict())
        if error is exc:
            raise
        raise error from exc
    except KeyboardInterrupt:
        run.update(status="interrupted")
        raise
    finally:
        try:
            summary = diagnose(root)
            _save(root / "diagnostics.json", summary)
            run.update(review_required=summary["review_required"],
                       signal_types=sorted(summary["signals"]))
        except (OSError, ValueError, BridgeError) as exc:
            run.update(review_required=True, diagnostic_error=str(exc))
    return run.state
