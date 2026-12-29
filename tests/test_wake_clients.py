"""Client protocol tests with pinned identities, fake transports and no providers."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch
from dataclasses import replace

from aedt_bridge.wakeup import (
    Codex, DshHeadless, DshSession, Notice, Permit, Readiness, Receipt,
    codex_capacity, dsh_capacity, headless_command,
)


def sample():
    event = dict(id="example", origin="offline", result="failed", review_required=True)
    return Notice.create(event, "selected")


class CodexClientTests(unittest.TestCase):
    def setUp(self):
        self.permit = Permit("codex", "thread", Path.cwd(), int(time.time()) + 60, True, True)
        self.notice = sample()
        self.thread = dict(id="thread", cwd=str(Path.cwd()), status={"type": "notLoaded"})
        self.prior = dict(id="first", status="completed")
        self.current = None
        self.limits = dict(ordinaryUsageAllowed=True, rateLimitsByLimitId={"normal": {}})
        self.call = Mock(side_effect=self.rpc)
        self.client = Codex(self.call, prior_turn_id="first", limit_id="normal", timeout_s=1)

    def rpc(self, method, params):
        if method == "thread/read":
            return {"thread": self.thread}
        if method == "thread/turns/list":
            return {"data": [self.current or self.prior]}
        if method == "account/rateLimits/read":
            return self.limits
        if method == "thread/resume":
            self.assertEqual(params["sandbox"], "read-only")
            self.thread["status"]["type"] = "idle"
            return {"thread": self.thread, "sandbox": {"type": "readOnly"}}
        self.assertEqual(method, "turn/start")
        self.assertEqual(params["threadId"], self.permit.session_id)
        self.assertEqual(params["input"], [])
        self.assertEqual(params["sandboxPolicy"], {"type": "readOnly", "networkAccess": False})
        tool = params["toolOutput"]
        self.assertEqual(tool["name"], "aedt_bridge_result")
        self.assertEqual(tool["output"], self.notice.text)
        self.current = dict(id="next", status="completed", items=[
            dict(type="functionCallOutput", name=tool["name"], output=tool["output"]),
            dict(type="agentMessage", text=self.notice.marker + " DIAGNOSE\nCheck convergence."),
        ])
        return {"turn": self.current}

    def test_reopens_exact_thread_and_observes_fresh_reply(self):
        self.assertEqual(self.client.probe(self.permit), Readiness("idle"))
        self.assertEqual(self.client.deliver(self.permit, self.notice), Receipt("completed", "DIAGNOSE"))
        methods = [c.args[0] for c in self.call.call_args_list]
        self.assertEqual(methods.count("turn/start"), 1)
        self.assertLess(methods.index("account/rateLimits/read"), methods.index("thread/resume"))

    def test_wrong_or_busy_thread_cannot_be_prompted(self):
        for state in ("active", "systemError", "unknown"):
            self.thread["status"]["type"] = state
            self.assertNotEqual(self.client.probe(self.permit).state, "idle")
        self.thread["status"]["type"] = "idle"
        for key, value in (("id", "other"), ("cwd", str(Path.cwd().parent)),
                           ("canAcceptDirectInput", False), ("ephemeral", True)):
            with patch.dict(self.thread, {key: value}):
                self.assertEqual(self.client.probe(self.permit).state, "blocked")
        self.assertNotIn("turn/start", [c.args[0] for c in self.call.call_args_list])

    def test_interrupted_failed_or_newer_predecessor(self):
        self.thread["status"]["type"] = "idle"
        for status in ("interrupted", "failed", "inProgress"):
            self.prior["status"] = status
            self.assertEqual(self.client.probe(self.permit).state, "blocked")
        self.prior.update(status="failed", error=dict(codexErrorInfo="usageLimitExceeded"))
        self.limits["ordinaryUsageAllowed"] = False
        self.assertEqual(self.client.probe(self.permit).state, "unavailable")
        self.limits["ordinaryUsageAllowed"] = True
        self.assertEqual(self.client.probe(self.permit).state, "idle")
        self.prior["id"] = "user-continued"
        self.assertEqual(self.client.deliver(self.permit, self.notice).status, "rejected")
        self.assertNotIn("turn/start", [c.args[0] for c in self.call.call_args_list])

    def test_wrong_turn_or_unrelated_output_never_confirms(self):
        self.assertEqual(self.client.probe(self.permit).state, "idle")

        def altered(method, params):
            result = self.rpc(method, params)
            if method == "turn/start":
                self.current["items"][0]["output"] = "another event"
            return result

        self.call.side_effect = altered
        self.assertEqual(self.client.deliver(self.permit, self.notice).status, "unconfirmed")

    def test_history_must_match_notice_and_predecessor(self):
        item = dict(type="functionCallOutput", name="aedt_bridge_result", output=self.notice.text)
        reply = dict(type="agentMessage", text=self.notice.marker + " DIAGNOSE\nCheck the exit code.")
        turn = dict(id="next", status="completed", items=[item, reply])
        for expected, data in (("completed", [turn, self.prior]), ("uncertain", [turn]),
                               ("uncertain", [self.prior, turn])):
            call = Mock(side_effect=[{"thread": self.thread}, {"data": data}])
            client = Codex(call, prior_turn_id="first", limit_id="normal")
            self.assertEqual(client.reconcile(self.permit, self.notice).status, expected)
            self.assertEqual([c.args[0] for c in call.call_args_list], ["thread/read", "thread/turns/list"])

    def test_later_exhausted_window_controls_check_time(self):
        rate = self.limits["rateLimitsByLimitId"]["normal"]
        rate.update(primary=dict(usedPercent=100, resetsAt=1500),
                    secondary=dict(usedPercent=100, resetsAt=3000))
        self.limits["ordinaryUsageAllowed"] = False
        self.assertEqual(codex_capacity(self.limits, "normal", 1000), Readiness("unavailable", 3060))
        self.assertEqual(codex_capacity(self.limits, "normal", 4000), Readiness("unavailable"))
        self.limits["ordinaryUsageAllowed"] = True
        self.assertNotEqual(codex_capacity(self.limits, "normal", 4000).state, "idle")

    def test_ambiguous_capacity_and_billing_blocks(self):
        for limit in ({"spendControlReached": True},
                      {"rateLimitReachedType": "workspace_member_credits_depleted"},
                      {"rateLimitReachedType": "unrecognized"}, {"primary": {}},
                      {"primary": {"usedPercent": True}}, {"limitId": "different"}):
            self.limits["rateLimitsByLimitId"]["normal"] = limit
            self.assertEqual(codex_capacity(self.limits, "normal", 0).state, "blocked")
        for value in (None, {}, {"ordinaryUsageAllowed": True, "rateLimitsByLimitId": {}}):
            self.assertNotEqual(codex_capacity(value, "normal", 0).state, "idle")
        single = {"ordinaryUsageAllowed": True, "rateLimits": {"limitId": "normal"}}
        self.assertEqual(codex_capacity(single, "normal", 0).state, "idle")
        self.assertEqual(codex_capacity(single, "another", 0).state, "blocked")


class DshClientTests(unittest.TestCase):
    def setUp(self):
        self.permit = Permit("dsh", "session-test", Path.cwd(), int(time.time()) + 60, True, True)
        self.notice = sample()
        self.check = Mock(return_value=Readiness("idle"))
        self.opening = dict(type="session", sessionId=self.permit.session_id, cwd=str(Path.cwd()))
        self.final = dict(type="final", sessionId=self.permit.session_id, reason={"kind": "completed"},
                          text=self.notice.marker + " DIAGNOSE\nInspect the error.")
        self.client = self.make()

    def make(self):
        return DshHeadless(sys.executable, session=self.opening, final=self.final, check=self.check)

    def reply(self, *events, code=0):
        return subprocess.CompletedProcess([], code, b"\n".join(json.dumps(x).encode() for x in events))

    def test_stable_controller_request_only_confirms_admission(self):
        prompt = Mock(return_value={"accepted": True})
        session = DshSession(check=self.check, prompt=prompt)
        self.assertEqual(session.deliver(self.permit, self.notice).status, "accepted")
        request = prompt.call_args.args[0]
        self.assertEqual(request["requestId"], sample().request_id)
        self.assertEqual(request["sessionId"], self.permit.session_id)
        self.assertEqual(request["mode"], "queue")
        self.check.return_value = Readiness("busy")
        self.assertEqual(session.deliver(self.permit, self.notice).status, "rejected")
        prompt.assert_called_once()

    def test_controller_correlates_exact_turn_and_terminal_reason(self):
        records = []

        def append(kind, **data):
            records.append({"event": dict(seq=len(records), type=kind, data=data)})

        append("turn/start", turn=7)
        source = dict(kind="user", rpcId=self.notice.request_id)
        append("user/message", source=source, content=[dict(type="text", text=self.notice.text)])
        append("assistant/message", turn=7, message=dict(content=[dict(type="text", text=self.final["text"])]))
        prompt = Mock()
        events = Mock(return_value=dict(records=records))
        host = DshSession(check=self.check, prompt=prompt, events=events)
        self.assertEqual(host.reconcile(self.permit, self.notice).status, "uncertain")
        append("turn/end", turn=7, reason=dict(kind="completed"))
        self.assertEqual(host.reconcile(self.permit, self.notice).status, "completed")
        with patch.dict(source, rpcId="another"):
            self.assertEqual(host.reconcile(self.permit, self.notice).status, "uncertain")
        with patch.dict(records[-1]["event"]["data"], turn=8):
            self.assertEqual(host.reconcile(self.permit, self.notice).status, "uncertain")
        with patch.dict(records[-1]["event"]["data"], reason={"kind": "error"}):
            self.assertEqual(host.reconcile(self.permit, self.notice).status, "rejected")
        with patch.dict(records[-1]["event"], seq=1):
            self.assertEqual(host.reconcile(self.permit, self.notice).status, "uncertain")
        prompt.assert_not_called()

    def test_session_and_permission_pinned_prompt_on_stdin(self):
        with patch("subprocess.run", return_value=self.reply(self.opening, self.final)) as run:
            self.assertEqual(self.client.deliver(self.permit, self.notice), Receipt("completed", "DIAGNOSE"))
        argv = run.call_args.args[0]
        self.assertEqual(argv[-3:], ["--session-id", self.permit.session_id, "-"])
        self.assertIn("read-only", argv)
        self.assertNotIn("--patch", argv)
        self.assertFalse(run.call_args.kwargs.get("shell"))
        self.assertEqual(run.call_args.kwargs["input"], self.notice.text.encode())

    def test_unexpected_identity_or_incomplete_first_turn(self):
        for invalid in ("", "session-name&exit", "session-name\n", "--last"):
            with patch.dict(self.opening, sessionId=invalid), patch.dict(self.final, sessionId=invalid):
                with self.assertRaises(ValueError):
                    self.make()
        with patch.dict(self.final, reason={"kind": "error"}):
            with self.assertRaises(ValueError):
                self.make()
        with patch("subprocess.run") as run:
            other = replace(self.permit, session_id="session-other")
            self.assertEqual(self.client.deliver(other, self.notice).status, "rejected")
            run.assert_not_called()

    def test_session_mismatch_incomplete_stream_and_wrong_classification(self):
        for events, result in (
            ([self.opening], "uncertain"),
            ([self.opening, {**self.final, "sessionId": "session-different"}], "uncertain"),
            ([self.opening, self.opening, self.final], "uncertain"),
            ([self.opening, {"type": "tool_call"}, self.final], "unconfirmed"),
            ([self.opening, {**self.final, "text": "Ready"}], "unconfirmed"),
            ([self.opening, {**self.final, "text": self.notice.marker + " REPORT\nDone."}], "unconfirmed"),
            ([self.opening, {**self.final, "text": self.notice.marker + " DIAGNOSE"}], "unconfirmed"),
        ):
            with patch("subprocess.run", return_value=self.reply(*events)):
                self.assertEqual(self.client.deliver(self.permit, self.notice).status, result)

    def test_negative_final_beats_successful_admission(self):
        error = {"kind": "error", "error": {"status": 402, "code": "QUOTA"}}
        reply = self.reply(self.opening, {**self.final, "reason": error}, code=1)
        with patch("subprocess.run", return_value=reply):
            self.assertEqual(self.client.deliver(self.permit, self.notice).status, "rejected")
        for status in (401, 402, 403, 500, "429"):
            self.assertEqual(dsh_capacity(route_ready=True, http_status=status).state, "blocked")
        for status in (429, 503):
            self.assertEqual(dsh_capacity(route_ready=False, http_status=status, retry_at=5000),
                             Readiness("unavailable", 5000))
        self.assertEqual(dsh_capacity(route_ready=None).state, "blocked")

    def test_sign_in_overlay_is_opt_in_and_removed(self):
        with headless_command(sys.executable, use_saved_sign_in=True) as cmd:
            overlay = Path(cmd[cmd.index("--patch") + 1])
            self.assertTrue(overlay.exists())
            self.assertEqual(overlay.read_text().count("disabled: false"), 3)
        self.assertFalse(overlay.exists())
