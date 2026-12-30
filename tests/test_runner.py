"""Offline integration tests. No AEDT installation or license needed."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from aedt_bridge import BridgeError, Job, Step, execute, load_job, verify
from aedt_bridge.process import launch
from aedt_bridge.adapters import Adapter, register

if __package__:
    from .offline_sample import EX
else:
    from offline_sample import EX


class TestHost(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "folder with spaces"
        self.base.mkdir()
        self.project = self.base / "source.aedt"
        self.project.write_bytes(b"source")
        self.job = replace(load_job(EX / "offline.json"), project=str(self.project))
        self.dest = self.base / "private"
        self.desktop = MagicMock()
        self.opened = self.desktop.OpenProject.return_value
        self.opened.GetTopDesignList.return_value = ["Cavity", "Extract", "Antenna"]
        self.design = self.opened.SetActiveDesign.return_value
        self.design.GetName.side_effect = lambda: self.opened.SetActiveDesign.call_args.args[0]
        self.design.GetVariables.return_value = ["width"]
        self.design.GetVariableValue.return_value = "1mm"
        self.design.GetDesignType.side_effect = lambda: {
            "Cavity": "HFSS", "Extract": "Q3D Extractor", "Antenna": "HFSS"
        }[self.design.GetName()]
        self.design.GetSolutionType.return_value = "Eigenmode"
        self.design.ValidateDesign.return_value = True
        self.module = self.design.GetModule.return_value
        self.module.GetSetups.return_value = ["Adaptive", "Static", "Sweep"]
        self.module.GetAllReportNames.return_value = ["S11"]
        self.module.GetAllQuantities.return_value = ["Mode(1)"]
        self.module.ExportEigenmodes.side_effect = lambda s, v, p: shutil.copyfile(
            EX / "evidence/box/native.eig", p)
        self.design.ExportMatrixData.side_effect = lambda p, *a: shutil.copyfile(
            EX / "evidence/capacitor/matrix.csv", p)
        self.module.ExportToFile.side_effect = lambda n, p, *a: shutil.copyfile(
            EX / ("evidence/response/report.csv" if n == "S11" else "evidence/box/native.csv"), p)
        self.calls = []

    def fake(self, argv, cwd, log, timeout):
        self.calls.append(argv)
        log.write_text("[info] simulated")
        self.assertNotEqual(cwd, self.project.parent)
        if "-BatchSolve" in argv:
            self.assertEqual(Path(argv[-1]).parent, cwd)
            if argv[3].startswith("Cavity:"):
                self.make_results(Path(argv[-1]))
        else:
            script = Path(argv[-1]).read_text(encoding="utf-8")
            with patch.dict(sys.modules, {"ScriptEnv": MagicMock()}):
                exec(script, {"oDesktop": self.desktop})
            self.assertEqual(Path(self.desktop.OpenProject.call_args.args[0]).parent, cwd)

    def make_results(self, project):
        step = next(s for s in self.job.steps if s.adapter == "hfss_eigenmode")
        setup_id = 1
        results = project.with_suffix(".aedtresults")
        folder = results / f"{step.design}.results"
        folder.mkdir(parents=True)
        (results / f"{step.design}.asol").write_text(
            f"SimSetupID={setup_id}\nSimSetupName='{step.setup}'"
        )
        shutil.copyfile(EX / "evidence/box/convergence.EMConvData",
                        folder / f"DV1_S{setup_id}_V0.EMConvData")

    def run_job(self, action="solve", fake=None):
        with patch("aedt_bridge.runner.resolve_exe", return_value="mock"), \
                patch("aedt_bridge.runner.launch", side_effect=fake or self.fake):
            return execute(self.job, self.dest, action=action)

    def test_roundtrip(self):
        result = self.run_job()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.project.read_bytes(), b"source")
        self.assertEqual(verify(self.job, self.dest / "evidence")["status"], "passed")
        self.assertTrue((self.dest / "events.jsonl").exists())
        with self.assertRaises(BridgeError):
            self.run_job()

    def test_batch_budget_and_process_metadata(self):
        def monitored(argv, cwd, log, timeout):
            expected = None if "-BatchSolve" in argv else self.job.timeout_s
            self.assertEqual(timeout, expected)
            log.with_suffix(".pid.json").write_text('{"pid":10}')
            return self.fake(argv, cwd, log, timeout)
        with patch("aedt_bridge.runner.resolve_exe", return_value="mock"), \
                patch("aedt_bridge.runner.launch", side_effect=monitored):
            result = execute(self.job, self.dest, action="solve", solve_timeout_s=0)
        self.assertEqual(result["status"], "passed")
        self.assertFalse(list((self.dest / "evidence").rglob("*.pid.json")))

    def test_extract(self):
        self.make_results(self.project)
        self.assertEqual(self.run_job("extract")["status"], "passed")
        self.assertFalse(any("-BatchSolve" in argv for argv in self.calls))

    def test_inspect(self):
        self.job = replace(self.job, variables={"Cavity": {"width": "2mm"}})
        self.assertEqual(self.run_job("inspect")["status"], "inspected")
        self.design.SetVariableValue.assert_not_called()
        self.opened.Save.assert_not_called()

    def test_validate(self):
        self.job = replace(self.job, variables={"Cavity": {"width": "2mm"}})
        self.design.SetVariableValue.side_effect = lambda k, v: setattr(
            self.design.GetVariableValue, "return_value", v)
        self.assertEqual(self.run_job("validate")["status"], "validated")
        self.assertEqual(len(self.calls), 1)
        self.opened.Save.assert_called_once()

    def test_locked(self):
        Path(str(self.project) + ".lock").touch()
        with self.assertRaises(BridgeError) as ctx:
            self.run_job()
        self.assertEqual(ctx.exception.code, "locked")
        self.assertFalse(self.calls)

    def test_missing_receipt(self):
        with self.assertRaises(BridgeError) as ctx:
            self.run_job(fake=lambda *args: None)
        self.assertEqual(ctx.exception.code, "missing_receipt")
        self.assertEqual(json.loads((self.dest/"result.json").read_text())["status"], "failed")

    def test_generic(self):
        self.job = Job(str(self.project), [Step("other", "Antenna", "Sweep")])
        self.assertEqual(self.run_job()["status"], "unchecked")

    def test_wrong_design_type_stops_before_solve(self):
        self.design.GetSolutionType.return_value = "DrivenModal"
        with self.assertRaises(BridgeError):
            self.run_job()
        self.assertEqual(len(self.calls), 1)

    def test_extract_rejects_changes(self):
        self.job = replace(self.job, variables={"Cavity": {"width": "2mm"}})
        with self.assertRaises(BridgeError):
            self.run_job("extract")
        self.assertFalse(self.calls)

    def test_retry(self):
        self.job = replace(self.job, license_retries=1)
        def busy(*args):
            if not self.calls:
                self.calls.append(args[0])
                raise BridgeError("license_unavailable", "busy")
            self.fake(*args)
        with patch("aedt_bridge.runner.time.sleep"):
            self.assertEqual(self.run_job("inspect", busy)["status"], "inspected")
        self.assertEqual(len(self.calls), 2)

    def test_stop_on_failed_solve(self):
        self.job = replace(self.job, license_retries=2)
        def busy(*args):
            if "-BatchSolve" in args[0]:
                self.calls.append(args[0])
                raise BridgeError("license_unavailable", "busy")
            self.fake(*args)
        with self.assertRaises(BridgeError):
            self.run_job(fake=busy)
        self.assertEqual(len(self.calls), 2)

    def test_external_adapter(self):
        def read(step, folder, steps):
            return {"value": 1}
        register("test_solver", Adapter(lambda s, ss: None, None, read))
        self.job = Job(str(self.project), [Step("other", "Antenna", "Sweep", adapter="test_solver")])
        self.assertEqual(self.run_job()["checks"][0]["readout"], {"value": 1})

    def test_subprocess_errors(self):
        for n, (msg, expected) in enumerate([("[error] no licenses available", "license_unavailable"),
                                             ("[error] wrong setup", "aedt_failed")]):
            with self.assertRaises(BridgeError) as ctx:
                launch([sys.executable, "-c", f"print({msg!r})"], self.base, self.base / str(n), 10)
            self.assertEqual(ctx.exception.code, expected)
