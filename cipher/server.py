"""FastAPI + Google ADK live voice WebSocket server for the Cipher Analyst Console."""

from __future__ import annotations

import asyncio
import base64
import copy
import inspect
import json
import logging
import os
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketState
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK
from google import genai
from google.adk.tools import FunctionTool
from google.genai import types
from pydantic import BaseModel

from cipher import telemetry
from cipher.agent import (
    build_cipher_agent,
    build_speech_config,
    get_live_model_name,
    get_speech_language_code,
    get_voice_name,
)
from cipher.data_loader import get_alert, get_alert_queue
from cipher.roles import executor, investigator
from cipher.systems import audit_log, base, reset_all_systems

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logger = logging.getLogger("cipher.server")

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="Cipher Voice Fraud Operations Console", version="0.3.0")


@app.middleware("http")
async def add_no_store_headers(request: Request, call_next: Any) -> Any:
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_active_investigation: dict[str, Any] | None = None
_ws_clients: set[WebSocket] = set()


class ProposeRequest(BaseModel):
    alert_id: str
    verdict: str
    assignee: str = "Sophia"
    reason: str = ""


class ConfirmRequest(BaseModel):
    confirmation_id: str
    transcript_snippet: str = "Confirmed via console button"


class ChangeRequest(BaseModel):
    confirmation_id: str
    assignee: str | None = None
    verdict: str | None = None
    reason: str | None = None


class CancelRequest(BaseModel):
    confirmation_id: str | None = None
    reason: str = "Cancelled via console"


class UndoRequest(BaseModel):
    confirmation_id: str | None = None
    transcript_snippet: str = "Undo via console button"


class SophiaDecisionRequest(BaseModel):
    decision: str
    note: str = ""


class SystemToggleRequest(BaseModel):
    down: bool


def build_state_snapshot() -> dict[str, Any]:
    """Assemble full console state for initial load, REST updates, and WS sync."""
    open_alerts = get_alert_queue(status="open")
    all_alerts = get_alert_queue(status=None)
    latest_plan = executor.get_latest_plan()
    inv = copy.deepcopy(_active_investigation)

    if inv and inv.get("alert"):
        fresh_alert = get_alert(inv["alert"]["alert_id"])
        if fresh_alert:
            inv["alert"] = fresh_alert

    echo_card_id = None
    echo_amount = None
    if latest_plan:
        echo_card_id = latest_plan.get("echo_card_id")
        echo_amount = latest_plan.get("echo_amount")
    elif inv:
        echo_card_id = inv.get("card_id")
        amt = inv.get("amount")
        echo_amount = f"INR {float(amt):,.2f}" if amt is not None else None

    return {
        "analyst": "John",
        "approver": "Sophia",
        "model": get_live_model_name(),
        "open_count": len(open_alerts),
        "total_alerts": len(all_alerts),
        "alerts": all_alerts[:35],
        "investigated": inv,
        "echo_card_id": echo_card_id,
        "echo_amount": echo_amount,
        "latest_plan": latest_plan,
        "pending_approvals": executor.list_pending_approvals(),
        "manual_queue": executor.get_manual_queue(),
        "audit_log": list(reversed(audit_log.get_entries())),
        "system_health": base.get_system_health(),
        "latency": telemetry.get_stats(),
    }


async def _broadcast_event(event: dict[str, Any]) -> None:
    if not _ws_clients:
        return
    payload = json.dumps(event)
    stale: list[WebSocket] = []
    for ws in list(_ws_clients):
        try:
            await ws.send_text(payload)
        except Exception:
            stale.append(ws)
    for ws in stale:
        _ws_clients.discard(ws)


async def _broadcast_state() -> None:
    await _broadcast_event({"type": "state", "state": build_state_snapshot()})



@app.get("/")
async def index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Console frontend not found.")
    return FileResponse(index_path)


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").strip().upper() == "TRUE"
    return {
        "ok": True,
        "model": get_live_model_name(),
        "voice_name": get_voice_name(),
        "speech_language": get_speech_language_code(),
        "voice_configured": bool(vertex or (api_key and api_key != "PASTE_KEY_HERE")),
        "system_health": base.get_system_health(),
    }


@app.get("/api/state")
async def api_state() -> dict[str, Any]:
    return build_state_snapshot()


