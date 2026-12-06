"""Executor role: plan proposal, code-enforced confirmation gating, execution, manual queue, and undo."""

from __future__ import annotations

import copy
import time
from typing import Any

from cipher.data_loader import close_alert, get_alert, reopen_alert
from cipher.roles.case_summary import write_case_summary
from cipher.roles.policy_guard import check_policy
from cipher.speech import spoken_card, spoken_inr
from cipher.systems import (
    audit_log,
    card_system,
    case_system,
    customer_messaging,
    disputes_ledger,
)
from cipher.systems.base import SystemDownError

VALID_VERDICTS = ("stolen_card", "risky_but_genuine", "false_alarm")
MAX_RETRIES = 2

_plans: dict[str, dict[str, Any]] = {}
_executed_idempotency_keys: set[str] = set()
_plan_order: list[str] = []
_pending_approvals: dict[str, dict[str, Any]] = {}  # case_id -> approval metadata
_manual_queue: list[dict[str, Any]] = []
_replacement_counts_by_card: dict[str, int] = {}
_plan_seq = 0
_manual_seq = 0
_live_user_turn_seq = 0
_last_live_user_transcript = ""

_NEGATIVE_WORDS = (
    "nahi",
    "no ",
    "cancel",
    "stop",
    "mat ",
    "change",
    "undo",
    "reject",
    "नहीं",
    "नही",
    "नाही",
    "रद्द",
    "रुको",
    "बदलो",
)


def record_live_user_turn(transcript: str = "") -> int:
    """Advance live turn counter when an analyst speaks or sends a message in run_live."""
    global _live_user_turn_seq, _last_live_user_transcript
    _live_user_turn_seq += 1
    _last_live_user_transcript = transcript.strip() if transcript else ""
    return _live_user_turn_seq


def update_live_user_transcript(transcript: str) -> None:
    """Update latest live transcript text without double-advancing the turn counter."""
    global _last_live_user_transcript
    if transcript:
        _last_live_user_transcript = transcript.strip()


def mark_readback_delivered(confirmation_id: str) -> None:
    """Mark that Cipher finished speaking/delivering the plan read-back to the analyst."""
    global _last_live_user_transcript
    plan = _plans.get(confirmation_id)
    if plan:
        plan["readback_delivered"] = True
    _last_live_user_transcript = ""


def reset_executor() -> None:
    """Clear in-memory plans, idempotency keys, pending approvals, and manual queue."""
    global _plan_seq, _manual_seq, _live_user_turn_seq, _last_live_user_transcript
    _plans.clear()
    _executed_idempotency_keys.clear()
    _plan_order.clear()
    _pending_approvals.clear()
    _manual_queue.clear()
    _replacement_counts_by_card.clear()
    _plan_seq = 0
    _manual_seq = 0
    _live_user_turn_seq = 0
    _last_live_user_transcript = ""


def _build_steps(verdict: str, alert: dict[str, Any], assignee: str, reason: str) -> list[dict[str, str]]:
    card_id = alert["card_id"]
    alert_id = alert["alert_id"]
    amount = float(alert["amount"])

    if verdict == "stolen_card":
        return [
            {"step": "block_card", "system": "card_system", "label": f"Block {card_id}"},
            {"step": "file_dispute", "system": "disputes_ledger", "label": f"File dispute for INR {amount:,.2f}"},
            {"step": "issue_temporary_refund", "system": "disputes_ledger", "label": f"Temporary refund INR {amount:,.2f}"},
            {"step": "order_replacement_card", "system": "card_system", "label": f"Order replacement for {card_id}"},
            {"step": "send_sms", "system": "customer_messaging", "label": f"Inform customer on {card_id}"},
            {"step": "open_case", "system": "case_system", "label": f"Open/link case for {assignee} with summary"},
            {"step": "close_alert", "system": "alerts", "label": f"Mark {alert_id} contained"},
        ]

    if verdict == "risky_but_genuine":
        return [
            {"step": "add_to_watchlist", "system": "case_system", "label": f"Add {card_id} to watchlist"},
            {"step": "open_case", "system": "case_system", "label": f"Escalate case to {assignee} with summary"},
            {"step": "add_case_note", "system": "case_system", "label": f"Add note: {reason or 'Risky but genuine'}"},
            {"step": "close_alert", "system": "alerts", "label": f"Mark {alert_id} escalated"},
        ]

    if verdict == "false_alarm":
        return [
            {"step": "close_alert", "system": "alerts", "label": f"Close {alert_id}: {reason or 'False alarm'}"},
            {"step": "unblock_card", "system": "card_system", "label": f"Unblock {card_id} if blocked"},
            {"step": "send_sms", "system": "customer_messaging", "label": f"Inform customer on {card_id}"},
        ]

    raise ValueError(f"Invalid verdict '{verdict}'. Must be one of {VALID_VERDICTS}.")


