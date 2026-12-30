"""Build the offline test directory once per process, outside the checkout."""
import atexit
from pathlib import Path
import runpy
import shutil
import tempfile

_SOURCE = Path(__file__).resolve().parents[1] / "examples"
_TEMP = tempfile.TemporaryDirectory(prefix="bridge-tests-")
atexit.register(_TEMP.cleanup)
EX = Path(_TEMP.name) / "example"
runpy.run_path(str(_SOURCE / "make_demo.py"))["create_demo"](EX)
for filename in ("offline.json", "report.json", "box_mesh.json", "q3d.json"):
    shutil.copyfile(_SOURCE / filename, EX / filename)
