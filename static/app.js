// Talkeep browser client: mic -> WebSocket (16 kHz PCM16) -> server -> Gemini Live -> 24 kHz PCM16 playback.
const $ = (s) => document.querySelector(s);
let ws, micCtx, micStream, micNode, playCtx;
let active = false, ready = false, state = "idle";
let nextTime = 0, sources = [];
let lastVoiceAt = 0, userSpoke = false, awaitingFirstAudio = true;
let bubble = { user: null, agent: null };
let toolCount = 0;
let sessionUsd = 0, sessionTokens = 0, sessionStart = 0;
const VOICE_RMS = 0.02; // mic level that counts as the elder speaking (for the latency badge only)

// ---------- languages: the elder picks one on the first screen ----------
const I18N = {
  ta: {
    name: "தமிழ்", hello: "வணக்கம்", locale: "ta-IN",
    idle: ["பேசலாமா?", "தொட்டுப் பேசுங்கள்"], connecting: ["ஒரு நிமிஷம்…", "இணைக்கிறது"],
    listening: ["கேட்கிறேன்…", "பேசுங்கள்"], speaking: ["Thinnai பேசுது", "இடையில் பேசலாம்"],
    hint: "தமிழ், Tanglish… எப்படியும் பேசுங்கள்", end: "முடிக்க மீண்டும் தொடுங்கள்",
    show: "காட்டு", radio: "வானொலி", stop: "நிறுத்துங்கள்", tuning: "இணைக்கிறது…", on: "நேரலை",
    tapFirst: "முதலில் ஆரஞ்சு பொத்தானைத் தொடுங்கள்", radioFail: "வானொலி இப்போது கிடைக்கவில்லை. சிறிது நேரம் கழித்து முயலுங்கள்.",
  },
  kn: {
    name: "ಕನ್ನಡ", hello: "ನಮಸ್ಕಾರ", locale: "kn-IN",
    idle: ["ಮಾತಾಡೋಣವಾ?", "ಒತ್ತಿ ಮಾತಾಡಿ"], connecting: ["ಒಂದು ನಿಮಿಷ…", "ಸಂಪರ್ಕಿಸುತ್ತಿದೆ"],
    listening: ["ಕೇಳುತ್ತಿದ್ದೇನೆ…", "ಮಾತಾಡಿ"], speaking: ["Thinnai ಮಾತಾಡುತ್ತಿದೆ", "ಮಧ್ಯೆ ಮಾತಾಡಬಹುದು"],
    hint: "ಕನ್ನಡ, Kanglish… ಹೇಗಾದರೂ ಮಾತಾಡಿ", end: "ಮುಗಿಸಲು ಮತ್ತೆ ಒತ್ತಿ",
    show: "ತೋರಿಸಿ", radio: "ರೇಡಿಯೋ", stop: "ನಿಲ್ಲಿಸಿ", tuning: "ಸಂಪರ್ಕಿಸುತ್ತಿದೆ…", on: "ನೇರ ಪ್ರಸಾರ",
    tapFirst: "ಮೊದಲು ಕಿತ್ತಳೆ ಬಟನ್ ಒತ್ತಿ", radioFail: "ರೇಡಿಯೋ ಈಗ ಸಿಗುತ್ತಿಲ್ಲ. ಸ್ವಲ್ಪ ಹೊತ್ತಿನ ನಂತರ ಪ್ರಯತ್ನಿಸಿ.",
  },
  hi: {
    name: "हिन्दी", hello: "नमस्ते", locale: "hi-IN",
    idle: ["बात करें?", "छूकर बोलिए"], connecting: ["एक मिनट…", "जुड़ रहे हैं"],
    listening: ["बोलिए…", "हम सुन रहे हैं"], speaking: ["Thinnai बोल रहा है", "बीच में बोल सकते हैं"],
    hint: "हिन्दी, Hinglish… जैसे चाहें बोलिए", end: "ख़त्म करने के लिए फिर छुएँ",
    show: "दिखाएँ", radio: "रेडियो", stop: "बंद करें", tuning: "जुड़ रहे हैं…", on: "लाइव",
    tapFirst: "पहले नारंगी बटन छुएँ", radioFail: "रेडियो अभी नहीं मिल रहा। थोड़ी देर बाद कोशिश करें।",
  },
  en: {
    name: "English", hello: "Hello", locale: "en-IN",
    idle: ["Shall we talk?", "Tap and speak"], connecting: ["One moment…", "Connecting"],
    listening: ["Listening…", "Go ahead"], speaking: ["Thinnai is speaking", "Interrupt any time"],
    hint: "Speak any way you like", end: "Tap again to end",
    show: "Show", radio: "Radio", stop: "Stop", tuning: "Tuning in…", on: "Live",
    tapFirst: "Tap the orange button first", radioFail: "The radio is not answering right now. Try again in a little while.",
  },
};
let lang = null;
try { lang = localStorage.getItem("talkeep-lang"); } catch (_) {} // storage can be blocked; then we just ask again
const T = () => I18N[lang] || I18N.ta;

