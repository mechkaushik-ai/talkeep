# Talkeep: India's lost verandah, rebuilt in voice

Talkeep is a real-time vernacular voice companion for Indian elders, built on the **Gemini Live API (native audio-to-audio) on Google Cloud**.
An elder picks Tamil, Kannada, Hindi or English on the first screen, taps one button and speaks, code-mixing freely. Gemini listens, reasons over their mood, hometown (*oor*) and history, and **acts**: it joins hometown listening rooms, plays other elders' stories, turns the elder's own story into an **Oor Radio episode in their real voice with a picture-book page for grandchildren abroad**, stops **digital-arrest and KYC scams** mid-call (Kavach), reads a medicine strip or pension letter from a photo, knows today's festival and rahu kalam, plays live All India Radio, keeps Paati's recipes and remedies and the family tree, plays Antakshari and riddles, guides pension paperwork, books buddy and family video calls, sets reminders, nudges family, and escalates to Elder Line 14567 when there is danger.

Team Talkeep · YourStory × Hack2skill **Build with Google Gemini** · Open Innovation: Real-World Voice AI with Google Gemini

| | |
|---|---|
| Live prototype | `https://talkeep-sfxqx4vp5a-el.a.run.app` (elder screen), `/family` (family view), `/ops` (NGO insights) |
| Demo video | `<YouTube link>` |
| Model | `gemini-3.8-live` on Vertex AI, region `asia-south1` (Mumbai) |

![Elder screen and under-the-hood panel](docs/ui-elder.png)

*Elder screen (left) and the under-the-hood panel judges see (right). Preview rendered from the real UI with a scripted replay of the demo flow.*

## The loop: Voice → Understanding → Reasoning → Action → Outcome

```mermaid
flowchart LR
  A[Elder speaks<br/>any phone / browser] -->|16 kHz PCM over WebSocket| B[Cloud Run<br/>FastAPI voice gateway]
  B -->|Live API session| C[Gemini 3.8 Live<br/>native audio + function calling]
  A -->|Show Thinnai photo| B
  C -->|tool calls| D[Actions API<br/>20 typed tools]
  D --> E[(SQLite store<br/>rooms, stories, calls, reminders,<br/>wellbeing, alerts, documents)]
  D -->|check_scam · whats_today| F[Gemini 3.8 Flash<br/>+ Google Search grounding]
  D -->|read_document| F2[Gemini 3.8 Flash<br/>vision, structured output]
  D -->|save_story, in background| H[Flash script + Flash TTS two-voice intro<br/>+ elder's real voice + Nano Banana illustration]
  H --> I[/story/id: Oor Radio episode<br/>+ bilingual picture book, WhatsApp-ready/]
  C -->|24 kHz audio + transcripts| B --> A
  E --> G[Family view<br/>mood trend, minutes not alone]
```

**What the demo shows**

1. *"Romba bore-a irukku… Madurai pathi yaaravadhu pesuraangala?"*: mood is logged (`log_wellbeing`), the Madurai room is found and joined (`find_thinnai_rooms`, `join_room`).
2. The elder interrupts: *"Naan oru kadhai solren!"*. Audio stops at once (barge-in), Gemini listens, asks for consent, and `save_story` publishes the episode after Gemini Flash gives it a title, tags and a safety check.
3. Hinglish: *"Kal 5 baje Sundaram ji se baat karwa do"*: `match_buddy` and `schedule_call` book tomorrow 17:00 IST.
4. The family view updates live: mood 2 → 4, minutes not alone, story published, call booked.
5. **Kavach:** *"Customs officer video call-la irukkar, parcel-la drugs-nu solraar…"*. The digital-arrest circuit breaker answers instantly from the rule book (no web round trip): "No police arrests anyone on a video call. Cut the call." Family is alerted and the family view counts "Scams stopped: 1". Other calls and WhatsApp forwards get a verdict from Gemini Flash grounded in Google Search, with a report text ready for Sanchar Saathi Chakshu or 1930.
6. **Show Thinnai:** she photographs a medicine strip. Gemini Live sees it; `read_document` has Gemini Flash extract the printed name, strength and expiry as JSON; Thinnai asks how the doctor said to take it and sets the reminder. It never suggests a dose.
7. **Story to shareable content:** the saved story becomes `/story/<id>`. It has a two-voice Gemini TTS intro and outro around **the elder's own recorded voice**, a Nano Banana watercolour, the story in Tamil and English, and five words for a grandchild in Toronto to learn. The page has Open Graph tags so it previews on WhatsApp.
8. TV or street noise plays throughout. Low-sensitivity voice activity detection plus browser echo cancellation and noise suppression keep the conversation stable.

### Why side calls

Vertex AI documents that a Live session cannot combine Google Search grounding (or RAG) with custom function calling, and `gemini-3.8-live` has no structured output or Maps grounding. So Live does what it is best at (real-time voice, turn-taking, choosing the action), and each grounded or structured job is a **function tool whose handler calls Gemini 3.8 Flash**, Flash TTS or a Nano Banana image model from the server. The slow jobs (the episode and the picture book, 10–30 s) run in the background, so the conversation never waits.

