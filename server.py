"""Talkeep voice gateway: browser <-> WebSocket <-> Gemini Live API, with tool calls executed server-side.

Browser sends: binary frames = 16 kHz mono PCM16 mic audio; JSON {"type": "text", "text": ...} for typed input;
               JSON {"type": "image", "data": <base64 JPEG>} when the elder taps "Show Thinnai".
Server sends:  binary frames = 24 kHz mono PCM16 agent audio; JSON events: ready, transcript, interrupted,
               turn_complete, tool, usage, error.
Pages:         / elder screen · /family family view · /story/<id> shareable Oor Radio episode + picture book
               · /ops NGO insights (aggregate numbers + a Gemini insights agent).
Radio:         /radio/<station>/<file> relays a live All India Radio HLS stream from its CDN (fixed list, no open proxy).
"""

import asyncio
import base64
import html
import json
import logging
import re
import time
import urllib.error
import urllib.request
from array import array
from collections import deque
from pathlib import Path
from string import Template
from urllib.parse import quote

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from google.genai import types

import tools
from agent import LIVE_MODEL, client, insights, live_config, usage_cost

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("talkeep")
STATIC = Path(__file__).parent / "static"
MAX_IMAGE_BYTES = 1_500_000  # the browser sends one resized JPEG, well under this
MEDIA_NAME = re.compile(r"^[a-z]+-[a-z0-9-]+\.(png|wav)$")
RADIO_FILE = re.compile(r"^[A-Za-z0-9_-]+\.(m3u8|ts|aac)$")  # playlists and segments sit next to each other

SHOW_PROMPT = ("(The elder is showing you this photo through the camera. Call read_document with the kind of thing it is, "
               "then tell them in their language, in two short sentences, what it says.)")
STORY_PAGE = Template((STATIC / "story.html").read_text(encoding="utf-8"))

app = FastAPI(title="Talkeep")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
tools.init_db()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/family")
def family_page():
    return FileResponse(STATIC / "family.html")


@app.get("/ops")
def ops_page():
    return FileResponse(STATIC / "ops.html")


@app.get("/api/ops")
def api_ops():
    return tools.ops_stats()


@app.post("/api/ops/ask")
async def api_ops_ask(question: str = Body(..., embed=True, min_length=3, max_length=300)):
    try:
        return {"answer": await insights(question, tools.ops_stats())}
    except Exception as exc:
        log.exception("insights failed")
        raise HTTPException(502, f"Insights agent unavailable: {type(exc).__name__}")


@app.get("/api/home")
def api_home():
    return tools.home()


@app.post("/api/language")
def api_language(lang: str = Body(..., embed=True)):
    if lang not in tools.LANGS:
        raise HTTPException(400, "lang must be one of " + ", ".join(tools.LANGS))
    tools.set_language(lang)
    return tools.home()


@app.get("/api/radio")
def api_radio():
    return tools.play_radio()  # the elder's own language; the radio button needs no conversation


def fetch_radio(url: str) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Talkeep radio)"})
    with urllib.request.urlopen(req, timeout=10) as r:  # follows the WAVES redirect to its CDN
        return r.read(), r.headers.get("Content-Type", "application/octet-stream")


@app.get("/radio/{key}/{name}")
async def radio(key: str, name: str):
    base = tools.RADIO_BASE.get(key)
    if not base or not RADIO_FILE.match(name):
        raise HTTPException(404)
    try:
        body, ctype = await asyncio.to_thread(fetch_radio, base + name)
    except (urllib.error.URLError, OSError):  # HTTP errors and timeouts: the browser tries the next station
        raise HTTPException(502, "radio station not answering")
    live = name.endswith(".m3u8")  # playlists change every few seconds; segments never do
    return Response(body, media_type=ctype,
                    headers={"Cache-Control": "no-cache" if live else "public, max-age=60"})


@app.get("/api/family")
def api_family():
    return tools.family()


@app.get("/health")  # not /healthz: Cloud Run reserves paths ending in z
def health():
    return {"ok": True, "model": LIVE_MODEL}


@app.get("/media/{name}")
def media(name: str):
    path = tools.MEDIA_DIR / name
    if not MEDIA_NAME.match(name) or not path.is_file():  # only files we generated; no path tricks
        raise HTTPException(404)
    return FileResponse(path)