function setState(s) {
  state = s;
  const [big, small] = T()[s];
  $("#talkBig").textContent = big;
  $("#talkSmall").textContent = small;
  $("#hint").textContent = s === "idle" ? T().hint : s === "connecting" ? "" : T().end;
  $("#talk").className = "talk " + s;
  $("#status strong").textContent = s;
}

function applyLang() {
  document.documentElement.lang = lang || "ta";
  $("#langChip").textContent = `🌐 ${T().name}`;
  $("#showLabel").textContent = T().show;
  setRadioUI(radio && radio.name, radio && !radio.playing);
  setState(state);
}

async function setLang(code) {
  lang = code;
  try { localStorage.setItem("talkeep-lang", code); } catch (_) {}
  $("#langPick").hidden = true;
  if (active) stop(); // the next conversation starts in the new language
  applyLang();
  const r = await fetch("/api/language", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lang: code }),
  });
  if (r.ok) renderHome(await r.json());
}

document.querySelectorAll("#langPick [data-lang]").forEach((b) => (b.onclick = () => setLang(b.dataset.lang)));
$("#langChip").onclick = () => { $("#langPick").hidden = false; };

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.style.display = "block";
  setTimeout(() => (t.style.display = "none"), 6000);
}

function fmtWhen(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return iso || "";
  return d.toLocaleString(T().locale, { weekday: "short", hour: "numeric", minute: "2-digit", day: "numeric", month: "short" });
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
    case "play_radio":
      queueRadio(r); // starts as soon as Thinnai finishes saying which station it is
      return addCard(`<b>📻 ${esc(r.playing)}</b><span class="sub">${esc(r.network)} · ${esc(r.language)}</span>`, "warm", "radio");
    case "save_recipe":
      return addCard(`<b>${r.kind === "home_remedy" ? "🌿" : "🍲"} ${esc(r.name)}</b><span class="sub">Paati's Kitchen · ${r.book_size} saved for ${esc(r.shared_with)}</span>`, "good");
    case "add_to_family_tree":
      return addCard(`<b>🌳 ${esc(r.name)} · ${esc(r.relation)}</b><span class="sub">Kudumbam family tree · ${r.family_tree_size} people</span>`, "", "kin");
    case "game_score":
      return addCard(`<b>🎲 ${esc(r.game.replace(/_/g, " "))} +${r.points}</b><span class="sub">Today ${r.today_total} points</span>`, "warm", "game");
    case "schedule_family_call":
      return addCard(`<b>📹 ${esc(r.with)}</b><span class="sub">Video call · ${esc(fmtWhen(r.when))}</span>`, "good", "famcall");
    case "paperwork_help":
      return addCard(`<b>📝 ${esc(r.task)}</b><span class="sub">${(r.steps || []).length} steps · ${esc(r.where)}${r.fee ? " · " + esc(r.fee) : ""}</span>`, "", "paper");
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

function renderHome(h) {
  const e = h.elder;
  $("#greet").textContent = `${T().hello}, ${e.name}${e.honorific ? " " + e.honorific : ""}`;
  $("#when").textContent = new Date().toLocaleString(T().locale, { weekday: "long", hour: "numeric", minute: "2-digit" });
  if (h.call) addCard(`<b>☎ ${esc(h.call.buddy_name)}</b><span class="sub">Thinnai buddy call · ${esc(fmtWhen(h.call.when_iso))}</span>`, "", "call");
  if (h.story) addCard(`<b>New from your oor</b><span class="sub">${esc(h.story.title)} · ${esc(h.story.teller)}</span>`, "", "story");
  if (h.room) addCard(`<span class="pill live">LIVE</span><b>${esc(h.room.title)}</b><span class="sub">${h.room.listeners} listening</span>`, "", "room");
}

// ---------- live All India Radio ----------
let radio = null; // { audio, hls, name, playing }
let pendingRadio = null, heardSinceRadio = false, radioTimer = 0, hlsLoading = null;

function setRadioUI(name, tuning) {
  $("#radioIco").textContent = name ? "⏹" : "📻";
  $("#radioLabel").textContent = name ? T().stop : T().radio;
  $("#radioBtn").classList.toggle("on", !!name);
  $("#radioBar").hidden = !name;
  if (name) {
    $("#radioName").textContent = name;
    $("#radioState").textContent = tuning ? T().tuning : T().on;
    $("#radioBar").classList.toggle("tuning", !!tuning);
  }
}

function loadHls() {
  hlsLoading = hlsLoading || new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = "/static/vendor/hls.light.min.js";
    s.onload = ok;
    s.onerror = fail;
    document.head.appendChild(s);
  });
  return hlsLoading;
}

