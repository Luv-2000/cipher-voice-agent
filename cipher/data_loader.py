"""In-memory loader and query helpers for synthetic alerts and 24h transactions."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

_alerts_by_id: dict[str, dict[str, Any]] = {}
_transactions_by_card: dict[str, list[dict[str, Any]]] = {}
_initial_state: dict[str, Any] = {}
_loaded = False


def reload_data(data_dir: Path | None = None) -> None:
    """Load (or reload) synthetic alerts, transactions, and initial state from disk."""
    global _alerts_by_id, _transactions_by_card, _initial_state, _loaded
    base = data_dir or DATA_DIR

    alerts = json.loads((base / "alerts.json").read_text(encoding="utf-8"))
    transactions = json.loads((base / "transactions.json").read_text(encoding="utf-8"))
    initial_state_path = base / "initial_state.json"
    _initial_state = (
        json.loads(initial_state_path.read_text(encoding="utf-8"))
        if initial_state_path.exists()
        else {}
    )

    _alerts_by_id = {a["alert_id"]: copy.deepcopy(a) for a in alerts}
    _transactions_by_card = {}
    for tx in transactions:
        _transactions_by_card.setdefault(tx["card_id"], []).append(copy.deepcopy(tx))
    _loaded = True


def _ensure_loaded() -> None:
    if not _loaded:
        reload_data()


def get_initial_state() -> dict[str, Any]:
    _ensure_loaded()
    return copy.deepcopy(_initial_state)


def get_alert_queue(status: str | None = "open") -> list[dict[str, Any]]:
    """Return alerts sorted strictly by rule count (desc), then amount (desc)."""
    _ensure_loaded()
    items = [
        copy.deepcopy(a)
        for a in _alerts_by_id.values()
        if status is None or a["status"] == status
    ]
    items.sort(key=lambda a: (-len(a["rules_fired"]), -a["amount"], a["alert_id"]))
    return items


def get_alert(alert_id: str) -> dict[str, Any] | None:
    _ensure_loaded()
    alert = _alerts_by_id.get(alert_id)
    return copy.deepcopy(alert) if alert else None


def get_card_history_24h(card_id: str) -> list[dict[str, Any]]:
    """Return all 24h transactions for a card, newest first."""
    _ensure_loaded()
    return copy.deepcopy(_transactions_by_card.get(card_id, []))


def get_other_open_alerts(card_id: str, exclude_alert_id: str | None = None) -> list[dict[str, Any]]:
    """Return other open alerts on the same card."""
    _ensure_loaded()
    return [
        copy.deepcopy(a)
        for a in _alerts_by_id.values()
        if a["card_id"] == card_id
        and a["status"] == "open"
        and a["alert_id"] != exclude_alert_id
    ]


def set_alert_status(alert_id: str, status: str, resolution_reason: str = "") -> dict[str, Any]:
    """Update an alert's status (used on verdict execution and undo)."""
    _ensure_loaded()
    alert = _alerts_by_id.get(alert_id)
    if not alert:
        raise KeyError(f"Alert not found: {alert_id}")
    before = {"status": alert["status"], "resolution_reason": alert.get("resolution_reason", "")}
    alert["status"] = status
    if resolution_reason:
        alert["resolution_reason"] = resolution_reason
    elif status == "open":
        alert.pop("resolution_reason", None)
    after = {"status": alert["status"], "resolution_reason": alert.get("resolution_reason", "")}
    return {"alert_id": alert_id, "before": before, "after": after}


def close_alert(alert_id: str, reason: str) -> dict[str, Any]:
    """Close an alert with a reason (used by false_alarm verdict)."""
    return set_alert_status(alert_id, "closed", reason)


def reopen_alert(alert_id: str) -> dict[str, Any]:
    """Reopen a previously closed alert (used by Undo)."""
    return set_alert_status(alert_id, "open", "")
