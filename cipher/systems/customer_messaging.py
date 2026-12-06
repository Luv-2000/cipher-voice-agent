"""Simulated Customer Notification System: inform customers and read reply evidence."""

from __future__ import annotations

import copy
from typing import Any

from cipher.data_loader import get_alert, get_initial_state
from cipher.systems.base import check_system_up

_sent_messages: list[dict[str, Any]] = []
_unreachable_cards: set[str] = set()
_sms_seq = 0
_initialized = False


def reset() -> None:
    global _sent_messages, _unreachable_cards, _sms_seq, _initialized
    _sent_messages = []
    _sms_seq = 0
    _unreachable_cards = set(get_initial_state().get("unreachable_cards", []))
    _initialized = True


def _ensure_init() -> None:
    if not _initialized:
        reset()


def send_sms(card_id: str, message: str, alert_id: str | None = None) -> dict[str, Any]:
    """Notify the cardholder across available channels. Reports unreachable if delivery fails."""
    global _sms_seq
    check_system_up("customer_messaging")
    _ensure_init()

    if card_id in _unreachable_cards:
        return {
            "system": "customer_messaging",
            "action": "send_sms",
            "status": "unreachable",
            "delivered": False,
            "card_id": card_id,
            "alert_id": alert_id,
            "before": None,
            "after": {"delivered": False, "reason": "Customer unreachable / notification failed"},
            "note": f"Customer for {card_id} is unreachable; flag and escalate.",
        }

    _sms_seq += 1
    sms_id = f"SMS-{_sms_seq:04d}"
    record = {
        "sms_id": sms_id,
        "card_id": card_id,
        "alert_id": alert_id,
        "message": message,
        "status": "sent",
    }
    _sent_messages.append(record)
    return {
        "system": "customer_messaging",
        "action": "send_sms",
        "status": "done",
        "delivered": True,
        "sms_id": sms_id,
        "card_id": card_id,
        "before": None,
        "after": copy.deepcopy(record),
    }


def read_customer_reply(alert_id: str) -> dict[str, Any]:
    """Read customer reply status for an alert (evidence only, never auto-decides)."""
    check_system_up("customer_messaging")
    _ensure_init()
    alert = get_alert(alert_id)
    if not alert:
        raise KeyError(f"Alert not found: {alert_id}")
    return {
        "system": "customer_messaging",
        "action": "read_customer_reply",
        "alert_id": alert_id,
        "card_id": alert["card_id"],
        "customer_reply": alert["customer_reply"],
        "unreachable": alert["card_id"] in _unreachable_cards,
        "evidence_only": True,
    }


def get_sent_messages(card_id: str | None = None) -> list[dict[str, Any]]:
    _ensure_init()
    if card_id is None:
        return copy.deepcopy(_sent_messages)
    return [copy.deepcopy(m) for m in _sent_messages if m["card_id"] == card_id]
