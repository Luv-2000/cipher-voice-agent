"""Stage 2 tests: Investigator, Policy Guard, Executor gating, Undo, Exceptions, Sophia approval, and ADK agent."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agents.cipher_agent import root_agent
from cipher.data_loader import get_alert
from cipher.roles import executor, investigator
from cipher.roles.case_summary import write_case_summary_with_meta
from cipher.systems import (
    audit_log,
    base,
    card_system,
    case_system,
    customer_messaging,
    disputes_ledger,
    reset_all_systems,
)


@pytest.fixture(autouse=True)
def _clean() -> None:
    reset_all_systems()
    executor.reset_executor()


def _find_alert_for_card(card_id: str) -> str:
    for a in investigator.get_top_alerts(limit=100)["alerts"]:
        if a["card_id"] == card_id:
            return a["alert_id"]
    raise AssertionError(f"No open alert found for {card_id}")


def test_investigator_is_read_only_and_returns_context() -> None:
    top = investigator.get_top_alerts(limit=5)
    assert top["total_open"] == 100
    first = top["alerts"][0]
    assert first["card_id"] == "CARD-10001"

    inv = investigator.investigate_alert(first["alert_id"])
    assert inv["history_24h_count"] >= 6
    assert inv["other_open_alerts_count"] >= 2
    assert inv["customer_reply"] == "no_reply"
    assert inv["suggested_verdict"] == "stolen_card"
    assert audit_log.get_entries() == []


def test_propose_changes_nothing_and_execute_refuses_unconfirmed() -> None:
    plan = executor.propose_plan("ALT-0001", "stolen_card", reason="Confirmed fraud by analyst")
    assert plan["status"] == "proposed"
    assert plan["echo_card_id"] == "CARD-10001"
    assert audit_log.get_entries() == []
    assert card_system.get_card_status("CARD-10001")["status"] == "active"

    # Refused without confirmation
    refused = executor.execute_plan(plan["confirmation_id"])
    assert refused["status"] == "refused_unconfirmed"
    assert card_system.get_card_status("CARD-10001")["status"] == "active"

    # Also refused inside ADK if called in the same invocation turn as propose_plan
    fake_ctx = SimpleNamespace(invocation_id="inv-1", session=None)
    p2 = executor.propose_plan("ALT-0001", "stolen_card", tool_context=fake_ctx)
    refused_same_turn = executor.execute_plan(p2["confirmation_id"], tool_context=fake_ctx)
    assert refused_same_turn["status"] == "refused_unconfirmed"


def test_stolen_card_verdict_idempotency_and_audit_fields() -> None:
    plan = executor.propose_plan("ALT-0001", "stolen_card", reason="Gambling SG unauthorized")
    cid = plan["confirmation_id"]
    executor.confirm_plan(cid, transcript_snippet="Theek hai, stolen card. Confirm.", confirmed_by="John")

    res = executor.execute_plan(cid)
    assert res["status"] == "done"
    assert card_system.get_card_status("CARD-10001")["status"] == "blocked"
    assert get_alert("ALT-0001")["status"] == "contained"
    assert len(customer_messaging.get_sent_messages("CARD-10001")) == 1
    assert len(case_system.list_cases(card_id="CARD-10001")) == 1

    # Repeated confirm / execute must be blocked by idempotency key
    dup = executor.execute_plan(cid)
    assert dup["status"] == "duplicate_blocked"

    entries = audit_log.get_entries(confirmation_id=cid)
    assert len(entries) == 7
    for e in entries:
        assert e["who"] == "John"
        assert e["when"]
        assert e["why"]
        assert e["confirmation_id"] == cid
        assert e["approver"] == "John"
        assert e["transcript_snippet"] == "Theek hai, stolen card. Confirm."


def test_risky_but_genuine_and_false_alarm_verdicts() -> None:
    # Risky but genuine: watchlist + Sophia case + note; NO block, NO replacement, NO refund
    p1 = executor.propose_plan("ALT-0001", "risky_but_genuine", reason="Customer travelling")
    executor.confirm_plan(p1["confirmation_id"], transcript_snippet="confirm")
    r1 = executor.execute_plan(p1["confirmation_id"])
    assert r1["status"] == "done"
    assert "CARD-10001" in case_system.get_watchlist()
    assert card_system.get_card_status("CARD-10001")["status"] == "active"
    assert get_alert("ALT-0001")["status"] == "escalated"

    # False alarm on pre-blocked CARD-10003: closes alert, unblocks card, sends SMS
    alt3 = _find_alert_for_card("CARD-10003")
    p2 = executor.propose_plan(alt3, "false_alarm", reason="Customer confirmed")
    executor.confirm_plan(p2["confirmation_id"], transcript_snippet="confirm")
    r2 = executor.execute_plan(p2["confirmation_id"])
    assert r2["status"] == "done"
    assert get_alert(alt3)["status"] == "closed"
    assert card_system.get_card_status("CARD-10003")["status"] == "active"
    assert len(customer_messaging.get_sent_messages("CARD-10003")) == 1


def test_mid_plan_correction_and_undo_stolen_card() -> None:
    plan = executor.propose_plan("ALT-0001", "stolen_card", assignee="John", reason="Initial")
    cid = plan["confirmation_id"]
    upd = executor.update_proposed_plan(cid, assignee="Sophia")
    assert upd["assignee"] == "Sophia"

    executor.confirm_plan(cid, transcript_snippet="nahi Sophia ko assign karo, confirm")
    res = executor.execute_plan(cid)
    assert res["status"] == "done"
    cases = case_system.list_cases(card_id="CARD-10001")
    assert cases[0]["assigned_to"] == "Sophia"

    # Undo reverses completed reversible steps
    undone = executor.undo_plan(cid, transcript_snippet="undo")
    assert undone["status"] == "undone"
    assert card_system.get_card_status("CARD-10001")["status"] == "active"
    assert get_alert("ALT-0001")["status"] == "open"
    assert case_system.list_cases(card_id="CARD-10001")[0]["status"] == "closed"

    # Reverse entries are logged in audit_log
    undo_entries = [e for e in audit_log.get_entries(confirmation_id=cid) if e["action"].startswith("undo_")]
    assert len(undo_entries) >= 5


def test_exceptions_already_blocked_open_case_unreachable_and_system_down() -> None:
    # 1. Card already blocked (CARD-10003) -> block_card skipped, plan completes
    alt3 = _find_alert_for_card("CARD-10003")
    p_blk = executor.propose_plan(alt3, "stolen_card")
    executor.confirm_plan(p_blk["confirmation_id"])
    r_blk = executor.execute_plan(p_blk["confirmation_id"])
    assert r_blk["status"] == "done"
    assert r_blk["steps"][0]["status"] == "skipped"

    # 2. Case already open (CARD-10004) -> links existing CASE-0001, no duplicate
    alt4 = _find_alert_for_card("CARD-10004")
    p_case = executor.propose_plan(alt4, "risky_but_genuine")
    executor.confirm_plan(p_case["confirmation_id"])
    r_case = executor.execute_plan(p_case["confirmation_id"])
    assert r_case["status"] == "done"
    assert r_case["case_id"] == "CASE-0001"
    assert len(case_system.list_cases(card_id="CARD-10004")) == 1

    # 3. Customer unreachable (CARD-10005) -> flagged and escalated
    alt5 = _find_alert_for_card("CARD-10005")
    p_un = executor.propose_plan(alt5, "false_alarm", reason="Rule threshold edge")
    executor.confirm_plan(p_un["confirmation_id"])
    r_un = executor.execute_plan(p_un["confirmation_id"])
    assert r_un["status"] == "done"
    assert r_un["customer_unreachable_escalated"] is True
    assert len(case_system.list_cases(card_id="CARD-10005")) == 1

    # 4. System down -> stops cleanly and puts remaining steps into manual queue
    base.set_system_down("disputes_ledger", True)
    p_down = executor.propose_plan("ALT-0001", "stolen_card")
    executor.confirm_plan(p_down["confirmation_id"])
    r_down = executor.execute_plan(p_down["confirmation_id"])
    assert r_down["status"] == "partial_manual_queue"
    assert r_down["failed_system"] == "disputes_ledger"
    manual = executor.get_manual_queue()
    assert len(manual) == 1
    assert "file_dispute" in manual[0]["remaining_steps"]


def test_over_limit_routes_to_sophia_and_approve_or_reject() -> None:
    alt_over = _find_alert_for_card("CARD-10002")  # INR 4,80,000 (> 2,50,000 limit)
    plan = executor.propose_plan(alt_over, "stolen_card")
    assert plan["requires_sophia_approval"] is True
    executor.confirm_plan(plan["confirmation_id"])

    # John executing routes to pending_approval instead of running
    pending = executor.execute_plan(plan["confirmation_id"])
    assert pending["status"] == "pending_approval"
    assert card_system.get_card_status("CARD-10002")["status"] == "active"
    approvals = executor.list_pending_approvals()
    assert len(approvals) == 1

    # Sophia approves -> executes through same execute_plan gating with approver='Sophia'
    approved = executor.sophia_decide(pending["case_id"], "approve")
    assert approved["status"] == "done"
    assert approved["approver"] == "Sophia"
    assert card_system.get_card_status("CARD-10002")["status"] == "blocked"
    assert any(
        e["approver"] == "Sophia" for e in audit_log.get_entries(confirmation_id=plan["confirmation_id"])
    )

    # Sophia rejects path on another over-limit alert
    reset_all_systems()
    executor.reset_executor()
    p_rej = executor.propose_plan(alt_over, "stolen_card")
    executor.confirm_plan(p_rej["confirmation_id"])
    pend2 = executor.execute_plan(p_rej["confirmation_id"])
    rejected = executor.sophia_decide(pend2["case_id"], "reject", note="Genuine VIP trade")
    assert rejected["status"] == "rejected"
    assert card_system.get_card_status("CARD-10002")["status"] == "active"


def test_case_summary_template_fallback_and_adk_agent_loads() -> None:
    meta = write_case_summary_with_meta("ALT-0001")
    assert "CARD-10001" in meta["summary"]
    assert root_agent.name == "cipher_agent"
    assert len(root_agent.tools) == 11
    tool_names = [t.__name__ for t in root_agent.tools]
    assert "cancel_pending_action" in tool_names
    assert "tool_get_audit_log" in tool_names
    sc = root_agent.generate_content_config.speech_config
    assert sc.language_code == "en-IN"
    assert sc.voice_config.prebuilt_voice_config.voice_name == "Zephyr"
    assert "female voice" in root_agent.instruction
    assert "Indian accent" in root_agent.instruction
    assert "NEVER switch or mix languages mid-reply" in root_agent.instruction
    assert "cancel_pending_action" in root_agent.instruction


def test_cancel_pending_action_clears_state_and_rejects_stale_confirm() -> None:
    from cipher.tools import cancel_pending_action

    fake_ctx = SimpleNamespace(invocation_id="inv-cancel", session=None, state={})
    plan = executor.propose_plan("ALT-0001", "stolen_card", tool_context=fake_ctx)
    cid = plan["confirmation_id"]
    assert fake_ctx.state["pending_confirmation_id"] == cid
    assert executor.get_pending_plan()["confirmation_id"] == cid

    cancelled = cancel_pending_action(reason="no, let me investigate again", tool_context=fake_ctx)
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancelled"] is True
    assert cancelled["confirmation_id"] == cid
    assert "pending_confirmation_id" not in fake_ctx.state
    assert "pending_action" not in fake_ctx.state
    assert executor.get_pending_plan() is None
    assert executor.get_latest_plan() is None
    assert audit_log.get_entries() == []
    assert card_system.get_card_status("CARD-10001")["status"] == "active"

    # Re-investigating works with zero writes
    inv = investigator.investigate_alert("ALT-0001")
    assert inv["alert"]["alert_id"] == "ALT-0001"
    assert audit_log.get_entries() == []

    # Trying to confirm or execute the cancelled plan does nothing
    conf_res = executor.confirm_plan(cid)
    assert "error" in conf_res
    exec_res = executor.execute_plan(cid, tool_context=fake_ctx)
    assert exec_res["status"] == "refused_cancelled"
    assert audit_log.get_entries() == []
    assert card_system.get_card_status("CARD-10001")["status"] == "active"


def test_new_proposal_replaces_stale_pending_action() -> None:
    fake_ctx = SimpleNamespace(invocation_id="inv-replace", session=None, state={})
    plan_a = executor.propose_plan("ALT-0001", "stolen_card", tool_context=fake_ctx)
    cid_a = plan_a["confirmation_id"]

    plan_b = executor.propose_plan("ALT-0001", "false_alarm", reason="Customer verified", tool_context=fake_ctx)
    cid_b = plan_b["confirmation_id"]
    assert cid_b != cid_a

    stored_a = executor.get_plan(cid_a)
    assert stored_a is not None
    assert stored_a["cancelled"] is True
    assert stored_a["status"] == "replaced"

    assert executor.get_pending_plan()["confirmation_id"] == cid_b
    assert fake_ctx.state["pending_confirmation_id"] == cid_b

    # Confirming/executing stale action A is rejected
    assert "error" in executor.confirm_plan(cid_a)
    assert executor.execute_plan(cid_a)["status"] == "refused_cancelled"

    # Confirming action B executes only B
    executor.confirm_plan(cid_b, transcript_snippet="confirm")
    res_b = executor.execute_plan(cid_b)
    assert res_b["status"] == "done"
    assert res_b["verdict"] == "false_alarm"


def test_tool_get_audit_log_returns_last_n_entries_and_summary() -> None:
    from cipher.tools import tool_get_audit_log

    empty = tool_get_audit_log(limit=5)
    assert empty["count"] == 0
    assert empty["entries"] == []
    assert "No actions" in empty["spoken_summary"]

    plan = executor.propose_plan("ALT-0001", "stolen_card", reason="Confirmed fraud")
    executor.confirm_plan(plan["confirmation_id"], transcript_snippet="confirm")
    assert executor.execute_plan(plan["confirmation_id"])["status"] == "done"

    res = tool_get_audit_log(limit=3, card_id="CARD-10001")
    assert res["count"] == 3
    assert res["total_count"] == 7
    assert "spoken_summary" in res and res["spoken_summary"]
    expected_keys = {"entry_id", "when", "who", "approver", "system", "action", "card_id", "why"}
    for entry in res["entries"]:
        assert set(entry.keys()) == expected_keys
        assert entry["card_id"] == "CARD-10001"
