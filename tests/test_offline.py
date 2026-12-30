import json
from pathlib import Path
import shutil
import tempfile
import unittest

from aedt_bridge import BridgeError, Job, Step, load_job, plan, verify
from aedt_bridge.adapters.q3d import parse_matrix

if __package__:
    from .offline_sample import EX
else:
    from offline_sample import EX


class TestPlans(unittest.TestCase):
    def test_sort_dependencies(self):
        job = load_job(EX / "box_mesh.json")
        self.assertEqual([s["id"] for s in plan(job)["steps"]], ["mesh", "refined"])

    def test_cycle_and_missing(self):
        for dep in ("refined", "missing"):
            job = load_job(EX / "box_mesh.json")
            job.steps[1].after.append(dep)
            with self.assertRaises(BridgeError):
                plan(job)

    def test_bad_input(self):
        for change in ({"id": "../out"}, {"id": "con"}, {"design": "*"},
                       {"setup": "A:Nominal"}, {"setup": ""}, {"adapter": "typo"},
                       {"adapter": "hfss_eigenmode"}, {"arbitrary_script": "x.py"}):
            step = {"id": "x", "design": "D", "setup": "S", **change}
            with self.subTest(change=change), self.assertRaises(BridgeError):
                Job.parse({"version": 1, "project": "p.aedt", "steps": [step]})

    def test_duplicate_id_or_target(self):
        for second in (Step("a", "Q", "S"), Step("b", "D", "S")):
            with self.assertRaises(BridgeError):
                plan(Job("p.aedt", [Step("a", "D", "S"), second]))

    def test_unchecked(self):
        self.assertEqual(verify(Job("p.aedt", [Step("a", "D", "S")]), EX)["status"],
                         "unchecked")


class TestEvidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "evidence"
        shutil.copytree(EX / "evidence", self.folder)
        self.job = load_job(EX / "offline.json")

    def test_complete(self):
        result = verify(self.job, self.folder)
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["checks"][0]["readout"]["passes"], 3)
        self.assertEqual(result["checks"][0]["readout"]["frequencies_ghz"], [10.02001])
        self.assertEqual(result["checks"][2]["readout"]["rows"], 2)

    def test_matrix_alignment(self):
        names, matrix = parse_matrix(self.folder / "capacitor/matrix.csv", self.job.steps[1])
        self.assertEqual(names, ["A", "B"])
        self.assertEqual(matrix, [[4, -1], [-1, 3]])

    def mutations(self, path, changes):
        file = self.folder / path
        text = file.read_text()
        for original, replacement in changes:
            with self.subTest(replacement=replacement):
                self.assertIn(original, text)
                file.write_text(text.replace(original, replacement))
                self.assertEqual(verify(self.job, self.folder)["status"], "failed")
        file.write_text(text)

    def test_bad_convergence(self):
        self.mutations("box/convergence.EMConvData",
                       [("true", "false"), ("0.1,", "0.02,"), ("PassNo=2", "PassNo=1"),
                        ("0.1,", "NaN,")])
        self.job.steps[0].options["consecutive"] = 3
        self.assertEqual(verify(self.job, self.folder)["status"], "failed")

    def test_eigenvalues(self):
        self.mutations("box/native.eig", [("GHz", "MHz"), ("Cavity", "Other"),
                                               ("10.02001", "inf"), ("10.02001", "11")])
        self.mutations("box/native.csv", [("10.01", "nan"), ("2,10.01", "3,10.01")])

    def test_bad_matrix(self):
        self.mutations("capacitor/matrix.csv", [("fF", "pF"), ("A,-1,4", "A,-2,4"),
                                               ("A,-1,4", "A,-1,nan"), ("GHz", "MHz"),
                                               ("B,3,-1", ""), ("B,A,", "B,B,")])

    def test_bad_report(self):
        self.mutations("response/report.csv", [("dB", "W"), ("-15", "nan"), ("2,-18", "")])

    def test_missing_files(self):
        result = verify(self.job, self.folder / "missing")
        self.assertTrue(all(c["status"] == "failed" for c in result["checks"]))

    def test_no_fallback_on_mesh_mismatch(self):
        step = self.job.steps[0]
        object_step = Step("box", "Cavity", "Adaptive", ["seed"], step.adapter,
                           {**step.options, "mesh_from": "seed"})
        job = Job("Test.aedt", [Step("seed", "Cavity", "Seed"), object_step])
        file = self.folder / "box/mesh.profile"
        file.write_text("ProfileItem('Mesh', Link, This Project*, This Design* - Other : LastAdaptive)")
        self.assertEqual(verify(job, self.folder)["checks"][1]["error"]["code"], "mesh_mismatch")
        file.write_text(file.read_text().replace("Other", "Seed"))
        self.assertEqual(verify(job, self.folder)["checks"][1]["status"], "passed")
