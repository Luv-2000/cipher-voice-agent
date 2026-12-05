"""Tests for all five simulated systems and failure-injection switches."""

from __future__ import annotations

import pytest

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
def _clean_state() -> None:
    reset_all_systems()


def test_card_system_block_unblock_and_replacement() -> None:
    res = card_system.block_card("CARD-10001", "Stolen card")
    assert res["status"] == "done"
    assert card_system.get_card_status("CARD-10001")["status"] == "blocked"

    # Exception #1: already blocked -> skipped gracefully
    dup = card_system.block_card("CARD-10001", "Repeat block")
    assert dup["status"] == "skipped"
    assert dup["already_blocked"] is True

    # Pre-seeded blocked card CARD-10003
    pre = card_system.block_card("CARD-10003", "Test")
    assert pre["status"] == "skipped"

    rep = card_system.order_replacement_card("CARD-10001", "Stolen card")
    assert rep["status"] == "done"
    rep_id = rep["replacement_id"]
    assert card_system.get_replacement(rep_id)["status"] == "ordered"

    cancel = card_system.cancel_replacement_card(rep_id, "Undo")
    assert cancel["after"]["status"] == "cancelled"

    unblk = card_system.unblock_card("CARD-10001", "Undo")
    assert unblk["after"]["status"] == "active"


def test_disputes_and_ledger_cycle() -> None:
    dsp = disputes_ledger.file_dispute("ALT-0001", "CARD-10001", 240000.0, "Unauthorized gambling")
    assert dsp["status"] == "done"
    dsp_id = dsp["dispute_id"]
    assert disputes_ledger.get_dispute(dsp_id)["status"] == "filed"

    rfd = disputes_ledger.issue_temporary_refund("CARD-10001", "ALT-0001", 240000.0, "Provisional credit")
    assert rfd["status"] == "done"
    rfd_id = rfd["refund_id"]
    assert disputes_ledger.get_refund(rfd_id)["status"] == "issued"

    rev = disputes_ledger.reverse_refund(rfd_id, "Undo refund")
    assert rev["after"]["status"] == "reversed"

    can = disputes_ledger.cancel_dispute(dsp_id, "Undo dispute")
    assert can["after"]["status"] == "cancelled"


def test_customer_messaging_sms_and_unreachable() -> None:
    ok = customer_messaging.send_sms("CARD-10001", "Card blocked.", alert_id="ALT-0001")
    assert ok["status"] == "done"
    assert ok["delivered"] is True
    assert len(customer_messaging.get_sent_messages("CARD-10001")) == 1

    # Exception #3: unreachable card CARD-10005
    unreach = customer_messaging.send_sms("CARD-10005", "Please confirm", alert_id="ALT-0029")
    assert unreach["status"] == "unreachable"
    assert unreach["delivered"] is False

    reply = customer_messaging.read_customer_reply("ALT-0001")
    assert reply["customer_reply"] == "no_reply"
    assert reply["evidence_only"] is True


def test_case_system_open_link_assign_note_and_watchlist() -> None:
    created = case_system.open_case("CARD-10001", "ALT-0001", "Suspected stolen card", assigned_to="Sophia")
    assert created["status"] == "done"
    assert created["linked_existing"] is False
    cid = created["case_id"]

    # Exception #2: CARD-10004 already has CASE-0001 open -> link, no duplicate
    linked = case_system.open_case("CARD-10004", "ALT-0028", "Second alert on same card")
    assert linked["status"] == "linked_existing"
    assert linked["linked_existing"] is True
    assert linked["case_id"] == "CASE-0001"

    case_system.assign_case(cid, "John")
    case_system.add_case_note(cid, "Verified 24h logs.")
    case_system.link_existing_case(cid, "ALT-0065")
    wl = case_system.add_to_watchlist("CARD-10002", "Risky but genuine")
    assert wl["after"]["status"] == "watchlisted"
    assert "CARD-10002" in case_system.get_watchlist()

    case_system.remove_from_watchlist("CARD-10002")
    assert "CARD-10002" not in case_system.get_watchlist()

    closed = case_system.close_case(cid, "Resolved")
    assert closed["after"]["status"] == "closed"


def test_audit_log_is_append_only_and_immutable() -> None:
    e1 = audit_log.append_entry(
        who="John",
        why="stolen_card",
        system="card_system",
        action="block_card",
        before={"status": "active"},
        after={"status": "blocked"},
        transcript_snippet="Theek hai, stolen card. Confirm.",
        confirmation_id="CONF-001",
        approver="John",
        idempotency_key="IDEM-001",
        card_id="CARD-10001",
        alert_id="ALT-0001",
    )
    assert e1["entry_id"] == "AUD-0001"

    # Mutating returned copy must not alter stored log
    entries = audit_log.get_entries()
    entries[0]["who"] = "TAMPERED"
    entries.clear()

    fresh = audit_log.get_entries()
    assert len(fresh) == 1
    assert fresh[0]["who"] == "John"


@pytest.mark.parametrize(
    ("system_name", "call"),
    [
        ("card_system", lambda: card_system.block_card("CARD-10001", "test")),
        ("disputes_ledger", lambda: disputes_ledger.file_dispute("ALT-0001", "CARD-10001", 100.0, "test")),
        ("customer_messaging", lambda: customer_messaging.send_sms("CARD-10001", "hi")),
        ("case_system", lambda: case_system.open_case("CARD-10001", "ALT-0001", "test")),
        (
            "audit_log",
            lambda: audit_log.append_entry(
                who="John", why="t", system="card_system", action="a", before=None, after={}
            ),
        ),
    ],
)
def test_failure_injection_for_every_system(system_name: str, call) -> None:
    base.set_system_down(system_name, True)
    assert base.get_system_health()[system_name] is False

    with pytest.raises(base.SystemDownError) as exc:
        call()
    assert exc.value.system_name == system_name

    base.set_system_down(system_name, False)
    assert base.get_system_health()[system_name] is True
    call()
