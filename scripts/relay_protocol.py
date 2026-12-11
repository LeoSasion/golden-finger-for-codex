"""Shared protocol and validation for Golden Finger for Codex.

The transport intentionally exposes no approval operation. Only the GUI process
may transition a pending request into an approved/running state.
"""

from __future__ import annotations

import copy
import codecs
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from relay_decisions import normalize_decision
from relay_validation import (
    RelayError, bounded_integer, bounded_text, reject_unknown_fields, reject_unsafe_display_characters,
)
from release_metadata import VERSION, sha256_file, source_build_id


PROTOCOL_VERSION = 9
PACKAGE_VERSION = VERSION
PACKAGE_BUILD_ID = "source"
PRODUCT_NAME = "GoldenFinger"
ENDPOINT_FILENAME = "endpoint.json"
REQUEST_ID_PREFIX = "gfr_"
CLIENT_INSTANCE_PREFIX = "gfi_"
CLAIM_TOKEN_PREFIX = "gfcap_"
CLAIM_FINGERPRINT_HEX_LENGTH = 12
MAX_WIRE_BYTES = 1_048_576
MAX_PENDING_REQUESTS = 16
MAX_OUTPUT_BYTES = 262_144
MAX_EXECUTABLE_BYTES = 1_073_741_824
MAX_SCRIPT_BYTES = 67_108_864
MAX_RESPONSE_FILES = 16
COMMAND_FIELDS = {
    "executable", "arguments", "working_directory", "timeout_seconds",
    "environment", "output_encoding", "response_files",
}
SCRIPT_EXTENSIONS = frozenset({".bat", ".cmd", ".ps1", ".py", ".pyw", ".js", ".mjs", ".cjs"})
MIN_APPROVAL_EXPIRY_SECONDS = 10
DEFAULT_APPROVAL_EXPIRY_SECONDS = 9_000
MAX_APPROVAL_EXPIRY_SECONDS = 36_000
DEFAULT_COMMAND_TIMEOUT_SECONDS = 9_000
MAX_COMMAND_TIMEOUT_SECONDS = 36_000
MIN_POLL_WAIT_SECONDS = 900
DEFAULT_POLL_WAIT_SECONDS = 900
MAX_POLL_WAIT_SECONDS = 900
MIN_PENDING_POLL_CYCLES = 10
DEFAULT_PENDING_POLL_CYCLES = 10
MAX_PENDING_POLL_CYCLES = 10
ACTIVE_STATES = frozenset({"pending", "running"})
TERMINAL_STATES = {
    "answered",
    "approved",
    "rejected",
    "cancelled",
    "expired",
    "completed",
    "failed",
    "timed_out",
    "terminated",
}


