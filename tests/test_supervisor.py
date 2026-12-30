"""Offline supervisor tests, including an independent process and simulated host loss."""
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from aedt_bridge import BridgeError, diagnose, list_jobs, report, status, submit
from aedt_bridge._worker import work
from aedt_bridge.monitor import health, Monitor
from aedt_bridge.supervisor import _spawn, read, write

if __package__:
    from .detached_processes import track_children
else:
    from detached_processes import track_children

if __package__:
    from .offline_sample import EX
else:
    from offline_sample import EX


class Supervisor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "folder with spaces"
        self.root.mkdir()
        self.job = self.root / "job.json"
        shutil.copyfile(EX / "offline.json", self.job)
        self.dest = self.root / "jobs/one"

    def wait(self):
        for _ in range(200):
            if (self.dest / "finished.json").exists():
                return report(self.dest)
            time.sleep(.05)
        self.fail((self.dest / "worker.log").read_text())

    def test_offline_process(self):
        with track_children(self):
            start = submit(self.job, self.dest, replay=EX, replay_seconds=3,
                           interval_s=1, quiet_s=1, objective="Check exports")
        self.assertEqual(start["ownership"], "acknowledged")
        self.job.write_text("{}")
        self.assertEqual(list_jobs(self.root / "jobs")["jobs"][0]["job_id"], start["job_id"])
        done = self.wait()
        self.assertEqual(done["origin"], "offline")
        self.assertEqual(done["status"], "passed")
        self.assertEqual(len(done["checks"]), 3)
        self.assertIn("quiet", (self.dest / "telemetry.jsonl").read_text())
        self.assertFalse(read(self.dest / "resume.json")["automatic_resolve_allowed"])
        self.assertTrue((self.dest / "report.md").exists())
        self.assertGreaterEqual(done["samples"], 2)
        with self.assertRaises(FileExistsError):
            work(self.dest)

    def test_failed_evidence_published(self):
        src = self.root / "bad"
        (src / "evidence").mkdir(parents=True)
        with track_children(self):
            submit(self.job, self.dest, replay=src)
        result = self.wait()
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["review_required"])
        self.assertIn("no_log_or_mesh_coverage", result["alerts"])
        self.assertIn(result["checks"][0]["error"]["code"], result["alerts"])
        self.assertEqual(len(result["checks"]), 3)
        with self.assertRaises(BridgeError) as ctx:
            submit(self.job, self.dest, replay=src)
        self.assertEqual(ctx.exception.code, "destination_exists")

    def test_stale_is_unknown(self):
        self.dest.mkdir(parents=True)
        fields = dict(job_id="fixed", objective="", origin="offline", interval_s=2,
                      created="2026-01-01T00:00:00+00:00")
        write(self.dest / "manifest.json", fields)
        write(self.dest / "heartbeat.json", {"updated": fields["created"]})
        with patch("aedt_bridge.supervisor.time.time", return_value=1767225600 + 5 * 3600):
            snap = status(self.dest)
            self.assertEqual(snap["status"], "unknown")
            self.assertTrue(snap["review_required"])
            self.assertFalse((self.dest / "finished.json").exists())

    def test_lost_offline_worker_is_never_relaunched(self):
        with patch("aedt_bridge.supervisor._spawn", side_effect=lambda root: None), \
             patch("aedt_bridge.supervisor.time.monotonic", side_effect=[0, 16]):
            with self.assertRaises(BridgeError) as ctx:
                submit(self.job, self.dest, replay=EX, replay_seconds=60, interval_s=1)
        self.assertEqual(ctx.exception.code, "startup_unconfirmed")
        child = _spawn(self.dest)
        try:
            for _ in range(100):
                if (self.dest / "heartbeat.json").exists():
                    break
                time.sleep(.05)
            self.assertEqual(status(self.dest)["ownership"], "acknowledged")
        finally:
            child.terminate()
            child.wait(timeout=10)
        future = time.time() + 30
        with patch("aedt_bridge.supervisor.time.time", return_value=future):
            self.assertEqual(status(self.dest)["status"], "unknown")
        self.assertFalse((self.dest / "finished.json").exists())
        with self.assertRaises(FileExistsError):
            work(self.dest)

    def test_lost_ack_after_claim(self):
        with patch("aedt_bridge.supervisor._spawn", side_effect=work) as start, \
             patch("aedt_bridge.supervisor._acknowledged", return_value=False):
            with self.assertRaises(BridgeError) as caught:
                submit(self.job, self.dest, replay=EX)
            self.assertEqual(caught.exception.code, "startup_unconfirmed")
            self.assertEqual(list_jobs(self.dest.parent)["jobs"][0]["status"], "passed")
            self.assertEqual(report(self.dest)["status"], "passed")
            start.assert_called_once()

    def test_partial_or_wrong_publication(self):
        with patch("aedt_bridge.supervisor._spawn", side_effect=work):
            submit(self.job, self.dest, replay=EX)
        final = self.dest / "finished.json"
        fields = read(final)
        fields.pop("job_id", None)  # old marker
        write(final, fields)
        with patch("aedt_bridge.supervisor.time.time", return_value=0):
            self.assertEqual(status(self.dest)["status"], "passed")
        for name in ("report.json", "resume.json", "report.md", "finished.json"):
            path = self.dest / name
            original = path.read_bytes()
            bad = [None, b"{"]
            if name.endswith(".json"):
                bad.append(json.dumps(dict(read(path), job_id="other")).encode())
            for value in bad:
                with self.subTest(name=name, value=str(value)[:8]):
                    if value is None:
                        path.unlink()
                    else:
                        path.write_bytes(value)
                    before = {p: p.stat().st_mtime_ns for p in self.dest.rglob("*")}
                    for reader in (status, report, status):
                        result = reader(self.dest)
                        self.assertEqual(result["status"], "unknown")
                        self.assertTrue(result["review_required"])
                        self.assertIn("next_action", result)
                    self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.dest.rglob("*")})
                    path.write_bytes(original)

    def test_publication_race(self):
        with patch("aedt_bridge.supervisor._spawn", side_effect=work):
            submit(self.job, self.dest, replay=EX)
        path = self.dest / "finished.json"
        terminal = read(path)
        path.unlink()
        self.assertEqual(report(self.dest)["status"], "unknown")
        write(path, terminal)
        self.assertEqual(report(self.dest)["status"], "passed")

    def test_job_and_manifest_damage(self):
        with patch("aedt_bridge.supervisor._spawn", side_effect=work):
            submit(self.job, self.dest, replay=EX)
        with (self.dest / "job.json").open("a") as f:
            f.write(" ")
        self.assertEqual(report(self.dest)["reason"], "changed_job")
        for content in ("{", "[]", "{}"):
            (self.dest / "manifest.json").write_text(content)
            self.assertEqual(list_jobs(self.dest.parent)["jobs"][0]["status"], "unknown")
            self.assertEqual(report(self.dest)["status"], "unknown")

    def test_heartbeat_identity_and_clock(self):
        from aedt_bridge.supervisor import utc
        self.dest.mkdir(parents=True)
        write(self.dest / "manifest.json", dict(job_id="one", origin="live",
              objective="", interval_s=30, created=utc()))
        write(self.dest / "heartbeat.json", dict(job_id="two", updated=utc()))
        self.assertEqual(status(self.dest)["reason"], "invalid_heartbeat")
        write(self.dest / "heartbeat.json", dict(job_id="one", updated=utc()))
        with patch("aedt_bridge.supervisor.time.time", return_value=0):
            self.assertEqual(report(self.dest)["status"], "unknown")

    def test_guards(self):
        for opts in ({}, {"replay": EX, "solve_timeout_s": 0}, {"replay": EX, "executable": "fake"},
                     {"replay": EX, "quiet_s": 1}, {"replay": EX, "replay_seconds": -1}):
            with self.assertRaises(BridgeError):
                submit(self.job, self.dest, **opts)
        self.assertFalse(self.dest.exists())

    def test_solver_identity_is_distinct_from_desktop(self):
        log = self.root / "process.log"
        log.write_text("[PROFILE] Solution Process : OS: NT 10.0, Product: HFSS Version 2026.1.0 (01:23)\n")
        d = diagnose(log)
        self.assertEqual(d["solver_products"], ["HFSS Version 2026.1.0"])
        self.assertIsNone(d["version"])

    def test_stall_needs_resources(self):
        self.assertEqual(health(18000, 60, False, None), "quiet")
        self.assertEqual(health(18000, 60, True, None), "computing")
        self.assertEqual(health(18000, 60, False, 130), "suspected_stall")
        self.assertEqual(health(1, 60, False, 130), "active")

    def test_incremental_monitor(self):
        log = self.root / "run/processes/solve-a-1/process.log"
        log.parent.mkdir(parents=True)
        write(self.root / "run/result.json", {"stage": "solve-a", "attempt": 1})
        m = Monitor(self.root, dict(origin="live", interval_s=1, quiet_s=5))
        log.write_bytes(b"[info] [CONVERGE] Pass Number:  4; Solved Elements: 8200; ")
        m.sample()
        with log.open("ab") as stream:
            stream.write(b"Max Delta Freq. %:  3.5e-07;\n[warning] poor tetrahedra\n")
        m.sample()
        m.sample()
        beat = read(self.root / "heartbeat.json")
        self.assertEqual(beat["progress"], {"last_completed_pass": 4, "elements": 8200, "max_delta_pct": 3.5e-7})
        self.assertEqual(beat["alerts"], ["mesh_quality"])
        events = [json.loads(line) for line in (self.root / "telemetry.jsonl").read_text().splitlines()]
        self.assertEqual(sum("pass" in e for e in events), 1)
        with log.open("a") as stream:
            stream.write("[info] [CONVERGE] Pass Number: 5; Max Delta Freq. %: 0.01;\n"
                         "[info] [CONVERGE] Pass Number: 6; Max Delta Freq. %: 0.02;\n"
                         "[progress: 10%] Solving Adaptive Pass #7\n")
        m.sample()
        self.assertEqual(m.latest["active_pass"], 7)
        self.assertEqual(m.latest["last_completed_pass"], 6)
        self.assertEqual(m.latest["delta_trend"], "rising")
        self.assertIn("rising_delta", m.alerts)

    def test_five_hours_virtual_time(self):
        with patch("aedt_bridge.monitor.time.monotonic", return_value=0.) as timer:
            monitor = Monitor(self.root, dict(interval_s=30, quiet_s=1800, origin="offline"))
            for second in range(0, 18001, 30):
                timer.return_value = second
                monitor.sample()
            beat = read(self.root / "heartbeat.json")
            self.assertEqual(beat["elapsed_s"], 18000)
            self.assertEqual(beat["sequence"], 601)
            self.assertEqual(beat["health"], "quiet")
            self.assertFalse((self.root / "finished.json").exists())

    def test_snapshot_is_verified(self):
        def tamper(root):
            (root / "job.json").write_text("{}")
            work(root)
        with patch("aedt_bridge.supervisor._spawn", side_effect=tamper):
            submit(self.job, self.dest, replay=EX)
        self.assertEqual(report(self.dest)["error"]["code"], "unstable_source")

    def test_live_submission_private_input(self):
        project = self.root / "Synthetic.aedt"
        project.write_bytes(b"original")
        def run(root):
            project.write_bytes(b"changed")
            work(root)
        def fake(job, folder, **options):
            self.assertEqual(Path(job.project).read_bytes(), b"original")
            self.assertEqual(options["solve_timeout_s"], 0)
            raise BridgeError("intentional", "No AEDT in test")
        with patch("aedt_bridge.supervisor._spawn", side_effect=run), \
             patch("aedt_bridge.supervisor.resolve_exe", return_value="mock"), \
             patch("aedt_bridge._worker.execute", side_effect=fake):
            submit(self.job, self.dest, solve_timeout_s=0)
        self.assertEqual(report(self.dest)["error"]["code"], "intentional")
