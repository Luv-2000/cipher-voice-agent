"""Simulated Disputes and Ledger System: file/cancel disputes and issue/reverse temporary refunds."""

from __future__ import annotations

import copy
from typing import Any

from cipher.systems.base import check_system_up

_disputes: dict[str, dict[str, Any]] = {}
_refunds: dict[str, dict[str, Any]] = {}
_dispute_seq = 0
_refund_seq = 0


def reset() -> None:
    global _disputes, _refunds, _dispute_seq, _refund_seq
    _disputes = {}
    _refunds = {}
    _dispute_seq = 0
    _refund_seq = 0


def file_dispute(alert_id: str, card_id: str, amount: float, reason: str) -> dict[str, Any]:
    """File a chargeback/dispute in the ledger."""
    global _dispute_seq
    check_system_up("disputes_ledger")
    _dispute_seq += 1
    dispute_id = f"DSP-{_dispute_seq:04d}"
    record = {
        "dispute_id": dispute_id,
        "alert_id": alert_id,
        "card_id": card_id,
        "amount": round(float(amount), 2),
        "status": "filed",
        "reason": reason,
    }
    _disputes[dispute_id] = record
    return {
        "system": "disputes_ledger",
        "action": "file_dispute",
        "status": "done",
        "dispute_id": dispute_id,
        "before": None,
        "after": copy.deepcopy(record),
    }


def cancel_dispute(dispute_id: str, reason: str = "Undo action") -> dict[str, Any]:
    """Cancel a filed dispute (for Undo)."""
    check_system_up("disputes_ledger")
    record = _disputes.get(dispute_id)
    if not record:
        raise KeyError(f"Dispute not found: {dispute_id}")
    before = copy.deepcopy(record)
    record["status"] = "cancelled"
    record["cancel_reason"] = reason
    return {
        "system": "disputes_ledger",
        "action": "cancel_dispute",
        "status": "done",
        "dispute_id": dispute_id,
        "before": before,
        "after": copy.deepcopy(record),
    }


def issue_temporary_refund(card_id: str, alert_id: str, amount: float, reason: str) -> dict[str, Any]:
    """Credit a provisional/temporary refund to the cardholder ledger."""
    global _refund_seq
    check_system_up("disputes_ledger")
    _refund_seq += 1
    refund_id = f"RFD-{_refund_seq:04d}"
    record = {
        "refund_id": refund_id,
        "alert_id": alert_id,
        "card_id": card_id,
        "amount": round(float(amount), 2),
        "status": "issued",
        "reason": reason,
    }
    _refunds[refund_id] = record
    return {
        "system": "disputes_ledger",
        "action": "issue_temporary_refund",
        "status": "done",
        "refund_id": refund_id,
        "before": None,
        "after": copy.deepcopy(record),
    }


def reverse_refund(refund_id: str, reason: str = "Undo action") -> dict[str, Any]:
    """Reverse an issued temporary refund."""
    check_system_up("disputes_ledger")
    record = _refunds.get(refund_id)
    if not record:
        raise KeyError(f"Refund not found: {refund_id}")
    before = copy.deepcopy(record)
    record["status"] = "reversed"
    record["reverse_reason"] = reason
    return {
        "system": "disputes_ledger",
        "action": "reverse_refund",
        "status": "done",
        "refund_id": refund_id,
        "before": before,
        "after": copy.deepcopy(record),
    }


def get_dispute(dispute_id: str) -> dict[str, Any] | None:
    rec = _disputes.get(dispute_id)
    return copy.deepcopy(rec) if rec else None


def get_refund(refund_id: str) -> dict[str, Any] | None:
    rec = _refunds.get(refund_id)
    return copy.deepcopy(rec) if rec else None