@app.get("/story/{story_id}", response_class=HTMLResponse)
def story_page(story_id: str, request: Request):
    """Server-rendered so WhatsApp link previews get the Open Graph title and illustration."""
    s = tools.story(story_id)
    if not s:
        raise HTTPException(404)
    host = request.headers.get("host", "")
    base = f"{'http' if host.startswith(('localhost', '127.')) else 'https'}://{host}"
    book = s["book"] or {}
    e = html.escape
    words = "".join(f"<tr><td lang='ta'>{e(w.get('native', ''))}</td><td>{e(w.get('roman', ''))}</td><td>{e(w.get('meaning', ''))}</td></tr>"
                    for w in book.get("words", []))
    title = book.get("title_en") or s["title_en"] or s["title"]
    url = f"{base}/story/{story_id}"
    return STORY_PAGE.substitute(
        title=e(title), title_native=e(book.get("title_native") or s["title"]),
        teller=e(f"{s['teller']}, {s['teller_age']} · {s['oor']}"),
        description=e(f"Told by {s['teller']} of {s['oor']}, in their own voice. Oor Radio on Talkeep."),
        og_image=e(f"{base}/media/{s['image']}" if s.get("image") else f"{base}/static/og-default.png"),
        image=(f"<img class='art' src='/media/{e(s['image'])}' alt='Watercolour illustration of the story'>" if s.get("image") else ""),
        story_native=e(book.get("story_native") or s["transcript"]),
        story_en=e(book.get("story_en") or s.get("summary") or ""),
        words=words or "<tr><td colspan='3'>Words to learn appear when the page is ready.</td></tr>",
        playlist=e(json.dumps([f"/media/{a}" for a in s["audio"]])),
        pending="" if book else "<p class='pending'>Thinnai is still making this page. Refresh in a minute.</p>",
        share=e(f"https://wa.me/?text={quote(title + ' — ' + url)}"),
        url=e(url),
    )


class VoiceRecorder:
    """The elder's last few minutes of speech (16 kHz PCM16, memory only), so a saved story keeps their real voice."""
    VOICED_RMS = 600  # int16 level; echo-cancelled silence and the agent's voice stay below this

    def __init__(self, seconds: int = 180):
        self.chunks = deque(maxlen=int(seconds / 0.04))  # browser sends 40 ms chunks

    def add(self, pcm: bytes) -> None:
        a = array("h", pcm[: len(pcm) - len(pcm) % 2])
        if a and (sum(x * x for x in a) / len(a)) ** 0.5 > self.VOICED_RMS:
            self.chunks.append(pcm)

    def clip(self, max_seconds: int = 90) -> bytes:
        return b"".join(list(self.chunks)[-int(max_seconds / 0.04):])


@app.websocket("/ws")
async def voice(ws: WebSocket):
    await ws.accept()
    tools.set_language(ws.query_params.get("lang", ""))  # the browser sends the language picked on screen one
    session_id, started = tools.session_start(), time.monotonic()
    recorder = VoiceRecorder()
    tools.LIVE["voice_clip"] = recorder.clip
    try:
        async with client().aio.live.connect(model=LIVE_MODEL, config=live_config(tools.elder())) as session:
            await ws.send_json({"type": "ready", "model": LIVE_MODEL})
            # The agent opens, like a neighbour calling out from the verandah.
            await session.send_realtime_input(text="(The elder just tapped the talk button. Greet them warmly by name in their language, in one short sentence, and ask how they are.)")
            tasks = [asyncio.create_task(browser_to_gemini(ws, session, recorder)),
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
        tools.LIVE.update(last_image=None, voice_clip=None)  # nothing from the session outlives it


async def browser_to_gemini(ws: WebSocket, session, recorder: VoiceRecorder) -> None:
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            raise WebSocketDisconnect()
        if msg.get("bytes"):
            recorder.add(msg["bytes"])
            await session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
        elif msg.get("text"):
            data = json.loads(msg["text"])
            if data.get("type") == "text" and data.get("text", "").strip():
                await session.send_realtime_input(text=data["text"].strip())
            elif data.get("type") == "image":  # "Show Thinnai": one camera photo into the live session
                try:
                    jpeg = base64.b64decode(data.get("data", ""), validate=True)
                except ValueError:  # malformed upload: drop it, keep the voice session alive
                    continue
                if 0 < len(jpeg) <= MAX_IMAGE_BYTES:
                    tools.LIVE["last_image"] = jpeg  # read_document sends the same photo to Gemini Flash
                    await session.send_realtime_input(video=types.Blob(data=jpeg, mime_type="image/jpeg"))
                    await session.send_realtime_input(text=SHOW_PROMPT)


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
