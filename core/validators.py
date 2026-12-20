"""Input validation and secret redaction utilities."""

from __future__ import annotations

import re
from typing import Iterable, Tuple
from urllib.parse import unquote

SESSION_ID_PATTERN = re.compile(r"^\d+[:][A-Za-z0-9_\-]+[:]\d+([:].+)?$")
NUMERIC_ID_PATTERN = re.compile(r"^\d+$")
URL_ENCODED_SESSION_RE = re.compile(r"\b\d+%3[Aa][A-Za-z0-9_\-]{10,}")
RAW_SESSION_RE = re.compile(r"\b\d{5,}:[A-Za-z0-9_\-]{10,}:\d+(?::[A-Za-z0-9_\-]+)?\b")


def normalize_session_id(raw_value: str) -> str:
    """Trim whitespace and URL-decode a pasted Instagram sessionid cookie."""
    if not isinstance(raw_value, str):
        return ""
    cleaned = unquote(raw_value.strip())
    # Strip optional surrounding quotes or cookie prefix like "sessionid=..."
    if cleaned.lower().startswith("sessionid="):
        cleaned = cleaned.split("=", 1)[1].strip()
    cleaned = cleaned.strip('"').strip("'").strip(";")
    return cleaned


def validate_session_id_format(session_id: str) -> Tuple[bool, str]:
    """Validate structural format of an Instagram sessionid before calling API."""
    if not session_id:
        return False, "Session ID is required."
    if len(session_id) <= 30:
        return (
            False,
            "Session ID appears too short. Paste the full Instagram 'sessionid' cookie value.",
        )
    if not re.match(r"^\d+", session_id):
        return (
            False,
            "Session ID must start with your numeric Instagram user ID.",
        )
    if not SESSION_ID_PATTERN.match(session_id) and ":" not in session_id:
        return (
            False,
            "Invalid Session ID format. Expected format: <user_id>:<token>:<version>.",
        )
    if any(ch.isspace() for ch in session_id):
        return False, "Session ID must not contain spaces or newlines."
    return True, ""


def extract_user_id_from_session(session_id: str) -> str:
    """Return the leading numeric Instagram user ID from a sessionid."""
    match = re.match(r"^(\d+)", session_id or "")
    return match.group(1) if match else ""


def validate_thread_id(thread_id: str | int) -> Tuple[bool, str]:
    """Validate an Instagram Direct thread ID."""
    value = str(thread_id).strip()
    if not value or not NUMERIC_ID_PATTERN.match(value):
        return False, "Group thread ID must be a numeric identifier."
    return True, value


def validate_message_text(text: str, max_length: int = 1000) -> Tuple[bool, str]:
    """Validate outgoing message text."""
    if not isinstance(text, str):
        return False, "Message must be text."
    cleaned = text.strip()
    if not cleaned:
        return False, "Message text cannot be empty."
    if len(cleaned) > max_length:
        return False, f"Message exceeds maximum length of {max_length} characters."
    return True, cleaned


def validate_interval(
    value: object, min_seconds: int = 30, max_seconds: int = 86400
) -> Tuple[bool, int | str]:
    """Validate message interval in seconds."""
    try:
        seconds = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False, "Interval must be a whole number of seconds."
    if seconds < min_seconds:
        return (
            False,
            f"Interval must be at least {min_seconds} seconds to respect Instagram rate limits.",
        )
    if seconds > max_seconds:
        return False, f"Interval cannot exceed {max_seconds} seconds."
    return True, seconds


def validate_max_messages(
    value: object, hard_cap: int = 0
) -> Tuple[bool, int | str]:
    """Validate maximum message/action count per task.

    0 (or empty/None) means unlimited — run until manually stopped or restricted.
    When hard_cap > 0, positive values cannot exceed hard_cap.
    """
    if value is None or str(value).strip() == "":
        return True, 0
    try:
        count = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False, "Max count must be a whole number (0 for unlimited)."
    if count < 0:
        return False, "Max count cannot be negative (use 0 for unlimited)."
    if hard_cap > 0 and (count == 0 or count > hard_cap):
        return False, f"Max count must be between 1 and {hard_cap}."
    return True, count


def validate_group_title(title: str, max_length: int = 250) -> Tuple[bool, str]:
    """Validate a single Instagram Direct group title."""
    if not isinstance(title, str):
        return False, "Group name must be text."
    cleaned = title.strip()
    if not cleaned:
        return False, "Group name cannot be empty."
    if len(cleaned) > max_length:
        return False, f"Group name exceeds maximum length of {max_length} characters."
    return True, cleaned


def validate_group_titles_list(raw_titles: object, max_length: int = 250) -> Tuple[bool, list | str]:
    """Parse and validate one or more group names (list or newline-separated string)."""
    if isinstance(raw_titles, str):
        candidates = [line.strip() for line in raw_titles.splitlines() if line.strip()]
    elif isinstance(raw_titles, list):
        candidates = [str(item).strip() for item in raw_titles if str(item).strip()]
    else:
        return False, "Provide at least one group name."

    if not candidates:
        return False, "Enter at least one group name."
    if len(candidates) > 100:
        return False, "Maximum 100 group names allowed per task."
    for title in candidates:
        ok, res = validate_group_title(title, max_length=max_length)
        if not ok:
            return False, res
    return True, candidates


def mask_identifier(value: str) -> str:
    """Return a short non-sensitive fingerprint of a user ID or label."""
    if not value:
        return ""
    if len(value) <= 4:
        return "*" * len(value)
    return f"{value[:2]}***{value[-2:]}"


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub any session IDs or sensitive tokens from log or error strings."""
    if not text:
        return ""
    result = str(text)
    for secret in extra_secrets:
        if secret and len(secret) > 6:
            result = result.replace(secret, "[REDACTED]")
            encoded = secret.replace(":", "%3A")
            result = result.replace(encoded, "[REDACTED]")
            encoded_low = secret.replace(":", "%3a")
            result = result.replace(encoded_low, "[REDACTED]")
    result = RAW_SESSION_RE.sub("[REDACTED_SESSION]", result)
    result = URL_ENCODED_SESSION_RE.sub("[REDACTED_SESSION]", result)
    return result
