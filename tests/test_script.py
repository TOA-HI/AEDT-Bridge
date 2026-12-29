"""Run real child interpreters with synthetic files only. Never start AEDT."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from aedt_bridge import BridgeError, report, status, submit
from aedt_bridge._worker import work
from aedt_bridge.supervisor import read

if __package__:
    from .detached_processes import track_children
else:
    from detached_processes import track_children

EX = Path(__file__).resolve().parents[1] / "examples"
SCRIPT = r"""
import sys
from pathlib import Path
project, job, evidence = map(Path, sys.argv[1:])
assert Path.cwd() == project.parent and job.is_file()
with project.open("ab") as output:
    output.write(b"private")
folder = evidence / "sweep"
folder.mkdir()
(folder / "report.csv").write_text('Freq [GHz],"dB(S(1,1)) []"\n1,-3\n2,-4\n3,-2\n')
"""


class ScriptTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample files"
        self.path.mkdir()
        self.job = self.path / "job.json"
        data = read(EX / "report.json")
        del data["variables"]
        self.job.write_text(json.dumps(data))
        self.project = self.path / data["project"]
        self.script = self.path / "test source.py"
        self.script.write_text(SCRIPT)
        self.dest = self.path / "output"

    def test_detached_private_copy(self):
        self.project.write_bytes(b"original")
        with track_children(self):
            submit(self.job, self.dest, script=self.script, interpreter=sys.executable, solve_timeout_s=30)
        self.script.write_text("raise RuntimeError")
        for _ in range(200):
            if (self.dest / "finished.json").exists():
                break
            time.sleep(.05)
        result = report(self.dest)
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["execution"]["exit_code"], 0)
        self.assertIn("python", result["execution"]["environment"])
        self.assertEqual(self.project.read_bytes(), b"original")
        self.assertEqual((self.dest / "run/model/Example.aedt").read_bytes(), b"originalprivate")
        export = self.dest / "run/evidence/sweep/report.csv"
        export.write_bytes(b"replaced")
        self.assertEqual(report(self.dest)["status"], "unknown")
        export.unlink()
        self.assertEqual(status(self.dest)["status"], "unknown")

    def run_once(self, script):
        self.script.write_text(script)
        with patch("aedt_bridge.supervisor._spawn", side_effect=work) as spawn, \
             patch("aedt_bridge._worker.execute") as native:
            submit(self.job, self.dest, script=self.script, new_project=True, solve_timeout_s=30)
            native.assert_not_called()
            spawn.assert_called_once()
        return report(self.dest)

    def test_nonzero_exit_after_export(self):
        result = self.run_once(SCRIPT + "\nsys.exit(17)")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["execution"]["exit_code"], 17)

    def test_missing_export(self):
        result = self.run_once(SCRIPT.split("folder =")[0])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["execution"]["exit_code"], 0)
        self.assertEqual(result["checks"][0]["status"], "failed")

    def test_missing_project(self):
        result = self.run_once("pass")
        self.assertEqual(result["error"]["code"], "missing_project")

    def test_script_timeout(self):
        self.script.write_text("import time\ntime.sleep(30)")
        with patch("aedt_bridge.supervisor._spawn", side_effect=work):
            submit(self.job, self.dest, script=self.script, new_project=True, solve_timeout_s=1)
        result = report(self.dest)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "timeout")

    def test_invalid_combinations(self):
        for args in (dict(interpreter=sys.executable), dict(new_project=True),
                     dict(script=self.script, replay=EX), dict(script=self.script, executable="x"),
                     dict(script=self.job, new_project=True), dict(script=self.script, interpreter="absent")):
            with self.assertRaises(BridgeError):
                submit(self.job, self.dest, solve_timeout_s=30, **args)
        with self.assertRaises(BridgeError):
            submit(EX / "report.json", self.dest, script=self.script, new_project=True, solve_timeout_s=1)
        self.assertFalse(self.dest.exists())
