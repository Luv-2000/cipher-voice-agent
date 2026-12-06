"""ADK function tools grouped cleanly into Investigator, Policy Guard, and Executor."""

from __future__ import annotations

from typing import Any

from google.adk.tools import ToolContext

from cipher.data_loader import get_alert
from cipher.roles import executor, investigator, policy_guard
from cipher.speech import spoken_card
from cipher.systems import audit_log


# --- Investigator (read-only) ---

def tool_get_top_alerts(
    limit: int = 5,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Get the top open alerts in the active demo queue order."""
    res = investigator.get_top_alerts(limit=limit)
    ctx_state = getattr(tool_context, "state", None) if tool_context else None
    if isinstance(ctx_state, dict):
        ui_id = ctx_state.get("ui_selected_alert_id")
        if ui_id:
            alert = get_alert(ui_id)
            if alert and alert.get("status") == "open":
                res["selected_alert_id_in_ui"] = ui_id
    return res


def tool_investigate_alert(alert_id: str) -> dict[str, Any]:
    """Investigate an alert (read-only): returns alert, 24h card history, other open alerts, customer reply, and suggested verdict."""
    return investigator.investigate_alert(alert_id=alert_id)


def tool_get_audit_log(limit: int = 5, card_id: str = "") -> dict[str, Any]:
    """Read-only: return the last N audit log entries (optionally filtered by card_id) plus a short spoken summary."""
    n = max(1, min(int(limit), 50))
    all_entries = audit_log.get_entries(card_id=card_id or None)
    recent = all_entries[-n:]
    entries = [
        {
            "entry_id": e["entry_id"],
            "when": e["when"],
            "who": e["who"],
            "approver": e["approver"],
            "system": e["system"],
            "action": e["action"],
            "card_id": e["card_id"],
            "why": e["why"],
        }
        for e in recent
    ]
    if not entries:
        spoken_summary = (
            f"No actions have been recorded yet for {spoken_card(card_id)}."
            if card_id
            else "No actions have been recorded in the audit log yet."
        )
    else:
        parts = []
        for e in entries:
            action_words = str(e["action"]).replace("_", " ")
            card_part = f" on {spoken_card(e['card_id'])}" if e["card_id"] else ""
            parts.append(f"{e['who']} did {action_words}{card_part}")
        spoken_summary = f"Last {len(entries)} actions: " + "; ".join(parts) + "."
    return {
        "total_count": len(all_entries),
        "count": len(entries),
        "entries": entries,
        "spoken_summary": spoken_summary,
    }


# --- Policy Guard (read-only check) ---

def tool_check_policy_for_alert(alert_id: str, verdict: str) -> dict[str, Any]:
    """Check whether a verdict for an alert is within analyst policy limits or needs Sophia's approval."""
    alert = get_alert(alert_id)
    if not alert:
        return {"error": f"Alert '{alert_id}' not found."}
    return policy_guard.check_policy(alert=alert, verdict=verdict, approver="John")


# --- Executor (propose, update, gated execute, undo, queues) ---

def tool_propose_plan(
    alert_id: str,
    verdict: str,
    tool_context: ToolContext,
    assignee: str = "Sophia",
    reason: str = "",
) -> dict[str, Any]:
    """Propose an action plan for verdict ('stolen_card', 'risky_but_genuine', or 'false_alarm'). Changes nothing; returns confirmation_id and read-back text."""
    return executor.propose_plan(
        alert_id=alert_id,
        verdict=verdict,
        assignee=assignee,
        reason=reason,
        tool_context=tool_context,
    )


def tool_update_proposed_plan(
    confirmation_id: str,
    assignee: str = "",
    verdict: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """Update an unexecuted proposed plan (for analyst corrections like changing assignee or verdict) before confirmation."""
    return executor.update_proposed_plan(
        confirmation_id=confirmation_id,
        assignee=assignee or None,
        verdict=verdict or None,
        reason=reason or None,
    )


def cancel_pending_action(
    reason: str = "",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Call this when the analyst declines, changes their mind, says wait, or asks to investigate or do something else instead of confirming a proposed change."""
    return executor.cancel_pending_action(
        reason=reason,
        tool_context=tool_context,
    )


def tool_execute_plan(
    confirmation_id: str,
    tool_context: ToolContext,
    transcript_snippet: str = "",
) -> dict[str, Any]:
    """Execute a proposed plan ONLY AFTER the analyst explicitly said 'confirm' in a new turn."""
    return executor.execute_plan(
        confirmation_id=confirmation_id,
        transcript_snippet=transcript_snippet,
        approver="John",
        tool_context=tool_context,
    )


def tool_undo_last_action(
    transcript_snippet: str = "undo",
    confirmation_id: str = "",
) -> dict[str, Any]:
    """Undo all completed reversible steps for the last executed plan (or specific confirmation_id)."""
    return executor.undo_plan(
        confirmation_id=confirmation_id or None,
        transcript_snippet=transcript_snippet,
        who="John",
    )


def tool_list_pending_approvals() -> dict[str, Any]:
    """List out-of-policy cases waiting for senior analyst Sophia's approval."""
    items = executor.list_pending_approvals()
    return {"count": len(items), "pending_approvals": items}


def tool_get_manual_queue() -> dict[str, Any]:
    """List remaining workflow steps queued for manual handling due to simulated system outages."""
    items = executor.get_manual_queue()
    return {"count": len(items), "manual_queue": items}


INVESTIGATOR_TOOLS = [tool_get_top_alerts, tool_investigate_alert, tool_get_audit_log]
POLICY_GUARD_TOOLS = [tool_check_policy_for_alert]
EXECUTOR_TOOLS = [
    tool_propose_plan,
    tool_update_proposed_plan,
    cancel_pending_action,
    tool_execute_plan,
    tool_undo_last_action,
    tool_list_pending_approvals,
    tool_get_manual_queue,
]

ALL_CIPHER_TOOLS = INVESTIGATOR_TOOLS + POLICY_GUARD_TOOLS + EXECUTOR_TOOLS
