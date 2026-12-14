"""First-success flow, exact result receipts, stable selection and safe practice."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import threading
import tkinter as tk
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import relay_broker as broker
import relay_mcp_server as mcp
from relay_experience import CHAT_TEST_PROMPT, PracticeSession, delivery_copy, repair_prompt
from relay_diagnostics import connection_steps
from relay_protocol import RelayClient, RelayError, TERMINAL_STATES
from relay_preferences import save_preferences, load_preferences
import test_contract as contracts
from test_decisions import question, CLIENT


def widgets(root):
    for child in root.winfo_children():
        yield child
        yield from widgets(child)


class ReceiptTests(TestCase):
    def setUp(self):
        self.store = broker.RequestStore(elevated=False)
        self.snapshot, _, self.claim = self.store.submit("decision", question(), CLIENT)
        self.request_id = self.snapshot["request_id"]

    def acknowledge(self, snapshot=None, claim=None, request_hash=None, state=None):
        current = snapshot or self.store.status(self.request_id, self.claim)
        return self.store.acknowledge_receipt(self.request_id, claim or self.claim,
                                            request_hash or current["request_hash"], state or current["state"])

    def test_only_the_exact_terminal_snapshot_can_be_acknowledged(self):
        with self.assertRaises(RelayError) as caught:
            self.acknowledge()
        self.assertEqual(caught.exception.code, "receipt_mismatch")
        result = self.store.reject_from_gui(self.request_id)
        self.assertIn(result["state"], TERMINAL_STATES)
        for changes in ({"state": "approved"}, {"request_hash": "0" * 64}):
            with self.subTest(changes=changes), self.assertRaises(RelayError) as caught:
                self.acknowledge(**changes)
            self.assertEqual(caught.exception.code, "receipt_mismatch")
        self.assertIsNone(self.store.recent_delivery())
        received = self.acknowledge()
        self.assertIs(received["result"]["answer"]["value"], False)
        self.assertEqual(received["delivery"]["status"], "connector_received")
        self.assertGreaterEqual(received["delivery"]["receipt_latency_ms"], 0)

    def test_wrong_capability_cannot_mark_another_question_as_received(self):
        _, _, other = self.store.submit("decision", question(key="another-receipt-question"), CLIENT)
        self.store.approve_from_gui(self.request_id)
        with self.assertRaises(RelayError) as caught:
            self.acknowledge(claim=other)
        self.assertEqual(caught.exception.code, "claim_mismatch")
        self.assertEqual(self.store.status(self.request_id, self.claim)["delivery"]["status"], "awaiting_connector")

    def test_repeated_receipts_do_not_change_answer_timestamp_or_replay(self):
        self.store.approve_from_gui(self.request_id)
        first = self.acknowledge()
        revision = self.store.gui_snapshot()[0]
        second = self.acknowledge()
        self.assertEqual(first, second)
        self.assertEqual(revision, self.store.gui_snapshot()[0])
        self.assertEqual(len(self.store._records), 1)
        self.assertEqual(self.store.active_counts(), (0, 0))

    def test_cancelled_question_receipt_does_not_approve_or_execute(self):
        self.store.cancel_from_gui(self.request_id)
        with patch.object(self.store, "approve_from_gui") as approve, patch.object(self.store, "_schedule_execution_locked") as execute:
            result = self.acknowledge()
        self.assertEqual(result["state"], "cancelled")
        self.assertNotIn("answer", result["result"])
        approve.assert_not_called()
        execute.assert_not_called()

    def test_acknowledgement_runs_over_authenticated_wire(self):
        server = broker.RelayTCPServer(("127.0.0.1", 0), broker.RelayRequestHandler,
                                       token="test-receipt-wire", store=self.store)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            metadata = {"host": "127.0.0.1", "port": server.server_address[1], "token": "test-receipt-wire"}
            with patch("relay_protocol.read_endpoint", return_value=metadata):
                client = RelayClient()
                current = self.store.reject_from_gui(self.request_id)
                result = client.call("acknowledge_receipt", request_id=self.request_id, claim_token=self.claim,
                                     request_hash=current["request_hash"], observed_state="answered")
            self.assertIs(result["request"]["result"]["answer"]["value"], False)
            self.assertEqual(result["request"]["delivery"]["status"], "connector_received")
        finally:
            server.shutdown()
            server.server_close()
            worker.join(2)

    def test_failed_acknowledgement_keeps_valid_result_and_terminal_journal(self):
        current = self.store.reject_from_gui(self.request_id)
        result = {"request": current}
        with patch.object(mcp, "RelayClient") as client, patch.object(mcp, "recovery_journal") as journal:
            client.return_value.call.side_effect = RelayError("broker_unavailable", "fixture")
            mcp._observe_receipt(result, current, self.claim, None)
            journal.return_value.observe.assert_called_once()
            self.assertTrue(journal.return_value.observe.call_args.kwargs["terminal"])
        self.assertIs(result["request"]["result"]["answer"]["value"], False)
        self.assertIn("Do not resubmit", result["delivery_warning"])

    def test_handshake_and_demo_are_not_current_chat_success(self):
        snapshot = {"component_match": True, "last_connector": {}, "plugin_enabled": True}
        self.assertEqual(connection_steps(snapshot)[3][1], "需在目标聊天验证")
        self.store.approve_from_gui(self.request_id)
        self.acknowledge()
        snapshot["recent_delivery"] = self.store.recent_delivery()
        step = connection_steps(snapshot)[3]
        self.assertEqual(step[1], "最近实测已取回")
        self.assertIn("不认证当前聊天", step[2])
        self.assertIn("不代表 Agent 已执行", step[2])

    def test_recent_receipt_follows_delivery_order_not_submission_order(self):
        second, _, second_claim = self.store.submit("decision", question(key="receipt-later-submission", source_task="Second"), CLIENT)
        self.store.approve_from_gui(second["request_id"])
        with patch("relay_broker.time.monotonic", return_value=1000):
            self.store.acknowledge_receipt(second["request_id"], second_claim, second["request_hash"], "answered")
        self.store.approve_from_gui(self.request_id)
        with patch("relay_broker.time.monotonic", return_value=1001):
            self.acknowledge()
        self.assertEqual(self.store.recent_delivery()["source_task"], "Semantic decision validation")


class CopyAndPracticeTests(TestCase):
    def test_repair_task_never_copies_secrets_or_caller_controlled_body(self):
        secret = "VERY-PRIVATE-CLAIM-AND-COMMAND"
        snapshot = {key: secret for key in ("token", "claim_token", "exact_action", "source_project",
                                           "source_task", "endpoint_path", "plugin_config_error", "last_connector")}
        snapshot.update(broker_version="0.5.0", broker_build_id="rel-1234567890abcdef12345678", protocol=9,
                        runtime_mode="self-contained-exe", plugin_enabled=True, component_match=True)
        self.assertNotIn(secret, repair_prompt(snapshot))
        snapshot["broker_version"] = "0.5.0\n" + secret
        self.assertNotIn(secret, repair_prompt(snapshot))

    def test_practice_covers_first_option_negative_question_and_no_answer(self):
        session = PracticeSession()
        self.assertFalse(session.advance())
        self.assertIn("第 1 项：保留现状", session.answer("agree"))
        self.assertIn("没有选择", session.answer("reject"))
        self.assertIn("不作答", session.answer("stop"))
        self.assertTrue(session.advance())
        self.assertIn("不再提示", session.answer("agree"))
        self.assertIn("保留提示", session.answer("reject"))
        self.assertFalse(session.advance())
        with self.assertRaises(ValueError):
            session.answer("execute")

    def test_view_preferences_cannot_write_approval_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "preferences.json"
            save_preferences(path, {"compact_mode": True, "auto_approve_wait_seconds": 100})
            self.assertTrue(load_preferences(path)["compact_mode"])
            self.assertNotIn("auto_approve_wait_seconds", path.read_text())


class ExperienceWindowTests(TestCase):
    @staticmethod
    def submit(window, key="experience-window-first", kind="boolean"):
        return window.store.submit("decision", question(kind, key=key), CLIENT)[0]["request_id"]

    def test_current_card_stays_stable_during_interaction(self):
        with contracts.AppearanceTests.hidden_relay() as window, patch.object(window, "_process_auto_approval", return_value=False):
            first = self.submit(window)
            window.refresh()
            window._note_decision_interaction()
            self.submit(window, key="experience-window-next")
            window.refresh()
            self.assertEqual(window.current_request_id, first)
            self.assertIn("2", window.queue_button.cget("text"))
            window.store.reject_from_gui(first)
            window.refresh()
            self.assertNotEqual(window.current_request_id, first)

    def test_pending_native_button_invoke_cannot_switch_to_new_request(self):
        with contracts.AppearanceTests.hidden_relay() as window, patch.object(window, "_process_auto_approval", return_value=False):
            first = self.submit(window)
            window.refresh()
            window.approve_button._native_invoke_pending = True
            self.submit(window, key="experience-native-next")
            window.refresh()
            self.assertEqual(window.current_request_id, first)
            window.approve_button._native_invoke_pending = False

    def test_focused_decision_button_keeps_its_question_when_another_arrives(self):
        with contracts.AppearanceTests.hidden_relay() as window, patch.object(window, "_process_auto_approval", return_value=False):
            first = self.submit(window)
            window.refresh()
            window.approve_button._on_focus_in(None)
            self.submit(window, key="experience-keyboard-arrival")
            window.refresh()
            self.assertEqual(window.current_request_id, first)

    def test_compact_mode_keeps_controls_and_selection_without_new_refresh_loop(self):
        with contracts.AppearanceTests.hidden_relay() as window, patch("relay_experience_ui.save_preferences") as save:
            request_id = self.submit(window)
            window.refresh()
            before = tuple(window.root.tk.call("after", "info"))
            window.toggle_compact_mode()
            self.assertTrue(window._compact_mode)
            self.assertFalse(window.task_panel.grid_info())
            self.assertEqual(int(window.decision_panel.grid_info()["columnspan"]), 2)
            self.assertEqual(window.current_request_id, request_id)
            self.assertTrue(window.approve_button._enabled)
            self.assertEqual(window._auto_approve_wait_seconds, 5)
            window.show_request_queue()
            self.assertTrue(window._compact_mode)
            self.assertFalse(window._compact_layout)
            self.assertTrue(window.task_panel.grid_info())
            self.assertEqual(window.current_request_id, request_id)
            self.assertEqual(window._on_escape(None), "break")
            self.assertTrue(window._compact_layout)
            self.assertFalse(window.task_panel.grid_info())
            self.assertEqual(save.call_count, 1)
            # Only the existing refresh callback is scheduled; mode switching
            # may add layout callbacks but must not multiply refresh loops.
            callbacks = [str(window.root.tk.call("after", "info", job)) for job in window.root.tk.call("after", "info")]
            self.assertLessEqual(sum("refresh" in callback for callback in callbacks),
                                 sum("refresh" in str(window.root.tk.call("after", "info", job)) for job in before if job in window.root.tk.call("after", "info")))

    def test_compact_startup_fits_the_card_and_returns_to_idle(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window:
            idle = window.root.minsize()
            self.assertLessEqual(idle[0], 380)
            self.assertLessEqual(idle[1], 60)
            self.assertFalse(window.decision_stage.grid_info())
            self.assertFalse(window.footer.grid_info())
            self.assertFalse(window.timer_panel.grid_info())
            request_id = self.submit(window, kind="single_select")
            window.refresh()
            card = window.root.minsize()
            self.assertEqual(card[0], idle[0])
            self.assertGreater(card[1], idle[1])
            self.assertLessEqual(card[1], 280)
            self.assertTrue(window.decision_stage.grid_info())
            self.assertEqual(window.other_option_button.cget("text"), "选项")
            self.assertIn("5 秒", window.approve_button.cget("text"))
            self.assertTrue(window.approve_button._enabled)
            window.show_request_queue()
            width, height = window.root.minsize()
            self.assertEqual(width, idle[0])
            self.assertGreater(height, card[1])
            self.assertGreater(int(window.task_panel.grid_info()["row"]),
                               int(window.decision_panel.grid_info()["row"]))
            window._on_escape(None)
            self.assertEqual(window.root.minsize(), card)
            window.store.cancel_from_gui(request_id)
            window.refresh()
            self.assertEqual(window.root.minsize(), idle)
            self.assertFalse(window.approve_button._enabled)

    def test_compact_approval_occupies_right_half_with_stop_above_reject(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window:
            self.submit(window, kind="single_select")
            window.refresh()
            root = window.root
            root.deiconify()
            root.update_idletasks()
            window._apply_responsive_layout(force=True)
            root.update_idletasks()
            window._position_decision_buttons()
            root.update_idletasks()
            key, stop, reject = window.approve_button, window.stop_button, window.reject_button
            stage = window.decision_stage
            self.assertEqual(key.winfo_y(), 0)
            self.assertEqual(key.winfo_height(), stage.winfo_height())
            self.assertEqual(key.winfo_x() + key.winfo_width(), stage.winfo_width())
            options = window.other_option_button
            self.assertTrue(options.winfo_ismapped())
            self.assertEqual(options.cget("text"), "选项")
            self.assertTrue(key._inside_button(20, 20))
            self.assertFalse(key._inside_button(0, 0))
            self.assertFalse(key._inside_button(key.winfo_width(), 20))

            def check_left(*buttons):
                y = stage.winfo_rooty()
                for button in buttons:
                    self.assertEqual(button.winfo_rootx(), stage.winfo_rootx())
                    self.assertEqual(button.winfo_rooty(), y)
                    self.assertEqual(button.winfo_width() + 4, key.winfo_x())
                    self.assertLessEqual(abs(key.winfo_width() - button.winfo_width()), 1)
                    self.assertLessEqual(abs(button.winfo_height() - stop.winfo_height()), 1)
                    self.assertGreaterEqual(button.winfo_height(), 40)
                    y += button.winfo_height() + 4
                self.assertEqual(y - 4, stage.winfo_rooty() + stage.winfo_height())

            check_left(options, stop, reject)
            for label in (window.action_label, window.target_label):
                self.assertLessEqual(label.winfo_rooty() + label.winfo_height(), key.winfo_rooty())
            first = window.current_request_id
            second = self.submit(window, key="compact-boolean-next")
            window.refresh()
            window._select_item(window._request_item_id(second))
            root.update_idletasks()
            self.assertFalse(options.winfo_ismapped())
            check_left(stop, reject)
            window._select_item(window._request_item_id(first))
            root.update_idletasks()
            check_left(options, stop, reject)
            single = question("single_select", key="compact-one-answer")
            single["options"] = single["options"][:1]
            request = window.store.submit("decision", single, CLIENT)[0]
            window.refresh()
            window._select_item(window._request_item_id(request["request_id"]))
            root.update_idletasks()
            self.assertFalse(options.winfo_ismapped())
            check_left(stop, reject)

    def test_compact_options_key_opens_picker_without_submitting(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window:
            request_id = self.submit(window, kind="single_select")
            window.refresh()
            root = window.root
            root.deiconify()
            root.update_idletasks()
            window._position_decision_buttons()
            root.update_idletasks()
            stage = window.decision_stage
            key = root.winfo_containing(stage.winfo_rootx() + 80, stage.winfo_rooty() + 24)
            self.assertIs(key, window.other_option_button)
            for submit in (False, True):
                key.event_generate("<Enter>", x=80, y=24)
                key.event_generate("<ButtonPress-1>", x=80, y=24)
                window.refresh()
                self.assertNotIn(request_id, window._auto_approve_started_at)
                key.event_generate("<ButtonRelease-1>", x=80, y=24)
                root.update_idletasks()
                picker = window._experience_windows["options"]
                radios = [item for item in widgets(picker) if isinstance(item, tk.Radiobutton)]
                radios[1].invoke()
                window.refresh()
                self.assertNotIn(request_id, window._auto_approve_started_at)
                self.assertEqual(window.store.detail_for_gui(request_id)["state"], "pending")
                action = "提交答案" if submit else "返回卡片"
                next(item for item in widgets(picker)
                     if isinstance(item, tk.ttk.Button) and item.cget("text") == action).invoke()
                result = window.store.detail_for_gui(request_id)
                self.assertEqual(result["state"], "answered" if submit else "pending")
            self.assertEqual(result["result"]["answer"]["selected_index"], 1)
            self.assertFalse(key.winfo_manager())

    def test_compact_clicks_exclude_corners_and_release_outside(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window:
            window.root.deiconify()
            for name, expected in (("approve", "answered"), ("stop", "cancelled"), ("reject", "rejected")):
                with self.subTest(name=name):
                    request_id = self.submit(window, "compact-key-" + name, "single_select")
                    window.refresh()
                    window.root.update_idletasks()
                    window._position_decision_buttons()
                    window.root.update_idletasks()
                    button = getattr(window, name + "_button")
                    for start, end in ((0, 0), (15, -1), (15, 15)):
                        button.event_generate("<Enter>", x=start, y=start)
                        button.event_generate("<ButtonPress-1>", x=start, y=start)
                        button.event_generate("<ButtonRelease-1>", x=end, y=end)
                        result = window.store.detail_for_gui(request_id)
                        self.assertEqual(result["state"], expected if end == 15 else "pending")
                    if name == "approve":
                        self.assertEqual(result["result"]["answer"]["selected_index"], 0)

    def test_compact_boolean_combines_only_short_answers_and_preserves_risk(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window:
            self.submit(window)
            window.refresh()
            window.root.deiconify()
            window.root.update_idletasks()
            window._apply_responsive_layout(force=True)
            self.assertIn("同意：不再提示", window.target_label.cget("text"))
            self.assertIn("拒绝：保留提示", window.target_label.cget("text"))
            window._set_decision_summary("测试", "如何处理？", "同意：" + "很长的答案" * 8,
                                         "拒绝：保持原样", boolean=True)
            self.assertTrue(window.risk_label.grid_info())
            self.assertIn("拒绝：保持原样", window.risk_label.cget("text"))
            window._set_decision_summary("测试", "导出报告", "报告目录", "风险 · 覆盖文件")
            self.assertTrue(window.risk_label.grid_info())
            self.assertIn("覆盖文件", window.risk_label.cget("text"))

    def test_compact_growth_keeps_actions_on_screen_and_respects_manual_moves(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window, \
                patch.object(window, "root") as root, \
                patch("relay_broker.native_window_top_limits") as limits:
            root.winfo_ismapped.return_value = True
            root.state.return_value = "normal"
            root.winfo_x.return_value = 80
            root.winfo_y.side_effect = [1036, 872, 646, 872, 1036, 700]
            move = root.geometry
            # Expand the card and queue, then fold both back to the idle position.
            for bottom, expected in [(872, 872), (646, 646), (872, 872), (1041, 1036)]:
                limits.return_value = (0, bottom)
                window._fit_compact_position()
                move.assert_called_once_with(f"+80+{expected}")
                move.reset_mock()
            limits.return_value = (0, 872)
            window._fit_compact_position()
            move.reset_mock()
            limits.return_value = (0, 1041)
            window._fit_compact_position()
            move.assert_not_called()

    def test_compact_timer_is_the_same_editor_and_does_not_change_policy_on_fold(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window, patch("relay_broker.save_ui_settings") as save:
            self.submit(window)
            window.refresh()
            card = window.root.minsize()
            window.compact_timer_button.invoke()
            self.assertTrue(window.timer_panel.grid_info())
            self.assertGreater(window.root.minsize()[1], card[1])
            window.auto_approve_wait_value.set("0")
            window._on_escape(None)
            window.refresh()
            self.assertFalse(window.timer_panel.grid_info())
            self.assertEqual(window.root.minsize(), card)
            self.assertIn("暂停", window.compact_timer_button.cget("text"))
            self.assertEqual(window._auto_approve_wait_seconds, 5)
            save.assert_not_called()
            window.compact_timer_button.invoke()
            window.auto_approve_apply_button.invoke()
            window.refresh()
            self.assertEqual(window._auto_approve_wait_seconds, 0)
            self.assertIn("手动", window.compact_timer_button.cget("text"))
            self.assertEqual(window.approve_button.cget("text"), "同意\n本次")
            save.assert_called_once()

    def test_compact_picker_and_detail_preserve_the_selected_request(self):
        with patch("relay_broker.load_preferences", return_value={"compact_mode": True}), \
                contracts.AppearanceTests.hidden_relay() as window, patch("relay_experience_ui.save_preferences"):
            request_id = self.submit(window, kind="single_select")
            window.refresh()
            window.other_option_button.invoke()
            picker = window._experience_windows["options"]
            self.assertEqual(picker.minsize()[0], window.COMPACT_WIDTH)
            next(item for item in widgets(picker) if isinstance(item, tk.Radiobutton)).invoke()
            picker.destroy()
            window.toggle_detail()
            self.assertIn("原始问题", window._detail_text)
            self.assertTrue(window._detail_expanded)
            window._on_escape(None)
            window.toggle_compact_mode()
            self.assertEqual(window.root.minsize()[0], broker.WINDOW_SNAP_MIN_WIDTH)
            self.assertEqual(window.other_option_button.cget("text"), "选其他")
            self.assertEqual(window.other_option_button.grid_info()["in"], window.answer_row)
            self.assertTrue(window.timer_panel.grid_info())
            self.assertTrue(window.footer.grid_info())
            self.assertTrue(window.task_panel.grid_info())
            self.assertEqual(window.current_request_id, request_id)
            self.assertEqual(window.store.detail_for_gui(request_id)["state"], "pending")

    def test_queue_burst_only_notifies_on_first_pending_question(self):
        with contracts.AppearanceTests.hidden_relay() as window, patch.object(window, "_process_auto_approval", return_value=False):
            first = self.submit(window)
            window.refresh()
            window._note_decision_interaction()
            second = self.submit(window, key="experience-focus-second")
            window.refresh()
            self.assertEqual(window.current_request_id, first)
            window._notify_new_request.assert_called_once()
            for request_id in (first, second):
                window.store.cancel_from_gui(request_id)
            window.refresh()
            self.submit(window, key="experience-focus-next-burst")
            window.refresh()
            self.assertEqual(window._notify_new_request.call_count, 2)

    def test_other_options_returns_frozen_choice_only_on_explicit_submit(self):
        with contracts.AppearanceTests.hidden_relay() as window:
            request_id = self.submit(window, kind="single_select")
            window.refresh()
            window.other_option_button.invoke()
            picker = window._experience_windows["options"]
            buttons = {item.cget("text"): item for item in widgets(picker) if isinstance(item, tk.ttk.Button)}
            radios = [item for item in widgets(picker) if isinstance(item, tk.Radiobutton)]
            self.assertTrue(buttons["提交答案"].instate(["disabled"]))
            radios[1].invoke()
            self.assertEqual(window.store.detail_for_gui(request_id)["state"], "pending")
            buttons["返回卡片"].invoke()
            self.assertEqual(window.store.detail_for_gui(request_id)["state"], "pending")
            window.other_option_button.invoke()
            picker = window._experience_windows["options"]
            radios = [item for item in widgets(picker) if isinstance(item, tk.Radiobutton)]
            second_id = radios[1].cget("value")
            radios[1].invoke()
            next(item for item in widgets(picker) if isinstance(item, tk.ttk.Button) and item.cget("text") == "提交答案").invoke()
            result = window.store.detail_for_gui(request_id)
            self.assertEqual(result["state"], "answered")
            self.assertIn("已选第 2 项", window._summary_values[2])
            self.assertIn(result["result"]["reply_text"], window._summary_values[2])
            self.assertFalse(window.other_option_button.grid_info())
            self.assertEqual(result["result"]["answer"]["selected_index"], 1)
            self.assertEqual(result["result"]["answer"]["option_id"], second_id)
            self.assertEqual(result["receipt"]["human_action"], "selected_option_once")
            with self.assertRaises(RelayError):
                window.store.select_option_from_gui(request_id, second_id)

    def test_hidden_practice_creates_no_real_request_or_evidence(self):
        with contracts.AppearanceTests.hidden_relay() as window, patch("relay_mcp_server.RelayClient") as client:
            window.show_practice()
            practice = window._experience_windows["practice"]
            self.assertEqual(practice.state(), "withdrawn")
            for label in ("同意", "拒绝", "停止"):
                button = next(item for item in widgets(practice) if isinstance(item, tk.ttk.Button) and item.cget("text") == label)
                button.invoke()
            self.assertEqual(window.store.active_counts(), (0, 0))
            self.assertEqual(len(window.store._records), 0)
            self.assertIsNone(window.store.recent_delivery())
            client.assert_not_called()
            practice.destroy()
            self.assertEqual(window._auto_approval_modal_depth, 0)

    def test_guide_exposes_real_next_steps_and_does_not_mark_chat_ready(self):
        with contracts.AppearanceTests.hidden_relay() as window, patch("relay_broker.collect_install_diagnostics", return_value={}), patch.object(window.root, "clipboard_clear"), patch.object(window.root, "clipboard_append") as clipboard:
            window.show_connection_guide()
            guide = window._experience_windows["guide"]
            buttons = [item for item in widgets(guide) if isinstance(item, tk.ttk.Button)]
            copy = next(item for item in buttons if item.cget("text") == "复制聊天测试提示词")
            copy.invoke()
            clipboard.assert_called_once_with(CHAT_TEST_PROMPT)
            self.assertIsNone(window.store.recent_delivery())
            self.assertTrue(any(item.cget("text") == "复制修复任务" for item in buttons))
            guide.destroy()

    def test_snap_summary_uses_displayed_font_at_high_dpi(self):
        with contracts.AppearanceTests.hidden_relay() as window:
            root = window.root
            previous = root.tk.call("tk", "scaling")
            try:
                root.tk.call("tk", "scaling", 2.0)
                with patch.object(root, "winfo_width", return_value=640):
                    window._apply_responsive_layout(force=True)
                    with patch.object(window.decision_panel, "winfo_width", return_value=302):
                        title = "要使用哪种报告视图？"
                        window._set_decision_summary("测试", title)
                        self.assertEqual(window.action_label.cget("text"), title)
                        self.assertFalse(window.answer_row.grid_info())
                        window._set_decision_summary("测试", title, "报告目录")
                        self.assertTrue(window.answer_row.grid_info())
            finally:
                root.tk.call("tk", "scaling", previous)

    def test_theme_changes_keep_card_selection_and_reuse_native_artwork(self):
        with contracts.AppearanceTests.hidden_relay() as window:
            request_id = self.submit(window, kind="single_select")
            window.refresh()
            window.show_other_options()
            picker = window._experience_windows["options"]
            radios = [item for item in widgets(picker) if isinstance(item, tk.Radiobutton)]
            radios[1].invoke()
            images = set(window.root.tk.call("image", "names"))
            for name in ("dark", "light", "dark"):
                window._effective_theme = name
                window.palette = broker.THEME_PALETTES[name]
                window._apply_theme()
                self.assertEqual(radios[1].cget("background"), window.palette.tint)
                self.assertEqual(radios[0].cget("background"), window.palette.surface)
                self.assertEqual(window.current_request_id, request_id)
                self.assertEqual(window.store.detail_for_gui(request_id)["state"], "pending")
                self.assertLessEqual(len(window.root.tk.call("image", "names")), len(images) + 3)
            picker.destroy()

    def test_manual_only_card_stays_visibly_manual_with_countdown_enabled(self):
        with contracts.AppearanceTests.hidden_relay() as window:
            snapshot, _, _ = window.store.submit("consent", {
                "exact_action": "Check the manual label", "target": "Offline test",
                "risk": "None", "recovery": "None", "manual_only": True,
                "idempotency_key": "manual-only-ui-test",
            }, CLIENT)
            window.refresh()
            self.assertIn("手动确认", window.decision_state_label.cget("text"))
            self.assertIn("不会自动同意", window.auto_approve_status.cget("text"))
            self.assertEqual(window.approve_button.cget("text"), "同意\n本次")
            self.assertNotIn(snapshot["request_id"], window._auto_approve_started_at)

    def test_pending_and_delivered_question_keep_distinct_outcomes(self):
        with contracts.AppearanceTests.hidden_relay() as window:
            request_id = self.submit(window)
            window.refresh()
            self.assertEqual(window.decision_heading_label.cget("text"), "回答问题")
            self.assertIn("不再提示", window._summary_values[1])
            current = window.store.reject_from_gui(request_id)
            window._render_detail(request_id)
            self.assertIn("等待连接器取回", window.guard_label.cget("text"))
            record = window.store._records[request_id]
            window.store.acknowledge_receipt(request_id, record.claim_token, current["request_hash"], "answered")
            window._render_detail(request_id)
            self.assertIn("已取回", window.guard_label.cget("text"))
            self.assertIn("不代表 Agent 已执行", window.guard_label.cget("text"))


if __name__ == "__main__":
    main()
