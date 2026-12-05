"""Simulated Audit Log: strictly append-only log of every state change."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from cipher.systems.base import check_system_up

_entries: list[dict[str, Any]] = []


def reset() -> None:
    """Clear audit entries (only for test/scenario isolation)."""
    _entries.clear()


def append_entry(
    *,
    who: str,
    why: str,
    system: str,
    action: str,
    before: Any,
    after: Any,
    transcript_snippet: str = "",
    confirmation_id: str = "",
    approver: str = "",
    idempotency_key: str = "",
    card_id: str = "",
    alert_id: str = "",
) -> dict[str, Any]:
    """Append an immutable audit record. Existing entries can never be edited or deleted."""
    check_system_up("audit_log")
    entry = {
        "entry_id": f"AUD-{len(_entries) + 1:04d}",
        "who": who,
        "when": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "why": why,
        "system": system,
        "action": action,
        "card_id": card_id,
        "alert_id": alert_id,
        "before": copy.deepcopy(before),
        "after": copy.deepcopy(after),
        "transcript_snippet": transcript_snippet,
        "confirmation_id": confirmation_id,
        "approver": approver,
        "idempotency_key": idempotency_key,
    }
    _entries.append(entry)
    return copy.deepcopy(entry)


def get_entries(
    *,
    card_id: str | None = None,
    confirmation_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return copies of audit entries (newest last) so callers cannot mutate the log."""
    result = []
    for entry in _entries:
        if card_id and entry["card_id"] != card_id:
            continue
        if confirmation_id and entry["confirmation_id"] != confirmation_id:
            continue
        result.append(copy.deepcopy(entry))
    return result