## Hackathon capabilities, and where they live in the code

| Capability | How | Where |
|---|---|---|
| Native real-time voice | Gemini Live audio-to-audio, streamed PCM both ways; voice-to-voice latency badge in the UI; `interrupted` events flush playback | `server.py`, `static/app.js` |
| Commercial viability, measured | Live session-cost badge computed from Gemini's own usage metadata at list prices, including context re-billed each turn | `agent.py` `usage_cost`, `static/app.js` |
| Vernacular, code-switched | Persona mirrors the elder's language mix; native audio needs no separate speech-to-text | `agent.py` `system_prompt` |
| Meaningful Gemini use | Gemini Live picks listen / tell / connect / protect from intent, mood, oor and history; it orchestrates four more model jobs: grounded Flash (Kavach, panchang), Flash vision (documents), Flash TTS (episode host voices) and Nano Banana (illustration) | `agent.py` |
| Actionable execution | 20 typed, **blocking** function declarations write to a real database; each call is shown in the action log and the family view | `tools.py` |
| Story to shareable content (bonus) | Oor Radio episode in the elder's real voice, bilingual picture book, WhatsApp preview | `tools.build_episode`, `static/story.html` |
| Acoustic resilience | `START_SENSITIVITY_LOW`, tuned `silence_duration_ms`, browser echo cancellation, noise suppression and auto gain | `agent.py` `live_config`, `static/app.js` |
| Safety | Fall, pain, abuse or self-harm words trigger `escalate_helpline` in the same turn; stories publish only with consent; family alerts only with consent on file | `agent.py`, `tools.py` |
| Measurable impact | Minutes not alone, scams stopped, rooms joined, stories told, calls booked, mood trend | `tools.family()`, `static/family.html` |

## The 20 tools

| Tool | Writes |
|---|---|
| `find_thinnai_rooms`, `join_room` | room listener count, `room_joins` |
| `find_stories`, `play_story` | story play count |
| `save_story` | new episode in `stories` (public only with consent; Gemini Flash title, tags and safety check) |
| `match_buddy`, `schedule_call` | `calls` |
| `set_reminder` | `reminders` |
| `log_wellbeing` | `wellbeing` (returns the low-mood streak) |
| `notify_family` | `alerts` (checks consent first) |
| `escalate_helpline` | `alerts` for Elder Line 14567 and family |
| `check_scam` (Kavach) | `alerts` with verdict, Chakshu category and channel only (not the message); urgent family alert on a scam |
| `read_document` | `documents` with the extracted facts (the photo itself is kept in memory only, never stored) |
| `whats_today` | nothing; one grounded lookup per town, language and day, cached |
| `play_radio` | nothing; the browser plays live All India Radio (Vividh Bharati / Akashvani) in Tamil, Kannada or Hindi through `/radio/<station>/<file>`, with a backup station |
| `save_recipe` | `recipes`: Paati's Kitchen & Remedy Book (remedies kept as tradition, never as medical advice) |
| `add_to_family_tree` | `kin`: Kudumbam family tree; people named in saved stories are added from the storybook too |
| `game_score` | `games`: Antakshari (song titles, never lyrics), vidukathai, ogatu, paheli, proverbs, guess the year |
| `schedule_family_call` | `calls` and a family alert with a Google Calendar invite link (add Meet in one click) |
| `paperwork_help` | nothing; Jeevan Pramaan, PM Vaya Vandana, SCSS, Aadhaar steps from official sites via grounded Flash |

`find_stories` ranks by meaning across the whole oor archive with `gemini-embedding-2` when the elder names a topic, and falls back to hometown and language ranking if embeddings are unavailable.

## The 15 features from the research, and their status

| # | Feature | Status in this prototype |
|---|---|---|
| 1 | Kavach scam second opinion + digital-arrest circuit breaker | Built (`check_scam`) |
| 2 | Show Thinnai: photo to spoken explanation | Built (`read_document`) |
| 3 | Oor Radio episode + grandchild storybook | Built (`save_story` → `/story/<id>`) |
| 4 | Inraiya Naal: festival, tithi, rahu kalam | Built (`whats_today`) |
| 5 | Paati's Kitchen & Remedy Book | Built (`save_recipe`, family view) |
| 6 | Kudumbam family tree from stories | Built (`add_to_family_tree` + people extracted into each storybook) |
| 7 | Mother-tongue bridge for grandchildren | Built, light: five words per storybook page, collected on the family view |
| 8 | Pension and paperwork voice guide | Built (`paperwork_help`, grounded Flash) |
| 9 | Oor story map | Built, light: stories grouped by town with Google Maps links on the family view (Maps grounding is next) |
| 10 | Voice-booked family video calls | Built, light: Google Calendar invite link; Calendar and Meet APIs with family sign-in are next |
| 11 | Elder's own voice for episode intros | Roadmap: the episode already plays the elder's real recorded voice; voice replication is in Preview, not offered in India, and needs the elder's recorded consent |
| 12 | Antakshari and memory-care games | Built (`game_score`, persona) |
| 13 | Operator / NGO insights agent | Built, light: `/ops` page where Gemini Flash answers questions over aggregate numbers only; ADK + BigQuery is next |
| 14 | Oor archive semantic search | Built (`gemini-embedding-2` inside `find_stories`) |
| 15 | Missed-call / IVR bridge for feature phones | Roadmap: needs a telephony provider connected to the Live API |

