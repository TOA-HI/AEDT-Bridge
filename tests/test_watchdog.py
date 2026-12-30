"""The observer never owns the solve. All fixtures use local files only."""
from contextlib import redirect_stdout
import io
import json
import multiprocessing
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from aedt_bridge import BridgeError, audit_job, status, submit, watch, watch_status
from aedt_bridge._worker import work
from aedt_bridge.cli import main
from aedt_bridge.runner import _hash
from aedt_bridge.supervisor import read, write

if __package__:
    from .detached_processes import track_children
else:
    from detached_processes import track_children

if __package__:
    from .offline_sample import EX
else:
    from offline_sample import EX


def inventory(root):
    return {p: (p.stat().st_mtime_ns, _hash(p)) for p in root.rglob("*") if p.is_file()}


class Watchdog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "watch μ"
        self.root.mkdir()
        self.job = self.root / "jobs/case"
        self.out = self.root / "reviews/first"

    def stage(self, spec=EX / "offline.json", source=EX):
        with patch("aedt_bridge.supervisor._spawn", side_effect=work):
            return submit(spec, self.job, replay=source, interval_s=1, quiet_s=2, objective="Review μ")

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as stream:
            code = main(list(map(str, args)))
        return code, json.loads(stream.getvalue())

    def test_immediate_and_watch_agree_and_leave_job_unchanged(self):
        submission = self.stage()
        before = inventory(self.job)
        with patch("aedt_bridge.supervisor._spawn", side_effect=AssertionError("duplicate")), \
             patch("aedt_bridge.runner.launch", side_effect=AssertionError("solver")):
            check = audit_job(self.job, job_id=submission["job_id"])
            result = watch(self.job, self.out, timeout_s=1)
            final = read(self.out / "final.json")
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["phase"], "complete")
        self.assertTrue(result["terminal_seen_utc"])
        self.assertEqual(check["verification"], final["verification"])
        self.assertEqual(len(final["verification"]["checks"]), 3)
        self.assertIn("no_log_or_mesh_coverage", final["alerts"])
        self.assertFalse(final["automatic_resolve_allowed"])
        self.assertEqual(final["physical_adequacy"], "not_assessed")
        self.assertEqual(inventory(self.job), before)
        self.assertEqual(result, watch_status(self.out))
        self.assertEqual(self.cli("watch-status", self.out)[0], 0)
        self.assertEqual(self.cli("audit", self.job, "--job-id", "other")[0], 4)
        target = self.root / "result.json"
        code, audit = self.cli("audit", self.job, "--json-out", target)
        self.assertEqual((code, audit), (0, read(target)))
        self.assertEqual(self.cli("watch", self.job, "--out", self.out, "--timeout-s", 1)[1]
                         ["error"]["code"], "watch_exists")
        self.assertEqual(inventory(self.job), before)

    def test_mismatched_reference_preserves_readout_and_primary_verdict(self):
        spec = read(EX / "offline.json")
        spec["steps"] = spec["steps"][:1]
        spec["steps"][0]["options"].update(reference_ghz=[10.02001], max_error_pct=.1)
        file = self.root / "job.json"
        write(file, spec)
        self.stage(file)
        other = self.root / "other"
        shutil.copytree(EX / "evidence/box", other / "box")
        for name in ("native.eig", "native.csv"):
            path = other / "box" / name
            path.write_text(path.read_text().replace("10.02001", "20.04002").replace("10.01", "20.02")
                            .replace("\n1,10\n", "\n1,20\n"))
        result = watch(self.job, self.out, timeout_s=1, comparison=other)
        self.assertEqual((result["status"], result["comparison_status"]), ("passed", "failed"))
        negative, = read(self.out / "final.json")["comparison"]["checks"]
        self.assertEqual(negative["error"]["code"], "reference_mismatch", negative)
        self.assertTrue(negative["readout"]["solver_converged"])
        self.assertEqual(negative["readout"]["absolute_error_pct"], [100.0])
        audit = audit_job(self.job, comparison=other)
        self.assertEqual((audit["status_scope"], audit["status"], audit["comparison_status"]),
                         ("primary_job", "passed", "failed"))
        self.assertIn("Primary job PASSED · Comparison FAILED", (self.out / "final.md").read_text("utf-8"))

    def test_variation_headers_are_advisory_and_preserve_blank_labels(self):
        a, b = self.root / "a", self.root / "b"
        for dest, label in ((a, ""), (b, "length='12mm'")):
            shutil.copytree(EX / "evidence", dest / "evidence")
            path = dest / "evidence/box/native.eig"
            path.write_text(f'# Variation: "{label}"\n' + path.read_text())
        self.stage(source=a)
        receipt = watch(self.job, self.out, timeout_s=1, comparison=b / "evidence")
        self.assertEqual((receipt["status"], receipt["comparison_status"]), ("passed", "passed"))
        final = read(self.out / "final.json")
        self.assertEqual(final["verification"]["variation_labels"]["box"], {"state": "blank", "label": ""})
        self.assertEqual(final["comparison"]["variation_labels"]["box"]["label"], "length='12mm'")
        self.assertEqual(final["different_variation_labels"], ["box"])
        self.assertIn("length='12mm'", (self.out / "final.md").read_text("utf-8"))

    def test_absent_and_ambiguous_variations_are_not_assumed_nominal(self):
        self.stage()
        other = self.root / "other"
        shutil.copytree(EX / "evidence", other)
        path = other / "box/native.eig"
        path.write_text('# Variation: "A"\n# Variation: "B"\n' + path.read_text())
        audit = audit_job(self.job, comparison=other)
        self.assertEqual(audit["verification"]["variation_labels"]["box"]["state"], "missing")
        self.assertEqual(audit["comparison"]["variation_labels"]["box"]["state"], "ambiguous")
        self.assertFalse(audit["different_variation_labels"])

    def test_recorded_failure_and_generic_step_cannot_be_promoted(self):
        bad = self.root / "missing"
        (bad / "evidence").mkdir(parents=True)
        self.stage(source=bad)
        self.assertEqual(self.cli("audit", self.job)[0], 1)
        self.assertEqual(watch(self.job, self.out, timeout_s=1)["status"], "failed")
        self.job = self.job.with_name("generic")
        write(self.root / "generic.json", dict(project="Test.aedt", version=1,
                                                 steps=[dict(id="step", design="D", setup="S")]))
        self.stage(self.root / "generic.json")
        self.assertEqual(self.cli("audit", self.job)[0], 3)

    def test_unknown_on_unfinished_and_partial_publication_then_recovers(self):
        self.stage()
        marker = self.job / "finished.json"
        data = read(marker)
        marker.unlink()
        self.assertEqual(audit_job(self.job)["reason"], "publication_pending")
        with patch("aedt_bridge.watchdog.time.sleep", side_effect=lambda _: write(marker, data)):
            result = watch(self.job, self.out, timeout_s=2, poll_s=1)
        self.assertEqual((result["poll_count"], result["phase"], result["status"]), (2, "complete", "passed"))
        self.assertIsNone(result["worker_stale"])

    def test_timeout_cannot_affect_worker_or_late_completion(self):
        self.stage()
        marker = self.job / "finished.json"
        data = read(marker)
        marker.unlink()
        before = inventory(self.job)
        with patch("aedt_bridge.watchdog.time.monotonic", side_effect=[0, 90]):
            result = watch(self.job, self.out, timeout_s=60)
        self.assertEqual(result["phase"], "timed_out")
        self.assertEqual(result["reason"], "watch_timeout")
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(result["terminal_seen_utc"])
        self.assertEqual(inventory(self.job), before)
        write(marker, data)
        self.assertEqual(audit_job(self.job)["status"], "passed")
        self.assertEqual(watch_status(self.out)["status"], "unknown")

    def test_stale_worker_without_publication(self):
        self.stage()
        for name in ("finished.json", "report.md", "report.json", "resume.json"):
            (self.job / name).unlink()
        before = inventory(self.job)
        with patch("aedt_bridge.supervisor.time.time", return_value=time.time() + 3600), \
             patch("aedt_bridge.watchdog.time.monotonic", side_effect=[0, 5]):
            result = watch(self.job, self.out, timeout_s=2)
        self.assertTrue(result["worker_stale"])
        self.assertEqual(result["worker_status"], "unknown")
        self.assertEqual(result["reason"], "watch_timeout")
        self.assertEqual(inventory(self.job), before)

    def test_manifest_replacement_during_wait(self):
        self.stage()
        (self.job / "finished.json").unlink()
        path = self.job / "manifest.json"
        with patch("aedt_bridge.watchdog.time.sleep", side_effect=lambda _: write(path, dict(read(path),
                                                                                          objective="other"))):
            result = watch(self.job, self.out, timeout_s=5, poll_s=1)
        self.assertEqual((result["status"], result["reason"]), ("unknown", "identity_mismatch"))

    def test_comparison_pinned_before_wait(self):
        self.stage()
        path = self.job / "finished.json"
        marker = read(path)
        path.unlink()
        other = self.root / "comparison"
        shutil.copytree(EX / "evidence", other)

        def publish(_):
            (other / "response/report.csv").write_text("changed")
            write(path, marker)

        with patch("aedt_bridge.watchdog.time.sleep", side_effect=publish):
            result = watch(self.job, self.out, timeout_s=5, poll_s=1, comparison=other)
        self.assertEqual((result["status"], result["reason"]), ("unknown", "comparison_changed"))
        self.assertEqual(audit_job(self.job)["status"], "passed")

    def test_terminated_observer_releases_lease_without_touching_job(self):
        self.stage()
        path = self.job / "finished.json"
        marker = read(path)
        path.unlink()
        before = inventory(self.job)
        # A Windows venv executable can be a launcher with a different PID.
        # Own the observer process directly so termination targets only this test.
        child = multiprocessing.get_context("spawn").Process(
            target=watch, args=(self.job, self.out), kwargs={"timeout_s": 60, "poll_s": 1}
        )
        child.start()
        try:
            for _ in range(150):
                if (self.out / "state.json").is_file():
                    break
                time.sleep(.05)
            self.assertTrue(child.is_alive())
            self.assertEqual(watch_status(self.out)["observer_pid"], child.pid)
        finally:
            child.terminate()
            child.join(timeout=10)
            self.assertFalse(child.is_alive())
            child.close()
        self.assertEqual(inventory(self.job), before)
        self.assertFalse((self.out / "final.json").exists())
        write(path, marker)
        next_watch = watch(self.job, self.out.with_name("new"), timeout_s=1)
        self.assertEqual(next_watch["status"], "passed", next_watch)
        self.assertEqual(next_watch["worker_pid"], marker["worker_pid"])

    def test_new_publication_pins_raw_records(self):
        self.stage()
        self.assertEqual(audit_job(self.job)["records_verified"], 7)
        with (self.job / "run/diagnostics.json").open("a", encoding="utf-8") as stream:
            stream.write(" ")
        self.assertEqual(audit_job(self.job)["reason"], "changed_records")

    def test_failed_execution_with_valid_exports_stays_failed(self):
        with patch("aedt_bridge._worker._replay", side_effect=BridgeError("forced_failure", "No solve")):
            self.stage()
        result = audit_job(self.job)
        self.assertEqual(result["verification"]["status"], "passed")
        self.assertEqual(result["status"], "failed")

    def test_comparison_never_conceals_primary_mesh_warning(self):
        source = self.root / "source"
        shutil.copytree(EX / "evidence", source / "evidence")
        log = source / "processes/demo/process.log"
        log.parent.mkdir(parents=True)
        log.write_text("[warning] poor tetrahedra detected\n")
        self.stage(source=source)
        result = audit_job(self.job, comparison=EX / "evidence")
        self.assertTrue(result["review_required"])
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["diagnostics"]["signals"]["mesh_quality"]["count"], 1)
        self.assertEqual(result["comparison"]["status"], "passed")

    def test_watcher_files_fail_closed(self):
        self.stage()
        watch(self.job, self.out, timeout_s=1)
        for name in ("state.json", "final.json", "final.md", "request.json"):
            with self.subTest(name=name):
                path = self.out / name
                data = path.read_bytes()
                path.write_bytes(b"{}")
                self.assertEqual(watch_status(self.out)["status"], "unknown")
                path.write_bytes(data)
        state = self.out / "state.json"
        write(state, dict(read(state), phase="waiting", status="running", updated_utc="2000-01-01T00:00:00+00:00"))
        self.assertEqual(watch_status(self.out)["reason"], "stale_observer")

    def test_mixed_or_damaged_worker_evidence(self):
        self.stage()
        for name in ("run/evidence/box/native.csv", "job.json", "report.md", "owner.json",
                     "run/result.json", "events.jsonl", "heartbeat.json", "telemetry.jsonl", "finished.json"):
            with self.subTest(name=name):
                path = self.job / name
                data = path.read_bytes()
                path.write_bytes(b"{}")
                self.assertEqual(audit_job(self.job)["status"], "unknown")
                path.write_bytes(data)
        self.assertEqual(audit_job(self.job)["status"], "passed")

    def test_out_of_order_mixed_and_pass_event_records(self):
        self.stage()
        path = self.job / "telemetry.jsonl"
        marker = self.job / "finished.json"
        legacy = read(marker)
        legacy.pop("records_sha256")
        write(marker, legacy)
        text = path.read_text()
        beat = json.loads(text.splitlines()[0])
        path.write_text(json.dumps({"pass": 1, "stage": "solve", "time": beat["updated"]}) + "\n" + text)
        self.assertEqual(audit_job(self.job)["history"]["pass_events"], 1)
        for changed in (dict(beat, job_id="other"), dict(beat, worker_pid=1234567), dict(beat, sequence=3)):
            path.write_text(json.dumps(changed) + "\n")
            self.assertEqual(audit_job(self.job)["status"], "unknown")

    def test_missing_legacy_hashes_are_uncertain(self):
        self.stage()
        path = self.job / "finished.json"
        old = read(path)
        del old["reports_sha256"]
        write(path, old)
        self.assertEqual(audit_job(self.job)["reason"], "unverified_publication")

    def test_report_labels_delta_window_by_adaptive_pass(self):
        self.stage()
        watch(self.job, self.out, timeout_s=1)
        text = (self.out / "final.md").read_text("utf-8")
        self.assertIn("Maximum frequency change across modes (%)", text)
        # The fixture has one mode and three completed passes. Its two deltas
        # are changes on passes 2 and 3, neither mode numbers nor padded rows.
        self.assertIn("| 2 | 0.1 |\n| 3 | 0.1 |", text)

    def test_exclusive_observer_across_processes_and_quiet_job(self):
        ticket = self.root / "worker μ.json"
        receipt = self.root / "watch μ.json"
        with track_children(self):
            code, start = self.cli("submit", EX / "offline.json", "--out", self.job, "--replay", EX,
                                   "--replay-seconds", 4, "--interval-s", 1, "--quiet-s", 1,
                                   "--objective", "Review μ", "--json-out", ticket)
            self.assertEqual((code, read(ticket)), (0, start))
            code, first = self.cli("watch", self.job, "--out", self.out, "--timeout-s", 15,
                                   "--poll-s", 1, "--detach", "--json-out", receipt)
            self.assertEqual((code, read(receipt)), (0, first))
        self.assertEqual(first["job_id"], start["job_id"])
        self.assertEqual(start["objective"], "Review μ")
        self.assertEqual(first["phase"], "waiting", first)
        self.assertIsNone(first["review_required"])
        duplicate = watch(self.job, self.out.parent / "second", timeout_s=10)
        self.assertEqual(duplicate["reason"], "watch_active", duplicate)
        for _ in range(250):
            result = watch_status(self.out)
            if result.get("phase") == "complete":
                break
            time.sleep(.05)
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["worker_pid"], start["worker_pid"])
        self.assertGreater(result["poll_count"], 1)
        self.assertGreater(read(self.out / "final.json")["history"]["quiet_samples"], 0)
        self.assertEqual(status(self.job)["status"], "passed")
        self.assertEqual((read(ticket), read(receipt)), (start, first))

    def test_invalid_parameters_have_no_side_effect(self):
        self.stage()
        before = inventory(self.root)
        for opts in (dict(poll_s=0), dict(poll_s=True), dict(timeout_s=-1), dict(timeout_s=0),
                     dict(job_id="other"), dict(output=self.job / "watch"), dict(comparison=self.job),
                     dict(output=EX / "evidence/subdir", comparison=EX / "evidence")):
            with self.subTest(opts=opts), self.assertRaises(BridgeError):
                watch(self.job, **{**dict(output=self.out, timeout_s=1), **opts})
        self.assertEqual(before, inventory(self.root))
