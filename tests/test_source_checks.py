"""Portable, generated examples for the source and distribution checks."""
from pathlib import Path
import runpy
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
inspect_file = runpy.run_path(str(ROOT / "tools" / "check_source.py"))["inspect_file"]
create_demo = runpy.run_path(str(ROOT / "examples" / "make_demo.py"))["create_demo"]


class SourceChecks(unittest.TestCase):
    def test_generic_sources_are_welcome(self):
        for name in ("tests/test_new.py", "examples/make_demo.py", "docs/usage.md"):
            with self.subTest(name=name):
                self.assertIsNone(inspect_file(name, b"# Generic input\n"))
        self.assertIsNone(inspect_file("examples/offline.json", b"{}"))
        name = "tests/fixtures/values.json"
        self.assertIsNone(inspect_file(name, b'{"values":[0,1]}'))
        self.assertTrue(inspect_file(name, b'{"worker_pid":1}'))

    def test_local_records_and_data_files(self):
        for name in (
            ".env", "examples/project.aedt", "examples/results.csv", "docs/private/notes.md",
            "tests/snapshot.json", "tests/report.md", "tests/evidence/stub.py", "tests/../x.py",
            "docs/output.zip", "jobs/plan.json", "docs/extra.log", "tests/receipt.json",
        ):
            with self.subTest(name=name):
                self.assertTrue(inspect_file(name, b""))

    def test_private_values(self):
        for value in (
            "Z:" + chr(92) + "folder" + chr(92) + "file", "/".join(("", "home", "sample", "data")),
            "user" + "@" + "example.invalid", "api_key" + " = " + "x" * 16,
            "Bearer " + "x" * 20, "worker PID " + str(123),
            "delta " + str(456) + " MHz", "text" + chr(0x202E),
            "https:" + "//user" + ":" + "pass" + "@example.invalid",
        ):
            self.assertTrue(inspect_file("docs/guide.md", value.encode()))

    def test_decoded_literals(self):
        drive = chr(92) + "x5a"
        code = 'folder = "' + drive + ':/example/data"\n'
        self.assertTrue(inspect_file("src/tool.py", code.encode()))
        path = chr(92) + "u005a"
        self.assertTrue(inspect_file("examples/offline.json", ('"' + path + ':/data"').encode()))

    def test_invalid_content(self):
        for data in (bytes([0]), bytes([255]), b"x" * (1024 * 1024 + 1), b"def broken("):
            self.assertTrue(inspect_file("tests/test_input.py", data))
        self.assertTrue(inspect_file("examples/report.json", b"{"))

    def test_demo_refuses_existing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "example"
            create_demo(root)
            marker = root / "evidence" / "box" / "native.csv"
            marker.write_bytes(b"preserve")
            with self.assertRaises(FileExistsError):
                create_demo(root)
            self.assertEqual(marker.read_bytes(), b"preserve")
