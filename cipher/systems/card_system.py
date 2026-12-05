"""Simulated Card System: block, unblock, order/cancel replacement card."""

from __future__ import annotations

import copy
from typing import Any

from cipher.data_loader import get_initial_state
from cipher.systems.base import check_system_up

_cards: dict[str, dict[str, Any]] = {}
_replacements: dict[str, dict[str, Any]] = {}
_rep_seq = 0
_initialized = False


def reset() -> None:
    """Reset card system state from data/initial_state.json."""
    global _cards, _replacements, _rep_seq, _initialized
    _cards = {}
    _replacements = {}
    _rep_seq = 0
    for card_id in get_initial_state().get("blocked_cards", []):
        _cards[card_id] = {"card_id": card_id, "status": "blocked", "reason": "Previously blocked"}
    _initialized = True


def _ensure_init() -> None:
    if not _initialized:
        reset()


def _get_or_create_card(card_id: str) -> dict[str, Any]:
    _ensure_init()
    if card_id not in _cards:
        _cards[card_id] = {"card_id": card_id, "status": "active", "reason": ""}
    return _cards[card_id]


def get_card_status(card_id: str) -> dict[str, Any]:
    """Read-only lookup of a card's current status."""
    check_system_up("card_system")
    return copy.deepcopy(_get_or_create_card(card_id))


def block_card(card_id: str, reason: str) -> dict[str, Any]:
    """Block a card; skips gracefully if the card is already blocked."""
    check_system_up("card_system")
    card = _get_or_create_card(card_id)
    before = copy.deepcopy(card)
    if card["status"] == "blocked":
        return {
            "system": "card_system",
            "action": "block_card",
            "status": "skipped",
            "already_blocked": True,
            "card_id": card_id,
            "before": before,
            "after": copy.deepcopy(card),
            "note": f"Card {card_id} is already blocked; skipped.",
        }
    card["status"] = "blocked"
    card["reason"] = reason
    return {
        "system": "card_system",
        "action": "block_card",
        "status": "done",
        "already_blocked": False,
        "card_id": card_id,
        "before": before,
        "after": copy.deepcopy(card),
    }


def unblock_card(card_id: str, reason: str) -> dict[str, Any]:
    """Unblock a card; skips gracefully if the card is already active."""
    check_system_up("card_system")
    card = _get_or_create_card(card_id)
    before = copy.deepcopy(card)
    if card["status"] == "active":
        return {
            "system": "card_system",
            "action": "unblock_card",
            "status": "skipped",
            "card_id": card_id,
            "before": before,
            "after": copy.deepcopy(card),
            "note": f"Card {card_id} is already active.",
        }
    card["status"] = "active"
    card["reason"] = reason
    return {
        "system": "card_system",
        "action": "unblock_card",
        "status": "done",
        "card_id": card_id,
        "before": before,
        "after": copy.deepcopy(card),
    }


def order_replacement_card(card_id: str, reason: str) -> dict[str, Any]:
    """Order a replacement card and return its replacement_id."""
    global _rep_seq
    check_system_up("card_system")
    _ensure_init()
    _rep_seq += 1
    rep_id = f"REP-{_rep_seq:04d}"
    record = {
        "replacement_id": rep_id,
        "card_id": card_id,
        "status": "ordered",
        "reason": reason,
    }
    _replacements[rep_id] = record
    return {
        "system": "card_system",
        "action": "order_replacement_card",
        "status": "done",
        "replacement_id": rep_id,
        "card_id": card_id,
        "before": None,
        "after": copy.deepcopy(record),
    }


def cancel_replacement_card(replacement_id: str, reason: str = "Undo action") -> dict[str, Any]:
    """Cancel a previously ordered replacement card (for Undo)."""
    check_system_up("card_system")
    _ensure_init()
    record = _replacements.get(replacement_id)
    if not record:
        raise KeyError(f"Replacement order not found: {replacement_id}")
    before = copy.deepcopy(record)
    record["status"] = "cancelled"
    record["reason"] = reason
    return {
        "system": "card_system",
        "action": "cancel_replacement_card",
        "status": "done",
        "replacement_id": replacement_id,
        "before": before,
        "after": copy.deepcopy(record),
    }


def get_replacement(replacement_id: str) -> dict[str, Any] | None:
    _ensure_init()
    rec = _replacements.get(replacement_id)
    return copy.deepcopy(rec) if rec else None