async def _timed_action(kind: str, result_key: str, fn: Any) -> dict[str, Any]:
    res = fn()
    if isinstance(res, dict) and (res.get("error") or res.get("status") == "error"):
        code = 404 if "not found" in str(res.get("error", "")).lower() else 400
        raise HTTPException(status_code=code, detail=res.get("error", "Request failed."))
    await _broadcast_state()
    return {result_key: res, "state": build_state_snapshot()}


@app.post("/api/investigate/{alert_id}")
async def api_investigate(alert_id: str) -> dict[str, Any]:
    global _active_investigation
    data = await _timed_action("investigate", "investigation", lambda: investigator.investigate_alert(alert_id))
    _active_investigation = data["investigation"]
    data["state"] = build_state_snapshot()
    return data


@app.post("/api/propose")
async def api_propose(req: ProposeRequest) -> dict[str, Any]:
    return await _timed_action(
        "propose",
        "plan",
        lambda: executor.propose_plan(
            alert_id=req.alert_id,
            verdict=req.verdict,
            assignee=req.assignee,
            reason=req.reason,
            transcript_snippet="Proposed via console fallback",
        ),
    )


@app.post("/api/confirm")
async def api_confirm(req: ConfirmRequest) -> dict[str, Any]:
    def _confirm_and_run() -> dict[str, Any]:
        conf = executor.confirm_plan(
            confirmation_id=req.confirmation_id,
            transcript_snippet=req.transcript_snippet,
            confirmed_by="John",
        )
        if "error" in conf:
            code = 404 if "unknown" in str(conf["error"]).lower() else 400
            raise HTTPException(status_code=code, detail=conf["error"])
        return executor.execute_plan(
            confirmation_id=req.confirmation_id,
            transcript_snippet=req.transcript_snippet,
            approver="John",
        )

    return await _timed_action("execute", "result", _confirm_and_run)


@app.post("/api/cancel")
async def api_cancel(req: CancelRequest) -> dict[str, Any]:
    res = executor.cancel_pending_action(reason=req.reason)
    await _broadcast_event(
        {
            "type": "cancelled",
            "confirmation_id": res.get("confirmation_id") or req.confirmation_id,
            "reason": res.get("reason", req.reason),
            "message": res.get("message", "Pending action cancelled."),
        }
    )
    await _broadcast_state()
    return {"result": res, "state": build_state_snapshot()}


@app.post("/api/change")
async def api_change(req: ChangeRequest) -> dict[str, Any]:
    return await _timed_action(
        "change",
        "plan",
        lambda: executor.update_proposed_plan(
            confirmation_id=req.confirmation_id,
            assignee=req.assignee,
            verdict=req.verdict,
            reason=req.reason,
        ),
    )


@app.post("/api/undo")
async def api_undo(req: UndoRequest) -> dict[str, Any]:
    return await _timed_action(
        "undo",
        "result",
        lambda: executor.undo_plan(
            confirmation_id=req.confirmation_id,
            transcript_snippet=req.transcript_snippet,
            who="John",
        ),
    )


@app.post("/api/sophia/{case_id}/decide")
async def api_sophia_decide(case_id: str, req: SophiaDecisionRequest) -> dict[str, Any]:
    return await _timed_action(
        "sophia_decide",
        "result",
        lambda: executor.sophia_decide(case_id=case_id, decision=req.decision, note=req.note),
    )


@app.post("/api/systems/{system_name}/toggle")
async def api_toggle_system(system_name: str, req: SystemToggleRequest) -> dict[str, Any]:
    try:
        health = base.set_system_down(system_name, req.down)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await _broadcast_state()
    return {"system_health": health, "state": build_state_snapshot()}


@app.post("/api/reset")
async def api_reset() -> dict[str, Any]:
    global _active_investigation
    reset_all_systems()
    executor.reset_executor()
    telemetry.reset()
    _active_investigation = None
    await _broadcast_state()
    return {"ok": True, "state": build_state_snapshot()}



def _pcm16_rms(raw_bytes: bytes) -> float:
    """Compute RMS amplitude of little-endian 16-bit PCM audio without external deps."""
    if len(raw_bytes) < 2:
        return 0.0
    import array

    samples = array.array("h")
    usable = len(raw_bytes) - (len(raw_bytes) % 2)
    samples.frombytes(raw_bytes[:usable])
    if not samples:
        return 0.0
    sq = sum(s * s for s in samples)
    return (sq / len(samples)) ** 0.5


