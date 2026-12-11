"""Primitive validation shared by protocol requests and decision options."""
from __future__ import annotations

from typing import Any


class RelayError(Exception):
    """A stable error safe to return across the local protocol."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
            },
        }
        if self.details:
            result["error"]["details"] = self.details
        return result


def bounded_text(
    value: Any,
    field: str,
    *,
    minimum: int = 1,
    maximum: int,
) -> str:
    if not isinstance(value, str):
        raise RelayError("invalid_request", f"{field} must be a string.")
    normalized = value.strip()
    if not (minimum <= len(normalized) <= maximum):
        raise RelayError(
            "invalid_request",
            f"{field} must contain between {minimum} and {maximum} characters.",
        )
    reject_unsafe_display_characters(normalized, field)
    return normalized


def reject_unsafe_display_characters(value: str, field: str) -> None:
    """Reject characters that can make displayed text disagree with its order."""

    unsafe_codepoints = {
        0x061C,
        0x200B,
        0x200C,
        0x200D,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
        0xFEFF,
    }
    for character in value:
        codepoint = ord(character)
        if (
            codepoint == 0
            or codepoint == 0x7F
            or 0xD800 <= codepoint <= 0xDFFF
            or codepoint in unsafe_codepoints
            or (codepoint < 0x20 and character not in "\t\n\r")
        ):
            raise RelayError(
                "unsafe_display_text",
                f"{field} contains a control character that cannot be displayed safely.",
            )


def bounded_integer(
    value: Any,
    field: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RelayError("invalid_request", f"{field} must be an integer.")
    if not (minimum <= value <= maximum):
        raise RelayError(
            "invalid_request",
            f"{field} must be between {minimum} and {maximum}.",
        )
    return value


def reject_unknown_fields(payload: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise RelayError(
            "invalid_request",
            "The request contains unsupported fields.",
            details={"fields": unknown},
        )
