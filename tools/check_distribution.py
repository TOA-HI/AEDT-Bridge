"""Exercise an installed wheel against the checkout, without starting AEDT."""

import json
import subprocess
import sys
import tempfile
from importlib.metadata import distribution
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args):
    result = subprocess.run(
        [sys.executable, "-I", "-m", "aedt_bridge", *args],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    return json.loads(result.stdout)


def main():
    package = distribution("aedt-bridge")
    if package.metadata.get("License-Expression") != "MIT":
        raise RuntimeError("Missing MIT license metadata")
    licenses = [
        path.locate() for path in package.files or ()
        if path.as_posix().endswith(".dist-info/licenses/LICENSE")
    ]
    if len(licenses) != 1 or licenses[0].read_bytes() != (ROOT / "LICENSE").read_bytes():
        raise RuntimeError("Installed license differs from the checkout")

    files = {
        path.as_posix().split("share/aedt-bridge/", 1)[1]: path.locate()
        for path in package.files or ()
        if "share/aedt-bridge/" in path.as_posix()
        # pip may record bytecode it generated locally for the example script.
        and not (path.suffix == ".pyc" and "__pycache__" in path.parts and path.hash is None)
    }
    expected = set()
    for folder in ("examples", "skills"):
        for source in (ROOT / folder).rglob("*"):
            if not source.is_file() or "__pycache__" in source.parts:
                continue
            key = source.relative_to(ROOT).as_posix()
            expected.add(key)
            if key not in files or source.read_bytes() != files[key].read_bytes():
                raise RuntimeError(f"Missing or changed distribution file: {key}")
    if set(files) != expected:
        raise RuntimeError("Unexpected files in the installed examples or agent skill")
    if "skills/aedt-bridge/SKILL.md" not in files:
        raise RuntimeError("Missing agent skill")

    schema = ROOT / "src/aedt_bridge/job.schema.json"
    if run_cli("schema") != json.loads(schema.read_text(encoding="utf-8")):
        raise RuntimeError("Installed job schema differs from source")

    examples = files["examples/offline.json"].parent
    jobs = sorted(examples.glob("*.json"))
    for job in jobs:
        run_cli("plan", job)
    for member in package.files or ():
        if ({"evidence", "tests", "validation"}.intersection(member.parts)
                or member.suffix.lower() in {".aedt", ".csv", ".eig", ".emconvdata", ".log", ".jsonl"}):
            raise RuntimeError("Unexpected data in the installed package")
    with tempfile.TemporaryDirectory() as tmp:
        demo = Path(tmp) / "demo"
        subprocess.run([sys.executable, "-I", str(examples / "make_demo.py"), str(demo)],
                       check=True, timeout=30)
        for name, count in (("offline", 3), ("q3d", 1)):
            result = run_cli("verify", examples / f"{name}.json", demo / "evidence")
            if (result["origin"], result["status"], len(result["checks"])) != ("offline", "passed", count):
                raise RuntimeError(f"Unexpected verification result for {name}")
    print(f"aedt-bridge {package.version}: checked the schema, skill, {len(jobs)} plans and two offline examples")


if __name__ == "__main__":
    main()
