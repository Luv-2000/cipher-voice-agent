"""Policy Guard role: checks limits, replacement rules, and senior-approval routing."""

from __future__ import annotations

from typing import Any

# Standard analyst (John) single-transaction refund/dispute execution ceiling in INR.
ANALYST_AMOUNT_LIMIT_INR = 250000.0


def check_policy(
    *,
    alert: dict[str, Any],
    verdict: str,
    approver: str = "John",
    existing_replacements_for_card: int = 0,
) -> dict[str, Any]:
    """Evaluate whether a verdict plan is within analyst policy or needs Sophia."""
    reasons: list[str] = []
    notes: list[str] = []
    amount = float(alert["amount"])

    if verdict == "stolen_card":
        if amount > ANALYST_AMOUNT_LIMIT_INR:
            reasons.append(
                f"Amount INR {amount:,.2f} exceeds analyst limit INR {ANALYST_AMOUNT_LIMIT_INR:,.2f}."
            )
        if existing_replacements_for_card >= 1:
            reasons.append(
                f"Card {alert['card_id']} already has {existing_replacements_for_card} replacement order(s); senior check required."
            )

    if verdict == "false_alarm" and amount > ANALYST_AMOUNT_LIMIT_INR and alert["customer_reply"] == "no_reply":
        reasons.append(
            f"High-value false alarm (INR {amount:,.2f}) with no customer confirmation requires Sophia's sign-off."
        )

    requires_sophia = bool(reasons)
    allowed = (not requires_sophia) or (approver == "Sophia")

    if requires_sophia and approver != "Sophia":
        notes.append("Out of policy for analyst John; route to Sophia (pending_approval).")
    elif requires_sophia and approver == "Sophia":
        notes.append("Out-of-policy exception approved by senior Sophia.")
    else:
        notes.append("Within standard analyst policy.")

    return {
        "allowed": allowed,
        "requires_sophia_approval": requires_sophia,
        "reasons": reasons,
        "policy_notes": notes,
        "approver": approver,
        "limit_inr": ANALYST_AMOUNT_LIMIT_INR,
    }
