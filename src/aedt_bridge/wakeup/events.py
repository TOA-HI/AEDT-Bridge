"""Create a small, fixed-vocabulary notice from a pinned, published audit."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from ..audit import audit_job
from ..errors import BridgeError
from ..runner import _hash
from ..supervisor import read
from ..watchdog import watch_status


@dataclass(frozen=True)
class WatchRef:
    """Pin both IDs from trusted launch receipts, independently of the observed files."""

    job: Path
    review: Path
    job_id: str
    watch_id: str
    comparison: Path | None = None


def digest(*fields):
    data = json.dumps(fields, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _held(reason):
    return {"status": "held", "reason": reason}


def _snapshot(ref):
    job, review = Path(ref.job).resolve(), Path(ref.review).resolve()
    comparison = str(Path(ref.comparison).resolve()) if ref.comparison is not None else None
    state = watch_status(review)
    if state.get("reason") == "stale_observer":
        return _held("stale_observer")
    if not ref.job_id or not ref.watch_id or (
        state.get("job_id"), state.get("watch_id"), state.get("directory")
    ) != (ref.job_id, ref.watch_id, str(job)):
        return _held("unconfirmed_watch")
    request = read(review / "request.json")
    if (request["comparison"] != comparison or request["manifest_sha256"] != _hash(job / "manifest.json")
            or _hash(review / "request.json") != state["request_sha256"]):
        return _held("identity_changed")
    if state["phase"] in ("waiting", "verifying"):
        return {"status": "waiting"}
    if state["phase"] != "complete":
        return _held("observation_ended_without_audit")

    final = read(review / "final.json")
    fresh = audit_job(job, job_id=ref.job_id, comparison=comparison)
    if (fresh.get("status") not in ("passed", "failed", "unchecked", "interrupted")
            or fresh.get("origin") not in ("live", "offline")
            or fresh.get("automatic_resolve_allowed") is not False
            or fresh.get("comparison_status") not in (None, "passed", "failed", "unchecked")
            or fresh.get("comparison", {}).get("sha256") != request.get("comparison_sha256")
            or fresh.get("worker_pid") != state.get("worker_pid")
            or "reason" in fresh or "error" in fresh):
        return _held("unverified_job")
    # Check the complete audit, including warnings and comparison, with only
    # observer metadata and the fresh audit's timestamp removed.
    observed = dict(final)
    for name in ("watch_id", "observer_pid", "poll_count", "phase", "terminal_seen_utc"):
        observed.pop(name)
    observed.pop("checked_utc")
    fresh.pop("checked_utc")
    if (digest(observed) != digest(fresh) or watch_status(review) != state
            or _hash(job / "manifest.json") != request["manifest_sha256"]):
        return _held("audit_changed")

    # Nothing from a path, objective, script, diagnostic, or output is a prompt.
    # Reduce warnings to a closed vocabulary. Preserve the primary verdict.
    alerts = set(fresh["alerts"])
    kinds = sorted(alerts & {
        "mesh_quality", "small_mesh_segment", "convergence", "not_converged",
        "solver_warning", "solver_error", "reference_mismatch", "no_log_or_mesh_coverage",
        "invalid_evidence", "mesh_mismatch", "rising_delta", "missing_setup", "script_syntax",
        "mesh_flag", "mesh_partial", "mesh_format", "mesh_unavailable", "log_unavailable",
        "diagnostics_unavailable", "diagnostics_changed", "failed_check",
    })
    if alerts - set(kinds):
        kinds.append("other")
    error = (fresh.get("recorded_error") or {}).get("code")
    if error not in (None, "timeout", "script_failed", "aedt_failed", "license_unavailable",
                     "missing_project", "not_converged",
                     "reference_mismatch", "invalid_evidence", "worker_error"):
        error = "other"
    inspect = bool(fresh["review_required"] or fresh["comparison_status"] not in (None, "passed")
                   or fresh.get("different_variation_labels"))
    event = {
        "version": 1, "id": digest("aedt-review", ref.job_id, request["manifest_sha256"]),
        "origin": fresh["origin"], "result": fresh["status"], "comparison": fresh["comparison_status"],
        "review_required": inspect, "alerts": kinds, "error": error,
        "automatic_resolve_allowed": False,
    }
    return {"status": "ready", "event": event}


def inspect_watch(ref: WatchRef) -> dict:
    """Read only. A failed *execution* can be verified. Broken records cannot."""
    try:
        return _snapshot(ref)
    except (BridgeError, OSError, ValueError, KeyError, TypeError, AttributeError,
            OverflowError, RecursionError, RuntimeError):
        return _held("unreadable_records")
