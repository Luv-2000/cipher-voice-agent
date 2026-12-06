"""Stage 3 tests: FastAPI console routes, latency telemetry, fallback controls, and WebSocket state sync."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cipher import telemetry
from cipher.roles import executor
from cipher.server import app
from cipher.systems import reset_all_systems


@pytest.fixture(autouse=True)
def _clean() -> None:
    reset_all_systems()
    executor.reset_executor()
    telemetry.reset()


def test_console_serves_html_and_health() -> None:
    client = TestClient(app)
    res_html = client.get("/")
    assert res_html.status_code == 200
    assert "Cipher" in res_html.text
    assert "John, Analyst" in res_html.text
    assert "All data is synthetic. Systems are simulated." in res_html.text
    assert 'id="btn-cancel"' in res_html.text
    assert "/static/styles.css?v=5" in res_html.text
    assert "/static/app.js?v=5" in res_html.text
    assert "no-store" in res_html.headers.get("cache-control", "").lower()

    res_js = client.get("/static/app.js?v=5")
    assert res_js.status_code == 200
    assert "no-store" in res_js.headers.get("cache-control", "").lower()

    res_css = client.get("/static/styles.css?v=5")
    assert res_css.status_code == 200
    assert "no-store" in res_css.headers.get("cache-control", "").lower()

    health = client.get("/api/health").json()
    assert health["ok"] is True
    assert health["model"] == "gemini-3.8-live"
    assert health["voice_name"] == "Zephyr"
    assert health["speech_language"] == "en-IN"


def test_investigate_propose_change_confirm_undo_via_rest() -> None:
    client = TestClient(app)

    inv = client.post("/api/investigate/ALT-0001")
    assert inv.status_code == 200
    data = inv.json()
    assert data["state"]["echo_card_id"] == "CARD-10001"

    prop = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "stolen_card", "assignee": "John"})
    assert prop.status_code == 200
    cid = prop.json()["plan"]["confirmation_id"]

    changed = client.post("/api/change", json={"confirmation_id": cid, "assignee": "Sophia"})
    assert changed.status_code == 200
    assert changed.json()["plan"]["assignee"] == "Sophia"

    conf = client.post("/api/confirm", json={"confirmation_id": cid})
    assert conf.status_code == 200
    assert conf.json()["result"]["status"] == "done"
    assert len(conf.json()["state"]["audit_log"]) == 7

    undone = client.post("/api/undo", json={"confirmation_id": cid})
    assert undone.status_code == 200
    assert undone.json()["result"]["status"] == "undone"
    assert undone.json()["state"]["latency"]["p50_ms"] is None
    assert undone.json()["state"]["latency"]["p95_ms"] is None
    assert undone.json()["state"]["latency"]["count"] == 0


def test_sophia_approval_and_outage_toggle_endpoints() -> None:
    client = TestClient(app)

    # Over-limit card CARD-10002 -> routes to Sophia
    state = client.get("/api/state").json()
    alt_over = next(a["alert_id"] for a in state["alerts"] if a["card_id"] == "CARD-10002")

    cid = client.post("/api/propose", json={"alert_id": alt_over, "verdict": "stolen_card"}).json()["plan"]["confirmation_id"]
    res = client.post("/api/confirm", json={"confirmation_id": cid}).json()
    assert res["result"]["status"] == "pending_approval"
    assert len(res["state"]["pending_approvals"]) == 1

    case_id = res["result"]["case_id"]
    approved = client.post(f"/api/sophia/{case_id}/decide", json={"decision": "approve"}).json()
    assert approved["result"]["status"] == "done"
    assert approved["state"]["pending_approvals"] == []

    # Toggle simulated outage and verify manual queue
    tog = client.post("/api/systems/disputes_ledger/toggle", json={"down": True}).json()
    assert tog["system_health"]["disputes_ledger"] is False

    cid2 = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "stolen_card"}).json()["plan"]["confirmation_id"]
    down_res = client.post("/api/confirm", json={"confirmation_id": cid2}).json()
    assert down_res["result"]["status"] == "partial_manual_queue"
    assert len(down_res["state"]["manual_queue"]) == 1

    reset = client.post("/api/reset").json()
    assert reset["ok"] is True
    assert reset["state"]["system_health"]["disputes_ledger"] is True
    assert reset["state"]["manual_queue"] == []


def test_websocket_initial_state_sync_without_live_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
    client = TestClient(app)
    with client.websocket_connect("/ws/voice") as ws:
        msg1 = ws.receive_json()
        assert msg1["type"] == "state"
        assert msg1["state"]["open_count"] == 100
        msg2 = ws.receive_json()
        assert msg2["type"] == "error"



def test_live_session_turn_confirmation_gate() -> None:
    from types import SimpleNamespace

    fake_ctx = SimpleNamespace(invocation_id="live-inv-1", session=None)
    plan = executor.propose_plan("ALT-0001", "stolen_card", tool_context=fake_ctx)
    cid = plan["confirmation_id"]

    # Same live invocation_id with no subsequent user turn -> refused
    refused = executor.execute_plan(cid, tool_context=fake_ctx)
    assert refused["status"] == "refused_unconfirmed"

    # Negative utterance in subsequent live turn -> refused
    executor.record_live_user_turn("nahi cancel karo")
    refused_neg = executor.execute_plan(cid, tool_context=fake_ctx)
    assert refused_neg["status"] == "refused_unconfirmed"

    # Devanagari Hindi negative utterance in subsequent live turn -> refused
    executor.record_live_user_turn("नहीं, रद्द करो")
    refused_hi_neg = executor.execute_plan(cid, tool_context=fake_ctx)
    assert refused_hi_neg["status"] == "refused_unconfirmed"

    # Positive spoken confirmation in subsequent live turn -> executes
    executor.record_live_user_turn("haan confirm")
    ok = executor.execute_plan(cid, transcript_snippet="haan confirm", tool_context=fake_ctx)
    assert ok["status"] == "done"


def test_live_audio_rms_and_prior_negative_transcript_cleared() -> None:
    import array
    from types import SimpleNamespace
    from cipher.server import _pcm16_rms

    silence = array.array("h", [0, 5, -5, 0]).tobytes()
    speech = array.array("h", [1200, -1400, 1600, -1100]).tobytes()
    assert _pcm16_rms(silence) < 350.0
    assert _pcm16_rms(speech) >= 350.0

    fake_ctx = SimpleNamespace(invocation_id="live-inv-2", session=None)
    # Prior negative utterance on an earlier turn must not poison next turn after read-back
    executor.record_live_user_turn("nahi, Sophia ko assign karo")
    plan = executor.propose_plan("ALT-0001", "stolen_card", assignee="Sophia", tool_context=fake_ctx)
    cid = plan["confirmation_id"]
    executor.mark_readback_delivered(cid)

    # Raw speech detected before input_transcription finishes
    executor.record_live_user_turn("")
    res = executor.execute_plan(cid, transcript_snippet="confirm", tool_context=fake_ctx)
    assert res["status"] == "done"


def test_ws_voice_closes_cleanly_on_live_session_end_preserving_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.websockets import WebSocketDisconnect
    import cipher.server as srv

    client = TestClient(app)

    # Create global state prior to live session disconnect
    inv = client.post("/api/investigate/ALT-0001")
    assert inv.status_code == 200
    prop = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "stolen_card"})
    assert prop.status_code == 200
    cid = prop.json()["plan"]["confirmation_id"]
    conf = client.post("/api/confirm", json={"confirmation_id": cid})
    assert conf.status_code == 200
    audit_count = len(conf.json()["state"]["audit_log"])
    assert audit_count > 0

    class FakeLiveSession:
        async def receive(self):
            if False:
                yield None

    class FakeConnectCtx:
        async def __aenter__(self):
            return FakeLiveSession()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeAioLive:
        def connect(self, **kwargs):
            return FakeConnectCtx()

    class FakeAio:
        live = FakeAioLive()

    class FakeGenaiClient:
        def __init__(self, **kwargs):
            self.aio = FakeAio()

    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
    monkeypatch.setattr(srv.genai, "Client", FakeGenaiClient)

    with client.websocket_connect("/ws/voice") as ws:
        msg1 = ws.receive_json()
        assert msg1["type"] == "state"
        msg2 = ws.receive_json()
        assert msg2 == {"type": "error", "message": "Live session ended"}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()

    # Global in-memory state survives the live session ending
    after = client.get("/api/state").json()
    assert after["investigated"]["alert"]["alert_id"] == "ALT-0001"
    assert after["latest_plan"]["confirmation_id"] == cid
    assert len(after["audit_log"]) == audit_count


def test_ws_voice_passes_female_indian_speech_config(monkeypatch: pytest.MonkeyPatch) -> None:
    import cipher.server as srv
    from cipher.agent import build_speech_config

    captured: dict = {}

    class FakeLiveSession:
        async def receive(self):
            if False:
                yield None

    class FakeConnectCtx:
        async def __aenter__(self):
            return FakeLiveSession()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeAioLive:
        def connect(self, **kwargs):
            captured.update(kwargs)
            return FakeConnectCtx()

    class FakeAio:
        live = FakeAioLive()

    class FakeGenaiClient:
        def __init__(self, **kwargs):
            self.aio = FakeAio()

    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
    monkeypatch.delenv("CIPHER_VOICE_NAME", raising=False)
    monkeypatch.delenv("CIPHER_SPEECH_LANGUAGE", raising=False)
    monkeypatch.setattr(srv.genai, "Client", FakeGenaiClient)

    client = TestClient(app)
    with client.websocket_connect("/ws/voice") as ws:
        assert ws.receive_json()["type"] == "state"
        assert ws.receive_json()["type"] == "error"

    cfg = captured["config"]
    assert cfg.speech_config is not None
    assert cfg.speech_config.language_code == "en-IN"
    assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == "Zephyr"

    monkeypatch.setenv("CIPHER_VOICE_NAME", "Aoede")
    monkeypatch.setenv("CIPHER_SPEECH_LANGUAGE", "hi-IN")
    override = build_speech_config()
    assert override.language_code == "hi-IN"
    assert override.voice_config.prebuilt_voice_config.voice_name == "Aoede"


def test_cancel_endpoint_and_reject_confirm_after_cancel_or_replace() -> None:
    client = TestClient(app)

    # 1. Propose action A, then cancel via /api/cancel
    prop_a = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "stolen_card"})
    assert prop_a.status_code == 200
    cid_a = prop_a.json()["plan"]["confirmation_id"]

    cancelled = client.post("/api/cancel", json={"confirmation_id": cid_a, "reason": "Cancelled via Cancel button"})
    assert cancelled.status_code == 200
    body = cancelled.json()
    assert body["result"]["status"] == "cancelled"
    assert body["result"]["cancelled"] is True
    assert body["state"]["latest_plan"] is None
    assert body["state"]["audit_log"] == []

    # Confirming cancelled action A must fail with 400 and write nothing
    stale_confirm = client.post("/api/confirm", json={"confirmation_id": cid_a})
    assert stale_confirm.status_code == 400
    assert client.get("/api/state").json()["audit_log"] == []

    # 2. Propose action B, then propose action C without confirming B -> B is replaced
    cid_b = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "stolen_card"}).json()["plan"]["confirmation_id"]
    cid_c = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "false_alarm"}).json()["plan"]["confirmation_id"]
    assert client.post("/api/confirm", json={"confirmation_id": cid_b}).status_code == 400

    ok_c = client.post("/api/confirm", json={"confirmation_id": cid_c})
    assert ok_c.status_code == 200
    assert ok_c.json()["result"]["status"] == "done"
    assert ok_c.json()["result"]["verdict"] == "false_alarm"


def test_ws_voice_cancel_tool_emits_cancelled_event_and_client_cancel_notifies_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from types import SimpleNamespace
    import cipher.server as srv

    client = TestClient(app)
    sent_client_contents: list = []

    # First: test agent calling cancel_pending_action emits `cancelled` event on WS
    prop = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "stolen_card"}).json()
    cid = prop["plan"]["confirmation_id"]

    class FakeToolSession:
        def __init__(self, messages):
            self._messages = list(messages)

        async def receive(self):
            for m in self._messages:
                yield m
            await asyncio.sleep(0.05)

        async def send_tool_response(self, function_responses):
            return None

        async def send_client_content(self, **kwargs):
            sent_client_contents.append(kwargs)

    tool_call_msg = SimpleNamespace(
        tool_call=SimpleNamespace(
            function_calls=[
                SimpleNamespace(id="fc-1", name="cancel_pending_action", args={"reason": "no, let me investigate again"})
            ]
        ),
        server_content=None,
    )

    class FakeConnectCtx:
        def __init__(self, session):
            self._session = session

        async def __aenter__(self):
            return self._session

        async def __aexit__(self, exc_type, exc, tb):
            return False

    fake_session = FakeToolSession([tool_call_msg])

    class FakeGenaiClient:
        def __init__(self, **kwargs):
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=lambda **kw: FakeConnectCtx(fake_session)))

    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
    monkeypatch.setattr(srv.genai, "Client", FakeGenaiClient)

    with client.websocket_connect("/ws/voice") as ws:
        assert ws.receive_json()["type"] == "state"
        assert ws.receive_json()["type"] == "tool_event"  # call
        ev_cancelled = ws.receive_json()
        assert ev_cancelled["type"] == "cancelled"
        assert ev_cancelled["confirmation_id"] == cid
        assert ws.receive_json()["type"] == "tool_event"  # response
        ev_state = ws.receive_json()
        assert ev_state["type"] == "state"
        assert ev_state["state"]["latest_plan"] is None

    # Confirming cancelled cid afterwards fails
    assert client.post("/api/confirm", json={"confirmation_id": cid}).status_code == 400

    # Second: test client_cancel over WS notifies the live session
    prop2 = client.post("/api/propose", json={"alert_id": "ALT-0001", "verdict": "stolen_card"}).json()
    cid2 = prop2["plan"]["confirmation_id"]

    class IdleSession:
        async def receive(self):
            await asyncio.sleep(0.2)
            if False:
                yield None

        async def send_client_content(self, **kwargs):
            sent_client_contents.append(kwargs)

    idle_session = IdleSession()

    class FakeGenaiClient2:
        def __init__(self, **kwargs):
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=lambda **kw: FakeConnectCtx(idle_session)))

    monkeypatch.setattr(srv.genai, "Client", FakeGenaiClient2)
    with client.websocket_connect("/ws/voice") as ws:
        assert ws.receive_json()["type"] == "state"
        ws.send_json({"type": "client_cancel", "confirmation_id": cid2, "reason": "Esc key"})
        import time as _t
        for _ in range(20):
            if sent_client_contents:
                break
            _t.sleep(0.02)

    assert len(sent_client_contents) == 1
    assert "cancelled" in sent_client_contents[0]["turns"].parts[0].text.lower()
    assert executor.get_pending_plan() is None


def test_tool_get_top_alerts_respects_open_ui_selected_alert_only() -> None:
    from types import SimpleNamespace
    from cipher.data_loader import set_alert_status
    from cipher.tools import tool_get_top_alerts

    ctx = SimpleNamespace(state={"ui_selected_alert_id": "ALT-0003"})
    top = tool_get_top_alerts(limit=5, tool_context=ctx)
    assert top["selected_alert_id_in_ui"] == "ALT-0003"

    # Once ALT-0003 is no longer open, it must not be suggested as selected_alert_id_in_ui
    set_alert_status("ALT-0003", "contained", "done")
    top_after = tool_get_top_alerts(limit=5, tool_context=ctx)
    assert "selected_alert_id_in_ui" not in top_after


def test_ws_voice_select_alert_updates_live_context_for_top_alerts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from types import SimpleNamespace
    import cipher.server as srv

    tool_results: list[dict] = []

    class FakeSelectSession:
        def __init__(self):
            self._step = 0

        async def receive(self):
            await asyncio.sleep(0.05)
            yield SimpleNamespace(
                tool_call=SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(id="fc-top", name="tool_get_top_alerts", args={"limit": 3})
                    ]
                ),
                server_content=None,
            )
            await asyncio.sleep(0.05)

        async def send_tool_response(self, function_responses):
            for fr in function_responses:
                tool_results.append(fr.response)

    fake_session = FakeSelectSession()

    class FakeConnectCtx:
        async def __aenter__(self):
            return fake_session

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeGenaiClient:
        def __init__(self, **kwargs):
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=lambda **kw: FakeConnectCtx()))

    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
    monkeypatch.setattr(srv.genai, "Client", FakeGenaiClient)

    client = TestClient(app)
    with client.websocket_connect("/ws/voice") as ws:
        assert ws.receive_json()["type"] == "state"
        ws.send_json({"type": "select_alert", "alert_id": "ALT-0002"})
        assert ws.receive_json()["type"] == "tool_event"  # call
        assert ws.receive_json()["type"] == "tool_event"  # response
        assert ws.receive_json()["type"] == "state"

    assert len(tool_results) == 1
    assert tool_results[0].get("selected_alert_id_in_ui") == "ALT-0002"


def test_fresh_session_boot_resets_processed_alerts_to_alert_1() -> None:
    client = TestClient(app)

    # Resolve ALT-0001 and ALT-0002 so the open queue would otherwise advance to ALT-0003
    for aid in ("ALT-0001", "ALT-0002"):
        client.post(f"/api/investigate/{aid}")
        cid = client.post("/api/propose", json={"alert_id": aid, "verdict": "false_alarm"}).json()["plan"]["confirmation_id"]
        assert client.post("/api/confirm", json={"confirmation_id": cid}).status_code == 200

    mid_state = client.get("/api/state").json()
    open_ids_mid = [a["alert_id"] for a in mid_state["alerts"] if a["status"] == "open"]
    assert open_ids_mid[0] == "ALT-0003"
    assert mid_state["open_count"] == 98

    # Frontend boots by calling POST /api/reset before connecting /ws/voice
    js_body = client.get("/static/app.js?v=5").text
    assert 'fetch("/api/reset", { method: "POST" })' in js_body
    assert "startFreshSession" in js_body

    fresh = client.post("/api/reset").json()["state"]
    assert fresh["open_count"] == 100
    assert fresh["alerts"][0]["alert_id"] == "ALT-0001"
    assert fresh["alerts"][0]["status"] == "open"
    assert fresh["investigated"] is None
    assert fresh["latest_plan"] is None
    assert fresh["audit_log"] == []




