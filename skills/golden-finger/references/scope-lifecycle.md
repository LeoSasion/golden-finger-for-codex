# Scope and window lifecycle

The project binding is a routing preference. Each pending action needs its own decision. The host owns the sandbox and native approval policy. The Broker does not persist or authenticate the binding.

## First activation and unbinding

Resolve the actual root of the Codex project selected by the user. Use the current saved project or an explicitly named project; a projectless task's output directory does not count. If the user asks to activate Golden Finger in the current project or explicitly loads it for that project, bind it immediately and disclose the target. Do not offer user-wide activation. If the project is unknown, ask which project to bind before calling the relay.

Use `bin/GoldenFingerSetup.exe` from the complete package. With the source checkout use `python scripts/install_release.py` in its place.

```powershell
GoldenFingerSetup.exe project-status --project-root '<absolute-project-root>'
GoldenFingerSetup.exe bind-project --project-root '<absolute-project-root>'
GoldenFingerSetup.exe unbind-project --project-root '<absolute-project-root>'
```

The helper adds or updates the section between `<!-- golden-finger-scope:start -->` and `<!-- golden-finger-scope:end -->` in the project's `AGENTS.md`. If the project already has an `AGENTS.override.md`, use that effective file. Unbinding removes only the marked section from both project-root instruction files so switching files later cannot reactivate an old binding. Use ordinary filesystem approval for these configuration edits. Installing the runtime makes the Skill and MCP available. Activation is a separate project action. If the marker is already present in an active task after unbinding, confirm the live files and obey the unbound status.

The marked section sends ordinary semantic questions to `request_decision` and planned system permission requests to `request_consent` before initiating native permission approval. Native cards that already exist must be handled in the host. This flow does not alter permission policy or grant access.

## Remaining approval cards in Full Access

- Route ordinary yes/no and ordered single-select questions before emitting a host card, regardless of the Codex approval mode. Full Access typically removes local command escalations. Free-text, multi-select and already displayed cards continue through the host.
- The bundled `PermissionRequest` hook can mediate an eligible local `send_message_to_thread` approval in Full Access when Codex dispatches it to the trusted hook. The user must already have authorized sending that exact message under the tool's own rules. The hook shows the local destination and complete message arguments and accepts only a manual click. It returns a decision to Codex, which controls execution.
- For a connector or Desktop approval the host does not dispatch, identify the blocked action and leave that card to the user. Cancelled, denied or expired hook requests stay closed. Never replay them or change permissions to make the action run.

## Window health and recovery

Call `relay_health` when the scope starts and immediately before every new relay request. A health preflight does not eliminate the race that the user may close the window a moment later, so request and wait errors must use the same recovery flow.

The connector is pull-only. It can notice loss only during an active Codex turn—through `relay_health`, a request call, or `wait_for_authorization`. It cannot watch in the background, wake an ended turn, or ask anything at the instant the user closes the window. On the next active use:

- Say **window closed** only when the result carries `reason_code=relay_window_closed`.
- For `broker_stopping`, say **window closing** and offer the same start-or-cancel recovery; it is the brief shutdown race before the endpoint disappears.
- For `broker_unavailable` or `reachable=false` without a close/closing reason, say **window unavailable**; do not claim the user closed it.
- Do not misclassify `protocol_mismatch`, an invalid endpoint, or another compatibility error as a closed window.

When `scope_recovery.must_ask_user=true`, ask exactly one choice:

1. Start the independent Golden Finger window and keep the agreed scope.
2. Cancel the agreed Golden Finger scope.

For start:

- Explain that Codex cannot start the independent authorization window automatically.
- Prefer the user-created “Codex金手指” desktop or Start-menu shortcut.
- For a self-contained Windows release, guide the user to open `bin\GoldenFinger.exe` from its stable installed directory. It must not require Python or PATH.
- For a source/development install, guide the user to open `scripts\launch_relay.pyw`; they may instead run `python scripts\relay_broker.py` from an ordinary unelevated terminal.
- After the user reports it open, call `relay_health` again. Do not infer success from the message alone.
- A restarted Broker cannot resume an old in-memory request. Re-evaluate the exact action before creating any fresh card. Never replay a last-known `running` command; report its outcome as uncertain until independently resolved.

For cancel:

- Run `unbind-project` for this project, then confirm the binding is inactive before using the ordinary question flow.
- If a request is still known to be `pending` and reachable, cancel it with its exact claim. If the Broker is unavailable, abandon it locally and do not replay it.
- Never claim that cancelling scope revoked an `approved` or `running` action. Scope cancellation is neither approval nor rejection of the current action; leave that action unapproved and stop unless the user chooses a fresh ordinary path.
