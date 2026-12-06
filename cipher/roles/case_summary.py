"""Case summary generator using Gemini text model with deterministic template fallback."""

from __future__ import annotations

import os
from typing import Any

from cipher.data_loader import get_alert, get_card_history_24h, get_other_open_alerts

DEFAULT_SUMMARY_MODEL = "gemini-3.5-flash-lite"


def _template_summary(
    alert: dict[str, Any],
    history: list[dict[str, Any]],
    other_alerts: list[dict[str, Any]],
) -> str:
    rules = ", ".join(alert["rules_fired"])
    countries = sorted({tx["country"] for tx in history}) or [alert["country"]]
    return (
        f"Card {alert['card_id']} flagged for INR {alert['amount']:,.2f} at "
        f"{alert['merchant_category']} ({alert['country']}) by rules: {rules}. "
        f"24h activity: {len(history)} transactions across {', '.join(countries)}; "
        f"{len(other_alerts)} other open alert(s) on this card. "
        f"Customer reply (evidence only): {alert['customer_reply']}."
    )


def write_case_summary_with_meta(alert_id: str) -> dict[str, Any]:
    """Generate a short Sophia case summary using Gemini API, falling back to template."""
    alert = get_alert(alert_id)
    if not alert:
        raise KeyError(f"Alert not found: {alert_id}")

    history = get_card_history_24h(alert["card_id"])
    other_alerts = get_other_open_alerts(alert["card_id"], exclude_alert_id=alert_id)
    fallback = _template_summary(alert, history, other_alerts)

    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key or api_key == "PASTE_KEY_HERE":
        return {"summary": fallback, "source": "template", "model": "none"}

    model = os.getenv("CIPHER_SUMMARY_MODEL", DEFAULT_SUMMARY_MODEL)
    countries = sorted({tx["country"] for tx in history})
    prompt = (
        "You are assisting a senior bank fraud analyst (Sophia). "
        "Using ONLY the synthetic facts below, write a clear 3-line case summary. "
        "Do not invent facts and do not declare fraud as confirmed.\n"
        f"- Alert ID: {alert['alert_id']} | Card: {alert['card_id']}\n"
        f"- Amount: INR {alert['amount']:,.2f} | Category: {alert['merchant_category']} | Country: {alert['country']}\n"
        f"- Rules fired: {', '.join(alert['rules_fired'])}\n"
        f"- 24h transactions: {len(history)} across countries {countries}\n"
        f"- Other open alerts on card: {len(other_alerts)}\n"
        f"- Customer reply (evidence only): {alert['customer_reply']}\n"
    )

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=220,
                http_options=types.HttpOptions(timeout=15000),
            ),
        )
        text = (resp.text or "").strip()
        if text:
            return {"summary": text, "source": "gemini", "model": model}
    except Exception:
        pass

    return {"summary": fallback, "source": "template", "model": model}


def write_case_summary(alert_id: str) -> str:
    """Return a short case summary string for Sophia (Gemini text model + template fallback)."""
    return write_case_summary_with_meta(alert_id)["summary"]
