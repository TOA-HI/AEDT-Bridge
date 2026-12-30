from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aedt_bridge.cli import main
from aedt_bridge import BridgeError

if __package__:
    from .offline_sample import EX
else:
    from offline_sample import EX


class TestCLI(unittest.TestCase):
    def call(self, *args):
        with redirect_stdout(io.StringIO()) as stream:
            status = main(list(map(str, args)))
        return status, json.loads(stream.getvalue())

    def test_offline_without_solver(self):
        with patch("aedt_bridge.runner.launch", side_effect=AssertionError("live call")):
            status, result = self.call("verify", EX / "offline.json", EX / "evidence")
            self.assertEqual((status, result["origin"]), (0, "offline"))
            self.assertEqual(self.call("verify", EX / "offline.json", EX / "absent")[0], 1)
            self.assertEqual(self.call("plan", EX / "box_mesh.json")[1]["steps"][0]["id"], "mesh")
            self.assertEqual(self.call("schema")[1]["properties"]["version"]["const"], 1)

    def test_doctor_reports_distribution_and_import(self):
        with patch("aedt_bridge.process.environment", return_value={"packages": {"pyaedt": "1.12.0"}}):
            code, result = self.call("doctor")
        self.assertEqual(code, 0)
        self.assertEqual(result["packages"]["pyaedt"], "1.12.0")
        self.assertEqual(result["pyaedt_import"], "from ansys.aedt.core import Hfss")
        self.assertTrue(result["interpreter"])

    def test_duplicate_json_and_usage_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.json"
            path.write_text('{"project":"a.aedt","project":"b.aedt","version":1,"steps":[]}')
            status, result = self.call("plan", path)
            self.assertEqual((status, result["error"]["code"]), (2, "invalid_job"))
        self.assertEqual(self.call("solve")[0], 2)

    def test_unchecked_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "job.json"
            path.write_text(json.dumps({"version": 1, "project": "Model.aedt",
                                        "steps": [{"id": "demo", "design": "D", "setup": "S"}]}))
            self.assertEqual(self.call("verify", path, directory)[0], 3)

    def test_utf8_output_for_offline_commands(self):
        commands = [("doctor",), ("schema",), ("plan", EX / "box_mesh.json"),
                    ("verify", EX / "offline.json", EX / "evidence")]
        with tempfile.TemporaryDirectory() as directory:
            for command in commands:
                target = Path(directory) / (command[0] + " μ.json")
                code, response = self.call(*command, "--json-out", target)
                self.assertEqual(code, 0)
                raw = target.read_bytes()
                self.assertFalse(raw.startswith((b"\xff\xfe", b"\xef\xbb\xbf")))
                self.assertEqual(json.loads(raw.decode("utf-8")), response)

    def test_file_preserves_failed_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "verdict.json"
            code, result = self.call("verify", EX / "offline.json", EX / "missing",
                                     "--json-out", target)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), result)

    def test_existing_destination_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "result.json"
            target.write_bytes(b"old")
            code, response = self.call("doctor", "--json-out", target)
            self.assertEqual((code, response["error"]["code"]), (2, "output_error"))
            self.assertEqual(target.read_bytes(), b"old")

    def test_launch_receipts_are_utf8_and_preserve_the_exit_code(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, flags, status, exit_code in (
                ("submit", [], "running", 0),
                ("watch", ["--timeout-s", 2], "failed", 1),
                ("watch", ["--timeout-s", 2, "--detach"], "unknown", 4),
            ):
                with self.subTest(name=name, status=status):
                    target = root / f"收据 μ {status}.json"
                    expected = {"status": status, "objective": "真空 μ", "job_id": "job"}
                    with patch("aedt_bridge.cli." + name, return_value=expected) as action:
                        code, response = self.call(name, root / "input", "--out", root / "output",
                                                   *flags, "--json-out", target)
                    action.assert_called_once()
                    self.assertEqual((code, response), (exit_code, expected))
                    data = target.read_bytes()
                    self.assertTrue(data.startswith(b"{") and data.endswith(b"}\n"))
                    self.assertNotIn(b"\r", data)
                    self.assertEqual(json.loads(data.decode("utf-8")), expected)

    def test_invalid_receipt_cannot_start_a_worker_or_observer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "keep.json"
            existing.write_bytes(b"original")
            job = root / "job"
            job.mkdir()
            for name, flags in (("submit", []), ("watch", ["--timeout-s", 2, "--detach"])):
                for target in (existing, root / "missing" / "file", root / "output",
                               root / "output" / "receipt"):
                    with self.subTest(command=name, target=target):
                        with patch("aedt_bridge.cli." + name) as action:
                            code, answer = self.call(name, job, "--out", root / "output", *flags,
                                                     "--json-out", target)
                        action.assert_not_called()
                        self.assertEqual((code, answer["error"]["code"]), (2, "output_error"))
                        self.assertFalse(answer["action_attempted"])
            self.assertEqual(existing.read_bytes(), b"original")
            self.assertEqual(set(root.iterdir()), {existing, job})

    @unittest.skipUnless(os.name == "nt", "Windows filenames")
    def test_windows_invalid_receipt_name_blocks_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("aedt_bridge.cli.submit") as start:
                for name in ("AUX.json", "bad|name", "receipt.json.", "extra:stream"):
                    code, response = self.call("submit", root / "job", "--out", root / "run",
                                               "--json-out", root / name)
                    self.assertEqual((code, response["action_attempted"]), (2, False))
                start.assert_not_called()

    def test_receipts_stay_outside_evidence_and_job_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            job = root / "worker"
            job.mkdir()
            evidence = root / "evidence"
            evidence.mkdir()
            for name, flags, target in (
                ("watch", ["--timeout-s", 2], job / "finished.json"),
                ("watch", ["--timeout-s", 2, "--comparison", evidence], evidence / "row.json"),
                ("submit", ["--replay", root], evidence / "item.json"),
            ):
                with patch("aedt_bridge.cli." + name) as action:
                    code, answer = self.call(name, job, "--out", root / "new", *flags,
                                             "--json-out", target)
                self.assertEqual((code, answer["action_attempted"]), (2, False))
                action.assert_not_called()
                self.assertFalse(target.exists())

    def test_receipt_race_preserves_initial_result_without_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, flags in (("submit", []), ("watch", ["--timeout-s", 3, "--detach"])):
                target = root / (name + ".json")
                result = {"status": "running", "job_id": "original", "objective": "μ"}

                def concurrent_writer(*args, **kwargs):
                    self.assertFalse(target.exists())
                    target.write_bytes(b"other writer")
                    return result

                with patch("aedt_bridge.cli." + name, side_effect=concurrent_writer) as action:
                    code, response = self.call(name, root / "in", "--out", root / "out", *flags,
                                               "--json-out", target)
                action.assert_called_once()
                self.assertEqual((code, response["error"]["code"]), (2, "output_error"))
                self.assertTrue(response["action_attempted"])
                self.assertEqual(response["result"], result)
                self.assertIn("status", response["error"]["hint"])
                self.assertEqual(target.read_bytes(), b"other writer")
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["submit.json", "watch.json"])

    def test_launch_error_still_gets_a_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "error.json"
            with patch("aedt_bridge.cli.submit", side_effect=BridgeError("startup_unconfirmed", "μ")):
                code, result = self.call("submit", "job.json", "--out", "jobs/demo",
                                         "--json-out", target)
            self.assertEqual((code, result["error"]["code"]), (1, "startup_unconfirmed"))
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), result)

    def test_windows_job_encodings_preserve_duplicate_key_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "job.json"
            source = (EX / "offline.json").read_text(encoding="utf-8")
            for encoding in ("utf-8-sig", "utf-16", "utf-16-be"):
                with self.subTest(encoding=encoding):
                    path.write_text(source, encoding=encoding)
                    self.assertEqual(self.call("plan", path)[0], 0)
                    path.write_text(source.replace('"version":', '"version": 1, "version":'),
                                    encoding=encoding)
                    code, result = self.call("plan", path)
                    self.assertEqual((code, result["error"]["code"]), (2, "invalid_job"))
