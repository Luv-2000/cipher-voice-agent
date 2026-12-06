"""Investigator role (read-only): gathers alert context and suggests a verdict."""

from __future__ import annotations

from typing import Any

from cipher.data_loader import (
    get_alert,
    get_alert_queue,
    get_card_history_24h,
    get_other_open_alerts,
)
from cipher.speech import spoken_card, spoken_country, spoken_inr
from cipher.systems import card_system, case_system, customer_messaging
from cipher.systems.base import SystemDownError

_RULE_WORDS = {
    "HIGH_AMOUNT": "High amount",
    "COUNTRY_CHANGE": "Country change",
    "HIGH_RISK_MERCHANT": "High-risk merchant",
    "VELOCITY": "Velocity",
}

_VERDICT_WORDS = {
    "stolen_card": "stolen card",
    "risky_but_genuine": "risky but genuine",
    "false_alarm": "false alarm",
}


def get_top_alerts(limit: int = 5) -> dict[str, Any]:
    """Read-only: return top open alerts in fixed priority queue order."""
    queue = get_alert_queue(status="open")
    capped = queue[: max(1, min(limit, 100))]
    return {
        "total_open": len(queue),
        "alerts": [
            {
                "alert_id": a["alert_id"],
                "card_id": a["card_id"],
                "amount": a["amount"],
                "currency": a["currency"],
                "merchant_category": a["merchant_category"],
                "country": a["country"],
                "rules_fired": a["rules_fired"],
                "customer_reply": a["customer_reply"],
            }
            for a in capped
        ],
    }


def _suggest_verdict(alert: dict[str, Any], other_open_count: int) -> tuple[str, str]:
    reply = alert["customer_reply"]
    rules = set(alert["rules_fired"])

    if reply == "confirmed":
        if len(rules) >= 3 or ("HIGH_RISK_MERCHANT" in rules and "COUNTRY_CHANGE" in rules):
            return (
                "risky_but_genuine",
                "Customer confirmed, but multiple high-risk rules fired; suggest watchlist escalation.",
            )
        return ("false_alarm", "Customer confirmed the transaction; suggest false_alarm.")

    if reply == "denied":
        return ("stolen_card", "Customer denied the transaction; suggest stolen_card containment.")

    if len(rules) >= 3 or ("HIGH_AMOUNT" in rules and "HIGH_RISK_MERCHANT" in rules) or "VELOCITY" in rules:
        return (
            "stolen_card",
            f"{len(rules)} high-risk rules fired and {other_open_count} other open alert(s) exist; suggest stolen_card.",
        )

    return ("risky_but_genuine", "Elevated risk without customer denial; suggest risky_but_genuine escalation.")


def investigate_alert(alert_id: str) -> dict[str, Any]:
    """Read-only: inspect alert, 24h card history, other open alerts, and customer reply."""
    alert = get_alert(alert_id)
    if not alert:
        return {"error": f"Alert '{alert_id}' not found."}

    card_id = alert["card_id"]
    history_24h = get_card_history_24h(card_id)
    other_open = get_other_open_alerts(card_id, exclude_alert_id=alert_id)
    countries_24h = sorted({tx["country"] for tx in history_24h})

    # Read customer reply & card/case state gracefully even if a system is down
    try:
        reply_info = customer_messaging.read_customer_reply(alert_id)
        customer_reply = reply_info["customer_reply"]
        customer_unreachable = reply_info["unreachable"]
    except SystemDownError:
        customer_reply = alert["customer_reply"]
        customer_unreachable = False

    try:
        card_status = card_system.get_card_status(card_id)["status"]
    except SystemDownError:
        card_status = "unknown (card_system down)"

    existing_case = case_system.find_open_case_for_card(card_id)
    suggested_verdict, suggestion_reason = _suggest_verdict(alert, len(other_open))

    s_card = spoken_card(card_id)
    s_amount = spoken_inr(alert["amount"])
    s_country = spoken_country(alert["country"])
    alert_num = alert["alert_id"].split("-")[-1].lstrip("0") or "0"
    rules_words = ", ".join(_RULE_WORDS.get(r, r.replace("_", " ").capitalize()) for r in alert["rules_fired"])
    countries_words = ", ".join(spoken_country(c) for c in countries_24h)
    verdict_words = _VERDICT_WORDS.get(suggested_verdict, suggested_verdict.replace("_", " "))

    spoken_summary = (
        f"Alert {alert_num} on {s_card} for {s_amount} at "
        f"{alert['merchant_category']} in {s_country}. "
        f"Rules: {rules_words}. "
        f"Last 24h: {len(history_24h)} payments across {countries_words}, "
        f"{len(other_open)} other open alert(s). "
        f"Customer reply (evidence only): {customer_reply}"
        f"{' (customer unreachable)' if customer_unreachable else ''}, "
        f"my suggestion is {verdict_words}."
    )

    return {
        "alert": alert,
        "card_id": card_id,
        "amount": alert["amount"],
        "spoken_card": s_card,
        "spoken_amount": s_amount,
        "spoken_country": s_country,
        "card_status": card_status,
        "existing_open_case_id": existing_case["case_id"] if existing_case else None,
        "history_24h_count": len(history_24h),
        "history_24h_countries": countries_24h,
        "history_24h_recent": history_24h[:6],
        "other_open_alerts_count": len(other_open),
        "other_open_alert_ids": [a["alert_id"] for a in other_open],
        "customer_reply": customer_reply,
        "customer_unreachable": customer_unreachable,
        "suggested_verdict": suggested_verdict,
        "suggestion_reason": suggestion_reason,
        "spoken_summary": spoken_summary,
        "note": "Read-only investigation complete. Cipher never declares fraud; analyst decides.",
    }
