// Talkeep browser client: mic -> WebSocket (16 kHz PCM16) -> server -> Gemini Live -> 24 kHz PCM16 playback.
const $ = (s) => document.querySelector(s);
let ws, micCtx, micStream, micNode, playCtx;
let active = false, ready = false;
let nextTime = 0, sources = [];
let lastVoiceAt = 0, userSpoke = false, awaitingFirstAudio = true;
let bubble = { user: null, agent: null };
let toolCount = 0;
let sessionUsd = 0, sessionTokens = 0, sessionStart = 0;
const VOICE_RMS = 0.02; // mic level that counts as the elder speaking (for the latency badge only)

const STATES = {
  idle: ["பேசலாமா?", "Tap & talk", "Tamil, Tanglish, Hindi, Hinglish… just speak"],
  connecting: ["ஒரு நிமிஷம்…", "Connecting", ""],
  listening: ["கேட்கிறேன்…", "Listening", "Tap again to end"],
  speaking: ["Thinnai பேசுது", "Interrupt any time", "Tap again to end"],
};

function setState(s) {
  const [big, small, hint] = STATES[s];
  $("#talkBig").textContent = big;
  $("#talkSmall").textContent = small;
  $("#hint").textContent = hint;
  $("#talk").className = "talk " + s;
  $("#status strong").textContent = s;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.style.display = "block";
  setTimeout(() => (t.style.display = "none"), 6000);
}

function fmtWhen(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return iso || "";
  return d.toLocaleString("en-IN", { weekday: "short", hour: "numeric", minute: "2-digit", day: "numeric", month: "short" });
}

// ---------- cards on the elder screen ----------
function addCard(html, cls = "", key = "") {
  if (key) document.querySelectorAll(`[data-key="${key}"]`).forEach((n) => n.remove()); // newest wins
  const c = document.createElement("div");
  c.className = `card enter ${cls}`;
  c.dataset.key = key;
  c.innerHTML = html;
  $("#cards").prepend(c);
  while ($("#cards").children.length > 5) $("#cards").lastChild.remove();
}

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));

function cardForTool(name, r) {
  if (r.error) return;
  switch (name) {
    case "join_room":
      return addCard(`<span class="pill live">LIVE</span><b>${esc(r.title)}</b><span class="sub">${r.listeners} listening · ${esc(r.now_speaking)}</span>`, "", "room");
    case "play_story":
      return addCard(`<b>▶ ${esc(r.title)}</b><span class="sub">${esc(r.teller)}, ${r.teller_age} · ${esc(r.oor)} ${esc(r.year)}</span>`);
    case "save_story":
      return addCard(`<b>★ ${esc(r.title)}</b><span class="sub">${r.public ? "Your story is live for " : "Saved for "}${esc(r.audience)} · ` +
        `<a href="${esc(r.storybook)}" target="_blank">Oor Radio episode + picture book ↗</a></span>`, "good");
    case "check_scam": {
      const bad = r.verdict === "SCAM";
      return addCard(`<b>🛡 Kavach: ${bad ? "SCAM. Cut the call." : esc(r.verdict)}</b><span class="sub">${esc(r.category)}` +
        `${r.family_alerted ? " · " + esc(r.family_alerted) + " alerted" : ""} · ${esc(r.checked_with)}</span>`, bad ? "alert" : "warm", "kavach");
    }
    case "read_document":
      return addCard(`<b>📄 ${esc((r.medicine_names || []).join(", ") || r.issuer || "Document read")}</b>` +
        `<span class="sub">${esc(r.summary_for_elder)}${r.expiry ? " · exp " + esc(r.expiry) : ""}</span>`, "", "show");
    case "whats_today":
      return addCard(`<b>🪔 ${esc((r.festivals || []).join(", ") || "Today")}</b><span class="sub">${esc(r.tithi || "")}` +
        `${r.rahu_kalam ? " · rahu kalam " + esc(r.rahu_kalam) : ""}</span>`, "warm", "today");
    case "schedule_call":
      return addCard(`<b>☎ ${esc(r.buddy)}</b><span class="sub">Thinnai buddy call · ${esc(fmtWhen(r.when))}</span>`, "", "call");
    case "set_reminder":
      return addCard(`<b>⏰ ${esc(r.text)}</b><span class="sub">${esc(fmtWhen(r.when))}${r.repeat && r.repeat !== "none" ? " · " + esc(r.repeat) : ""}</span>`);
    case "notify_family":
      return r.sent && addCard(`<b>💬 ${esc(r.to)} will call</b><span class="sub">${esc(r.message)}</span>`, "warm");
    case "escalate_helpline":
      return addCard(`<b>Help is on the way</b><span class="sub">${esc(r.helpline)} · ticket ${esc(r.ticket)} · ${esc(r.family_alerted)} alerted</span>`, "alert");
  }
}

