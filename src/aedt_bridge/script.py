"""Execute a trusted Python file once. The manifest is local execution state."""
from pathlib import Path
import shutil

from .errors import require
from .process import launch
from .runner import verify
from .supervisor import read, write


def run_script(job, root, spec):
    run = root / "run"
    model = run / "model"
    folder = run / "processes/script-1"
    evidence = run / "evidence"
    project = model / Path(job.project).name
    model.mkdir(parents=True)
    folder.mkdir(parents=True)
    evidence.mkdir()
    if not spec["new_project"]:
        shutil.copyfile(job.project, project)
    receipt = dict(interpreter=spec["interpreter"], script_sha256=spec["sha256"]["input/script.py"],
                   exit_code=None)
    state = dict(status="running", stage="script", origin="live", execution=receipt, checks=[])
    write(run / "result.json", state)
    argv = [spec["interpreter"], "-I", "-B", "-u", str(Path(__file__).with_name("_script_host.py")),
            str(root / "input/script.py"), str(project), str(root / "job.json"), str(evidence)]
    try:
        launch(argv, model, folder / "process.log", spec["solve_timeout_s"] or None, receipt=receipt)
    finally:
        receipt["environment"] = read(run / "environment.json", {})
        write(run / "result.json", state)
    require(project.is_file() and project.stat().st_size, "Script did not save the private project",
            "missing_project")
    require(not Path(str(project) + ".lock").exists(), "Inspect the remaining project lock", "locked")
    state["stage"] = "verify"
    write(run / "result.json", state)
    checked = verify(job, evidence)
    state.update(status=checked["status"], checks=checked["checks"])
    write(run / "result.json", state)
    return state