def _format_read_back(plan: dict[str, Any], updated: bool = False) -> str:
    prefix = "Updated read-back" if updated else "Read-back"
    step_labels = ", ".join(s["label"] for s in plan["steps"])
    msg = f"{prefix} for {plan['card_id']}, amount {plan['echo_amount']}, verdict {plan['verdict']}: {step_labels}. "
    if plan["requires_sophia_approval"]:
        msg += "Policy notice: this exceeds analyst limits and will route to Sophia for approval. "
    return msg + f"Say 'confirm' to proceed (confirmation ID {plan['confirmation_id']})."


def _step_spoken_phrase(step_name: str, assignee: str) -> str:
    phrases = {
        "block_card": "block the card",
        "file_dispute": "file a dispute",
        "issue_temporary_refund": "give a temporary refund",
        "order_replacement_card": "order a replacement",
        "send_sms": "inform the customer",
        "open_case": f"open a case for {assignee}",
        "add_to_watchlist": "add the card to the watchlist",
        "add_case_note": "add a note",
        "close_alert": "close the alert",
        "unblock_card": "unblock the card",
    }
    return phrases.get(step_name, step_name.replace("_", " "))


def _format_spoken_read_back(plan: dict[str, Any]) -> str:
    s_card = plan["spoken_card"]
    s_amount = plan["spoken_amount"]
    step_phrases = [_step_spoken_phrase(s["step"], plan["assignee"]) for s in plan["steps"]]
    if len(step_phrases) > 1:
        actions = ", ".join(step_phrases[:-1]) + " and " + step_phrases[-1]
    elif step_phrases:
        actions = step_phrases[0]
    else:
        actions = "take no action"
    notice = ", which requires Sophia's approval" if plan["requires_sophia_approval"] else ""
    return f"For {s_card}, {s_amount}, I'll {actions}{notice}. Shall I go ahead?"


def _apply_policy_and_steps(plan: dict[str, Any], alert: dict[str, Any], updated: bool = False) -> None:
    policy = check_policy(
        alert=alert,
        verdict=plan["verdict"],
        approver="John",
        existing_replacements_for_card=_replacement_counts_by_card.get(plan["card_id"], 0),
    )
    steps = _build_steps(plan["verdict"], alert, plan["assignee"], plan["reason"])
    plan["policy"] = policy
    plan["requires_sophia_approval"] = policy["requires_sophia_approval"]
    plan["steps"] = [{**s, "status": "pending", "duration_ms": 0.0, "detail": "", "result": None} for s in steps]
    plan["spoken_card"] = spoken_card(plan["card_id"])
    plan["spoken_amount"] = spoken_inr(plan["amount"])
    plan["read_back_text"] = _format_read_back(plan, updated=updated)
    plan["spoken_read_back"] = _format_spoken_read_back(plan)


def _plan_summary_response(plan: dict[str, Any], status: str) -> dict[str, Any]:
    return {
        "confirmation_id": plan["confirmation_id"],
        "idempotency_key": plan["idempotency_key"],
        "alert_id": plan["alert_id"],
        "card_id": plan["card_id"],
        "amount": plan["amount"],
        "echo_card_id": plan["echo_card_id"],
        "echo_amount": plan["echo_amount"],
        "spoken_card": plan["spoken_card"],
        "spoken_amount": plan["spoken_amount"],
        "verdict": plan["verdict"],
        "assignee": plan["assignee"],
        "steps": copy.deepcopy(plan["steps"]),
        "requires_sophia_approval": plan["requires_sophia_approval"],
        "policy_reasons": plan["policy"]["reasons"],
        "read_back_text": plan["read_back_text"],
        "spoken_read_back": plan["spoken_read_back"],
        "status": status,
    }