async function playRadio(stations, i = 0) {
  stopRadio();
  const st = stations[i];
  if (!st) return toast(T().radioFail);
  const audio = new Audio();
  const mine = { audio, hls: null, name: st.name, playing: false };
  radio = mine;
  setRadioUI(st.name, true);
  const next = () => radio === mine && playRadio(stations, i + 1); // this station failed: try the backup
  const go = () => audio.play().catch((err) => {
    if (err.name !== "NotAllowedError") return next();
    stopRadio(); // the browser wants a tap first: the radio button is right there
    toast(`📻 ${T().radio}`);
  });
  audio.onplaying = () => { if (radio === mine) { mine.playing = true; setRadioUI(st.name, false); } };
  audio.onerror = next;
  try { await loadHls(); } catch (_) { /* fall back to the browser's own HLS player */ }
  if (radio !== mine) return; // stopped while the player loaded
  if (window.Hls && Hls.isSupported()) {
    mine.hls = new Hls();
    mine.hls.on(Hls.Events.ERROR, (_, d) => d.fatal && next());
    mine.hls.on(Hls.Events.MANIFEST_PARSED, go);
    mine.hls.loadSource(st.stream);
    mine.hls.attachMedia(audio);
  } else if (audio.canPlayType("application/vnd.apple.mpegurl")) { // iPhone Safari
    audio.src = st.stream;
    go();
  } else next();
}

function stopRadio() {
  if (!radio) return;
  const r = radio;
  radio = null; // first, so the error events below do not start the backup station
  r.hls && r.hls.destroy();
  r.audio.pause();
  r.audio.removeAttribute("src");
  setRadioUI(null);
}

function queueRadio(r) {
  pendingRadio = r;
  heardSinceRadio = false;
  clearTimeout(radioTimer);
  radioTimer = setTimeout(startPendingRadio, 12000); // in case Thinnai says nothing
}

function startPendingRadio() {
  clearTimeout(radioTimer);
  const r = pendingRadio;
  pendingRadio = null;
  if (!r) return;
  if (active) stop(); // end the talk: the mic would hear the radio, and an idle session still costs
  playRadio(r.stations);
}

$("#radioBtn").onclick = async () => {
  if (radio) return stopRadio();
  if (active) stop();
  const r = await (await fetch("/api/radio")).json();
  playRadio(r.stations);
};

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
  if (pendingRadio) heardSinceRadio = true;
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
      if (pendingRadio && heardSinceRadio) { // Thinnai has named the station: start it when the sentence ends
        setTimeout(startPendingRadio, Math.max(0, (nextTime - playCtx.currentTime) * 1000) + 300);
      }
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
  stopRadio(); // tapping to talk always silences the radio
  pendingRadio = null;
  clearTimeout(radioTimer);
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

    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws?lang=${lang || "ta"}`);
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
  if (!ws || ws.readyState !== WebSocket.OPEN) return toast(T().tapFirst);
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
  if (!ws || ws.readyState !== WebSocket.OPEN) return toast(T().tapFirst);
  ws.send(JSON.stringify({ type: "text", text }));
  say("user", text);
  bubble.user = null;
  $("#typedText").value = "";
};

if (matchMedia("(min-width: 901px)").matches) $("#hood").open = true; // judges on a laptop see it; elders on a phone do not
applyLang();
if (lang && I18N[lang]) setLang(lang); // tell the server again: its memory resets when Cloud Run restarts
else $("#langPick").hidden = false; // first visit: ask for the language before anything else
