"""Simulated backend systems and shared reset helper."""

from __future__ import annotations

from cipher.data_loader import reload_data
from cipher.systems import audit_log, base, card_system, case_system, customer_messaging, disputes_ledger


def reset_all_systems() -> None:
    """Reload seed data and reset all 5 simulated systems + failure switches."""
    reload_data()
    base.reset_failures()
    card_system.reset()
    disputes_ledger.reset()
    customer_messaging.reset()
    case_system.reset()
    audit_log.reset()


__all__ = [
    "audit_log",
    "base",
    "card_system",
    "case_system",
    "customer_messaging",
    "disputes_ledger",
    "reset_all_systems",
]