def propose_plan(
    alert_id: str,
    verdict: str,
    assignee: str = "Sophia",
    reason: str = "",
    transcript_snippet: str = "",
    tool_context: Any = None,
) -> dict[str, Any]:
    """Build a plan and return confirmation_id + read-back text without changing any state."""
    global _plan_seq
    if verdict not in VALID_VERDICTS:
        return {"error": f"Unknown verdict '{verdict}'. Choose one of {VALID_VERDICTS}."}
    alert = get_alert(alert_id)
    if not alert:
        return {"error": f"Alert '{alert_id}' not found."}

    _plan_seq += 1
    conf_id = f"CONF-{_plan_seq:04d}"
    amount = float(alert["amount"])
    proposed_session = getattr(tool_context, "session", None) if tool_context else None

    # Replace any existing unconfirmed pending plan rather than stacking pending actions.
    for existing_cid in _plan_order:
        existing = _plans.get(existing_cid)
        if (
            existing
            and not existing["executed"]
            and not existing.get("cancelled")
            and existing["status"] in ("proposed", "updated")
        ):
            existing["cancelled"] = True
            existing["confirmed"] = False
            existing["status"] = "replaced"
            existing["cancelled_reason"] = f"Replaced by {conf_id}"

    plan: dict[str, Any] = {
        "confirmation_id": conf_id,
        "idempotency_key": f"IDEM-{conf_id}",
        "alert_id": alert_id,
        "card_id": alert["card_id"],
        "amount": amount,
        "echo_card_id": alert["card_id"],
        "echo_amount": f"INR {amount:,.2f}",
        "verdict": verdict,
        "assignee": assignee,
        "reason": reason or verdict,
        "transcript_snippet": transcript_snippet,
        "steps": [],
        "policy": {},
        "requires_sophia_approval": False,
        "confirmed": False,
        "confirmed_by": None,
        "executed": False,
        "undone": False,
        "cancelled": False,
        "cancelled_reason": "",
        "status": "proposed",
        "proposed_invocation_id": getattr(tool_context, "invocation_id", None) if tool_context else None,
        "proposed_event_count": len(getattr(proposed_session, "events", None) or []),
        "proposed_user_turn_seq": _live_user_turn_seq,
        "readback_delivered": False,
        "completed_steps": [],
        "created_case_id": None,
        "read_back_text": "",
    }
    _apply_policy_and_steps(plan, alert, updated=False)
    _plans[conf_id] = plan
    _plan_order.append(conf_id)

    ctx_state = getattr(tool_context, "state", None) if tool_context else None
    if isinstance(ctx_state, dict):
        ctx_state["pending_confirmation_id"] = conf_id
        ctx_state["pending_action"] = {
            "confirmation_id": conf_id,
            "alert_id": alert_id,
            "card_id": alert["card_id"],
            "verdict": verdict,
        }

    return _plan_summary_response(plan, "proposed")


def cancel_pending_action(
    reason: str = "",
    tool_context: Any = None,
) -> dict[str, Any]:
    """Clear any pending unconfirmed plan from session state without writing to backend systems."""
    clean_reason = (reason or "").strip() or "Cancelled by analyst"
    cancelled_ids: list[str] = []
    last_cancelled: dict[str, Any] | None = None

    for cid in _plan_order:
        plan = _plans.get(cid)
        if (
            plan
            and not plan["executed"]
            and not plan.get("cancelled")
            and plan["status"] in ("proposed", "updated")
        ):
            plan["cancelled"] = True
            plan["confirmed"] = False
            plan["status"] = "cancelled"
            plan["cancelled_reason"] = clean_reason
            cancelled_ids.append(cid)
            last_cancelled = plan

    ctx_state = getattr(tool_context, "state", None) if tool_context else None
    if isinstance(ctx_state, dict):
        ctx_state.pop("pending_confirmation_id", None)
        ctx_state.pop("pending_action", None)

    if last_cancelled is not None:
        return {
            "status": "cancelled",
            "cancelled": True,
            "confirmation_id": last_cancelled["confirmation_id"],
            "cancelled_ids": cancelled_ids,
            "alert_id": last_cancelled["alert_id"],
            "card_id": last_cancelled["card_id"],
            "reason": clean_reason,
            "message": "Pending action cancelled. No changes were written.",
        }

    return {
        "status": "cancelled",
        "cancelled": False,
        "confirmation_id": None,
        "cancelled_ids": [],
        "reason": clean_reason,
        "message": "No pending action to cancel.",
    }


