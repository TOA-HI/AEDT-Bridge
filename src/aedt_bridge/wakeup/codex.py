"""App Server adapter for a host that already owns the selected Codex thread."""
from pathlib import Path
import time

from .protocol import Readiness, Receipt


def codex_capacity(response, limit_id, now):
    """Use the approved bucket only. A reset estimate never grants permission."""
    if (not isinstance(response, dict) or not isinstance(limit_id, str) or not limit_id
            or type(now) is not int or now < 0):
        return Readiness("blocked")
    by_id = response.get("rateLimitsByLimitId")
    if by_id is None:
        bucket = response.get("rateLimits")
        if not isinstance(bucket, dict) or bucket.get("limitId") != limit_id:
            return Readiness("blocked")
    elif isinstance(by_id, dict):
        bucket = by_id.get(limit_id)
    else:
        return Readiness("blocked")
    if not isinstance(bucket, dict) or bucket.get("limitId", limit_id) != limit_id:
        return Readiness("blocked")
    cause = bucket.get("rateLimitReachedType")
    spend = bucket.get("spendControlReached")
    if (spend is not None and spend is not False) or cause not in (
        None, "rate_limit_reached", "workspace_owner_usage_limit_reached",
        "workspace_member_usage_limit_reached",
    ):
        return Readiness("blocked")
    allowed = response.get("ordinaryUsageAllowed")
    resets = []
    exhausted = False
    for key in ("primary", "secondary"):
        slot = bucket.get(key)
        if slot is None:
            continue
        if not isinstance(slot, dict):
            return Readiness("blocked")
        used, reset = slot.get("usedPercent"), slot.get("resetsAt")
        if type(used) not in (int, float) or not 0 <= used <= 100:
            return Readiness("blocked")
        if used >= 100:
            exhausted = True
            if type(reset) is int and reset > now:
                resets.append(reset)
    if allowed is True and cause is None and not exhausted:
        return Readiness("idle")
    return Readiness("unavailable", max(resets) + 60 if resets else None)


class Codex:
    """Use the owner's initialized RPC transport, with finite timeouts on every call.

    A cold thread requires an explicit handoff. A second server cannot see
    another process's active turn reliably. Pin the predecessor to detect drift.
    """

    platform = "codex"

    def __init__(self, call, *, prior_turn_id, limit_id, timeout_s=90):
        if not prior_turn_id or not limit_id or type(timeout_s) is not int or not 1 <= timeout_s <= 600:
            raise ValueError("Expected a pinned turn, limit and a bounded timeout")
        self.call = call
        self.prior_turn_id = prior_turn_id
        self.limit_id = limit_id
        self.timeout_s = timeout_s

    def _thread(self, permit):
        thread = self.call("thread/read", {"threadId": permit.session_id})["thread"]
        if (thread["id"] != permit.session_id
                or Path(thread["cwd"]).resolve() != Path(permit.workspace).resolve()
                or thread.get("ephemeral") is True or thread.get("canAcceptDirectInput") is False):
            return "blocked"
        return thread["status"]["type"]

    def _turns(self, permit, limit, view):
        return self.call("thread/turns/list", {
            "threadId": permit.session_id, "limit": limit, "itemsView": view,
        })["data"]

    def _predecessor(self, permit):
        turns = self._turns(permit, 1, "notLoaded")
        if len(turns) != 1 or turns[0]["id"] != self.prior_turn_id:
            return False
        turn = turns[0]
        if turn["status"] == "completed":
            return True
        # An explicit stop, an interrupted turn or an ambiguous error stays held.
        return (turn["status"] == "failed"
                and (turn.get("error") or {}).get("codexErrorInfo") == "usageLimitExceeded")

    def probe(self, permit):
        state = self._thread(permit)
        if state == "active":
            return Readiness("busy")
        if state not in ("idle", "notLoaded") or not self._predecessor(permit):
            return Readiness("blocked")
        window = codex_capacity(self.call("account/rateLimits/read", {}), self.limit_id, int(time.time()))
        if window.state != "idle":
            return window
        if state == "notLoaded":
            resumed = self.call("thread/resume", {
                "threadId": permit.session_id, "excludeTurns": True, "sandbox": "read-only",
            })
            if (resumed["thread"]["id"] != permit.session_id
                    or resumed["sandbox"]["type"] != "readOnly" or self._thread(permit) != "idle"):
                return Readiness("blocked")
        return Readiness("idle")

    def deliver(self, permit, notice):
        if self._thread(permit) != "idle" or not self._predecessor(permit) or time.time() >= permit.expires_at:
            return Receipt("rejected")
        response = self.call("turn/start", {
            "threadId": permit.session_id, "input": [],
            "sandboxPolicy": {"type": "readOnly", "networkAccess": False},
            "toolOutput": {"name": "aedt_bridge_result", "kind": "toolResult",
                           "output": notice.text, "retain": True},
        })
        turn_id = response["turn"]["id"]
        if not turn_id or turn_id == self.prior_turn_id:
            return Receipt("uncertain")
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            turns = self._turns(permit, 3, "full")
            for turn in turns:
                if turn["id"] != turn_id:
                    continue
                if turn["status"] in ("failed", "interrupted", "completed"):
                    return self._receipt(turn, notice)
            time.sleep(.25)
        return Receipt("accepted")

    @staticmethod
    def _receipt(turn, notice):
        if turn["status"] in ("failed", "interrupted"):
            return Receipt("rejected")
        if turn["status"] != "completed":
            return Receipt("uncertain")
        items = turn["items"]
        linked = any(i["type"] == "functionCallOutput" and i.get("name") == "aedt_bridge_result"
                     and i.get("output") == notice.text for i in items)
        replies = [i.get("text") for i in items if i["type"] == "agentMessage"]
        if linked and replies and all(i["type"] in ("functionCallOutput", "agentMessage", "reasoning")
                                      for i in items):
            return notice.read_reply(replies[-1])
        return Receipt("unconfirmed")

    def reconcile(self, permit, notice):
        """Inspect the successor without resuming a thread or starting a turn."""
        if self._thread(permit) not in ("idle", "notLoaded"):
            return Receipt("uncertain")
        turns = self._turns(permit, 5, "full")
        for turn, older in zip(turns, turns[1:]):
            if older["id"] != self.prior_turn_id or turn["id"] == self.prior_turn_id:
                continue
            if any(i["type"] == "functionCallOutput" and i.get("name") == "aedt_bridge_result"
                   and i.get("output") == notice.text for i in turn["items"]):
                return self._receipt(turn, notice)
        return Receipt("uncertain")