async function loadHome() {
  const h = await (await fetch("/api/home")).json();
  const e = h.elder;
  $("#greet").textContent = `வணக்கம், ${e.name} ${e.honorific}`;
  $("#when").textContent = new Date().toLocaleString("en-IN", { weekday: "long", hour: "numeric", minute: "2-digit" });
  if (h.call) addCard(`<b>☎ ${esc(h.call.buddy_name)}</b><span class="sub">Thinnai buddy call · ${esc(fmtWhen(h.call.when_iso))}</span>`, "", "call");
  if (h.story) addCard(`<b>New from your oor</b><span class="sub">${esc(h.story.title)} · ${esc(h.story.teller)}</span>`);
  if (h.room) addCard(`<span class="pill live">LIVE</span><b>${esc(h.room.title)}</b><span class="sub">${h.room.listeners} listening</span>`, "", "room");
}

// ---------- transcript + action log ----------
function say(role, text) {
  const other = role === "user" ? "agent" : "user";
  bubble[other] = null; // the other side spoke, so the next text starts a new bubble
  if (!bubble[role]) {
    const d = document.createElement("div");
    d.className = `msg ${role}`;
    d.innerHTML = `<span class="who">${role === "user" ? "Elder" : "Thinnai (Gemini)"}</span><span class="txt"></span>`;
    $("#transcript").appendChild(d);
    bubble[role] = d;
  }
  bubble[role].querySelector(".txt").textContent += text;
  $("#transcript").scrollTop = 1e9;
}

function logAction(name, args, result) {
  const d = document.createElement("div");
  d.className = "act" + (name === "escalate_helpline" || (name === "check_scam" && result.verdict === "SCAM") ? " danger" : "");
  const { _ms, ...rest } = result;
  d.innerHTML = `<b>${esc(name)}</b> <span class="t">${new Date().toLocaleTimeString()} · ${_ms} ms</span>\n` +
    `args: ${esc(JSON.stringify(args))}\n→ ${esc(JSON.stringify(rest).slice(0, 260))}`;
  $("#actions").appendChild(d);
  $("#actions").scrollTop = 1e9;
  $("#tools strong").textContent = ++toolCount;
}

// ---------- audio out ----------
function flushPlayback() {
  sources.forEach((s) => { try { s.stop(); } catch (_) {} });
  sources = [];
  nextTime = 0;
}

function playChunk(buf) {
  const i16 = new Int16Array(buf);
  const f32 = new Float32Array(i16.length);
  for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
  const ab = playCtx.createBuffer(1, f32.length, 24000);
  ab.copyToChannel(f32, 0);
  const src = playCtx.createBufferSource();
  src.buffer = ab;
  src.connect(playCtx.destination);
  const t = Math.max(nextTime, playCtx.currentTime + 0.03);
  src.start(t);
  nextTime = t + ab.duration;
  sources.push(src);
  src.onended = () => {
    sources = sources.filter((s) => s !== src);
    if (!sources.length && active) setState("listening");
  };
  if (awaitingFirstAudio) {
    awaitingFirstAudio = false;
    if (userSpoke) showLatency(performance.now() - lastVoiceAt);
    userSpoke = false;
  }
  setState("speaking");
}

function showLatency(ms) {
  const b = $("#latency");
  b.querySelector("strong").textContent = `${Math.round(ms)} ms`;
  b.className = "badge " + (ms < 1000 ? "ok" : "slow");
}