def update_proposed_plan(
    confirmation_id: str,
    assignee: str | None = None,
    verdict: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Modify an unexecuted proposed plan (for mid-plan voice corrections)."""
    plan = _plans.get(confirmation_id)
    if not plan:
        return {"error": f"Unknown confirmation_id '{confirmation_id}'."}
    if plan.get("cancelled") or plan["status"] in ("cancelled", "replaced"):
        return {"error": f"Plan {confirmation_id} has been {plan['status']} and cannot be edited."}
    if plan["executed"]:
        return {"error": f"Plan {confirmation_id} has already executed and cannot be edited."}
    if verdict:
        if verdict not in VALID_VERDICTS:
            return {"error": f"Invalid verdict '{verdict}'."}
        plan["verdict"] = verdict
    if assignee:
        plan["assignee"] = assignee
    if reason:
        plan["reason"] = reason

    alert = get_alert(plan["alert_id"])
    assert alert is not None
    _apply_policy_and_steps(plan, alert, updated=True)
    return _plan_summary_response(plan, "updated")


def confirm_plan(
    confirmation_id: str,
    transcript_snippet: str = "confirm",
    confirmed_by: str = "John",
) -> dict[str, Any]:
    """Explicitly confirm a proposed plan (code gate before execute_plan)."""
    plan = _plans.get(confirmation_id)
    if not plan:
        return {"error": f"Unknown confirmation_id '{confirmation_id}'."}
    if plan.get("cancelled") or plan["status"] in ("cancelled", "replaced"):
        return {
            "error": f"Plan {confirmation_id} was {plan['status']} and cannot be confirmed.",
            "status": plan["status"],
        }
    plan["confirmed"] = True
    plan["confirmed_by"] = confirmed_by
    if transcript_snippet:
        plan["transcript_snippet"] = transcript_snippet
    return {
        "confirmation_id": confirmation_id,
        "confirmed": True,
        "confirmed_by": confirmed_by,
    }


def _check_adk_turn_confirmation(plan: dict[str, Any], tool_context: Any) -> tuple[bool, str]:
    """Verify in code that an ADK live/async session did not self-confirm in the same turn."""
    current_inv = getattr(tool_context, "invocation_id", None)
    session = getattr(tool_context, "session", None)
    events = getattr(session, "events", None) or []

    if current_inv and current_inv == plan.get("proposed_invocation_id"):
        # In run_async each turn has a distinct invocation_id; in run_live one invocation_id
        # spans the live session, so require a subsequent user turn/event after propose_plan.
        proposed_idx = int(plan.get("proposed_event_count", 0))
        new_user_event = any(
            getattr(ev, "author", None) == "user" for ev in events[proposed_idx:]
        )
        new_live_turn = _live_user_turn_seq > int(plan.get("proposed_user_turn_seq", 0))
        if not (new_user_event or new_live_turn):
            return False, "Refused: execute_plan cannot run in the same turn as propose_plan without analyst confirmation."

    latest_user_text = ""
    for ev in reversed(events):
        if getattr(ev, "author", None) == "user":
            content = getattr(ev, "content", None)
            parts = getattr(content, "parts", None) or []
            texts = [getattr(p, "text", "") or "" for p in parts]
            latest_user_text = " ".join(texts).strip().lower()
            break
    if not latest_user_text and _last_live_user_transcript:
        latest_user_text = _last_live_user_transcript.lower()

    if latest_user_text and any(neg in latest_user_text for neg in _NEGATIVE_WORDS):
        return False, f"Refused: latest analyst utterance ('{latest_user_text}') did not confirm."

    return True, "Confirmed in subsequent ADK user turn."


def _run_step_with_retries(fn, *args, **kwargs) -> dict[str, Any]:
    last_exc: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            return fn(*args, **kwargs)
        except SystemDownError as exc:
            last_exc = exc
            if attempt < MAX_RETRIES:
                time.sleep(0.01)
    assert last_exc is not None
    raise last_exc


def _audit_plan_event(
    plan: dict[str, Any],
    *,
    who: str,
    why: str,
    system: str,
    action: str,
    before: Any,
    after: Any,
    transcript_snippet: str,
    approver: str,
    idempotency_key: str | None = None,
) -> dict[str, Any] | None:
    try:
        return audit_log.append_entry(
            who=who,
            why=why,
            system=system,
            action=action,
            before=before,
            after=after,
            transcript_snippet=transcript_snippet,
            confirmation_id=plan["confirmation_id"],
            approver=approver,
            idempotency_key=idempotency_key or plan["idempotency_key"],
            card_id=plan["card_id"],
            alert_id=plan["alert_id"],
        )
    except SystemDownError:
        return None


def _enqueue_manual(plan: dict[str, Any], remaining_steps: list[dict[str, Any]], failed_system: str, error_msg: str) -> dict[str, Any]:
    global _manual_seq
    _manual_seq += 1
    item = {
        "manual_id": f"MAN-{_manual_seq:04d}",
        "confirmation_id": plan["confirmation_id"],
        "alert_id": plan["alert_id"],
        "card_id": plan["card_id"],
        "verdict": plan["verdict"],
        "failed_system": failed_system,
        "error": error_msg,
        "remaining_steps": [s["step"] for s in remaining_steps],
        "status": "pending_manual",
    }
    _manual_queue.append(item)
    return item


def _route_out_of_policy(plan: dict[str, Any], policy: dict[str, Any], snippet: str) -> dict[str, Any]:
    cid = plan["confirmation_id"]
    summary = write_case_summary(plan["alert_id"])
    try:
        case_res = case_system.open_case(
            card_id=plan["card_id"],
            alert_id=plan["alert_id"],
            summary=summary,
            assigned_to="Sophia",
            status="pending_approval",
        )
    except SystemDownError as exc:
        manual = _enqueue_manual(plan, plan["steps"], exc.system_name, str(exc))
        return {
            "status": "partial_manual_queue",
            "confirmation_id": cid,
            "manual_item": manual,
            "message": "Out-of-policy escalation failed because case_system is down; queued manually.",
        }

    case_id = case_res["case_id"]
    plan["status"] = "pending_approval"
    plan["created_case_id"] = case_id
    _pending_approvals[case_id] = {
        "case_id": case_id,
        "confirmation_id": cid,
        "alert_id": plan["alert_id"],
        "card_id": plan["card_id"],
        "amount": plan["amount"],
        "verdict": plan["verdict"],
        "reasons": policy["reasons"],
        "summary": summary,
        "status": "pending_approval",
    }
    _audit_plan_event(
        plan,
        who="John",
        why=f"out_of_policy:{plan['verdict']}",
        system="case_system",
        action="route_pending_approval",
        before=case_res.get("before"),
        after=case_res.get("after"),
        transcript_snippet=snippet,
        approver="pending:Sophia",
    )
    return {
        "status": "pending_approval",
        "confirmation_id": cid,
        "case_id": case_id,
        "requires_sophia_approval": True,
        "reasons": policy["reasons"],
        "summary": summary,
        "message": f"Out of policy ({'; '.join(policy['reasons'])}). Routed to Sophia as {case_id} (pending_approval).",
    }

def _execute_step(
    plan: dict[str, Any],
    step: dict[str, Any],
    case_summary_text: str | None,
    unreachable_flagged: bool,
) -> tuple[dict[str, Any], str | None, bool]:
    step_name = step["step"]
    card_id, alert_id = plan["card_id"], plan["alert_id"]
    amount = float(plan["amount"])
    verdict, assignee, reason = plan["verdict"], plan["assignee"], plan["reason"]

    if step_name == "block_card":
        res = _run_step_with_retries(card_system.block_card, card_id, f"{verdict}: {alert_id}")
    elif step_name == "unblock_card":
        res = _run_step_with_retries(card_system.unblock_card, card_id, f"{verdict}: {reason}")
    elif step_name == "file_dispute":
        res = _run_step_with_retries(disputes_ledger.file_dispute, alert_id, card_id, amount, f"{verdict}: {reason}")
    elif step_name == "issue_temporary_refund":
        res = _run_step_with_retries(disputes_ledger.issue_temporary_refund, card_id, alert_id, amount, f"{verdict}: {reason}")
    elif step_name == "order_replacement_card":
        res = _run_step_with_retries(card_system.order_replacement_card, card_id, f"{verdict}: {alert_id}")
        _replacement_counts_by_card[card_id] = _replacement_counts_by_card.get(card_id, 0) + 1
    elif step_name == "send_sms":
        msg = (
            f"Cipher Bank Alert: Your card {card_id} was blocked for INR {amount:,.2f}. Replacement ordered."
            if verdict == "stolen_card"
            else f"Cipher Bank Alert: Transaction of INR {amount:,.2f} on {card_id} marked cleared."
        )
        res = _run_step_with_retries(customer_messaging.send_sms, card_id, msg, alert_id=alert_id)
        unreachable_flagged = unreachable_flagged or (res.get("status") == "unreachable")
    elif step_name == "open_case":
        if case_summary_text is None:
            case_summary_text = write_case_summary(alert_id)
        res = _run_step_with_retries(case_system.open_case, card_id, alert_id, case_summary_text, assigned_to=assignee, status="open")
        plan["created_case_id"] = res["case_id"]
    elif step_name == "add_case_note":
        target_case = plan.get("created_case_id")
        if target_case:
            note_text = f"[{alert_id}] {reason}" + (" | Customer unreachable." if unreachable_flagged else "")
            res = _run_step_with_retries(case_system.add_case_note, target_case, note_text)
        else:
            res = {"system": "case_system", "action": "add_case_note", "status": "skipped", "before": None, "after": None}
    elif step_name == "add_to_watchlist":
        res = _run_step_with_retries(case_system.add_to_watchlist, card_id, f"{verdict}: {reason}")
    elif step_name == "close_alert":
        from cipher.data_loader import set_alert_status

        target_status = "closed" if verdict == "false_alarm" else ("contained" if verdict == "stolen_card" else "escalated")
        res = set_alert_status(alert_id, target_status, f"{verdict}: {reason}")
        res.update({"system": "alerts", "action": "close_alert", "status": "done"})
    else:
        res = {"system": step["system"], "action": step_name, "status": "skipped", "before": None, "after": None}

    return res, case_summary_text, unreachable_flagged


def _halt_to_manual(
    plan: dict[str, Any],
    idx: int,
    failed_system: str,
    detail: str,
    who: str,
    snippet: str,
    approver: str,
    include_current: bool,
) -> dict[str, Any]:
    step = plan["steps"][idx]
    step["status"] = "failed"
    remaining = plan["steps"][idx:] if include_current else plan["steps"][idx + 1 :]
    for rem in (remaining[1:] if include_current else remaining):
        rem["status"] = "queued_manual"
    manual = _enqueue_manual(plan, remaining, failed_system, detail)
    if include_current:
        _audit_plan_event(
            plan,
            who=who,
            why=f"system_down:{failed_system}",
            system=failed_system,
            action=step["step"],
            before=None,
            after={"manual_id": manual["manual_id"], "error": detail},
            transcript_snippet=snippet,
            approver=approver,
        )
    plan["status"] = "partial_manual_queue"
    return {
        "status": "partial_manual_queue",
        "confirmation_id": plan["confirmation_id"],
        "failed_system": failed_system,
        "manual_item": manual,
        "steps": copy.deepcopy(plan["steps"]),
        "message": f"{failed_system} is down. Stopped cleanly; remaining steps added to manual queue ({manual['manual_id']}).",
    }




def execute_plan(
    confirmation_id: str,
    transcript_snippet: str = "",
    approver: str = "John",
    tool_context: Any = None,
) -> dict[str, Any]:
    """Execute a proposed plan ONLY if confirmed and within policy (or approved by Sophia)."""
    plan = _plans.get(confirmation_id)
    if not plan:
        return {"status": "error", "error": f"Unknown confirmation_id '{confirmation_id}'."}

    if plan.get("cancelled") or plan["status"] in ("cancelled", "replaced"):
        return {
            "status": "refused_cancelled",
            "error": f"Plan {confirmation_id} was {plan['status']} and cannot be executed.",
            "confirmation_id": confirmation_id,
            "message": f"Refused: plan {confirmation_id} was {plan['status']}.",
        }

    idem_key = plan["idempotency_key"]
    if plan["executed"] or idem_key in _executed_idempotency_keys:
        return {
            "status": "duplicate_blocked",
            "confirmation_id": confirmation_id,
            "idempotency_key": idem_key,
            "message": f"Plan {confirmation_id} already executed (idempotency key {idem_key} blocked duplicate).",
        }

    # Code-enforced confirmation check
    if not plan["confirmed"]:
        if tool_context is not None:
            ok, msg = _check_adk_turn_confirmation(plan, tool_context)
            if not ok:
                return {"status": "refused_unconfirmed", "confirmation_id": confirmation_id, "message": msg}
            plan["confirmed"] = True
            plan["confirmed_by"] = approver
        else:
            return {
                "status": "refused_unconfirmed",
                "confirmation_id": confirmation_id,
                "message": "Refused: plan has not been confirmed by the analyst.",
            }

    snippet = transcript_snippet or plan.get("transcript_snippet") or "confirm"
    alert = get_alert(plan["alert_id"])
    assert alert is not None

    # Policy guard enforcement
    policy = check_policy(
        alert=alert,
        verdict=plan["verdict"],
        approver=approver,
        existing_replacements_for_card=_replacement_counts_by_card.get(plan["card_id"], 0),
    )
    if not policy["allowed"]:
        ctx_state = getattr(tool_context, "state", None) if tool_context else None
        if isinstance(ctx_state, dict):
            ctx_state.pop("pending_confirmation_id", None)
            ctx_state.pop("pending_action", None)
        return _route_out_of_policy(plan, policy, snippet)

    ctx_state = getattr(tool_context, "state", None) if tool_context else None
    if isinstance(ctx_state, dict):
        ctx_state.pop("pending_confirmation_id", None)
        ctx_state.pop("pending_action", None)

    # Mark idempotency key consumed before running side effects
    _executed_idempotency_keys.add(idem_key)
    plan["executed"] = True
    plan["status"] = "executing"

    card_id = plan["card_id"]
    alert_id = plan["alert_id"]
    amount = float(plan["amount"])
    verdict = plan["verdict"]
    assignee = plan["assignee"]
    reason = plan["reason"]
    who = approver if approver == "Sophia" else "John"

    case_summary_text: str | None = None
    unreachable_flagged = False

    for idx, step in enumerate(plan["steps"]):
        t0 = time.perf_counter()
        try:
            res, case_summary_text, unreachable_flagged = _execute_step(plan, step, case_summary_text, unreachable_flagged)
        except SystemDownError as exc:
            step["duration_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            step["detail"] = str(exc)
            return _halt_to_manual(plan, idx, exc.system_name, str(exc), who, snippet, approver, include_current=True)

        step["duration_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        step_status = res.get("status", "done")
        step["status"] = step_status if step_status in ("skipped", "unreachable") else "done"
        step["detail"] = res.get("note", "")
        step["result"] = copy.deepcopy(res)
        plan["completed_steps"].append({"step": step["step"], "system": step["system"], "result": copy.deepcopy(res)})

        audit_entry = _audit_plan_event(
            plan,
            who=who,
            why=f"{verdict}:{reason}",
            system=step["system"],
            action=step["step"],
            before=res.get("before"),
            after=res.get("after"),
            transcript_snippet=snippet,
            approver=approver,
        )
        if audit_entry is None:
            return _halt_to_manual(plan, idx, "audit_log", "audit_log is down", who, snippet, approver, include_current=False)

    if unreachable_flagged:
        try:
            if plan.get("created_case_id"):
                case_system.add_case_note(
                    plan["created_case_id"],
                    f"EXCEPTION: Customer unreachable on {card_id}; flagged for follow-up.",
                )
            else:
                esc = case_system.open_case(
                    card_id,
                    alert_id,
                    f"Customer unreachable while notifying {verdict} on {card_id}.",
                    assigned_to="Sophia",
                    status="open",
                )
                plan["created_case_id"] = esc["case_id"]
        except SystemDownError:
            pass

    ctx_state = getattr(tool_context, "state", None) if tool_context else None
    if isinstance(ctx_state, dict):
        ctx_state.pop("pending_confirmation_id", None)
        ctx_state.pop("pending_action", None)

    plan["status"] = "done"
    return {
        "status": "done",
        "confirmation_id": confirmation_id,
        "idempotency_key": idem_key,
        "alert_id": alert_id,
        "card_id": card_id,
        "verdict": verdict,
        "approver": approver,
        "customer_unreachable_escalated": unreachable_flagged,
        "case_id": plan.get("created_case_id"),
        "steps": copy.deepcopy(plan["steps"]),
        "message": f"Executed {verdict} for {card_id} ({alert_id}).",
    }


def undo_plan(
    confirmation_id: str | None = None,
    transcript_snippet: str = "undo",
    who: str = "John",
) -> dict[str, Any]:
    """Reverse all completed reversible steps of an executed plan and audit-log each reversal."""
    if confirmation_id is None:
        for cid in reversed(_plan_order):
            p = _plans[cid]
            if p["executed"] and not p["undone"]:
                confirmation_id = cid
                break
    if not confirmation_id or confirmation_id not in _plans:
        return {"status": "error", "error": "No executed plan found to undo."}

    plan = _plans[confirmation_id]
    if not plan["executed"]:
        return {"status": "error", "error": f"Plan {confirmation_id} has not been executed."}
    if plan["undone"]:
        return {"status": "already_undone", "confirmation_id": confirmation_id}

    reversed_actions: list[dict[str, Any]] = []
    for item in reversed(plan["completed_steps"]):
        step_name = item["step"]
        res = item["result"]
        if res.get("status") == "skipped":
            continue

        undo_res: dict[str, Any] | None = None
        undo_action = f"undo_{step_name}"
        try:
            if step_name == "block_card":
                undo_res = card_system.unblock_card(plan["card_id"], f"Undo {confirmation_id}")
            elif step_name == "unblock_card":
                undo_res = card_system.block_card(plan["card_id"], f"Undo {confirmation_id}")
            elif step_name == "order_replacement_card" and res.get("replacement_id"):
                undo_res = card_system.cancel_replacement_card(res["replacement_id"], f"Undo {confirmation_id}")
                _replacement_counts_by_card[plan["card_id"]] = max(
                    0, _replacement_counts_by_card.get(plan["card_id"], 1) - 1
                )
            elif step_name == "file_dispute" and res.get("dispute_id"):
                undo_res = disputes_ledger.cancel_dispute(res["dispute_id"], f"Undo {confirmation_id}")
            elif step_name == "issue_temporary_refund" and res.get("refund_id"):
                undo_res = disputes_ledger.reverse_refund(res["refund_id"], f"Undo {confirmation_id}")
            elif step_name == "open_case" and res.get("case_id") and not res.get("linked_existing"):
                undo_res = case_system.close_case(res["case_id"], f"Undo {confirmation_id}")
            elif step_name == "add_to_watchlist":
                undo_res = case_system.remove_from_watchlist(plan["card_id"], f"Undo {confirmation_id}")
            elif step_name == "close_alert":
                undo_res = reopen_alert(plan["alert_id"])
                undo_res["system"] = "alerts"
                undo_res["action"] = "reopen_alert"
            elif step_name == "send_sms":
                undo_res = {
                    "system": "customer_messaging",
                    "action": "sms_non_reversible_note",
                    "status": "noted",
                    "before": res.get("after"),
                    "after": {"note": "Customer already informed; logged undo notice."},
                }
        except SystemDownError as exc:
            return {
                "status": "partial_undo_error",
                "confirmation_id": confirmation_id,
                "error": str(exc),
                "reversed": reversed_actions,
            }

        if undo_res:
            reversed_actions.append({"step": step_name, "undo_action": undo_action, "result": undo_res})
            _audit_plan_event(
                plan,
                who=who,
                why=f"undo:{confirmation_id}",
                system=undo_res.get("system", item["system"]),
                action=undo_action,
                before=undo_res.get("before"),
                after=undo_res.get("after"),
                transcript_snippet=transcript_snippet,
                approver=who,
                idempotency_key=f"UNDO-{plan['idempotency_key']}-{step_name}",
            )

    plan["undone"] = True
    plan["status"] = "undone"
    return {
        "status": "undone",
        "confirmation_id": confirmation_id,
        "card_id": plan["card_id"],
        "alert_id": plan["alert_id"],
        "reversed_count": len(reversed_actions),
        "reversed": reversed_actions,
    }


def list_pending_approvals() -> list[dict[str, Any]]:
    return [copy.deepcopy(v) for v in _pending_approvals.values() if v["status"] == "pending_approval"]


def sophia_decide(case_id: str, decision: str, note: str = "") -> dict[str, Any]:
    """Senior analyst Sophia approves or rejects a pending_approval case."""
    approval = _pending_approvals.get(case_id)
    if not approval:
        return {"status": "error", "error": f"No pending approval found for {case_id}."}
    if approval["status"] != "pending_approval":
        return {"status": "error", "error": f"Case {case_id} already decided ({approval['status']})."}

    decision_norm = decision.strip().lower()
    if decision_norm == "approve":
        approval["status"] = "approved"
        case_system.set_case_status(case_id, "open", f"Approved by Sophia. {note}".strip())
        return execute_plan(
            approval["confirmation_id"],
            transcript_snippet=f"Sophia approved {case_id}",
            approver="Sophia",
        )

    if decision_norm == "reject":
        approval["status"] = "rejected"
        case_res = case_system.set_case_status(case_id, "rejected", f"Rejected by Sophia. {note}".strip())
        plan = _plans.get(approval["confirmation_id"])
        if plan:
            _audit_plan_event(
                plan,
                who="Sophia",
                why=f"sophia_rejected:{case_id}",
                system="case_system",
                action="reject_pending_approval",
                before=case_res.get("before"),
                after=case_res.get("after"),
                transcript_snippet=f"Sophia rejected {case_id}",
                approver="Sophia",
                idempotency_key=f"REJECT-{case_id}",
            )
        return {
            "status": "rejected",
            "case_id": case_id,
            "approver": "Sophia",
            "message": f"Case {case_id} rejected by Sophia.",
        }

    return {"status": "error", "error": f"Invalid decision '{decision}'. Use 'approve' or 'reject'."}


def get_manual_queue() -> list[dict[str, Any]]:
    return copy.deepcopy(_manual_queue)


def get_plan(confirmation_id: str) -> dict[str, Any] | None:
    p = _plans.get(confirmation_id)
    return copy.deepcopy(p) if p else None


def get_pending_plan() -> dict[str, Any] | None:
    if not _plan_order:
        return None
    plan = _plans[_plan_order[-1]]
    if (
        not plan["executed"]
        and not plan.get("cancelled")
        and plan["status"] in ("proposed", "updated")
    ):
        return copy.deepcopy(plan)
    return None


def get_latest_plan() -> dict[str, Any] | None:
    if not _plan_order:
        return None
    plan = _plans[_plan_order[-1]]
    if plan.get("cancelled") or plan["status"] in ("cancelled", "replaced"):
        return None
    return copy.deepcopy(plan)
