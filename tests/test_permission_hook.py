"""Offline tests for the trusted Windows PermissionRequest hook."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from project_scope import BLOCK
from relay_broker import RequestStore
import relay_mcp_server as mcp
from relay_protocol import RelayError


@unittest.skipUnless(os.name == "nt", "Windows-only pilot")
class PermissionHookTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / "AGENTS.md").write_text(BLOCK, encoding="utf-8")
        self.enterContext(patch.object(Path, "cwd", return_value=self.root))
        self.event = {
            "hook_event_name": "PermissionRequest",
            "tool_name": "Bash",
            "cwd": str(self.root),
            "tool_input": {"command": mcp.PERMISSION_HOOK_COMMAND, "description": mcp.PERMISSION_HOOK_REASON},
        }
        self.message_event = {
            "hook_event_name": "PermissionRequest",
            "tool_name": mcp.PERMISSION_HOOK_THREAD_TOOL,
            "permission_mode": "bypassPermissions",
            "cwd": str(self.root),
            "session_id": "11111111-2222-4333-8444-555555555555",
            "tool_input": {
                "hostId": "local",
                "threadId": "66666666-7777-4888-8999-aaaaaaaaaaaa",
                "prompt": '回归测试。\n保留 "引号" 与末尾空格。 ',
            },
        }

    def test_only_a_manual_click_allows_the_exact_request(self):
        for state, receipt, expected in (
            ("approved", {"approval_mode": "manual", "human_action": "approved_once"}, "allow"),
            ("approved", {"approval_mode": "automatic"}, "deny"),
            ("rejected", {}, "deny"),
            ("cancelled", {}, "deny"),
            ("expired", {}, "deny"),
        ):
            with self.subTest(state=state, receipt=receipt), patch.object(mcp, "call_tool", side_effect=[
                {"reachable": True},
                {"request": {"state": state, "receipt": receipt, "result": {"reply_text": mcp.PERMISSION_HOOK_REPLY}}},
            ]) as call:
                decision = mcp.permission_hook_response(self.event)["hookSpecificOutput"]["decision"]
                self.assertEqual(decision["behavior"], expected)
                self.assertEqual([item.args[0] for item in call.call_args_list], ["relay_health", "request_consent"])
                consent = call.call_args.args[1]
                self.assertTrue(consent["manual_only"])
                self.assertGreater(consent["wait_seconds"], consent["expires_in_seconds"])
                self.assertIn(mcp.PERMISSION_HOOK_COMMAND, consent["exact_action"])

    def test_full_access_message_freezes_the_complete_request_for_manual_decision(self):
        for mode, expected in (("manual", "allow"), ("automatic", "deny")):
            with self.subTest(mode=mode), patch.object(mcp, "call_tool", side_effect=[
                {"reachable": True},
                {"request": {
                    "state": "approved", "receipt": {"approval_mode": mode, "human_action": "approved_once"},
                    "result": {"reply_text": mcp.PERMISSION_HOOK_THREAD_REPLY},
                }},
            ]) as call:
                decision = mcp.permission_hook_response(self.message_event)["hookSpecificOutput"]["decision"]
                self.assertEqual(decision["behavior"], expected)
                self.assertEqual([item.args[0] for item in call.call_args_list], ["relay_health", "request_consent"])
                self.assertEqual(call.call_args.kwargs["codex_thread_id"], self.message_event["session_id"])
                consent = call.call_args.args[1]
                self.assertTrue(consent["manual_only"])
                self.assertEqual(json.loads(consent["exact_action"].split("\n", 1)[1]), self.message_event["tool_input"])
                self.assertIn(self.message_event["tool_input"]["threadId"], consent["target"])

    def test_unrecognized_or_incomplete_message_requests_leave_native_flow(self):
        original = self.message_event
        args = original["tool_input"]
        for event in (
            {**original, "permission_mode": "default"},
            {**original, "session_id": None},
            {**original, "tool_name": "mcp__codex_app__create_thread"},
            {**original, "tool_input": {**args, "hostId": "remote"}},
            {**original, "tool_input": {key: value for key, value in args.items() if key != "hostId"}},
            {**original, "tool_input": {**args, "model": "override"}},
            {**original, "tool_input": {**args, "threadId": original["session_id"]}},
            {**original, "tool_input": {**args, "prompt": "a" * 4_000}},
            {**original, "tool_input": {**args, "prompt": "text\u202espoof"}},
        ):
            with self.subTest(event=event), patch.object(mcp, "call_tool") as call:
                self.assertEqual(mcp.permission_hook_response(event), {})
                call.assert_not_called()

    def test_unrelated_inputs_and_unbound_projects_leave_native_flow(self):
        for event in (
            {**self.event, "tool_name": "mcp__codex_app__send_message_to_thread"},
            {**self.event, "tool_input": {"command": mcp.PERMISSION_HOOK_COMMAND + "; Get-Date"}},
            {**self.event, "tool_input": {"command": mcp.PERMISSION_HOOK_COMMAND, "description": "network-access example.com"}},
            {**self.event, "cwd": str(self.root.parent)},
        ):
            with self.subTest(event=event), patch.object(mcp, "call_tool") as call:
                self.assertEqual(mcp.permission_hook_response(event), {})
                call.assert_not_called()
        (self.root / "AGENTS.md").write_text("# Unbound project", encoding="utf-8")
        with patch.object(mcp, "call_tool") as call:
            self.assertEqual(mcp.permission_hook_response(self.event), {})
            call.assert_not_called()

    def test_window_unreachable_before_submission_leaves_native_flow(self):
        with patch.object(mcp, "call_tool", return_value={"reachable": False}) as call:
            self.assertEqual(mcp.permission_hook_response(self.event), {})
            call.assert_called_once()

    def test_broker_timer_cannot_finish_a_manual_only_card(self):
        store = RequestStore(elevated=False)
        try:
            snapshot, _, _ = store.submit("consent", {
                "exact_action": mcp.PERMISSION_HOOK_COMMAND,
                "target": "Offline test",
                "risk": "None",
                "recovery": "None",
                "idempotency_key": "manual-only-hook-test",
                "manual_only": True,
            }, "gfi_" + "D" * 32)
            request_id = snapshot["request_id"]
            self.assertTrue(store.rows_for_gui()[0]["manual_only"])
            with self.assertRaises(RelayError) as caught:
                store.approve_from_gui(request_id, automatic_wait_seconds=1)
            self.assertEqual(caught.exception.code, "manual_approval_required")
            self.assertEqual(store.detail_for_gui(request_id)["state"], "pending")
            self.assertEqual(store.approve_from_gui(request_id)["receipt"]["approval_mode"], "manual")
        finally:
            store.shutdown()
