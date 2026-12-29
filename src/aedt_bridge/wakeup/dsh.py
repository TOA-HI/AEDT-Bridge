"""Windows and Linux DSH adapters. An owning host and a closed CLI session differ."""
import json
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time

from .protocol import Readiness, Receipt


def dsh_capacity(*, route_ready, http_status=None, retry_at=None):
    """Map a trusted route observation, without spending tokens to check it."""
    if type(http_status) is int and http_status in (429, 503):
        return Readiness("unavailable", retry_at if type(retry_at) is int else None)
    if http_status is not None or route_ready is not True:
        return Readiness("blocked")
    return Readiness("idle")


def _session(value):
    # On Windows a .cmd launcher may pass through a command processor.
    return isinstance(value, str) and re.fullmatch(r"session-[a-zA-Z0-9-]{1,96}", value) is not None


@contextmanager
def headless_command(executable, *, use_saved_sign_in=False):
    """Use the same explicit authentication choice at launch and resume.

    The optional overlay only selects installed DSH services. The client
    manages authentication. No credential is supplied to this package.
    """
    path = Path(executable)
    if not path.is_absolute() or not path.is_file() or type(use_saved_sign_in) is not bool:
        raise ValueError("Expected a trusted absolute launcher and an explicit sign-in choice")
    command = [str(path), "--profile", "headless"]
    options = ["--json", "--permission-mode", "read-only"]
    if not use_saved_sign_in:
        yield command + options
        return
    with TemporaryDirectory(prefix="aedt-review-") as folder:
        overlay = Path(folder) / "services.yml"
        overlay.write_text("".join(
            f"- id: {service}\n  disabled: false\n"
            for service in ("credentials", "authorization", "deepseek-account")
        ), encoding="utf-8")
        yield command + ["--patch", str(overlay)] + options


class DshSession:
    """For the owning DSH Session Controller. Queue admission alone proves no reply.

    check(permit) verifies the live session, cwd, approvals and route.
    prompt(request) calls the host's sessionController.prompt with a deadline.
    """

    platform = "dsh"

    def __init__(self, *, check, prompt, events=None):
        self.check = check
        self.prompt = prompt
        self.events = events

    def probe(self, permit):
        return self.check(permit) if _session(permit.session_id) else Readiness("blocked")

    def deliver(self, permit, notice):
        if self.probe(permit) != Readiness("idle") or time.time() >= permit.expires_at:
            return Receipt("rejected")
        result = self.prompt({
            "sessionId": permit.session_id, "requestId": notice.request_id,
            "mode": "queue", "content": [{"type": "text", "text": notice.text}],
        })
        if result.get("accepted") is True:
            return Receipt("accepted")
        return Receipt("rejected" if result.get("accepted") is False else "uncertain")

    def reconcile(self, permit, notice):
        """Read one bounded history page. Never issue another prompt."""
        if self.events is None or self.probe(permit) != Readiness("idle"):
            return Receipt("uncertain")
        page = self.events({
            "address": {"kind": "session", "sessionId": permit.session_id}, "maxMessages": 16,
        })
        turn = matched = last_seq = None
        reply = None
        for row in page["records"]:
            event = row.get("event")
            if not event:
                continue
            seq = event["seq"]
            if type(seq) is not int or (last_seq is not None and seq <= last_seq):
                return Receipt("uncertain")
            last_seq = seq
            kind, data = event["type"], event["data"]
            if kind == "turn/start":
                if matched is not None:
                    return Receipt("uncertain")
                turn = data["turn"]
            elif kind == "user/message" and data.get("source", {}).get("kind") == "user":
                if matched is not None:
                    return Receipt("uncertain")
                if (turn is not None and data["source"].get("rpcId") == notice.request_id
                        and data["content"] == [{"type": "text", "text": notice.text}]):
                    matched = turn
            elif kind == "assistant/message" and matched is not None and data["turn"] == matched:
                parts = data["message"]["content"]
                if any(p.get("type") == "tool-call" for p in parts):
                    return Receipt("unconfirmed")
                reply = "".join(p["text"] for p in parts if p.get("type") == "text")
            elif kind == "turn/end":
                if matched is not None and data["turn"] == matched:
                    reason = data["reason"]["kind"]
                    if reason == "completed":
                        return notice.read_reply(reply)
                    if reason == "error":
                        return Receipt("rejected")
                    return Receipt("uncertain")
                turn = None
        return Receipt("uncertain")


class DshHeadless:
    """Resume only an exclusively handed-off, already closed headless session.

    Pin the original session and final events from a successful --json launch.
    The caller owns a trusted executable and a private, unchanged profile.
    """

    platform = "dsh"

    def __init__(self, executable, *, session, final, check, timeout_s=90, use_saved_sign_in=False):
        self.executable = Path(executable)
        if not self.executable.is_absolute() or not self.executable.is_file():
            raise ValueError("Supply the absolute path of the trusted DSH launcher")
        if type(timeout_s) is not int or not 1 <= timeout_s <= 600:
            raise ValueError("Expected a bounded client timeout")
        if (session.get("type") != "session" or not _session(session.get("sessionId"))
                or final.get("type") != "final" or final.get("sessionId") != session["sessionId"]
                or final.get("reason", {}).get("kind") != "completed"
                or not Path(session["cwd"]).is_absolute()):
            raise ValueError("Expected a completed DSH headless exchange")
        self.session_id = session["sessionId"]
        self.workspace = Path(session["cwd"]).resolve()
        self.check = check
        self.timeout_s = timeout_s
        if type(use_saved_sign_in) is not bool:
            raise ValueError("Expected an explicit sign-in choice")
        self.use_saved_sign_in = use_saved_sign_in

    def probe(self, permit):
        if permit.session_id != self.session_id or Path(permit.workspace).resolve() != self.workspace:
            return Readiness("blocked")
        return self.check(permit)

    def deliver(self, permit, notice):
        if self.probe(permit) != Readiness("idle") or time.time() >= permit.expires_at:
            return Receipt("rejected")
        # The prompt is data on stdin. No shell expansion of job or model text.
        with headless_command(self.executable, use_saved_sign_in=self.use_saved_sign_in) as command:
            result = subprocess.run(
                command + ["--session-id", self.session_id, "-"],
                cwd=self.workspace, input=notice.text.encode("utf-8"), timeout=self.timeout_s,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        events = [json.loads(raw) for raw in result.stdout.splitlines() if raw.strip()]
        if (len(events) < 2 or events[0].get("type") != "session"
                or events[0].get("sessionId") != self.session_id
                or Path(events[0]["cwd"]).resolve() != self.workspace
                or events[-1].get("type") != "final" or events[-1].get("sessionId") != self.session_id
                or any(e.get("type") in ("session", "final") for e in events[1:-1])):
            return Receipt("uncertain")
        reason = events[-1].get("reason", {}).get("kind")
        if reason == "error":
            return Receipt("rejected")
        if result.returncode or reason != "completed":
            return Receipt("uncertain")
        if any(e.get("type") in ("error", "tool_call") for e in events):
            return Receipt("unconfirmed")
        return notice.read_reply(events[-1].get("text"))
