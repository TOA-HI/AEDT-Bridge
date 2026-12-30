"""Offline regression tests for diagnostics, journal framing and edit controls."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from aedt_bridge import BridgeError, Job, diagnose, load_job, plan, verify
from aedt_bridge.adapters.eigenmode import export
from aedt_bridge.embedded import _edit, render, snapshot

if __package__:
    from .offline_sample import EX
else:
    from offline_sample import EX


class TestSignals(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / "processes/solve-one-1/process.log"
        self.log.parent.mkdir(parents=True)
        (self.root / "result.json").write_text('{"status":"passed"}')

    def test_mesh_without_failure(self):
        self.log.write_text("[warning] Poor quality tetrahedra detected in object Trace\n"
                            "[info] Normal completion\n")
        result = diagnose(self.root)
        self.assertTrue(result["review_required"])
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["signals"]["mesh_quality"]["examples"][0]["line"], 1)

    def test_utf16_and_convergence(self):
        self.log.write_text("[warning] Adaptive passes did not converge\n"
                            "[warning] Check field setting\n", encoding="utf-16")
        result = diagnose(self.root)
        self.assertEqual(set(result["signals"]), {"convergence", "solver_warning"})

    def test_increasing_delta(self):
        self.log.write_text("[info] Adaptive Passes converged\n")
        folder = self.root / "evidence/cavity"
        folder.mkdir(parents=True)
        (folder / "convergence.EMConvData").write_text("IsConverged=true\n" + "".join(
            f"$begin 'QuantityValues'\nPassNo={i}\nMaxDeltaFreq({i / 100},0)\n$end 'QuantityValues'\n"
            for i in range(2, 5)))
        result = diagnose(self.root)
        self.assertTrue(result["convergence"]["cavity"]["converged"])
        self.assertIn("rising_delta", result["signals"])

    def test_clean(self):
        self.log.write_text("[info] Mesh tetrahedra: 2560\n[info] Adaptive Passes converged")
        self.assertFalse(diagnose(self.root)["review_required"])

    def test_standalone_log(self):
        self.log.write_text("[info] 0 poor tetrahedra\n[warning] Adaptive Passes did not converge based on specified criteria.\n")
        result = diagnose(self.log)
        self.assertEqual(result["status"], "log_only")
        self.assertEqual(set(result["signals"]), {"convergence"})
        self.assertEqual(result["signals"]["convergence"]["examples"][0]["line"], 2)

    def test_live_progress_is_not_a_result(self):
        (self.root / "result.json").write_text('{"status": "running"}')
        self.log.write_text("[CONVERGE] Pass Number: 1\n[progress: 1%] Solving Adaptive Pass #2\n")
        response = diagnose(self.root)
        self.assertEqual(response["status"], "running")
        self.assertEqual(response["latest_solver_message"]["line"], 1)
        self.assertEqual(response["last_progress_message"]["line"], 2)
        self.assertEqual(response["convergence"], {})

    def test_native_mesh_flags(self):
        flags = self.root / "model/M.aedtresults/D.results/X.cmesh/current.g3derr"
        flags.parent.mkdir(parents=True)
        metadata = ("G3dErrFileVersion 2025R1\nMesh Size - S, Pass #4 :Title\n"
                    "Listing of mesh elements with poor quality. :ToolTip\n")
        flags.write_text(metadata)
        self.assertFalse(diagnose(flags)["signals"])
        flags.write_text(metadata + "BEGIN_ERR\n26 Small mesh segment detected on body : Interior\n"
                         "Small mesh segment detected on body : Interior\n"
                         "Segment Statistics - Number of Segments : 1 --- Segment length(s) : 4.2mm\nEND_ERR\n"
                         "BEGIN_ERR\n27 Poor tetrahedra detected\nEND_ERR\n")
        summary = diagnose(self.root)
        self.assertTrue(summary["review_required"])
        self.assertEqual(summary["mesh_files"][0]["records_by_pass"], {"4": 2})
        self.assertEqual(summary["signals"]["small_mesh_segment"]["count"], 1)
        self.assertEqual(summary["signals"]["mesh_quality"]["count"], 1)
        self.assertIn("4.2mm", summary["signals"]["small_mesh_segment"]["examples"][0]["message"])

    def test_incomplete_flag_is_not_silent(self):
        flags = self.root / "current.g3derr"
        flags.write_text("G3dErrFileVersion 2025R1\nBEGIN_ERR\n")
        self.assertIn("mesh_partial", diagnose(flags)["signals"])

    def test_mesh_directory_is_not_a_flag_file(self):
        nested = self.root / "model/M.aedtresults/D.results/DV1.g3derr/current.g3derr"
        nested.parent.mkdir(parents=True)
        nested.write_text("G3dErrFileVersion 2025R1\nBEGIN_ERR\n26 Small mesh segment\nEND_ERR\n")
        summary = diagnose(self.root)
        self.assertEqual(list(summary["signals"]), ["small_mesh_segment"])
        self.assertEqual(len(summary["mesh_files"]), 1)

    def test_mirrored_flags_and_pyaedt_messages(self):
        # Generate two copies for the first synthetic setup and one for the second.
        for setup, variation, suffix in ((1, 0, "g3derr"), (1, 1, "cmesh"), (2, 0, "cmesh")):
            name = f"DV1_S{setup}_V{variation}.{suffix}"
            f = self.root / "model/M.aedtresults/D.results" / name / "current.g3derr"
            f.parent.mkdir(parents=True)
            f.write_text("G3dErrFileVersion 2025R1\nBEGIN_ERR\n26 Small mesh segment\nEND_ERR\n")
        (self.root / "model/batch.log").write_text("PyAEDT WARNING: caution\nPyAEDT ERROR: failed\n")
        result = diagnose(self.root)
        self.assertEqual(result["signals"]["small_mesh_segment"]["count"], 2)
        self.assertEqual(len(result["mesh_files"][0]["identical_copies"]), 1)
        self.assertIn("solver_warning", result["signals"])
        self.assertIn("solver_error", result["signals"])

    def test_saved_settings_are_scoped(self):
        model = self.root / "model/Example.aedt"
        model.parent.mkdir()
        model.write_text("""$begin 'HFSSModel'
