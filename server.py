"""Talkeep voice gateway: browser <-> WebSocket <-> Gemini Live API, with tool calls executed server-side.

Browser sends: binary frames = 16 kHz mono PCM16 mic audio; JSON {"type": "text", "text": ...} for typed input.
Server sends:  binary frames = 24 kHz mono PCM16 agent audio; JSON events: ready, transcript, interrupted,
               turn_complete, tool, error.
"""

import asyncio
import json
import logging
import time
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google.genai import types

import tools
from agent import LIVE_MODEL, client, live_config, usage_cost

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("talkeep")
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Talkeep")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
tools.init_db()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/family")
def family_page():
    return FileResponse(STATIC / "family.html")


@app.get("/api/home")
def api_home():
    return tools.home()


@app.get("/api/family")
def api_family():
    return tools.family()


@app.get("/healthz")
def healthz():
    return {"ok": True, "model": LIVE_MODEL}


@app.websocket("/ws")
async def voice(ws: WebSocket):
    await ws.accept()
    session_id, started = tools.session_start(), time.monotonic()
    try:
        async with client().aio.live.connect(model=LIVE_MODEL, config=live_config(tools.elder())) as session:
            await ws.send_json({"type": "ready", "model": LIVE_MODEL})
            # The agent opens, like a neighbour calling out from the verandah.
            await session.send_realtime_input(text="(The elder just tapped the talk button. Greet them warmly by name in their language, in one short sentence, and ask how they are.)")
            tasks = [asyncio.create_task(browser_to_gemini(ws, session)),
                     asyncio.create_task(gemini_to_browser(ws, session))]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                    raise t.exception()
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.exception("live session failed")
        try:
            await ws.send_json({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        except Exception:
            pass  # browser already gone
    finally:
        tools.session_end(session_id, int(time.monotonic() - started))


async def browser_to_gemini(ws: WebSocket, session) -> None:
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            raise WebSocketDisconnect()
        if msg.get("bytes"):
            await session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
        elif msg.get("text"):
            data = json.loads(msg["text"])
            if data.get("type") == "text" and data.get("text", "").strip():
                await session.send_realtime_input(text=data["text"].strip())


async def gemini_to_browser(ws: WebSocket, session) -> None:
    while True:  # receive() ends after each turn_complete, so keep re-entering it
        async for resp in session.receive():
            sc = resp.server_content
            if sc:
                if sc.model_turn:
                    for part in sc.model_turn.parts or []:
                        if part.inline_data and part.inline_data.data:
                            await ws.send_bytes(part.inline_data.data)
                if sc.input_transcription and sc.input_transcription.text:
                    await ws.send_json({"type": "transcript", "role": "user", "text": sc.input_transcription.text})
                if sc.output_transcription and sc.output_transcription.text:
                    await ws.send_json({"type": "transcript", "role": "agent", "text": sc.output_transcription.text})
                if sc.interrupted:
                    await ws.send_json({"type": "interrupted"})
                if sc.turn_complete:
                    await ws.send_json({"type": "turn_complete"})
            if resp.tool_call:
                await handle_tool_call(ws, session, resp.tool_call)
            if resp.usage_metadata:  # real token counts -> live cost badge, so unit economics are measured
                u = resp.usage_metadata
                await ws.send_json({"type": "usage", "usd": usage_cost(u), "tokens": u.total_token_count or 0})
            if resp.go_away:
                await ws.send_json({"type": "error", "message": "Session ending soon (Gemini go_away). Tap to reconnect."})


async def handle_tool_call(ws: WebSocket, session, tool_call) -> None:
    responses = []
    for fc in tool_call.function_calls or []:
        args = dict(fc.args or {})
        result = await tools.run_tool(fc.name, args)
        log.info("tool %s %s -> %s", fc.name, args, result)
        await ws.send_json({"type": "tool", "name": fc.name, "args": args, "result": result})
        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
    await session.send_tool_response(function_responses=responses)
