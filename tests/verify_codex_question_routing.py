"""Exercise real Codex App Server and Golden Finger using a loopback model fixture.

All questions, click invocations, state and credentials are test-owned. See
EXTERNAL-TESTING.md for the scope and how to run the fixture.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
import tempfile
from threading import Thread
import time
import tkinter as tk
from unittest.mock import patch

from test_contract import AppearanceTests
from test_experience import widgets
from project_scope import BLOCK, START, edit_project_scope
from relay_broker import iso_timestamp
from relay_protocol import PROTOCOL_VERSION, RUNTIME_BUILD_ID, new_bearer_token, write_endpoint
from release_metadata import VERSION


ROOT = Path(__file__).resolve().parents[1]
OPTIONS = [
    {"id": "first", "label": "Compact (Recommended)", "description": "Use the short view."},
    {"id": "second", "label": "Detailed", "description": "Use the longer view."},
]
QUESTION = "Which display should this isolated test use?"
LIMIT = 25
CASES = ("relay", "native", "async", "project-scope", "shared-native", "permission")
NATIVE_COMMAND_APPROVAL = "item/commandExecution/requestApproval"
PERMISSION_PROBE_FILE = "gf-permission-probe.txt"
PERMISSION_COMMAND = f"Set-Content -LiteralPath {PERMISSION_PROBE_FILE} -Value test"


def question_payload(options, question_id):
    return {
        "exact_action": QUESTION, "target": "isolated text-only routing fixture",
        "risk": "Only returns an answer. No command or user data changes.",
        "recovery": "Stop this test request without making changes.",
        "source_label": "App Server fixture", "source_project": "Golden Finger fixture",
        "source_task": "Question routing verification", "idempotency_key": f"fixture-{question_id}",
        "question_id": question_id, "decision_type": "single_select", "options": options,
    }


def tool_ref(tools, key):
    for tool in tools:
        if tool.get("name", "").endswith(key):
            return {"name": tool["name"]}
        for child in tool.get("tools", []):
            if child.get("name", "").endswith(key):
                return {"name": child["name"], "namespace": tool["name"]}
    names = [item.get("name", item.get("type")) for item in tools]
    raise AssertionError(f"Codex did not expose fixture tool {key}: {names}")


class ScriptedModel:
    def __init__(self, stages):
        self.stages = iter(stages)
        self.calls = []
        self.failure = None

    def respond(self, data):
        key, arguments = next(self.stages)
        tools = data.get("tools", [])
        self.calls.append(data.get("input", []))
        seq = len(self.calls)
        response_id = f"fixture-response-{seq}"
        if key:
            item = {"type": "function_call", "call_id": f"fixture-call-{seq}",
                    "arguments": json.dumps(arguments), **tool_ref(tools, key)}
        else:
            item = {"type": "message", "role": "assistant", "id": f"fixture-message-{seq}",
                    "content": [{"type": "output_text", "text": "Fixture turn completed."}]}
        events = (
            {"type": "response.created", "response": {"id": response_id}},
            {"type": "response.output_item.done", "item": item},
            {"type": "response.completed", "response": {"id": response_id,
                      "usage": {"input_tokens": 1, "input_tokens_details": None,
                                "output_tokens": 1, "output_tokens_details": None, "total_tokens": 2}}},
        )
        return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()

    @contextmanager
    def serve(self):
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                if self.path != "/v1/responses":
                    self.send_error(404)
                    return
                try:
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    output = model.respond(body)
                except (AssertionError, StopIteration, ValueError) as exc:
                    model.failure = str(exc) or "Unexpected model request"
                    self.send_error(400, "Unexpected fixture request")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(output)))
                self.end_headers()
                self.wfile.write(output)

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}/v1"
            finally:
                server.shutdown()
                thread.join()


class Client:
    def __init__(self, incoming, write):
        self.write = write
        self.messages = Queue()
        self.trace = []
        self.native_questions = []
        self.ids = iter(range(100, 10000))
        Thread(target=self._read, args=(incoming,), daemon=True).start()

    def _read(self, incoming):
        try:
            for message in incoming:
                if message.strip():
                    self.messages.put(json.loads(message))
        except Exception as exc:
            self.messages.put(exc)
        finally:
            self.messages.put(None)

    def send(self, **message):
        self.write(json.dumps(message))

    def read_until(self, predicate, *, timeout=LIMIT):
        deadline = time.monotonic() + timeout
        while True:
            try:
                message = self.messages.get(timeout=max(0, deadline - time.monotonic()))
            except Empty as exc:
                raise AssertionError(f"App Server event not received. Events: {self.trace}") from exc
            if isinstance(message, Exception):
                raise AssertionError("App Server test transport failed") from message
            if message is None:
                raise AssertionError("App Server closed its test connection")
            if message.get("method"):
                self.trace.append(message["method"])
            if message.get("method") == "item/tool/requestUserInput" and "id" in message:
                self.native_questions.append(message)
            if message.get("method") == "error":
                raise AssertionError(message.get("params", {}).get("error", {}).get("message", "App Server error"))
            if predicate(message):
                return message

    def call(self, method, **params):
        request_id = next(self.ids)
        self.send(id=request_id, method=method, params=params)
        response = self.read_until(lambda msg: msg.get("id") == request_id and "method" not in msg)
        assert "result" in response, response.get("error")
        return response["result"]

    def initialize(self, name):
        self.call("initialize", clientInfo={"name": name, "version": "1"},
                  capabilities={"experimentalApi": True})
        self.send(method="initialized")

    def native_card(self, thread_id, turn_id):
        def same_turn(message):
            params = message.get("params", {})
            return (message.get("method") == "item/tool/requestUserInput"
                    and params.get("threadId") == thread_id and params.get("turnId") == turn_id)

        for card in self.native_questions:
            if same_turn(card):
                return card
        event = self.read_until(lambda msg: same_turn(msg) or msg.get("method") == "turn/completed")
        assert same_turn(event), "Codex did not produce a native card for the test turn"
        return event


def choose_second(window, request_id):
    window.refresh()
    window._select_item(window._request_item_id(request_id))
    window.other_option_button.invoke()
    picker = window._experience_windows["options"]
    radios = [item for item in widgets(picker) if isinstance(item, tk.Radiobutton)]
    radios[1].invoke()
    submit = next(item for item in widgets(picker)
                  if isinstance(item, tk.ttk.Button) and item.cget("text") == "提交答案")
    submit.invoke()
    detail = window.store.detail_for_gui(request_id)
    assert detail["receipt"]["human_action"] == "selected_option_once"
    answer = detail["result"]["answer"]
    assert answer["selected_index"] == 1
    return answer["label"]


def wait_for_relay(window, client):
    deadline = time.monotonic() + LIMIT
    while time.monotonic() < deadline:
        _, rows, _, _ = window.store.gui_snapshot()
        if pending := next((row for row in rows if row["state"] == "pending"), None):
            return pending["request_id"]
        try:
            raw = client.messages.get(timeout=0.04)
        except Empty:
            continue
        assert raw is not None, "App Server disconnected before the relay card"
        if raw.get("method") in {"turn/completed", "error", "item/tool/requestUserInput", NATIVE_COMMAND_APPROVAL}:
            description = raw.get("params", {}).get("error") or raw.get("params", {}).get("turn", {}).get("error")
            raise AssertionError(f"{raw['method']} arrived before the relay card: {description}")
        if raw.get("method") == "item/completed":
            item = raw.get("params", {}).get("item", {})
            if item.get("status") == "failed":
                result = item.get("result") or {}
                structured = result.get("structuredContent") or result.get("structured_content") or {}
                error = structured.get("error") or item.get("error")
                code = error.get("code") if isinstance(error, dict) else None
                raise AssertionError(f"Fixture MCP {item.get('tool')} item failed: {code or 'no error code'}")
    raise AssertionError("Codex did not submit a relay request")


def model_outputs(model, call_id):
    decoder = json.JSONDecoder()
    for request in model.calls:
        for item in request:
            if item.get("type") != "function_call_output" or item.get("call_id") != call_id:
                continue
            output = item["output"]
            texts = [part["text"] for part in output if "text" in part] if isinstance(output, list) else [output]
            for body in texts:
                if isinstance(body, str):
                    # Codex may prefix a function result with a textual tool status.
                    start = body.find("{")
                    if start < 0:
                        continue
                    try:
                        body, _ = decoder.raw_decode(body, start)
                    except json.JSONDecodeError:
                        continue
                if isinstance(body, dict):
                    yield body.get("structuredContent", body)


def answer_as_relay_question(window, labels, question_id):
    record, _, _ = window.store.submit("decision", question_payload(labels, question_id), "gfi_" + "D" * 32)
    return choose_second(window, record["request_id"])


def complete_turn(client):
    completion = client.read_until(lambda msg: msg.get("method") == "turn/completed")
    turn = completion["params"]["turn"]
    assert turn["status"] == "completed", turn.get("error")
    return turn["id"]


def verify_project_scope(client, model, workspace):
    client.initialize("golden-finger-project-scope-fixture")
    other = workspace.parent / "other-project"
    other.mkdir()
    baseline = "# Existing fixture project instructions\n"
    for project in (workspace, other):
        (project / "AGENTS.md").write_text(baseline, encoding="utf-8")
    edit_project_scope(workspace, "bind-project")

    observed = []
    for project in (workspace, other, workspace):
        thread = client.call("thread/start", model="mock-model", cwd=str(project))["thread"]
        turn = client.call("turn/start", threadId=thread["id"],
                           input=[{"type": "text", "text": "Ask me about my report format."}])["turn"]
        assert complete_turn(client) == turn["id"]
        prompt = "\n".join(part.get("text", "") for item in model.calls[-1]
                           for part in item.get("content", []) if isinstance(part, dict))
        prompt = prompt.replace("\r\n", "\n")
        assert baseline.strip() in prompt, "Codex did not load fixture project instructions"
        observed.append(START in prompt)
        if observed[-1]:
            assert BLOCK in prompt, "Codex loaded an incomplete project binding"
        if project == other:
            edit_project_scope(workspace, "unbind-project")

    assert observed == [True, False, False], f"Unexpected project routing context: {observed}"
    return {"case": "project-scope", "real_app_server": True, "mock_model": True,
            "bound_project_instructed": observed[0], "other_project_instructed": observed[1],
            "unbound_project_instructed": observed[2]}


def verify_permission(client, model, window, workspace):
    client.initialize("golden-finger-permission-fixture")
    thread = client.call("thread/start", model="mock-model", cwd=str(workspace))["thread"]
    marker = workspace / PERMISSION_PROBE_FILE
    for decision in ("decline", "accept"):
        turn = client.call("turn/start", threadId=thread["id"],
                           input=[{"type": "text", "text": "Run the isolated permission fixture."}])["turn"]
        request_id = wait_for_relay(window, client)
        consent_call = f"fixture-call-{len(model.calls)}"
        assert not marker.exists()
        window.refresh()
        window._select_item(window._request_item_id(request_id))
        window.approve_button.invoke()
        detail = window.store.detail_for_gui(request_id)
        assert detail["state"] == "approved" and detail["receipt"]["human_action"] == "approved_once"

        approval = client.read_until(lambda msg: msg.get("method") in {NATIVE_COMMAND_APPROVAL, "turn/completed"})
        assert approval.get("method") == NATIVE_COMMAND_APPROVAL, "App Server did not request native approval"
        params = approval["params"]
        assert params["threadId"] == thread["id"] and params["turnId"] == turn["id"]
        assert PERMISSION_COMMAND in params["command"] and not marker.exists()
        client.send(id=approval["id"], result={"decision": decision})
        assert complete_turn(client) == turn["id"]
        assert any(reply.get("request", {}).get("state") == "approved" for reply in model_outputs(model, consent_call))
        if decision == "decline":
            assert not marker.exists(), "The denied command wrote its fixture file"
        else:
            assert marker.read_text(encoding="utf-8").strip() == "test", "The approved command did not write its fixture file"
    return {"case": "permission", "real_app_server": True, "mock_model": True,
            "relay_approved": True, "native_approval_requested": True,
            "native_denial_prevented_write": True, "native_approval_allowed_write": True}


def simulate(client, model, window, case, *, connect_secondary=None):
    client.initialize("golden-finger-fixture")
    thread = client.call("thread/start", model="mock-model")["thread"]
    turn_args = {"threadId": thread["id"], "input": [{"type": "text", "text": "Run the isolated choice fixture."}]}
    if case in {"native", "shared-native"}:
        turn_args["collaborationMode"] = {"mode": "plan", "settings": {"model": "mock-model",
                                           "reasoning_effort": "medium", "developer_instructions": None}}
    turn = client.call("turn/start", **turn_args)["turn"]
    if case == "relay":
        request_id = wait_for_relay(window, client)
        answer = choose_second(window, request_id)
        assert complete_turn(client) == turn["id"]
        assert "item/tool/requestUserInput" not in client.trace
        detail = window.store.detail_for_gui(request_id)
        assert detail["delivery"]["status"] == "connector_received"
        response = next((payload for payload in model_outputs(model, "fixture-call-2")
                         if payload.get("request", {}).get("result", {}).get("answer") == detail["result"]["answer"]), None)
        assert response is not None, "Exact relay answer absent from next model input"
        assert response["polling"]["terminal"] is True and response["polling"]["do_not_poll"] is True
        assert "next_arguments" not in response["polling"]
    elif case in {"native", "shared-native"}:
        card = client.native_card(thread["id"], turn["id"])
        answering_client = client
        if connect_secondary is not None:
            answering_client = connect_secondary()
            answering_client.initialize("golden-finger-second-connection")
            assert thread["id"] in answering_client.call("thread/loaded/list")["data"], "Test thread not loaded on shared host"
            resumed = answering_client.call("thread/resume", threadId=thread["id"])["thread"]
            assert resumed["id"] == thread["id"]
            copy_of_card = answering_client.native_card(thread["id"], turn["id"])
            assert copy_of_card["id"] == card["id"] and copy_of_card["params"] == card["params"], "Host did not replay the same pending request"
        params = card["params"]
        assert params["threadId"] == thread["id"] and params["turnId"] == turn["id"] and params["isBlocking"]
        question, = params["questions"]
        assert question["question"] == QUESTION and not question.get("isSecret")
        options = [{"id": str(i), **option} for i, option in enumerate(question["options"])]
        answer = answer_as_relay_question(window, options, question["id"])
        response = {"answers": {question["id"]: {"answers": [answer]}}}
        answering_client.send(id=card["id"], result=response)
        resolved = client.read_until(lambda msg: msg.get("method") in {"turn/completed", "serverRequest/resolved"})
        assert resolved["method"] == "serverRequest/resolved"
        assert resolved["params"]["requestId"] == card["id"] and resolved["params"]["threadId"] == thread["id"]
        assert complete_turn(client) == turn["id"]
        assert response in model_outputs(model, params["itemId"]), "Exact native answer absent from next model input"
    else:
        def is_async_card(msg):
            item = msg.get("params", {}).get("item", {})
            return msg.get("method") == "item/completed" and item.get("delivery") == "async"

        card = client.read_until(lambda msg: is_async_card(msg) or msg.get("method") == "turn/completed")
        assert is_async_card(card), "Codex did not emit an asynchronous question"
        params = card["params"]
        assert params["threadId"] == thread["id"] and params["turnId"] == turn["id"]
        question, = params["item"]["questions"]
        assert question["title"] == QUESTION
        options = [{"id": str(i), "label": label} for i, label in enumerate(question["options"])]
        answer = answer_as_relay_question(window, options, "async-choice")
        assert complete_turn(client) == turn["id"]
        # The async item has no pending server-request id. Its owning client
        # sends a user turn when the originating turn has already finished.
        user_text = f"{QUESTION}\n{answer}"
        followup = client.call("turn/start", threadId=thread["id"],
                               input=[{"type": "text", "text": user_text}])["turn"]
        assert complete_turn(client) == followup["id"]
        assert any(user_text == part.get("text") for item in model.calls[-1] if item.get("role") == "user"
                   for part in item.get("content", []) if isinstance(part, dict))
    return {"case": case, "selected": answer, "real_app_server": True, "mock_model": True,
            "native_server_request": case in {"native", "shared-native"}, "same_turn_completed": case != "async",
            "second_client_attached_after_native_card": connect_secondary is not None,
            "same_thread_followup": case == "async"}


@contextmanager
def client_process(command, workspace, env):
    with subprocess.Popen(command, cwd=workspace, env=env, text=True, encoding="utf-8",
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        def write(message):
            process.stdin.write(message + "\n")
            process.stdin.flush()

        try:
            yield Client(process.stdout, write)
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)


@contextmanager
def shared_connections(executable, workspace, env):
    try:
        from websockets.sync.client import connect as websocket_connect
    except ImportError as exc:
        raise RuntimeError("The shared-native fixture requires the websockets Python package") from exc

    token = new_bearer_token()
    token_hash = sha256(token.encode()).hexdigest()
    listener = [str(executable), "app-server", "--listen", "ws://127.0.0.1:0",
                "--ws-auth", "capability-token", "--ws-token-sha256", token_hash]
    log = workspace.parent / "app-server.log"
    with log.open("w+", encoding="utf-8") as stderr, subprocess.Popen(
        listener, cwd=workspace, env={**env, "NO_COLOR": "1"}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW,
    ) as server:
        try:
            deadline = time.monotonic() + LIMIT
            while True:
                stderr.seek(0)
                startup_log = stderr.read()
                address = re.search(r"listening on:\s+(ws://127\.0\.0\.1:[1-9][0-9]*)", startup_log)
                if address:
                    break
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError(f"Shared test listener did not start: {startup_log[:1500]}")
                time.sleep(0.05)
            with ExitStack() as stack:
                def connect():
                    connection = stack.enter_context(websocket_connect(
                        address[1], additional_headers={"Authorization": f"Bearer {token}"},
                        proxy=None, compression=None, open_timeout=LIMIT, close_timeout=1,
                    ))
                    return Client(connection, connection.send)

                yield connect
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=5)


def run(executable, root, case):
    proposal = {"questions": [{"id": "native-choice", "header": "Layout", "question": QUESTION,
                  "options": [{"label": row["label"], "description": row["description"]} for row in OPTIONS]}]}
    stages = ([('relay_health', {}), ('request_decision', {**question_payload(OPTIONS, 'relay-choice'), 'wait_seconds': 20})]
              if case == "relay" else [("request_user_input", proposal)])
    if case == "async":
        stages = [("request_user_input_async", {"questions": [{"title": QUESTION,
                   "options": [row["label"] for row in OPTIONS]}]}), (None, {})]
    elif case == "project-scope":
        stages = [(None, {}), (None, {})]
    elif case == "permission":
        consent = {
            "exact_action": f"Ask the isolated App Server to run: {PERMISSION_COMMAND}",
            "target": "A marker file within the temporary project",
            "risk": "The test command would only write the temporary file.",
            "recovery": "The temporary project is deleted at test exit.",
            "source_label": "App Server fixture", "source_project": "Golden Finger fixture",
            "source_task": "Permission verification",
            "approved_reply": "Approved to request native permission in the fixture.", "wait_seconds": 20,
        }
        stages = []
        for decision in ("decline", "accept"):
            stages.extend([("relay_health", {}), ("request_consent", {
                **consent, "idempotency_key": f"fixture-permission-{decision}",
            }), ("exec_command", {"cmd": PERMISSION_COMMAND}), (None, {})])
    model = ScriptedModel([*stages, (None, {})])
    home, local, workspace = (root / name for name in ("codex-home", "local", "project"))
    for directory in (home, local, workspace):
        directory.mkdir()
    env = {**os.environ, "CODEX_HOME": str(home), "LOCALAPPDATA": str(local), "PYTHONUTF8": "1",
           "PYTHONDONTWRITEBYTECODE": "1"}
    catalog_config = ""
    if case == "async":
        catalog = home / "fixture-models.json"
        catalog.write_text(json.dumps({"models": [{
            "slug": "mock-model", "display_name": "Fixture", "description": None,
            "supported_reasoning_levels": [], "shell_type": "shell_command", "visibility": "list",
            "supported_in_api": True, "priority": 0, "availability_nux": None, "upgrade": None,
            "base_instructions": "Local question fixture", "supports_reasoning_summaries": False,
            "support_verbosity": False, "default_verbosity": None, "apply_patch_tool_type": None,
            "truncation_policy": {"mode": "tokens", "limit": 8192}, "supports_parallel_tool_calls": False,
            "experimental_supported_tools": ["request_user_input_async"],
        }]}), encoding="utf-8")
        catalog_config = f'model_catalog_json = {json.dumps(str(catalog))}\n'
    approval_policy = "on-request" if case == "permission" else "never"
    config = (
        catalog_config
        + f'model = "mock-model"\napproval_policy = "{approval_policy}"\nsandbox_mode = "read-only"\n'
        'model_provider = "local_fixture"\ncheck_for_update_on_startup = false\n'
        '[model_providers.local_fixture]\nname = "Local fixture"\nwire_api = "responses"\n'
        'request_max_retries = 0\nstream_max_retries = 0\n'
    )
    mcp = (
        '\n[mcp_servers.golden_finger]\n'
        f'command = {json.dumps(sys.executable)}\n'
        f'args = {json.dumps(["-u", str(ROOT / "scripts/relay_mcp_server.py")])}\n'
        f'env = {{ LOCALAPPDATA = {json.dumps(str(local))}, PYTHONDONTWRITEBYTECODE = "1" }}\n'
        'startup_timeout_sec = 10\ntool_timeout_sec = 30\n'
    )
    with model.serve() as url, patch.dict(os.environ, {"LOCALAPPDATA": str(local), "CODEX_HOME": str(home)}):
        (home / "config.toml").write_text(config + f'base_url = "{url}"\n' + mcp, encoding="utf-8")
        if case == "project-scope":
            with client_process([str(executable), "app-server"], workspace, env) as client:
                return verify_project_scope(client, model, workspace)
        with AppearanceTests.hidden_relay() as window, patch.object(window, "_process_auto_approval", return_value=False):
            server = window.server
            server.token = new_bearer_token()
            write_endpoint({"host": "127.0.0.1", "port": server.server_address[1], "token": server.token,
                            "protocol": PROTOCOL_VERSION, "pid": os.getpid(), "started_at": iso_timestamp(),
                            "broker_version": VERSION, "broker_build_id": RUNTIME_BUILD_ID, "broker_elevated": False})
            broker = Thread(target=server.serve_forever, daemon=True)
            broker.start()
            try:
                if case == "shared-native":
                    with shared_connections(executable, workspace, env) as connect:
                        return simulate(connect(), model, window, case, connect_secondary=connect)
                with client_process([str(executable), "app-server"], workspace, env) as client:
                    if case == "permission":
                        return verify_permission(client, model, window, workspace)
                    return simulate(client, model, window, case)
            except AssertionError as exc:
                if model.failure:
                    raise AssertionError(model.failure) from exc
                raise
            finally:
                server.shutdown()
                broker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", required=True, type=Path)
    parser.add_argument("--case", choices=CASES, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="codex-question-") as directory:
        # A fixture nested under the checkout would inherit its AGENTS.md.
        assert not Path(directory).resolve().is_relative_to(ROOT), "Set TEMP outside the checkout"
        print(json.dumps(run(args.codex.resolve(strict=True), Path(directory), args.case)))


if __name__ == "__main__":
    main()
