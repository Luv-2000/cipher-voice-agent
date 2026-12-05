"""Simulated Case System: open, assign, add note, link existing case, watchlist."""

from __future__ import annotations

import copy
from typing import Any

from cipher.data_loader import get_initial_state
from cipher.systems.base import check_system_up

_cases: dict[str, dict[str, Any]] = {}
_watchlist: dict[str, dict[str, Any]] = {}
_case_seq = 0
_initialized = False


def reset() -> None:
    """Reset cases and watchlist from data/initial_state.json."""
    global _cases, _watchlist, _case_seq, _initialized
    _cases = {}
    _watchlist = {}
    _case_seq = 0
    for c in get_initial_state().get("existing_open_cases", []):
        case_copy = copy.deepcopy(c)
        _cases[case_copy["case_id"]] = case_copy
        # Advance sequence counter past seeded CASE-0001 etc.
        if case_copy["case_id"].startswith("CASE-"):
            try:
                _case_seq = max(_case_seq, int(case_copy["case_id"].split("-")[1]))
            except (IndexError, ValueError):
                pass
    _initialized = True


def _ensure_init() -> None:
    if not _initialized:
        reset()


def find_open_case_for_card(card_id: str) -> dict[str, Any] | None:
    _ensure_init()
    for case in _cases.values():
        if case["card_id"] == card_id and case["status"] in ("open", "pending_approval"):
            return copy.deepcopy(case)
    return None


def open_case(
    card_id: str,
    alert_id: str,
    summary: str,
    assigned_to: str = "Sophia",
    status: str = "open",
) -> dict[str, Any]:
    """Open a case, or link to an existing open case for the same card (no duplicates)."""
    global _case_seq
    check_system_up("case_system")
    _ensure_init()

    # Exception #2: if a case is already open on this card, link instead of duplicating.
    for existing in _cases.values():
        if existing["card_id"] == card_id and existing["status"] in ("open", "pending_approval"):
            before = copy.deepcopy(existing)
            if alert_id not in existing["linked_alerts"]:
                existing["linked_alerts"].append(alert_id)
            if summary:
                existing["notes"].append(f"[{alert_id}] {summary}")
            if status == "pending_approval":
                existing["status"] = "pending_approval"
            return {
                "system": "case_system",
                "action": "open_case",
                "status": "linked_existing",
                "linked_existing": True,
                "case_id": existing["case_id"],
                "before": before,
                "after": copy.deepcopy(existing),
                "note": f"Linked {alert_id} to existing case {existing['case_id']} (no duplicate).",
            }

    _case_seq += 1
    case_id = f"CASE-{_case_seq:04d}"
    record = {
        "case_id": case_id,
        "card_id": card_id,
        "linked_alerts": [alert_id],
        "summary": summary,
        "assigned_to": assigned_to,
        "status": status,
        "notes": [],
    }
    _cases[case_id] = record
    return {
        "system": "case_system",
        "action": "open_case",
        "status": "done",
        "linked_existing": False,
        "case_id": case_id,
        "before": None,
        "after": copy.deepcopy(record),
    }


def assign_case(case_id: str, assignee: str) -> dict[str, Any]:
    check_system_up("case_system")
    _ensure_init()
    case = _cases.get(case_id)
    if not case:
        raise KeyError(f"Case not found: {case_id}")
    before = copy.deepcopy(case)
    case["assigned_to"] = assignee
    return {
        "system": "case_system",
        "action": "assign_case",
        "status": "done",
        "case_id": case_id,
        "before": before,
        "after": copy.deepcopy(case),
    }


def add_case_note(case_id: str, note: str) -> dict[str, Any]:
    check_system_up("case_system")
    _ensure_init()
    case = _cases.get(case_id)
    if not case:
        raise KeyError(f"Case not found: {case_id}")
    before = copy.deepcopy(case)
    case["notes"].append(note)
    return {
        "system": "case_system",
        "action": "add_case_note",
        "status": "done",
        "case_id": case_id,
        "before": before,
        "after": copy.deepcopy(case),
    }


def link_existing_case(case_id: str, alert_id: str) -> dict[str, Any]:
    check_system_up("case_system")
    _ensure_init()
    case = _cases.get(case_id)
    if not case:
        raise KeyError(f"Case not found: {case_id}")
    before = copy.deepcopy(case)
    if alert_id not in case["linked_alerts"]:
        case["linked_alerts"].append(alert_id)
    return {
        "system": "case_system",
        "action": "link_existing_case",
        "status": "done",
        "case_id": case_id,
        "before": before,
        "after": copy.deepcopy(case),
    }


def add_to_watchlist(card_id: str, reason: str) -> dict[str, Any]:
    check_system_up("case_system")
    _ensure_init()
    before = copy.deepcopy(_watchlist.get(card_id))
    record = {"card_id": card_id, "status": "watchlisted", "reason": reason}
    _watchlist[card_id] = record
    return {
        "system": "case_system",
        "action": "add_to_watchlist",
        "status": "done",
        "card_id": card_id,
        "before": before,
        "after": copy.deepcopy(record),
    }


def remove_from_watchlist(card_id: str, reason: str = "Undo action") -> dict[str, Any]:
    check_system_up("case_system")
    _ensure_init()
    before = copy.deepcopy(_watchlist.pop(card_id, None))
    return {
        "system": "case_system",
        "action": "remove_from_watchlist",
        "status": "done" if before else "skipped",
        "card_id": card_id,
        "before": before,
        "after": None,
        "reason": reason,
    }


def close_case(case_id: str, reason: str = "Closed") -> dict[str, Any]:
    """Close a case (used for resolution and Undo)."""
    check_system_up("case_system")
    _ensure_init()
    case = _cases.get(case_id)
    if not case:
        raise KeyError(f"Case not found: {case_id}")
    before = copy.deepcopy(case)
    case["status"] = "closed"
    case["notes"].append(f"Closed: {reason}")
    return {
        "system": "case_system",
        "action": "close_case",
        "status": "done",
        "case_id": case_id,
        "before": before,
        "after": copy.deepcopy(case),
    }


def set_case_status(case_id: str, status: str, note: str = "") -> dict[str, Any]:
    check_system_up("case_system")
    _ensure_init()
    case = _cases.get(case_id)
    if not case:
        raise KeyError(f"Case not found: {case_id}")
    before = copy.deepcopy(case)
    case["status"] = status
    if note:
        case["notes"].append(note)
    return {
        "system": "case_system",
        "action": "set_case_status",
        "status": "done",
        "case_id": case_id,
        "before": before,
        "after": copy.deepcopy(case),
    }


def list_cases(status: str | None = None, card_id: str | None = None) -> list[dict[str, Any]]:
    _ensure_init()
    result = []
    for case in _cases.values():
        if status and case["status"] != status:
            continue
        if card_id and case["card_id"] != card_id:
            continue
        result.append(copy.deepcopy(case))
    return result


def get_watchlist() -> dict[str, dict[str, Any]]:
    _ensure_init()
    return copy.deepcopy(_watchlist)