Name='Box'
$begin 'AnalysisSetup'
$begin 'SolveSetups'
$begin 'Modes'
SetupType='HfssEigen'
MinimumFrequency='5GHz'
$begin 'MeshLink'
MinimumFrequency='9GHz'
$end 'MeshLink'
$end 'Modes'
$end 'SolveSetups'
$end 'AnalysisSetup'
$begin 'MeshSetup'
$begin 'MeshOperations'
$begin 'Length'
Type='LengthBased'
MaxLength='5mm'
$end 'Length'
$end 'MeshOperations'
$end 'MeshSetup'
$end 'HFSSModel'
$begin 'HFSSModel'
Name='Second'
$end 'HFSSModel'
""")
        a, b = diagnose(self.root)["saved_settings"][0]["designs"]
        self.assertEqual(a["eigenmode_setups"][0]["MinimumFrequency"], "5GHz")
        self.assertEqual(a["mesh_operations"][0]["MaxLength"], "5mm")
        self.assertEqual(b["eigenmode_setups"], [])
        self.assertEqual(b["mesh_operations"], [])
        model.write_text("$begin 'HFSSModel'\nName='Box'\n")
        self.assertEqual(diagnose(self.root)["saved_settings"][0]["status"], "unavailable")

    def test_native_limits(self):
        folder = self.root / "evidence/cavity"
        folder.mkdir(parents=True)
        (folder / "convergence.EMConvData").write_text(
            "IsConverged=false\nMaxPasses='12'\nMinPasses='4'\nConvTarget='0.03'\n")
        report = diagnose(self.root)
        self.assertEqual(report["convergence"]["cavity"]["min_passes"], 4)
        self.assertIn("convergence", report["signals"])

    def test_reference(self):
        job = load_job(EX / "offline.json")
        opts = job.steps[0].options
        opts.update(reference_ghz=[10.02], max_error_pct=0.1)
        self.assertEqual(verify(job, EX / "evidence")["status"], "passed")
        opts["reference_ghz"] = [15]
        result = verify(job, EX / "evidence")
        self.assertEqual(result["checks"][0]["error"]["code"], "reference_mismatch")
        opts.pop("max_error_pct")
        with self.assertRaises(BridgeError):
            plan(job)


class TestEdits(unittest.TestCase):
    def test_wall_guard(self):
        change = {"op": "replace_wall", "design": "D", "name": "End", "faces": [8],
                  "from": "Perfect H", "to": "Perfect E"}
        self.assertEqual(plan(Job("x.aedt", [], edits=[change]))["edits"], [change])
        design = MagicMock()
        design.GetDesignType.return_value = "HFSS"
        module = design.GetModule.return_value
        module.GetBoundaries.return_value = ["End", "Perfect H"]
        module.GetBoundaryAssignment.return_value = ["12"]
        with self.assertRaises(ValueError):
            _edit(design, change)
        module.DeleteBoundaries.assert_not_called()

    def test_setup_creation(self):
        change = dict(op="create_eigenmode", design="D", name="Eigen", min_ghz=5, modes=2,
                      max_delta_pct=0.03, min_passes=4, max_passes=12, consecutive=2,
                      refine_pct=25, basis_order=2)
        job = Job("x.aedt", [], edits=[change])
        self.assertEqual(plan(job)["edits"], [change])
        design = MagicMock()
        design.GetDesignType.return_value = "HFSS"
        design.GetSolutionType.return_value = "Eigenmode"
        module = design.GetModule.return_value
        module.GetSetups.return_value = ["Eigen"]
        with self.assertRaises(ValueError):
            _edit(design, change)
        module.InsertSetup.assert_not_called()
        for invalid in ({"max_passes": 1}, {"basis_order": -1}, {"op": "python"}):
            with self.assertRaises(BridgeError):
                plan(replace(job, edits=[{**change, **invalid}]))

    def test_source_frozen_before_execution(self):
        body = snapshot(export)
        with patch("inspect.getsource", side_effect=RuntimeError("file changed during job")):
            journal = render({"action": "export"}, Path("."), body)
            compile(journal, "journal.py", "exec")
        with patch("inspect.getsource", return_value="def other(): pass"):
            with self.assertRaises(ValueError):
                snapshot(export)