def _has_live_credentials() -> bool:
    vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").strip().upper() == "TRUE"
    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    return bool(vertex or (api_key and api_key != "PASTE_KEY_HERE"))


def _is_normal_close(exc: BaseException) -> bool:
    if isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError, ConnectionClosedOK)):
        return True
    if isinstance(exc, ConnectionClosed) and getattr(exc, "code", None) in (1000, 1001):
        return True
    msg = str(exc).lower()
    return "close message has been received" in msg or "websocket is not connected" in msg


@app.websocket("/ws/voice")
async def ws_voice(websocket: WebSocket) -> None:
    """Bidirectional live voice + state sync WebSocket powered by ADK run_live()."""
    global _active_investigation
    await websocket.accept()
    _ws_clients.add(websocket)

    try:
        await websocket.send_text(
            json.dumps({"type": "state", "state": build_state_snapshot()})
        )

        if not _has_live_credentials():
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "error",
                        "message": "GOOGLE_API_KEY is not set. Console buttons still work; set GOOGLE_API_KEY in .env for live voice.",
                    }
                )
            )
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))

        agent = build_cipher_agent()
        tool_decls = [FunctionTool(fn)._get_declaration() for fn in agent.tools]
        tool_map = {fn.__name__: fn for fn in agent.tools}
        session_id = f"live-{uuid.uuid4().hex[:10]}"
        live_ctx = SimpleNamespace(invocation_id=session_id, session=None, state={})

        vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").strip().upper() == "TRUE"
        if vertex:
            client = genai.Client(vertexai=True)
        else:
            client = genai.Client(
                api_key=os.getenv("GOOGLE_API_KEY", "").strip(),
                http_options={"api_version": "v1alpha"},
            )

        live_config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            speech_config=build_speech_config(),
            system_instruction=types.Content(
                parts=[types.Part.from_text(text=agent.instruction)]
            ),
            tools=[types.Tool(function_declarations=tool_decls)],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )

        turn_start_perf: float | None = None
        recorded_turn_latency = False
        user_turn_marked = False
        user_turn_buffer = ""
        model_responded_in_turn = False
        awaiting_user_voice_reply = True
        pending_readback_cids: list[str] = []

        async def send_json(obj: dict[str, Any]) -> None:
            await websocket.send_text(json.dumps(obj))

        async def forward_events(session: Any) -> None:
                global _active_investigation
                nonlocal turn_start_perf, recorded_turn_latency, user_turn_marked, user_turn_buffer
                nonlocal model_responded_in_turn, awaiting_user_voice_reply

                while True:
                    received_any = False
                    async for msg in session.receive():
                        received_any = True
                        if msg.tool_call and msg.tool_call.function_calls:
                            responses: list[types.FunctionResponse] = []
                            for fc in msg.tool_call.function_calls:
                                await send_json(
                                    {"type": "tool_event", "kind": "call", "name": fc.name}
                                )
                                fn = tool_map.get(fc.name)
                                if not fn:
                                    res: Any = {"error": f"Unknown tool: {fc.name}"}
                                else:
                                    args = dict(fc.args or {})
                                    if "tool_context" in inspect.signature(fn).parameters:
                                        args["tool_context"] = live_ctx
                                    try:
                                        res = await asyncio.to_thread(fn, **args)
                                    except Exception as exc:
                                        res = {"error": str(exc)}
                                if fc.name == "tool_investigate_alert" and isinstance(res, dict):
                                    if "error" not in res:
                                        _active_investigation = copy.deepcopy(res)
                                if fc.name == "tool_propose_plan" and isinstance(res, dict):
                                    cid = res.get("confirmation_id")
                                    pending_readback_cids.clear()
                                    if cid:
                                        pending_readback_cids.append(cid)
                                elif fc.name == "tool_update_proposed_plan" and isinstance(res, dict):
                                    cid = res.get("confirmation_id")
                                    if cid and cid not in pending_readback_cids:
                                        pending_readback_cids.append(cid)
                                elif fc.name == "cancel_pending_action" and isinstance(res, dict):
                                    pending_readback_cids.clear()
                                    await send_json(
                                        {
                                            "type": "cancelled",
                                            "confirmation_id": res.get("confirmation_id"),
                                            "reason": res.get("reason", ""),
                                            "message": res.get("message", "Pending action cancelled."),
                                        }
                                    )
                                elif fc.name == "tool_execute_plan" and isinstance(res, dict):
                                    if res.get("status") in ("done", "pending_approval", "partial_manual_queue"):
                                        pending_readback_cids.clear()
                                responses.append(
                                    types.FunctionResponse(
                                        id=fc.id,
                                        name=fc.name,
                                        response=res if isinstance(res, dict) else {"result": res},
                                    )
                                )
                                detail = res.get("status", "") if isinstance(res, dict) else ""
                                await send_json(
                                    {"type": "tool_event", "kind": "response", "name": fc.name, "detail": detail}
                                )
                            await session.send_tool_response(function_responses=responses)
                            await send_json({"type": "state", "state": build_state_snapshot()})

                        sc = msg.server_content
                        if not sc:
                            continue

                        in_tr = getattr(sc, "input_transcription", None)
                        if in_tr and getattr(in_tr, "text", None):
                            finished = bool(getattr(in_tr, "finished", False))
                            user_turn_buffer = (user_turn_buffer + " " + in_tr.text).strip()
                            if not user_turn_marked:
                                executor.record_live_user_turn(user_turn_buffer)
                                user_turn_marked = True
                                awaiting_user_voice_reply = False
                            else:
                                executor.update_live_user_transcript(user_turn_buffer)
                            await send_json(
                                {
                                    "type": "input_transcript",
                                    "text": in_tr.text,
                                    "finished": finished,
                                }
                            )
                            if finished and turn_start_perf is None:
                                turn_start_perf = time.perf_counter()
                                recorded_turn_latency = False

                        out_tr = getattr(sc, "output_transcription", None)
                        if out_tr and getattr(out_tr, "text", None):
                            model_responded_in_turn = True
                            if turn_start_perf is not None and not recorded_turn_latency:
                                telemetry.record_latency(
                                    (time.perf_counter() - turn_start_perf) * 1000.0,
                                    kind="live_voice",
                                )
                                recorded_turn_latency = True
                            await send_json(
                                {
                                    "type": "output_transcript",
                                    "text": out_tr.text,
                                    "finished": bool(getattr(out_tr, "finished", False)),
                                }
                            )

                        if sc.model_turn and sc.model_turn.parts:
                            for part in sc.model_turn.parts:
                                if getattr(part, "thought", False):
                                    continue
                                inline = getattr(part, "inline_data", None)
                                if inline and getattr(inline, "data", None):
                                    model_responded_in_turn = True
                                    if turn_start_perf is not None and not recorded_turn_latency:
                                        telemetry.record_latency(
                                            (time.perf_counter() - turn_start_perf) * 1000.0,
                                            kind="live_audio",
                                        )
                                        recorded_turn_latency = True
                                    b64 = base64.b64encode(inline.data).decode("ascii")
                                    await send_json(
                                        {
                                            "type": "audio",
                                            "data": b64,
                                            "mime_type": inline.mime_type or "audio/pcm;rate=24000",
                                        }
                                    )


                        if getattr(sc, "interrupted", False):
                            for cid in pending_readback_cids:
                                executor.mark_readback_delivered(cid)
                            pending_readback_cids.clear()
                            awaiting_user_voice_reply = True
                            user_turn_marked = False
                            user_turn_buffer = ""
                            model_responded_in_turn = False
                            await send_json({"type": "interrupted"})

                        if getattr(sc, "turn_complete", False):
                            if model_responded_in_turn:
                                for cid in pending_readback_cids:
                                    executor.mark_readback_delivered(cid)
                                pending_readback_cids.clear()
                                turn_start_perf = None
                                recorded_turn_latency = False
                                user_turn_marked = False
                                user_turn_buffer = ""
                                model_responded_in_turn = False
                                awaiting_user_voice_reply = True
                            await send_json({"type": "state", "state": build_state_snapshot()})
                            await send_json({"type": "turn_complete"})

                    if not received_any:
                        break

        async def receive_client(session: Any) -> None:
                nonlocal turn_start_perf, recorded_turn_latency, user_turn_marked, user_turn_buffer
                nonlocal awaiting_user_voice_reply
                while True:
                    raw = await websocket.receive_text()
                    msg = json.loads(raw)
                    mtype = msg.get("type")

                    if mtype == "audio":
                        raw_bytes = base64.b64decode(msg["data"])
                        if awaiting_user_voice_reply and not user_turn_marked and _pcm16_rms(raw_bytes) >= 350.0:
                            executor.record_live_user_turn("")
                            user_turn_marked = True
                            awaiting_user_voice_reply = False
                            turn_start_perf = time.perf_counter()
                            recorded_turn_latency = False
                        mime = msg.get("mime_type") or "audio/pcm;rate=16000"
                        await session.send_realtime_input(
                            audio=types.Blob(data=raw_bytes, mime_type=mime)
                        )
                    elif mtype == "audio_end":
                        turn_start_perf = time.perf_counter()
                        recorded_turn_latency = False
                        await session.send_realtime_input(audio_stream_end=True)
                    elif mtype == "select_alert":
                        selected_id = (msg.get("alert_id") or "").strip()
                        if selected_id:
                            live_ctx.state["ui_selected_alert_id"] = selected_id
                    elif mtype == "text":
                        selected_id = (msg.get("selected_alert_id") or "").strip()
                        if selected_id:
                            live_ctx.state["ui_selected_alert_id"] = selected_id
                        text = (msg.get("text") or "").strip()
                        if text:
                            executor.record_live_user_turn(text)
                            user_turn_marked = True
                            awaiting_user_voice_reply = False
                            user_turn_buffer = text
                            turn_start_perf = time.perf_counter()
                            recorded_turn_latency = False
                            await session.send_client_content(
                                turns=types.Content(
                                    role="user",
                                    parts=[types.Part.from_text(text=text)],
                                ),
                                turn_complete=True,
                            )
                    elif mtype == "cancel":
                        reason = (msg.get("reason") or "Cancelled via console").strip()
                        res = executor.cancel_pending_action(reason=reason, tool_context=live_ctx)
                        pending_readback_cids.clear()
                        await send_json(
                            {
                                "type": "cancelled",
                                "confirmation_id": res.get("confirmation_id") or msg.get("confirmation_id"),
                                "reason": reason,
                                "message": res.get("message", "Pending action cancelled."),
                            }
                        )
                        await send_json({"type": "state", "state": build_state_snapshot()})
                        await session.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[
                                    types.Part.from_text(
                                        text="[System notice: The analyst cancelled the pending confirmation via the console UI. Do not execute it. Acknowledge briefly and ask what they would like to do next.]"
                                    )
                                ],
                            ),
                            turn_complete=True,
                        )
                    elif mtype == "client_cancel":
                        reason = (msg.get("reason") or "Cancelled via console").strip()
                        executor.cancel_pending_action(reason=reason, tool_context=live_ctx)
                        pending_readback_cids.clear()
                        await session.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[
                                    types.Part.from_text(
                                        text="[System notice: The analyst cancelled the pending confirmation via the console UI. Do not execute it. Acknowledge briefly and ask what they would like to do next.]"
                                    )
                                ],
                            ),
                            turn_complete=True,
                        )
                    elif mtype == "ping":
                        await send_json({"type": "pong"})

        live_ended = False
        client_disconnected = False

        try:
            async with client.aio.live.connect(
                model=agent.model, config=live_config
            ) as session:
                forward_task = asyncio.create_task(forward_events(session))
                receive_task = asyncio.create_task(receive_client(session))
                tasks = [forward_task, receive_task]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

                for task in done:
                    if task.cancelled():
                        continue
                    exc = task.exception()
                    if task is receive_task:
                        client_disconnected = True
                        if exc is not None and not _is_normal_close(exc):
                            logger.exception("Live voice client receive error", exc_info=exc)
                    elif task is forward_task:
                        live_ended = True
                        if exc is not None and not _is_normal_close(exc):
                            logger.exception("Live voice session error", exc_info=exc)
        except (WebSocketDisconnect, asyncio.CancelledError):
            client_disconnected = True
        except Exception as exc:
            live_ended = True
            if not _is_normal_close(exc):
                logger.exception("Live voice WebSocket error", exc_info=exc)

        if live_ended and not client_disconnected and websocket.client_state == WebSocketState.CONNECTED:
            try:
                await send_json({"type": "error", "message": "Live session ended"})
            except Exception:
                pass
            try:
                await websocket.close()
            except Exception:
                pass
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except Exception as exc:
        if not _is_normal_close(exc):
            logger.exception("Live voice WebSocket setup error", exc_info=exc)
    finally:
        _ws_clients.discard(websocket)


def main() -> None:
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("cipher.server:app", host="0.0.0.0", port=port, reload=False)


if __name__ == "__main__":
    main()

