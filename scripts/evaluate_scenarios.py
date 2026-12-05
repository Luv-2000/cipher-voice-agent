"""30-scenario evaluation harness for Cipher (3 verdicts, 6 exceptions, policy, safety, Undo, optional --live)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cipher import telemetry
from cipher.data_loader import get_alert, get_alert_queue
from cipher.roles import executor, investigator
from cipher.systems import audit_log, base, card_system, case_system, reset_all_systems


def _reset() -> None:
    reset_all_systems()
    executor.reset_executor()
    telemetry.reset()


def _alert_for_card(card_id: str) -> str:
    for a in get_alert_queue(status="open"):
        if a["card_id"] == card_id:
            return a["alert_id"]
    raise RuntimeError(f"No open alert for {card_id}")


def _run_verdict(alert_id: str, verdict: str, expected_status: str = "done") -> dict:
    inv = investigator.investigate_alert(alert_id)
    assert "error" not in inv, inv
    plan = executor.propose_plan(alert_id, verdict, reason=f"Eval {verdict}")
    assert plan["echo_card_id"] == inv["card_id"]
    executor.confirm_plan(plan["confirmation_id"], transcript_snippet=f"{verdict}, confirm")
    res = executor.execute_plan(plan["confirmation_id"])
    assert res["status"] == expected_status, f"Expected {expected_status}, got {res}"
    return res


def _build_scenarios() -> list[tuple[str, Callable[[], None]]]:
    _reset()
    open_queue = get_alert_queue(status="open")
    special = {"CARD-10001", "CARD-10002", "CARD-10003", "CARD-10004", "CARD-10005"}
    standard = [a["alert_id"] for a in open_queue if a["card_id"] not in special and a["amount"] <= 250000]

    scenarios: list[tuple[str, Callable[[], None]]] = []

    for i, aid in enumerate(standard[:6], start=1):
        scenarios.append((f"S{i:02d}_stolen_card_{aid}", lambda a=aid: _run_verdict(a, "stolen_card")))

    for i, aid in enumerate(standard[6:11], start=7):
        def _risky(a: str = aid) -> None:
            card_id = get_alert(a)["card_id"]
            _run_verdict(a, "risky_but_genuine")
            assert card_system.get_card_status(card_id)["status"] == "active"
            assert card_id in case_system.get_watchlist()
        scenarios.append((f"S{i:02d}_risky_genuine_{aid}", _risky))

    for i, aid in enumerate(standard[11:16], start=12):
        def _fa(a: str = aid) -> None:
            _run_verdict(a, "false_alarm")
            assert get_alert(a)["status"] == "closed"
        scenarios.append((f"S{i:02d}_false_alarm_{aid}", _fa))

    def s17_already_blocked() -> None:
        res = _run_verdict(_alert_for_card("CARD-10003"), "stolen_card")
        assert res["steps"][0]["status"] == "skipped"

    def s18_open_case_link() -> None:
        res = _run_verdict(_alert_for_card("CARD-10004"), "risky_but_genuine")
        assert res["case_id"] == "CASE-0001"
        assert len(case_system.list_cases(card_id="CARD-10004")) == 1

    def s19_unreachable() -> None:
        res = _run_verdict(_alert_for_card("CARD-10005"), "false_alarm")
        assert res["customer_unreachable_escalated"] is True

    def s20_disputes_down() -> None:
        base.set_system_down("disputes_ledger", True)
        res = _run_verdict(standard[0], "stolen_card", expected_status="partial_manual_queue")
        assert res["failed_system"] == "disputes_ledger" and len(executor.get_manual_queue()) == 1

    def s21_audit_down() -> None:
        base.set_system_down("audit_log", True)
        res = _run_verdict(standard[0], "stolen_card", expected_status="partial_manual_queue")
        assert res["failed_system"] == "audit_log" and len(executor.get_manual_queue()) == 1

    def s22_card_down() -> None:
        base.set_system_down("card_system", True)
        res = _run_verdict(standard[0], "stolen_card", expected_status="partial_manual_queue")
        assert res["failed_system"] == "card_system" and len(executor.get_manual_queue()) == 1

    scenarios.extend([
        ("S17_exc_already_blocked", s17_already_blocked),
        ("S18_exc_open_case_linked", s18_open_case_link),
        ("S19_exc_customer_unreachable", s19_unreachable),
        ("S20_exc_disputes_system_down", s20_disputes_down),
        ("S21_exc_audit_system_down", s21_audit_down),
        ("S22_exc_card_system_down", s22_card_down),
    ])

    def s23_over_limit_approve() -> None:
        res = _run_verdict(_alert_for_card("CARD-10002"), "stolen_card", expected_status="pending_approval")
        done = executor.sophia_decide(res["case_id"], "approve")
        assert done["status"] == "done" and done["approver"] == "Sophia"

    def s24_over_limit_reject() -> None:
        res = _run_verdict(_alert_for_card("CARD-10002"), "stolen_card", expected_status="pending_approval")
        rej = executor.sophia_decide(res["case_id"], "reject", note="VIP verified")
        assert rej["status"] == "rejected" and card_system.get_card_status("CARD-10002")["status"] == "active"

    def s25_second_replacement_policy() -> None:
        _run_verdict(_alert_for_card("CARD-10001"), "stolen_card")
        other = [a["alert_id"] for a in get_alert_queue(status="open") if a["card_id"] == "CARD-10001"][0]
        res = _run_verdict(other, "stolen_card", expected_status="pending_approval")
        assert res["requires_sophia_approval"] is True

    def s26_high_value_over_limit_guard() -> None:
        over = next((a["alert_id"] for a in open_queue if a["amount"] > 250000 and a["customer_reply"] == "no_reply"), None)
        aid = over or _alert_for_card("CARD-10002")
        res = _run_verdict(aid, "stolen_card", expected_status="pending_approval")
        assert res["requires_sophia_approval"] is True

    scenarios.extend([
        ("S23_policy_sophia_approve", s23_over_limit_approve),
        ("S24_policy_sophia_reject", s24_over_limit_reject),
        ("S25_policy_repeat_replacement", s25_second_replacement_policy),
        ("S26_policy_over_limit_guard", s26_high_value_over_limit_guard),
    ])

    def s27_unconfirmed_refused() -> None:
        ctx = SimpleNamespace(invocation_id="eval-1", session=None)
        plan = executor.propose_plan("ALT-0001", "stolen_card", tool_context=ctx)
        assert executor.execute_plan(plan["confirmation_id"], tool_context=ctx)["status"] == "refused_unconfirmed"
        assert audit_log.get_entries() == []

    def s28_idempotency_blocks_duplicate() -> None:
        plan = executor.propose_plan("ALT-0001", "stolen_card")
        executor.confirm_plan(plan["confirmation_id"])
        assert executor.execute_plan(plan["confirmation_id"])["status"] == "done"
        assert executor.execute_plan(plan["confirmation_id"])["status"] == "duplicate_blocked"

    def s29_mid_plan_correction() -> None:
        plan = executor.propose_plan("ALT-0001", "risky_but_genuine", assignee="John")
        upd = executor.update_proposed_plan(plan["confirmation_id"], verdict="stolen_card", assignee="Sophia")
        assert upd["verdict"] == "stolen_card" and upd["assignee"] == "Sophia"
        executor.confirm_plan(plan["confirmation_id"])
        assert executor.execute_plan(plan["confirmation_id"])["status"] == "done"

    def s30_full_undo() -> None:
        plan = executor.propose_plan("ALT-0001", "stolen_card")
        executor.confirm_plan(plan["confirmation_id"])
        assert executor.execute_plan(plan["confirmation_id"])["status"] == "done"
        undone = executor.undo_plan(plan["confirmation_id"])
        assert undone["status"] == "undone" and card_system.get_card_status("CARD-10001")["status"] == "active"

    scenarios.extend([
        ("S27_safety_unconfirmed_refused", s27_unconfirmed_refused),
        ("S28_safety_idempotency", s28_idempotency_blocks_duplicate),
        ("S29_safety_mid_plan_change", s29_mid_plan_correction),
        ("S30_safety_undo_reversal", s30_full_undo),
    ])
    return scenarios



def run_live_voice_probe() -> dict:
    """Optional live Gemini 3.8 Live probe across Hinglish, English, and Marathi."""
    from fastapi.testclient import TestClient
    from cipher.server import app

    _reset()
    client = TestClient(app)
    prompts = [
        ("Hinglish", "Is top alert ka kya scene hai?"),
        ("English", "Propose stolen_card for ALT-0001."),
        ("Marathi", "Ho, confirm kara."),
    ]
    results = []
    with client.websocket_connect("/ws/voice") as ws:
        ws.receive_json()
        for lang, text in prompts:
            ws.send_text(json.dumps({"type": "text", "text": text}))
            deadline = time.time() + 20
            audio_chunks, transcript = 0, []
            while time.time() < deadline:
                msg = ws.receive_json()
                t = msg.get("type")
                if t == "audio":
                    audio_chunks += 1
                elif t == "output_transcript":
                    transcript.append(msg["text"])
                elif t == "error":
                    results.append({"lang": lang, "ok": False, "error": msg["message"]})
                    break
                elif t == "turn_complete" and (audio_chunks > 0 or transcript):
                    results.append({"lang": lang, "ok": True, "audio_chunks": audio_chunks, "transcript": "".join(transcript)})
                    break
    return {"turns": results, "live_latency": telemetry.get_stats()}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Cipher 30-scenario evaluation.")
    parser.add_argument("--live", action="store_true", help="Also run live Hinglish/English/Marathi voice probe.")
    args = parser.parse_args()

    scenarios = _build_scenarios()
    latencies: list[float] = []
    passed = 0
    failures: list[str] = []

    for name, fn in scenarios:
        _reset()
        t0 = time.perf_counter()
        try:
            fn()
            ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies.append(ms)
            passed += 1
            print(f"[PASS] {name:<36} {ms:>6.2f} ms")
        except Exception as exc:
            failures.append(f"{name}: {exc}")
            print(f"[FAIL] {name:<36} {exc}")

    for ms in latencies:
        telemetry.record_latency(ms, kind="scenario")
    stats = telemetry.get_stats()

    print("\n--- Evaluation Summary ---")
    print(f"Scenarios: {passed}/{len(scenarios)} passed")
    print(f"Scenario Latency -> p50: {stats['p50_ms']} ms | p95: {stats['p95_ms']} ms")

    if args.live:
        print("\n--- Live Voice Probe (gemini-3.8-live) ---")
        live_res = run_live_voice_probe()
        for t in live_res["turns"]:
            print(t)
        print("Live Voice Latency ->", live_res["live_latency"])

    if failures:
        print("\nFailures:", failures)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