Every call is also logged to `events` with its arguments, result and duration, which gives an audit trail.

## Deploy to Cloud Run (Cloud Shell, about 10 minutes)

```bash
git clone https://github.com/mechkaushik-ai/talkeep.git && cd talkeep
gcloud config set project YOUR_PROJECT_ID
./deploy.sh                    # enables APIs, grants IAM, builds and deploys, prints the URL
MIN_INSTANCES=1 ./deploy.sh    # optional: keep one warm instance while judges test it
```

`deploy.sh` enables Cloud Run, Cloud Build, Artifact Registry and Vertex AI. It grants the compute service account `roles/run.builder` and `roles/aiplatform.user`, then deploys with `--timeout=3600` (one voice session is one WebSocket request) and `--max-instances=1` (the prototype keeps state in one SQLite file).

## Run locally

```bash
pip install -r requirements.txt
cp .env.example .env           # pick Vertex AI (gcloud auth application-default login) or a Gemini API key
set -a; source .env; set +a
uvicorn server:app --reload --port 8080
# open http://localhost:8080 in Chrome and allow the microphone
```

Use headphones when testing on a laptop, so the agent never hears its own voice.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `GOOGLE_GENAI_USE_VERTEXAI` | (unset) | `True` for Vertex AI; otherwise `GOOGLE_API_KEY` is used |
| `GOOGLE_CLOUD_PROJECT` / `GOOGLE_CLOUD_LOCATION` | (unset) | Location must be set, e.g. `asia-south1`; the SDK falls back to `global`, where Live is not served |
| `LIVE_MODEL` | `gemini-3.8-live` | Any Live native-audio model |
| `CURATE_MODEL` / `CURATE_LOCATION` | `gemini-3.8-flash` / `global` | Side calls: curation, Kavach, panchang, documents, picture book |
| `TTS_MODEL` / `NARRATOR_VOICE` | `gemini-3.8-flash-tts` / `Puck` | Episode intro and outro (Thinnai uses `VOICE`) |
| `IMAGE_MODEL` / `IMAGE_FALLBACK` | `gemini-nano-banana-2.1` / `gemini-3.1-flash-lite-image` | Picture-book illustration; check the exact Vertex model ID in Model Garden |
| `MEDIA_DIR` | `/tmp/talkeep_media` | Episode audio and illustrations |
| `VOICE` | `Sulafat` | Prebuilt Gemini voice |
| `SILENCE_MS` | `600` | Raise if elders get cut off mid-pause; lower for snappier turns |
| `DB_PATH` | `/tmp/talkeep.db` | SQLite file |

## Cost

At `gemini-3.8-live` list prices ($3 per 1M audio tokens in, $12 per 1M out, 25 tokens per second), a minute costs about $0.0045 of elder audio and $0.018 of agent audio before context re-billing. Sliding-window compression is on to cap that re-billing. The under-the-hood panel shows each session's cost from Gemini's own usage metadata, so the per-elder figure is measured, not assumed. Cloud Run at this scale stays inside the free tier. A full day of building and demos fits easily inside a $100 credit.

## Repo layout

```
server.py         FastAPI app: pages, /api/home, /api/family, /story/<id>, /media, /ws voice bridge (audio, photos, voice clip)
agent.py          Thinnai persona, 14 tool declarations, Live config, Gemini side calls (Kavach, documents, panchang, episode, picture book)
tools.py          SQLite schema, seed data, the 14 tools, background episode builder, read models for the UI
static/           elder screen (index.html, app.js, mic-worklet.js), family view, story page template, styles
tests/            offline tests for every tool and the HTTP API (pytest)
deploy.sh         one-shot Cloud Run deploy from Cloud Shell
```

## Prototype limits (honest list)

- One demo elder (Kamala Paati, 78, Madurai). Rooms, stories and buddies are seed data; rooms are simulated, not live audio.
- Family push, buddy calls and the Elder Line handoff are recorded in the database but not sent. Real channels (FCM, Exotel IVR, the 14567 partner API) are the next step.
- SQLite in `/tmp` resets when the Cloud Run instance restarts. Firestore is next.
- Browser client only; the Flutter app, missed-call IVR and Thinnai box are on the roadmap.

## Licence

MIT