// ---------- server events ----------
function onEvent(ev) {
  switch (ev.type) {
    case "ready":
      ready = true;
      sessionUsd = 0;
      sessionTokens = 0;
      sessionStart = performance.now();
      $("#model strong").textContent = ev.model;
      setState("listening");
      break;
    case "transcript":
      say(ev.role, ev.text);
      break;
    case "interrupted": // barge-in: stop talking at once
      flushPlayback();
      if (bubble.agent) bubble.agent.classList.add("cut");
      bubble.agent = null;
      awaitingFirstAudio = true;
      setState("listening");
      break;
    case "turn_complete":
      awaitingFirstAudio = true;
      bubble = { user: null, agent: null };
      break;
    case "tool":
      logAction(ev.name, ev.args, ev.result);
      cardForTool(ev.name, ev.result);
      break;
    case "usage": {
      sessionUsd += ev.usd;
      sessionTokens += ev.tokens;
      const mins = Math.max((performance.now() - sessionStart) / 60000, 0.1);
      const b = $("#cost");
      b.querySelector("strong").textContent = `$${sessionUsd.toFixed(3)}`;
      b.title = `${sessionTokens} tokens · ≈ $${(sessionUsd / mins).toFixed(3)}/min over ${mins.toFixed(1)} min · gemini-3.8-live list prices`;
      break;
    }
    case "error":
      toast(ev.message);
      break;
  }
}

// ---------- start / stop ----------
async function start() {
  active = true;
  ready = false;
  setState("connecting");
  try {
    playCtx = playCtx || new AudioContext({ sampleRate: 24000 });
    await playCtx.resume();
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    micCtx = new AudioContext();
    await micCtx.audioWorklet.addModule("/static/mic-worklet.js");
    micNode = new AudioWorkletNode(micCtx, "mic-processor");
    const mute = micCtx.createGain();
    mute.gain.value = 0; // keep the worklet pulled without echoing the mic to the speakers
    micCtx.createMediaStreamSource(micStream).connect(micNode).connect(mute).connect(micCtx.destination);

    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    ws.binaryType = "arraybuffer";
    ws.onmessage = (e) => (typeof e.data === "string" ? onEvent(JSON.parse(e.data)) : playChunk(e.data));
    ws.onclose = () => active && stop();
    micNode.port.onmessage = (e) => {
      const { pcm, rms } = e.data;
      if (rms > VOICE_RMS) { lastVoiceAt = performance.now(); userSpoke = true; }
      $("#talk").style.boxShadow = `0 0 0 ${Math.min(28, rms * 400)}px rgba(245,165,36,.35)`;
      if (ready && ws.readyState === WebSocket.OPEN) ws.send(pcm);
    };
  } catch (err) {
    toast(`Could not start: ${err.message}`);
    stop();
  }
}

function stop() {
  active = false;
  ready = false;
  try { ws && ws.close(); } catch (_) {}
  micStream && micStream.getTracks().forEach((t) => t.stop());
  micCtx && micCtx.close();
  micCtx = null;
  flushPlayback();
  $("#talk").style.boxShadow = "";
  setState("idle");
}

$("#talk").onclick = () => (active ? stop() : start());

// "Show Thinnai": phone camera (or file picker on a laptop) -> one resized JPEG into the live session
$("#showFile").onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) return toast("Tap the orange button first, then show Thinnai.");
  const img = await createImageBitmap(file);
  const scale = Math.min(1, 1024 / Math.max(img.width, img.height));
  const c = document.createElement("canvas");
  c.width = Math.round(img.width * scale);
  c.height = Math.round(img.height * scale);
  c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
  const data = c.toDataURL("image/jpeg", 0.8).split(",")[1];
  ws.send(JSON.stringify({ type: "image", data }));
  addCard(`<b>📷 Showing Thinnai…</b><span class="sub">${esc(file.name || "camera photo")}</span>`, "", "show");
};
$("#typed").onsubmit = (e) => {
  e.preventDefault();
  const text = $("#typedText").value.trim();
  if (!text) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) return toast("Tap the orange button first to connect.");
  ws.send(JSON.stringify({ type: "text", text }));
  say("user", text);
  bubble.user = null;
  $("#typedText").value = "";
};

setState("idle");
loadHome();