def json_ascii(value: Any) -> str:
    """Produce a single-line ASCII JSON wire value."""

    return json.dumps(
        value,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def fit_wire_response(
    response: dict[str, Any], *, max_bytes: int = MAX_WIRE_BYTES
) -> dict[str, Any]:
    """Budget serialized bytes, preserving execution metadata ahead of log text.

    Retained process bytes can expand substantially when ASCII JSON escapes
    Unicode or control characters. Never modify the stored request snapshot.
    """

    if max_bytes < 1_024:
        raise ValueError("A wire response budget must allow at least 1024 bytes.")
    if len(json_ascii(response)) + 1 <= max_bytes:
        return response
    bounded = copy.deepcopy(response)
    outputs: list[tuple[dict[str, Any], str, str]] = []

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for key in ("stdout", "stderr"):
                if isinstance(value.get(key), str):
                    outputs.append((value, key, value[key]))
            for child in value.values():
                if isinstance(child, (dict, list)):
                    collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(bounded)
    for container, key, original in outputs:
        container[key] = ""
        if original:
            container[key + "_truncated"] = True
        container["wire_output_truncated"] = True
    if len(json_ascii(bounded)) + 1 > max_bytes:
        # Metadata should already be bounded at submission. Still fail with a
        # small explicit error, retaining the outcome if a future field grows.
        request = bounded.get("request", {})
        result = request.get("result", {}) if isinstance(request, dict) else {}
        request_id = request.get("request_id") if isinstance(request, dict) else None
        state = request.get("state") if isinstance(request, dict) else None
        exit_code = result.get("exit_code") if isinstance(result, dict) else None
        return RelayError(
            "response_too_large",
            "Response metadata exceeded the wire budget; output was omitted.",
            details={
                "request_id": request_id[:256] if isinstance(request_id, str) else None,
                "state": state[:64] if isinstance(state, str) else None,
                "exit_code": exit_code if type(exit_code) is int else None,
            },
        ).as_dict()
    low, high = 0, max((len(original) for _, _, original in outputs), default=0)
    while low < high:
        middle = (low + high + 1) // 2
        for container, key, original in outputs:
            container[key] = original[:middle]
        if len(json_ascii(bounded)) + 1 <= max_bytes:
            low = middle
        else:
            high = middle - 1
    for container, key, original in outputs:
        container[key] = original[:low]
    return bounded


def canonical_hash(value: Any) -> str:
    encoded = json_ascii(value).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def runtime_build_id() -> str:
    """Identify the exact source/runtime bundle shared by MCP and Broker."""

    if getattr(sys, "frozen", False) or PACKAGE_BUILD_ID != "source":
        return PACKAGE_BUILD_ID
    try:
        return source_build_id(Path(__file__).resolve().parent)
    except OSError as exc:
        raise RelayError(
            "runtime_unreadable", "A Golden Finger runtime component could not be read."
        ) from exc


RUNTIME_BUILD_ID = runtime_build_id()


def endpoint_directory() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base = Path(local_app_data)
    else:
        base = Path.home() / "AppData" / "Local"
    return base / PRODUCT_NAME


def endpoint_path() -> Path:
    return endpoint_directory() / ENDPOINT_FILENAME


def new_bearer_token() -> str:
    return secrets.token_urlsafe(32)


def new_client_instance_id() -> str:
    """Return an opaque namespace for one MCP connector process."""

    return CLIENT_INSTANCE_PREFIX + secrets.token_urlsafe(24)


def normalize_client_instance_id(value: Any) -> str:
    """Validate a bounded connector namespace without treating it as task identity."""

    if not isinstance(value, str) or not value.startswith(CLIENT_INSTANCE_PREFIX):
        raise RelayError(
            "invalid_client_instance",
            "client_instance_id is missing or invalid.",
        )
    suffix = value[len(CLIENT_INSTANCE_PREFIX) :]
    if not (24 <= len(suffix) <= 128) or any(
        not (character.isascii() and (character.isalnum() or character in "-_"))
        for character in suffix
    ):
        raise RelayError(
            "invalid_client_instance",
            "client_instance_id is missing or invalid.",
        )
    return value


def new_claim_token() -> str:
    """Return the capability required to observe or cancel one request."""

    return CLAIM_TOKEN_PREFIX + secrets.token_urlsafe(32)


def claim_fingerprint(claim_token: str) -> str:
    """Return a short non-secret correlation value for the relay UI."""

    digest = hashlib.sha256(claim_token.encode("utf-8")).hexdigest()
    return digest[:CLAIM_FINGERPRINT_HEX_LENGTH]


def write_endpoint(metadata: dict[str, Any]) -> Path:
    """Atomically publish connection metadata for the current user."""

    directory = endpoint_directory()
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / ENDPOINT_FILENAME
    fd, temporary_name = tempfile.mkstemp(
        prefix="endpoint-",
        suffix=".tmp",
        dir=directory,
        text=True,
    )
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as handle:
            handle.write(json_ascii(metadata))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temporary_name, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            # Windows chmod is best-effort. The security model explicitly treats
            # the token as same-user isolation, not a hard same-user boundary.
            pass
        os.replace(temporary_name, destination)
        return destination
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass


def read_endpoint() -> dict[str, Any]:
    path = endpoint_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise RelayError(
            "broker_unavailable",
            "The Codex金手指 human-authorization relay window is not running. Launch it manually first.",
        ) from exc
    except OSError as exc:
        raise RelayError(
            "endpoint_unreadable",
            "The relay endpoint metadata could not be read.",
        ) from exc

    if len(raw) > 16_384:
        raise RelayError("invalid_endpoint", "Relay endpoint metadata is too large.")
    try:
        metadata = json.loads(raw.decode("ascii"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RelayError("invalid_endpoint", "Relay endpoint metadata is invalid.") from exc
    if not isinstance(metadata, dict):
        raise RelayError("invalid_endpoint", "Relay endpoint metadata is not an object.")

    required = {
        "protocol": int,
        "broker_version": str,
        "broker_build_id": str,
        "host": str,
        "port": int,
        "token": str,
        "pid": int,
        "started_at": str,
    }
    for key, expected_type in required.items():
        if not isinstance(metadata.get(key), expected_type):
            raise RelayError(
                "invalid_endpoint",
                f"Relay endpoint field {key!r} is missing or invalid.",
            )
    if metadata["protocol"] != PROTOCOL_VERSION:
        raise RelayError(
            "protocol_mismatch",
            "The relay window and plugin use different protocol versions.",
        )
    if (
        metadata["broker_version"] != PACKAGE_VERSION
        or metadata["broker_build_id"] != RUNTIME_BUILD_ID
    ):
        raise RelayError(
            "component_mismatch",
            "The Golden Finger plugin and relay window are different builds.",
            details={
                "expected_version": PACKAGE_VERSION,
                "observed_broker_version": metadata["broker_version"],
                "expected_build_id": RUNTIME_BUILD_ID,
                "observed_broker_build_id": metadata["broker_build_id"],
            },
        )
    if metadata["host"] != "127.0.0.1":
        raise RelayError("invalid_endpoint", "Relay endpoint is not loopback-only.")
    if not (1 <= metadata["port"] <= 65535):
        raise RelayError("invalid_endpoint", "Relay endpoint port is invalid.")
    if not (32 <= len(metadata["token"]) <= 256):
        raise RelayError("invalid_endpoint", "Relay endpoint token is invalid.")
    return metadata


def remove_endpoint_if_owned(pid: int, token: str) -> None:
    path = endpoint_path()
    try:
        metadata = json.loads(path.read_text(encoding="ascii"))
    except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        return
    if (
        isinstance(metadata, dict)
        and metadata.get("pid") == pid
        and isinstance(metadata.get("token"), str)
        and hmac.compare_digest(metadata["token"], token)
    ):
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _resolve_executable(value: Any, *, search_path: str | None = None, working_directory: Path | None = None) -> str:
    requested = bounded_text(value, "executable", maximum=1_024)
    requested_path = Path(requested)
    if requested_path.is_absolute():
        resolved = requested_path
    elif requested_path.drive or any(separator in requested for separator in ("/", "\\")):
        raise RelayError(
            "invalid_request",
            "A relative executable containing a path separator is not allowed.",
        )
    else:
        # Resolve each PATH entry from the child working directory. Passing an
        # absolute candidate to which also avoids Windows implicitly searching
        # the broker's own current directory before the requested PATH.
        base = working_directory or Path.cwd()
        found = None
        for item in (search_path if search_path is not None else os.defpath).split(os.pathsep):
            directory = Path(item or ".")
            if directory.drive and not directory.is_absolute():
                raise RelayError("invalid_environment", "Drive-relative PATH entries are not supported; use absolute paths.")
            directory = directory if directory.is_absolute() else base / directory
            found = shutil.which(str(directory.resolve() / requested))
            if found:
                break
        if not found:
            raise RelayError(
                "executable_not_found",
                f"Executable {requested!r} was not found in the requested environment PATH.",
            )
        resolved = Path(found)

    try:
        resolved = resolved.resolve(strict=True)
    except (FileNotFoundError, OSError) as exc:
        raise RelayError(
            "executable_not_found",
            f"Executable {requested!r} does not exist.",
        ) from exc
    if not resolved.is_file():
        raise RelayError("invalid_request", "Executable does not resolve to a file.")
    if resolved.suffix.casefold() in {".bat", ".cmd", ".ps1", ".py"}:
        raise RelayError(
            "unsupported_executable",
            "Script files cannot be the executable. Use an explicit interpreter executable and pass the script as an argument.",
        )
    return str(resolved)


def _fingerprint_file(path: Path, *, script: bool) -> tuple[int, str]:
    """Use one stat/hash/stat check for both kinds, keeping their error contracts."""
    kind = "script" if script else "executable"
    subject = "A direct script dependency" if script else "The executable"
    readable = subject if script else "The resolved executable"
    details = {"path": str(path)} if script else None
    limit = MAX_SCRIPT_BYTES if script else MAX_EXECUTABLE_BYTES
    try:
        before = path.stat()
    except OSError as exc:
        raise RelayError(f"{kind}_not_found", f"{readable} can no longer be read.", details=details) from exc
    if not stat.S_ISREG(before.st_mode):
        raise RelayError("invalid_request", f"{subject} is not a regular file.", details=details)
    if before.st_size > limit:
        size = "64 MiB" if script else "1 GiB"
        raise RelayError(
            f"unsupported_{kind}", f"{subject} exceeds the {size} fingerprinting limit.", details=details,
        )
    try:
        digest = sha256_file(path)
        after = path.stat()
    except OSError as exc:
        raise RelayError(
            f"{kind}_unreadable", f"{readable} could not be fingerprinted.", details=details,
        ) from exc
    if (after.st_size, after.st_mtime_ns, after.st_ino) != (before.st_size, before.st_mtime_ns, before.st_ino):
        raise RelayError(
            f"{kind}_changed", f"{subject} changed while it was being fingerprinted.", details=details,
        )
    return before.st_size, digest


def fingerprint_executable(executable: str) -> tuple[int, str]:
    return _fingerprint_file(Path(executable), script=False)


def fingerprint_script(script_path: str) -> tuple[int, str]:
    return _fingerprint_file(Path(script_path), script=True)


def _script_argument_candidates(
    executable: str,
    arguments: list[str],
) -> list[tuple[int, str]]:
    """Find direct script argv entries without interpreting a composed shell command."""

    executable_name = Path(executable).name.casefold()
    candidates: list[tuple[int, str]] = []
    if executable_name in {"powershell.exe", "pwsh.exe", "powershell", "pwsh"}:
        for index, argument in enumerate(arguments):
            lowered = argument.casefold()
            if lowered in {"-file", "-f"} and index + 1 < len(arguments):
                candidates.append((index + 1, arguments[index + 1]))
            elif lowered.startswith("-file:") or lowered.startswith("-file="):
                candidates.append((index, argument[6:]))
    elif executable_name in {"python.exe", "pythonw.exe", "python", "pythonw", "py.exe", "py"}:
        for index, argument in enumerate(arguments):
            lowered = argument.casefold()
            if lowered in {"-c", "-m"}:
                break
            if Path(argument).suffix.casefold() in {".py", ".pyw"}:
                candidates.append((index, argument))
                break
    elif executable_name in {"cmd.exe", "cmd"}:
        for index, argument in enumerate(arguments):
            if argument.casefold() in {"/c", "/k"} and index + 1 < len(arguments):
                following = arguments[index + 1]
                if Path(following).suffix.casefold() in {".bat", ".cmd"}:
                    candidates.append((index + 1, following))
                break

    known = {(index, value) for index, value in candidates}
    for index, argument in enumerate(arguments):
        if Path(argument).suffix.casefold() in SCRIPT_EXTENSIONS:
            known.add((index, argument))
    return sorted(known)


def freeze_script_dependencies(
    executable: str,
    arguments: list[str],
    working_directory: str,
    *,
    response_arguments: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Resolve and fingerprint direct script files named by the approved argv."""

    dependencies: list[dict[str, Any]] = []
    working_path = Path(working_directory)
    for argument_index, argument_value in _script_argument_candidates(executable, arguments):
        if argument_value in response_arguments:
            continue
        requested = Path(argument_value)
        candidate = requested if requested.is_absolute() else working_path / requested
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError) as exc:
            raise RelayError(
                "script_not_found",
                "A direct script argument does not exist.",
                details={
                    "argument_index": argument_index,
                    "argument_value": argument_value,
                },
            ) from exc
        if resolved.suffix.casefold() not in SCRIPT_EXTENSIONS:
            continue
        size, sha256 = fingerprint_script(str(resolved))
        dependencies.append(
            {
                "argument_index": argument_index,
                "argument_value": argument_value,
                "path": str(resolved),
                "size": size,
                "sha256": sha256,
            }
        )
    return dependencies


def verify_script_dependencies(
    dependencies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return direct script dependencies whose current bytes differ from the card."""

    mismatches: list[dict[str, Any]] = []
    for dependency in dependencies:
        current_size, current_sha256 = fingerprint_script(str(dependency["path"]))
        if (
            current_size != dependency["size"]
            or current_sha256 != dependency["sha256"]
        ):
            mismatches.append(
                {
                    "path": dependency["path"],
                    "expected_size": dependency["size"],
                    "observed_size": current_size,
                    "expected_sha256": dependency["sha256"],
                    "observed_sha256": current_sha256,
                }
            )
    return mismatches


def _enforce_protected_boundary(executable: str, arguments: list[str]) -> None:
    executable_name = Path(executable).name.casefold()
    if executable_name in {"codex", "codex.exe", "codex.cmd", "codex.com"}:
        raise RelayError(
            "protected_target",
            "The relay is not allowed to launch or control Codex.",
        )

    command_surface = "\n".join(arguments).casefold().replace("/", "\\")
    protected_fragments = {
        "app-server",
        "thread\\resume",
        "turn\\start",
        "state_5.sqlite",
        "session_index.jsonl",
        "\\.codex\\sessions",
        "\\.codex\\rollouts",
        "rollout-",
        "relay_broker.py",
        "relay_mcp_server.py",
        "humanauthorizationrelay\\endpoint.json",
        "--dangerously-bypass-approvals-and-sandbox",
    }
    matched = sorted(fragment for fragment in protected_fragments if fragment in command_surface)
    if matched:
        raise RelayError(
            "protected_target",
            "The request crosses an unsupported Codex/self-control boundary.",
            details={"matched_policy": matched},
        )


def validate_recovery_token(value: Any) -> str:
    if not isinstance(value, str) or not value.startswith("gfrc_") or not 40 <= len(value) <= 128 or not all(
        char.isascii() and (char.isalnum() or char in "_-") for char in value
    ):
        raise RelayError("invalid_recovery_token", "Invalid recovery capability.")
    return value


def normalize_environment(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 64:
        raise RelayError("invalid_environment", "Environment must contain at most 64 string overrides.")
    result: dict[str, str] = {}
    for key, text in value.items():
        if not isinstance(key, str) or not key or len(key) > 128 or any(c in key for c in "=\x00\r\n"):
            raise RelayError("invalid_environment", "Invalid environment variable name.")
        if not isinstance(text, str) or len(text) > 8192 or "\x00" in text:
            raise RelayError("invalid_environment", "Invalid environment variable value.")
        normalized = key.upper() if os.name == "nt" else key
        if normalized in result:
            raise RelayError("invalid_environment", "Duplicate environment variable name.")
        result[normalized] = text
    if sum(len(k) + len(v) + 2 for k, v in result.items()) > 32768:
        raise RelayError("invalid_environment", "Environment overrides are too large.")
    return result


def merge_execution_environment(overrides: dict[str, str] | None) -> dict[str, str]:
    environment = {(key.upper() if os.name == "nt" else key): value for key, value in os.environ.items()}
    environment.update(normalize_environment(overrides))
    return environment


def normalize_output_encoding(value: Any) -> str:
    if value is None or value == "auto":
        return "auto"
    try:
        name = codecs.lookup(value).name if isinstance(value, str) else ""
    except LookupError:
        name = ""
    if name not in {"utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be", "gbk", "gb18030", "cp437", "cp850", "cp1252", "ascii", "iso8859-1"}:
        raise RelayError("invalid_output_encoding", "Unsupported output text encoding.")
    return name


def windows_command_line_units(executable: str, arguments: list[str]) -> int:
    try:
        units = len(subprocess.list2cmdline([executable, *arguments]).encode("utf-16-le")) // 2 + 1
    except UnicodeEncodeError as exc:
        raise RelayError("invalid_request", "Command line contains invalid Unicode.") from exc
    if units > 32767:
        raise RelayError("command_line_too_long", "The quoted Windows command line exceeds 32767 UTF-16 units. Use the tool's explicit response-file support.", details={"utf16_units": units, "maximum": 32767})
    return units


def _normalize_arguments(arguments: Any) -> list[str]:
    if not isinstance(arguments, list):
        raise RelayError("invalid_request", "arguments must be an array of strings.")
    if len(arguments) > 128:
        raise RelayError("invalid_request", "arguments contains too many entries.")
    normalized_arguments: list[str] = []
    total_argument_characters = 0
    for index, argument in enumerate(arguments):
        if not isinstance(argument, str):
            raise RelayError(
                "invalid_request",
                f"arguments[{index}] must be a string.",
            )
        if len(argument) > 8_192:
            raise RelayError(
                "invalid_request",
                f"arguments[{index}] is too long.",
            )
        reject_unsafe_display_characters(argument, f"arguments[{index}]")
        normalized_arguments.append(argument)
        total_argument_characters += len(argument)
    if total_argument_characters > 65_536:
        raise RelayError("invalid_request", "arguments are too large.")
    return normalized_arguments


def _resolve_working_directory(value: Any) -> Path:
    working_directory = bounded_text(value, "working_directory", maximum=4_096)
    working_path = Path(working_directory)
    if not working_path.is_absolute():
        raise RelayError(
            "invalid_request",
            "working_directory must be an absolute path.",
        )
    try:
        resolved_working_path = working_path.resolve(strict=True)
    except (FileNotFoundError, OSError) as exc:
        raise RelayError(
            "working_directory_not_found",
            "working_directory does not exist.",
        ) from exc
    if not resolved_working_path.is_dir():
        raise RelayError(
            "invalid_request",
            "working_directory does not resolve to a directory.",
        )
    return resolved_working_path


def _normalize_command(payload: dict[str, Any]) -> dict[str, Any]:
    """Resolve and fingerprint exactly the same inputs for preview and submission."""
    normalized_arguments = _normalize_arguments(payload.get("arguments"))
    resolved_working_path = _resolve_working_directory(payload.get("working_directory"))
    environment = normalize_environment(payload.get("environment"))
    merged_environment = merge_execution_environment(environment)
    resolved_executable = _resolve_executable(
        payload.get("executable"), search_path=merged_environment.get("PATH"),
        working_directory=resolved_working_path,
    )
    command_line_units = windows_command_line_units(resolved_executable, normalized_arguments)
    executable_size, executable_sha256 = fingerprint_executable(resolved_executable)
    _enforce_protected_boundary(resolved_executable, normalized_arguments)
    response_files = payload.get("response_files", [])
    if not isinstance(response_files, list) or len(response_files) > MAX_RESPONSE_FILES:
        raise RelayError("invalid_request", f"response_files must be an array of at most {MAX_RESPONSE_FILES} paths.")
    response_names = [bounded_text(value, "response_files", maximum=4096) for value in response_files]
    for name in response_names:
        if "@" + name not in normalized_arguments:
            raise RelayError("invalid_request", "Each response file must appear as an exact @path argument.")
    frozen: dict[str, Any] = {
        "executable": resolved_executable,
        "executable_size": executable_size,
        "executable_sha256": executable_sha256,
        "arguments": normalized_arguments,
        "working_directory": str(resolved_working_path),
        "execution_environment": environment,
        "output_encoding": normalize_output_encoding(payload.get("output_encoding")),
        "command_line_utf16_units": command_line_units,
        "script_dependencies": freeze_script_dependencies(
            resolved_executable,
            normalized_arguments,
            str(resolved_working_path),
            response_arguments=frozenset("@" + name for name in response_names),
        ),
        "timeout_seconds": bounded_integer(
            payload.get("timeout_seconds", DEFAULT_COMMAND_TIMEOUT_SECONDS),
            "timeout_seconds",
            minimum=1,
            maximum=MAX_COMMAND_TIMEOUT_SECONDS,
        ),
    }
    for name in response_names:
        path = Path(name)
        path = path if path.is_absolute() else resolved_working_path / path
        try:
            path = path.resolve(strict=True)
        except OSError as exc:
            raise RelayError("script_not_found", "Response file is unavailable.") from exc
        size, digest = fingerprint_script(str(path))
        frozen["script_dependencies"].append({
            "argument_index": normalized_arguments.index("@" + name),
            "argument_value": name,
            "path": str(path),
            "size": size,
            "sha256": digest,
            "kind": "response_file",
        })
    return frozen


def normalize_request(kind: Any, payload: Any) -> dict[str, Any]:
    """Validate, resolve, and freeze a request before it is displayed."""

    if not isinstance(kind, str) or kind not in {"consent", "command", "decision"}:
        raise RelayError("invalid_request", "kind must be consent, command or decision.")
    if not isinstance(payload, dict):
        raise RelayError("invalid_request", "payload must be an object.")

    common_fields = {
        "exact_action",
        "target",
        "risk",
        "recovery",
        "expires_in_seconds",
        "idempotency_key",
        "source_label",
        "source_project",
        "source_task",
    }
    kind_fields = (
        {"approved_reply", "manual_only"}
        if kind == "consent"
        else {"decision_type", "question_id", "options", "true_label", "false_label"}
        if kind == "decision"
        else COMMAND_FIELDS
    )
    reject_unknown_fields(payload, common_fields | kind_fields)

    frozen: dict[str, Any] = {
        "kind": kind,
        "exact_action": bounded_text(
            payload.get("exact_action"),
            "exact_action",
            maximum=4_000,
        ),
        "target": bounded_text(payload.get("target"), "target", maximum=2_000),
        "risk": bounded_text(payload.get("risk"), "risk", maximum=4_000),
        "recovery": bounded_text(
            payload.get("recovery"),
            "recovery",
            maximum=4_000,
        ),
        "expires_in_seconds": bounded_integer(
            payload.get("expires_in_seconds", DEFAULT_APPROVAL_EXPIRY_SECONDS),
            "expires_in_seconds",
            minimum=MIN_APPROVAL_EXPIRY_SECONDS,
            maximum=MAX_APPROVAL_EXPIRY_SECONDS,
        ),
        "idempotency_key": bounded_text(
            payload.get("idempotency_key"),
            "idempotency_key",
            minimum=8,
            maximum=128,
        ),
        "source_label": bounded_text(
            payload.get("source_label", "Codex current MCP tool call"),
            "source_label",
            maximum=200,
        ),
        "source_project": bounded_text(
            payload.get("source_project", "(project not supplied)"),
            "source_project",
            maximum=4_096,
        ),
        "source_task": bounded_text(
            payload.get("source_task", "(task not supplied)"),
            "source_task",
            maximum=300,
        ),
    }

    if kind == "consent":
        if "manual_only" in payload:
            if type(payload["manual_only"]) is not bool:
                raise RelayError("invalid_request", "manual_only must be a boolean.")
            frozen["manual_only"] = payload["manual_only"]
        frozen["approved_reply"] = bounded_text(
            payload.get("approved_reply", "同意"),
            "approved_reply",
            maximum=200,
        )
    elif kind == "decision":
        frozen.update(normalize_decision(payload))
    else:
        frozen.update(_normalize_command(payload))

    # This hash is what the user sees. Nothing executable is added later.
    frozen["request_hash"] = canonical_hash(frozen)
    return frozen


def preflight_command(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RelayError("invalid_request", "Preflight arguments must be an object.")
    reject_unknown_fields(payload, COMMAND_FIELDS)
    frozen = _normalize_command(payload)
    return {
        "ok": True,
        "executed": False,
        "executable": frozen["executable"],
        "executable_sha256": frozen["executable_sha256"],
        "working_directory": frozen["working_directory"],
        "command_line_utf16_units": frozen["command_line_utf16_units"],
        "environment_keys": sorted(frozen["execution_environment"]),
        "output_encoding": frozen["output_encoding"],
        "script_dependencies": frozen["script_dependencies"],
        "interactive_stdin": False,
        "note": (
            "Preflight is not approval; submit the exact command separately. "
            "Environment overrides are literal strings; other variables inherit the window environment."
        ),
    }


class RelayClient:
    """Small authenticated client for the loopback broker."""

    def __init__(self, metadata: dict[str, Any] | None = None) -> None:
        self.metadata = metadata or read_endpoint()

    def call(
        self,
        operation: str,
        *,
        cancellation_event: threading.Event | None = None,
        **parameters: Any,
    ) -> dict[str, Any]:
        wait_seconds = parameters.get("wait_seconds", 0)
        if isinstance(wait_seconds, bool) or not isinstance(wait_seconds, (int, float)):
            wait_seconds = 0
        socket_timeout = (
            min(float(MAX_POLL_WAIT_SECONDS), float(wait_seconds)) + 5.0
            if operation == "wait" and float(wait_seconds) > 0
            else 30.0 if operation in {"submit", "preflight"} else 3.0
        )
        request = {
            "protocol": PROTOCOL_VERSION,
            "client_version": PACKAGE_VERSION,
            "client_build_id": RUNTIME_BUILD_ID,
            "token": self.metadata["token"],
            "operation": operation,
            **parameters,
        }
        encoded = (json_ascii(request) + "\n").encode("ascii")
        if len(encoded) > MAX_WIRE_BYTES:
            raise RelayError("request_too_large", "Relay request exceeds the wire limit.")

        try:
            with socket.create_connection(
                (self.metadata["host"], self.metadata["port"]),
                timeout=socket_timeout,
            ) as connection:
                connection.settimeout(socket_timeout)
                connection.sendall(encoded)
                connection.shutdown(socket.SHUT_WR)
                chunks = bytearray()
                deadline = time.monotonic() + socket_timeout
                if cancellation_event is not None:
                    connection.settimeout(min(0.2, socket_timeout))
                while True:
                    if cancellation_event is not None and cancellation_event.is_set():
                        raise RelayError(
                            "request_cancelled",
                            "The MCP wait was cancelled; this does not terminate a running command.",
                        )
                    try:
                        chunk = connection.recv(65_536)
                    except socket.timeout:
                        if cancellation_event is None or time.monotonic() >= deadline:
                            raise
                        continue
                    if not chunk:
                        break
                    chunks.extend(chunk)
                    if len(chunks) > MAX_WIRE_BYTES:
                        raise RelayError(
                            "response_too_large",
                            "Relay response exceeds the wire limit.",
                        )
        except RelayError:
            raise
        except (ConnectionError, OSError, socket.timeout) as exc:
            raise RelayError(
                "broker_unavailable",
                "The Codex金手指 human-authorization relay window could not be reached.",
            ) from exc

        try:
            response = json.loads(bytes(chunks).decode("ascii"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RelayError(
                "invalid_response",
                "The relay returned an invalid response.",
            ) from exc
        if not isinstance(response, dict):
            raise RelayError("invalid_response", "The relay response is not an object.")
        if response.get("ok") is False:
            error = response.get("error")
            if isinstance(error, dict):
                raise RelayError(
                    str(error.get("code", "relay_error")),
                    str(error.get("message", "Relay operation failed.")),
                    details=error.get("details")
                    if isinstance(error.get("details"), dict)
                    else None,
                )
            raise RelayError("relay_error", "Relay operation failed.")
        return response


def broker_is_reachable() -> bool:
    try:
        response = RelayClient().call("health")
    except RelayError:
        return False
    return response.get("ok") is True
