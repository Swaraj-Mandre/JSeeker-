"""Small helpers shared by the source adapters."""

from __future__ import annotations

from datetime import datetime, timezone


def parse_iso(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp like '2026-11-25T20:53:40.125+00:00'. None if absent/bad."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def from_epoch_ms(value: object) -> datetime | None:
    """Convert milliseconds since 1970 (Lever's format) to a UTC datetime."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def clean(value: object) -> str:
    """Strip whitespace; turn None into ''."""
    return " ".join(str(value).split()) if value is not None else ""
