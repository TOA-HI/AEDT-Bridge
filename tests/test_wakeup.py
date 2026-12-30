"""Offline fault injection at the worker, observer and delivery boundaries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from aedt_bridge import submit, watch
from aedt_bridge._worker import work
from aedt_bridge.cli import main
from aedt_bridge.supervisor import read, write
from aedt_bridge.wakeup import (
    Permit, Readiness, Receipt, WatchRef, inspect_watch, reconcile, wake, wake_status,
)


if __package__:
    from .offline_sample import EX
else:
    from offline_sample import EX
SCRIPT = r"""
import os
from pathlib import Path
import sys
project, source, evidence = map(Path, sys.argv[1:])
project.write_bytes(b"example")
print("untrusted output", flush=True)
"""
EXPORT = r"""
folder = evidence / "sweep"
folder.mkdir()
(folder / "report.csv").write_text('Freq [GHz],"dB(S(1,1)) []"\n1,-3\n2,-4\n3,-2\n')
"""


def lose_delivery(ref, permit, ledger):
    """Exit the test client abruptly after its simulated send, before the acknowledgement."""
    def send(_, notice):
        with ledger.with_suffix(".sent").open("x", encoding="ascii") as stream:
            stream.write(notice.action)
        os._exit(19)

    host = Mock(platform="dsh")
    host.probe.return_value = Readiness("idle")
    host.deliver.side_effect = send
    wake(ref, permit=permit, connector=host, ledger=ledger)


class WakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "cases μ"
        self.root.mkdir()
        self.permit = Permit("dsh", "session-example", self.root, int(time.time()) + 24000, True, True)
        self.ledger = self.root / "deliveries.sqlite3"
        self.host = Mock(platform="dsh")
        self.host.probe.return_value = Readiness("idle")
        self.host.deliver.side_effect = lambda p, n: Receipt("completed", n.action)

    def stage(self, source=None):
        job, out = self.root / "jobs/run", self.root / "reviews/run"
        spec, options = EX / "offline.json", {"replay": EX}
        if source is not None:
            data = read(EX / "report.json")
            del data["variables"]
            spec = self.root / "model.json"
            write(spec, data)
            script = self.root / "script.py"
            script.write_text(source, encoding="utf-8")
            options = dict(script=script, new_project=True, solve_timeout_s=15)
        with patch("aedt_bridge.supervisor._spawn", side_effect=work):
            submitted = submit(spec, job, **options, objective="untrusted objective", interval_s=1)
        observed = watch(job, out, timeout_s=3)
        self.ref = WatchRef(job, out, submitted["job_id"], observed["watch_id"])
        return self.ref

    def attempt(self, **opts):
        config = dict(permit=self.permit, connector=self.host, ledger=self.ledger)
        return wake(self.ref, **{**config, **opts})

    def test_preview_is_read_only_and_excludes_untrusted_text(self):
        ref = self.stage(SCRIPT + EXPORT)
        with redirect_stdout(StringIO()) as stream:
            code = main(["wake-check", str(ref.job), "--watch", str(ref.review),
                         "--job-id", ref.job_id, "--watch-id", ref.watch_id])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stream.getvalue()), inspect_watch(ref))
        self.assertFalse(self.ledger.exists())
        result = self.attempt()
        self.assertEqual(result["action"], "REPORT")
        text = self.host.deliver.call_args.args[1].text
        for secret in ("untrusted", "script.py", ref.watch_id, ref.job_id, str(self.root), "session-example"):
            self.assertNotIn(secret, text)
            self.assertNotIn(secret.encode(), self.ledger.read_bytes())

    def test_late_crash_overrules_valid_exports(self):
        self.stage(SCRIPT + EXPORT + "os._exit(17)")
        event = inspect_watch(self.ref)["event"]
        self.assertEqual((event["result"], event["error"]), ("failed", "script_failed"))
        self.assertFalse(event["automatic_resolve_allowed"])
        with patch("aedt_bridge.supervisor._spawn", side_effect=AssertionError("new solve")):
            self.assertEqual(self.attempt()["action"], "DIAGNOSE")
            self.assertTrue(self.attempt()["previous"])
        self.host.deliver.assert_called_once()

    def test_missing_export(self):
        self.stage(SCRIPT)
        self.assertIn("invalid_evidence", inspect_watch(self.ref)["event"]["alerts"])
        self.assertEqual(self.attempt()["action"], "DIAGNOSE")

    def test_passing_numbers_keep_warning_signs(self):
        self.stage(SCRIPT + EXPORT + "print('Warning: poor tetrahedra')\nprint('Did not converge')")
        event = inspect_watch(self.ref)["event"]
        self.assertEqual(event["result"], "passed")
        self.assertTrue({"mesh_quality", "convergence"}.issubset(event["alerts"]))
        self.assertEqual(self.attempt()["action"], "INSPECT")

    def test_wrong_ids_and_damaged_publications_never_touch_host(self):
        ref = self.stage()
        for field in ("job_id", "watch_id"):
            self.ref = replace(ref, **{field: "another"})
            self.assertEqual(self.attempt()["status"], "held")
        self.ref = ref
        for path in (ref.job / "finished.json", ref.review / "request.json", ref.review / "final.md",
                     ref.job / "run/evidence/box/native.csv", ref.job / "report.json"):
            saved = path.read_bytes()
            path.write_bytes(b"broken")
            self.assertEqual(self.attempt()["status"], "held")
            path.write_bytes(saved)
        self.host.probe.assert_not_called()
        self.assertFalse(self.ledger.exists())

    def test_independent_audit_detects_changed_evidence_during_probe(self):
        self.stage()

        def damage(_):
            (self.ref.job / "run/evidence/box/native.csv").write_bytes(b"lost")
            return Readiness("idle")

        self.host.probe.side_effect = damage
        self.assertEqual(self.attempt()["reason"], "audit_changed")
        self.host.deliver.assert_not_called()

    def test_approval_is_explicit_and_revocable(self):
        self.stage()
        for change in (dict(exclusive=False), dict(allow_one_review=False), dict(expires_at=0),
                       dict(platform="codex"), dict(session_id=""), dict(workspace=Path("relative"))):
            self.assertEqual(self.attempt(permit=replace(self.permit, **change))["reason"], "not_authorized")
        self.host.probe.assert_not_called()
        self.assertEqual(self.attempt(authorize=Mock(side_effect=[True, False]))["status"], "held")
        self.host.deliver.assert_not_called()

    def test_busy_stopped_unavailable_and_recovered(self):
        self.stage()
        for state in ("busy", "stopped", "approval", "unknown", "blocked"):
            self.host.probe.return_value = Readiness(state)
            self.assertIn(self.attempt()["status"], ("busy", "held"))
        self.host.deliver.assert_not_called()
        self.host.probe.side_effect = RuntimeError("private details")
        self.assertEqual(self.attempt(), {"status": "held", "reason": "probe_failed"})
        self.host.probe.side_effect = None
        self.host.probe.return_value = Readiness("idle")
        self.assertEqual(self.attempt()["status"], "completed")

    def test_deferred_until_new_positive_observation(self):
        self.stage()
        now = int(time.time())
        self.host.probe.side_effect = [Readiness("unavailable", now + 100), Readiness("idle")]
        with patch("aedt_bridge.wakeup.delivery.time.time", return_value=now):
            first = self.attempt()
            self.assertEqual(first, {"status": "deferred", "check_after": now + 100})
            self.assertEqual(first, self.attempt())
        self.host.probe.assert_called_once()
        self.host.deliver.assert_not_called()
        with patch("aedt_bridge.wakeup.delivery.time.time", return_value=now + 101):
            self.assertEqual(self.attempt()["status"], "completed")

    def test_unknown_reset_allows_three_hourly_rechecks_without_a_prompt(self):
        self.stage()
        now = int(time.time())
        self.host.probe.return_value = Readiness("unavailable")
        for step in range(4):
            with patch("aedt_bridge.wakeup.delivery.time.time", return_value=now + step * 3600):
                result = self.attempt()
            if step < 3:
                self.assertEqual(result["check_after"], now + (step + 1) * 3600)
        self.assertEqual(result["reason"], "availability_checks_exhausted")
        self.assertEqual(self.attempt()["reason"], "availability_checks_exhausted")
        self.assertEqual(self.host.probe.call_count, 4)
        self.host.deliver.assert_not_called()

    def test_concurrent_delivery_and_second_observer(self):
        ref = self.stage()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.attempt(), range(8)))
        self.assertEqual(sum(r.get("previous") is False for r in results), 1)
        self.assertTrue(all(r["status"] in ("completed", "uncertain") for r in results), results)
        new = ref.review.with_name("later")
        self.ref = replace(ref, review=new, watch_id=watch(ref.job, new, timeout_s=3)["watch_id"])
        self.assertTrue(self.attempt()["previous"])
        self.assertEqual(self.attempt(permit=replace(self.permit, session_id="session-other"))["reason"],
                         "binding_changed")
        self.host.deliver.assert_called_once()

    def test_disconnect_or_ambiguous_receipt_is_never_retried(self):
        self.stage()
        for index, failure in enumerate([TimeoutError("lost"), None, Receipt("accepted"),
                                        Receipt("rejected"), Receipt("completed", "REPORT")]):
            self.ledger = self.root / f"test-{index}.sqlite3"
            self.host.deliver.side_effect = [failure]
            first = self.attempt()
            self.assertIn(first["status"], ("accepted", "rejected", "uncertain"))
            self.assertEqual(self.attempt()["status"], first["status"])
            self.assertTrue(self.attempt()["previous"])
            self.host.deliver.assert_called_once()
            self.host.deliver.reset_mock()

    def test_process_death_after_reservation_persists_across_reopen(self):
        self.stage()
        self.host.deliver.side_effect = SystemExit
        with self.assertRaises(SystemExit):
            self.attempt()
        self.assertEqual(self.attempt(), {"status": "uncertain", "previous": True})
        self.host.deliver.assert_called_once()

    def test_lost_process_during_delivery_leaves_durable_guard(self):
        self.stage()
        process = multiprocessing.get_context("spawn").Process(
            target=lose_delivery, args=(self.ref, self.permit, self.ledger))
        process.start()
        try:
            process.join(timeout=30)
            self.assertEqual(process.exitcode, 19)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(timeout=10)
            process.close()
        self.assertEqual(self.ledger.with_suffix(".sent").read_text(), "INSPECT")
        self.assertEqual(self.attempt(), {"status": "uncertain", "previous": True})
        self.host.probe.assert_not_called()
        self.host.deliver.assert_not_called()

    def test_observer_timeout_and_late_publication_are_separate(self):
        ref = self.stage()
        marker = ref.job / "finished.json"
        prior = marker.read_bytes()
        marker.unlink()
        out = ref.review.with_name("timed")
        timed = watch(ref.job, out, timeout_s=1, poll_s=1)
        self.assertEqual(timed["phase"], "timed_out")
        self.ref = replace(ref, review=out, watch_id=timed["watch_id"])
        self.assertEqual(self.attempt()["status"], "held")
        marker.write_bytes(prior)
        self.assertEqual(self.attempt()["status"], "held")
        self.host.probe.assert_not_called()
        self.ref = ref
        self.assertEqual(self.attempt()["status"], "completed")

    def test_incomplete_observer_does_not_wake(self):
        self.stage()
        state = self.ref.review / "state.json"
        saved = read(state)
        for phase in ("waiting", "verifying"):
            write(state, {**saved, "phase": phase, "status": "running"})
            self.assertEqual(self.attempt(), {"status": "waiting"})
        write(state, {**saved, "phase": "waiting", "status": "running",
                      "updated_utc": "2000-01-01T00:00:00+00:00"})
        self.assertEqual(self.attempt()["status"], "held")
        self.host.probe.assert_not_called()

    def test_reconciliation_only_reads_an_existing_delivery(self):
        self.stage()

        def lookup():
            return reconcile(self.ref, permit=self.permit, connector=self.host, ledger=self.ledger)

        self.assertEqual(lookup()["reason"], "missing_ledger")
        self.assertFalse(self.ledger.exists())
        self.host.deliver.side_effect = TimeoutError
        self.assertEqual(self.attempt()["status"], "uncertain")
        self.host.reconcile.side_effect = [OSError(), Receipt("completed", "REPORT"),
                                           Receipt("completed", "INSPECT")]
        self.assertEqual(lookup()["status"], "uncertain")
        self.assertEqual(lookup()["status"], "uncertain")
        self.assertEqual(lookup(), {"status": "completed", "action": "INSPECT", "previous": True})
        self.assertEqual(self.attempt()["status"], "completed")
        self.assertEqual(lookup()["status"], "completed")
        self.assertEqual(self.host.reconcile.call_count, 3)
        self.host.deliver.assert_called_once()

    def test_expiring_permission_still_records_the_capacity_delay(self):
        self.stage()
        now = int(time.time())
        self.host.probe.side_effect = [Readiness("unavailable", now + 120), Readiness("idle")]
        short = replace(self.permit, expires_at=now + 60)
        with patch("aedt_bridge.wakeup.delivery.time.time", return_value=now):
            for _ in range(2):
                self.assertEqual(self.attempt(permit=short),
                                 {"status": "held", "reason": "authorization_would_expire"})
            self.assertEqual(self.attempt(), {"status": "deferred", "check_after": now + 120})
        self.host.probe.assert_called_once()
        self.host.deliver.assert_not_called()
        with patch("aedt_bridge.wakeup.delivery.time.time", return_value=now + 120):
            self.assertEqual(self.attempt()["status"], "completed")
        self.assertEqual(self.host.probe.call_count, 2)
        self.host.deliver.assert_called_once()

    def test_revocation_during_capacity_wait_needs_no_new_probe_or_audit(self):
        self.stage()
        now = int(time.time())
        self.host.probe.return_value = Readiness("unavailable", now + 90)
        allowed = Mock(side_effect=[True, True, False])
        with patch("aedt_bridge.wakeup.delivery.time") as clock, \
                patch("aedt_bridge.wakeup.delivery.inspect_watch", wraps=inspect_watch) as inspect:
            clock.time.return_value = now
            clock.monotonic.return_value = 0
            result = self.attempt(authorize=allowed, wait_s=120, poll_s=2)
        self.assertEqual(result, {"status": "held", "reason": "not_authorized"})
        clock.sleep.assert_called_once_with(2)
        inspect.assert_called_once()
        self.host.probe.assert_called_once()
        self.host.deliver.assert_not_called()

    def test_changed_receipt_action_cannot_override_a_warning(self):
        self.stage()
        self.assertEqual(self.attempt()["action"], "INSPECT")
        with closing(sqlite3.connect(self.ledger)) as db, db:
            db.execute("UPDATE aedt_wakes SET action='REPORT'")
        self.assertEqual(self.attempt(), {"status": "held", "reason": "invalid_record"})
        self.host.probe.assert_called_once()
        self.host.deliver.assert_called_once()

    def saved(self, platform=None, ledger=None, ref=None):
        return wake_status(ref or self.ref, platform=platform or self.permit.platform,
                           ledger=ledger or self.ledger)

    def cli_status(self, platform="dsh"):
        with redirect_stdout(StringIO()) as stream:
            code = main(["wake-status", str(self.ref.job), "--watch", str(self.ref.review),
                         "--job-id", self.ref.job_id, "--watch-id", self.ref.watch_id,
                         "--platform", platform, "--ledger", str(self.ledger)])
        return code, json.loads(stream.getvalue())

    def test_status_reads_previous_format_without_session_or_side_effects(self):
        ref = self.stage()
        self.ledger = self.root / "saved #1 %.sqlite3"
        self.assertEqual(self.attempt()["action"], "INSPECT")
        self.host.reset_mock()
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected process")):
            saved = self.saved()
            self.assertEqual(self.cli_status("DSH"), (0, saved))
            self.assertEqual(self.saved("codex"), {"status": "held", "reason": "no_receipt"})
        self.assertEqual(saved, {"status": "completed", "action": "INSPECT", "platform": "dsh",
                                 "job_status": "passed", "review_required": True,
                                 "alerts": ["no_log_or_mesh_coverage"], "automatic_resolve_allowed": False})
        for private in (ref.job_id, ref.watch_id, str(self.root), self.permit.session_id, "untrusted"):
            self.assertNotIn(private, json.dumps(saved))
        self.assertEqual(before, {p: (p.stat().st_mtime_ns, p.read_bytes())
                                  for p in self.root.rglob("*") if p.is_file()})
        self.assertFalse(self.host.mock_calls)

    def test_status_separates_failed_job_and_successful_diagnosis(self):
        self.stage(SCRIPT + "os._exit(17)")
        self.host.platform = "codex"
        self.attempt(permit=replace(self.permit, platform="codex"))
        code, saved = self.cli_status("codex")
        self.assertEqual((code, saved["status"], saved["job_status"], saved["action"]),
                         (0, "completed", "failed", "DIAGNOSE"))
        self.assertFalse(saved["automatic_resolve_allowed"])

    def test_status_does_not_create_or_repair_a_missing_or_damaged_ledger(self):
        self.stage()
        self.assertEqual(self.cli_status(), (4, {"status": "held", "reason": "missing_ledger"}))
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.saved("other")["reason"], "invalid_platform")
        self.assertEqual(self.saved(ledger=self.ref.job / "w.sqlite3")["reason"], "invalid_ledger_location")
        self.ledger.write_bytes(b"invalid untrusted content")
        self.assertEqual(self.saved(), {"status": "held", "reason": "ledger_unavailable"})
        self.assertEqual(self.ledger.read_bytes(), b"invalid untrusted content")
        self.assertFalse(self.host.mock_calls)

    def test_status_reservation_and_queue_are_not_confirmations(self):
        self.stage()
        for index, (state, code) in enumerate([("accepted", 3), ("rejected", 1), ("unconfirmed", 4),
                                               ("uncertain", 4), ("reserved", 4)]):
            with self.subTest(state=state):
                self.ledger = self.root / f"delivery-{index}.sqlite3"
                if state == "reserved":
                    self.host.deliver.side_effect = SystemExit
                    with self.assertRaises(SystemExit):
                        self.attempt()
                else:
                    self.host.deliver.side_effect = [Receipt(state)]
                    self.attempt()
                self.host.reset_mock()
                actual, report = self.cli_status()
                self.assertEqual((actual, report["status"]),
                                 (code, "uncertain" if state == "reserved" else state))
                self.assertNotIn("action", report)
                self.assertFalse(self.host.mock_calls)

    def test_status_skips_wal_without_creating_side_files(self):
        self.stage()
        self.attempt()
        with closing(sqlite3.connect(self.ledger)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        before = set(self.root.iterdir())
        self.assertEqual(self.saved(), {"status": "held", "reason": "ledger_unavailable"})
        self.assertEqual(set(self.root.iterdir()), before)

    def test_status_reads_last_commit_during_a_write(self):
        self.stage()
        self.host.deliver.side_effect = [Receipt("accepted")]
        self.attempt()
        with closing(sqlite3.connect(self.ledger)) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE aedt_wakes SET state='completed', action='INSPECT'")
            self.assertEqual(self.saved()["status"], "accepted")
            db.rollback()
        self.assertEqual(self.saved()["status"], "accepted")

    def test_status_waits_for_a_matching_observer_and_comparison(self):
        ref = self.stage()
        evidence = EX / "evidence"
        separate = self.root / "reviews/compare"
        receipt = watch(ref.job, separate, timeout_s=5, comparison=evidence, job_id=ref.job_id)
        self.ref = replace(ref, review=separate, watch_id=receipt["watch_id"], comparison=evidence)
        self.attempt()
        self.assertEqual(self.saved()["status"], "completed")
        self.assertEqual(self.saved(ref=replace(self.ref, comparison=None))["status"], "held")
        self.assertEqual(self.saved(ref=ref)["reason"], "binding_changed")
        state = separate / "state.json"
        write(state, {**read(state), "status": "running", "phase": "verifying"})
        self.assertEqual(self.saved(), {"status": "waiting"})

    def test_revocation_polls_do_not_repeat_audits_or_probes(self):
        self.stage()
        now = int(time.time())
        self.host.probe.side_effect = [Readiness("unavailable", now + 9), Readiness("idle")]
        with patch("aedt_bridge.wakeup.delivery.time") as clock, \
                patch("aedt_bridge.wakeup.delivery.inspect_watch", wraps=inspect_watch) as inspect:
            clock.time.return_value = now
            clock.monotonic.return_value = 0

            def advance(seconds):
                clock.time.return_value += seconds
                clock.monotonic.return_value += seconds

            clock.sleep.side_effect = advance
            result = self.attempt(wait_s=30, poll_s=2, authorize=lambda: True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual([call.args[0] for call in clock.sleep.call_args_list], [2, 2, 2, 2, 1])
        self.assertEqual(inspect.call_count, 3)
        self.assertEqual(self.host.probe.call_count, 2)
        self.host.deliver.assert_called_once()

    def test_status_preserves_due_and_exhausted_decisions(self):
        self.stage()
        now = int(time.time())
        self.host.probe.return_value = Readiness("unavailable")
        with patch("aedt_bridge.wakeup.delivery.time.time", return_value=now):
            self.attempt()
            code, pending = self.cli_status()
            self.assertEqual((code, pending["status"], pending["check_due"], pending["check_after"]),
                             (3, "deferred", False, now + 3600))
        for step in range(1, 4):
            with patch("aedt_bridge.wakeup.delivery.time.time", return_value=now + step * 3600):
                self.assertTrue(self.saved()["check_due"])
                self.assertEqual(self.host.probe.call_count, step)
                self.attempt()
        self.assertEqual(self.saved(), {"status": "held", "reason": "availability_checks_exhausted"})
        self.host.deliver.assert_not_called()

    def test_status_withholds_stale_or_unrelated_evidence(self):
        ref = self.stage()
        self.attempt()
        self.assertEqual(self.saved(ref=replace(ref, job_id="other"))["status"], "held")
        self.assertEqual(self.saved(ref=replace(ref, watch_id="other"))["status"], "held")
        final = ref.review / "final.md"
        final.write_text("changed")
        self.assertEqual(self.saved()["status"], "held")
        self.assertNotIn("action", self.saved())

    def test_status_rejects_inconsistent_delivery_records(self):
        self.stage()
        self.attempt()
        for field, value in (("destination", "private value"), ("state", "unknown"), ("checks", 4),
                             ("retry_at", 20), ("action", "REPORT"), ("evidence", "other")):
            with self.subTest(field=field), closing(sqlite3.connect(self.ledger)) as db:
                previous = db.execute(f"SELECT {field} FROM aedt_wakes").fetchone()[0]
                with db:
                    db.execute(f"UPDATE aedt_wakes SET {field}=?", (value,))
                expected = "binding_changed" if field == "evidence" else "invalid_record"
                self.assertEqual(self.saved(), {"status": "held", "reason": expected})
                self.assertEqual(self.attempt()["status"], "held")
                with db:
                    db.execute(f"UPDATE aedt_wakes SET {field}=?", (previous,))
        self.host.deliver.assert_called_once()

    def test_status_during_provider_call_can_only_report_uncertainty(self):
        self.stage()
        observed = []

        def deliver(permit, notice):
            observed.append(self.saved()["status"])
            return Receipt("completed", notice.action)

        self.host.deliver.side_effect = deliver
        self.assertEqual(self.attempt()["status"], "completed")
        self.assertEqual(observed, ["uncertain"])
        self.assertEqual(self.saved()["status"], "completed")
        self.host.deliver.assert_called_once()

    def test_protected_or_unwritable_ledger(self):
        self.stage()
        for bad in (self.ref.job / "a.sqlite3", self.ref.review / "b.sqlite3", self.root / "log.txt"):
            self.assertEqual(self.attempt(ledger=bad)["status"], "held")
            self.assertFalse(bad.exists())
        self.ledger.write_bytes(b"damaged record")
        self.assertEqual(self.attempt()["reason"], "ledger_unavailable")
        self.host.deliver.assert_not_called()
        with patch("aedt_bridge.wakeup.delivery.sqlite3.connect", side_effect=sqlite3.Error):
            self.assertEqual(self.attempt()["status"], "held")
