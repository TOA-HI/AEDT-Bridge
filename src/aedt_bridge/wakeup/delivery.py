"""Bounded follow-up of an existing observer. No scheduler or solver ownership."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import time

from .events import WatchRef, digest, inspect_watch
from .protocol import Connector, Notice, Permit, Readiness, Receipt, review_action


_FINAL = ("completed", "unconfirmed", "accepted", "rejected", "uncertain")
_SCHEMA = """CREATE TABLE IF NOT EXISTS aedt_wakes (
    job TEXT PRIMARY KEY, destination TEXT NOT NULL, evidence TEXT NOT NULL,
    state TEXT NOT NULL, action TEXT, checks INTEGER NOT NULL, retry_at INTEGER
)"""


def _held(reason):
    return {"status": "held", "reason": reason}


def _allowed(permit, connector, authorize):
    if (permit.platform not in ("codex", "dsh") or connector.platform != permit.platform
            or permit.exclusive is not True or permit.allow_one_review is not True
            or not isinstance(permit.session_id, str) or not permit.session_id.strip()
            or type(permit.expires_at) is not int or time.time() >= permit.expires_at
            or not Path(permit.workspace).is_absolute() or not Path(permit.workspace).is_dir()):
        return False
    return authorize is None or authorize() is True


def _record(row, evidence, expected_action, destination=None):
    """Check a saved receipt without deciding to probe or submit."""
    if row is None:
        return None
    target, signature, state, action, checks, retry_at = row
    if not isinstance(target, str) or not re.fullmatch(r"[a-f0-9]{64}", target):
        return _held("invalid_record")
    if signature != evidence or (destination is not None and target != destination):
        return _held("binding_changed")
    if (type(checks) is not int or checks not in range(4)
            or action != (expected_action if state == "completed" else None)):
        return _held("invalid_record")
    if state == "deferred":
        if type(retry_at) is not int or retry_at <= 0:
            return _held("invalid_record")
        return {"status": "deferred", "check_after": retry_at}
    if retry_at is not None or checks != (3 if state == "exhausted" else 0):
        return _held("invalid_record")
    if state == "exhausted":
        return _held("availability_checks_exhausted")
    if state == "reserved":
        # This includes a crash before the send and a lost acknowledgement.
        return {"status": "uncertain", "previous": True}
    if state not in _FINAL:
        return _held("invalid_record")
    return {"status": state, "action": action, "previous": True}


def _existing(row, destination, evidence, expected_action, expires):
    prior = _record(row, evidence, expected_action, destination)
    if prior and prior["status"] == "deferred":
        if prior["check_after"] >= expires:
            return _held("authorization_would_expire")
        if time.time() >= prior["check_after"]:
            return None
    return prior


def _read(db, key):
    rows = db.execute(
        "SELECT destination, evidence, state, action, checks, retry_at FROM aedt_wakes WHERE job=?",
        (key,),
    ).fetchmany(2)
    if len(rows) > 1:
        raise sqlite3.DatabaseError("Ambiguous delivery record")
    return rows[0] if rows else None


def _defer(db, values, ready, row, expires):
    now = int(time.time())
    checks = row[4] if row else 0
    retry = ready.check_after
    if type(retry) is not int or retry <= now:
        if checks >= 3:
            db.execute("UPDATE aedt_wakes SET state='exhausted', retry_at=NULL WHERE job=?", (values[0],))
            return _held("availability_checks_exhausted")
        checks += 1
        retry = now + 3600
    # A renewed permission must still respect a known capacity delay.
    db.execute("INSERT OR REPLACE INTO aedt_wakes VALUES (?,?,?, 'deferred', NULL, ?, ?)",
               (*values, checks, retry))
    if retry >= expires:
        return _held("authorization_would_expire")
    return {"status": "deferred", "check_after": retry}


def _location(ref, ledger):
    path = Path(ledger).resolve()
    if (path.suffix != ".sqlite3" or not path.parent.is_dir() or
            any(path.is_relative_to(Path(folder).resolve()) for folder in
                (ref.job, ref.review, ref.comparison) if folder is not None)):
        return None
    return path


def _job_key(ref, platform):
    return digest("job-v1", ref.job_id, platform)


def _keys(ref, event, permit):
    destination = digest(permit.platform, permit.session_id, str(Path(permit.workspace).resolve()))
    return _job_key(ref, permit.platform), destination, digest(event)


def wake_status(ref: WatchRef, *, platform: str, ledger: Path) -> dict:
    """Read a job's saved platform receipt without a client, permission or write.

    A receipt describes prior delivery. It does not identify the destination
    session, establish that a listener is running or authorize another request.
    """
    if platform not in ("codex", "dsh"):
        return _held("invalid_platform")
    snapshot = inspect_watch(ref)
    if snapshot["status"] != "ready":
        return snapshot
    event = snapshot["event"]
    try:
        path = _location(ref, ledger)
        if path is None:
            return _held("invalid_ledger_location")
        if not path.is_file():
            return _held("missing_ledger")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.execute("PRAGMA query_only=ON")
            # A read-only WAL connection can still create shared-memory files.
            # Keep the read lock until close and use the bridge's rollback format.
            db.execute("PRAGMA locking_mode=EXCLUSIVE")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                return _held("ledger_unavailable")
            row = _read(db, _job_key(ref, platform))
        saved = _record(row, digest(event), review_action(event))
    except (OSError, sqlite3.Error):
        return _held("ledger_unavailable")
    except (TypeError, ValueError, RuntimeError):
        return _held("invalid_configuration")
    if saved is None:
        return _held("no_receipt")
    if saved["status"] == "held":
        return saved
    result = {"platform": platform, "status": saved["status"], "job_status": event["result"],
              "review_required": event["review_required"], "alerts": event["alerts"],
              "automatic_resolve_allowed": False}
    if saved["status"] == "completed":
        result["action"] = saved["action"]
    if saved["status"] == "deferred":
        result.update(check_after=saved["check_after"], check_due=time.time() >= saved["check_after"])
    return result


def _attempt(ref, event, permit, connector, ledger, authorize):
    path = _location(ref, ledger)
    if path is None:
        return _held("invalid_ledger_location")
    key, destination, evidence = _keys(ref, event, permit)
    notice = Notice.create(event, destination)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute(_SCHEMA)
        prior = _existing(_read(db, key), destination, evidence, notice.action, permit.expires_at)
        if prior:
            return prior
        try:
            ready = connector.probe(permit)
        except Exception:
            # No submission was attempted. Provider errors can contain private data.
            return _held("probe_failed")
        if (not isinstance(ready, Readiness) or ready.state not in ("idle", "unavailable", "busy")
                or (ready.state == "idle" and ready.check_after is not None)):
            return _held("host_not_ready")
        if ready.state == "busy":
            return {"status": "busy"}
        if ready.state == "idle" and inspect_watch(ref) != {"status": "ready", "event": event}:
            return _held("audit_changed")
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _read(db, key)
            prior = _existing(row, destination, evidence, notice.action, permit.expires_at)
            if prior:
                return prior
            if not _allowed(permit, connector, authorize):
                return _held("not_authorized")
            if ready.state == "unavailable":
                return _defer(db, (key, destination, evidence), ready, row, permit.expires_at)
            db.execute("INSERT OR REPLACE INTO aedt_wakes VALUES (?,?,?, 'reserved', NULL, 0, NULL)",
                       (key, destination, evidence))

        # A committed reservation survives process death. Never hold a SQLite
        # transaction across a model call and never silently retry that call.
        try:
            result = connector.deliver(permit, notice)
            if (not isinstance(result, Receipt) or result.status not in _FINAL
                    or (result.action is not None and result.status != "completed")
                    or (result.status == "completed" and result.action != notice.action)):
                result = Receipt("uncertain")
        except Exception:
            result = Receipt("uncertain")
        try:
            with db:
                changed = db.execute(
                    "UPDATE aedt_wakes SET state=?, action=? WHERE job=? AND state='reserved'",
                    (result.status, result.action, key),
                ).rowcount
                if changed != 1:
                    return {"status": "uncertain", "previous": False}
        except sqlite3.Error:
            return {"status": "uncertain", "previous": False}
        return {"status": result.status, "action": result.action, "previous": False}


def reconcile(ref: WatchRef, *, permit: Permit, connector: Connector, ledger: Path,
              authorize=None) -> dict:
    """Resolve a prior admission or interrupted delivery from host history only.

    A matching, terminal reply may update the local receipt. A missing turn
    never clears a reservation, even if the client appears idle.
    """
    try:
        if not _allowed(permit, connector, authorize):
            return _held("not_authorized")
        snapshot = inspect_watch(ref)
        if snapshot["status"] != "ready":
            return snapshot
        path = _location(ref, ledger)
        if path is None or not path.is_file():
            return _held("missing_ledger")
        key, destination, evidence = _keys(ref, snapshot["event"], permit)
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)) as db:
            row = _read(db, key)
            notice = Notice.create(snapshot["event"], destination)
            prior = _record(row, evidence, notice.action, destination)
            if not prior or not row:
                return _held("no_previous_delivery")
            if prior["status"] not in ("accepted", "uncertain"):
                return prior
            lookup = getattr(connector, "reconcile", None)
            if lookup is None:
                return prior
            try:
                receipt = lookup(permit, notice)
            except Exception:
                return prior
            if (not isinstance(receipt, Receipt)
                    or receipt.status not in ("completed", "rejected", "unconfirmed")
                    or receipt.action != (notice.action if receipt.status == "completed" else None)
                    or inspect_watch(ref) != snapshot or not _allowed(permit, connector, authorize)):
                return prior
            with db:
                db.execute(
                    "UPDATE aedt_wakes SET state=?, action=? WHERE job=? AND destination=? AND evidence=? "
                    "AND state IN ('reserved','accepted','uncertain')",
                    (receipt.status, receipt.action, key, destination, evidence),
                )
            return _record(_read(db, key), evidence, notice.action, destination) or prior
    except sqlite3.Error:
        return _held("ledger_unavailable")
    except Exception:
        return _held("invalid_configuration")


def wake(ref: WatchRef, *, permit: Permit, connector: Connector, ledger: Path,
         wait_s: int = 0, poll_s: int = 10, authorize=None) -> dict:
    """Check once or wait locally for up to wait_s before a single review attempt.

    The owner supplies a private, stable ledger and can revoke via authorize().
    Client I/O timeouts are separate from the local wait. No background service
    is installed. Run in an independent process to outlive a submitting agent.
    """
    if (type(wait_s) is not int or not 0 <= wait_s <= 604800 or
            type(poll_s) is not int or not 1 <= poll_s <= 3600):
        return _held("invalid_wait")
    deadline = time.monotonic() + wait_s
    deferred = None
    while True:
        try:
            if not _allowed(permit, connector, authorize):
                return _held("not_authorized")
            if deferred and time.time() < deferred["check_after"]:
                # Poll local revocation only. A fresh audit and host check wait until due.
                result = deferred
            else:
                result = inspect_watch(ref)
                if result["status"] == "ready":
                    result = _attempt(ref, result["event"], permit, connector, ledger, authorize)
        except sqlite3.Error:
            return _held("ledger_unavailable")
        except Exception:
            return _held("invalid_configuration")
        if result["status"] not in ("waiting", "busy", "deferred"):
            return result
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return result
        deferred = result if result["status"] == "deferred" else None
        delay = poll_s
        if deferred:
            delay = deferred["check_after"] - time.time()
            if delay > remaining:
                return result
            if authorize is not None:
                delay = min(delay, poll_s)
        time.sleep(max(0, min(remaining, delay, permit.expires_at - time.time())))
