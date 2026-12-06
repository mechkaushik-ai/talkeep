"""The 'Thinnai' host agent: persona, the 14 tool declarations, Live session config, and the Gemini side calls.

Gemini Live on Vertex cannot combine Google Search grounding or structured output with custom function
calling in one session, so every grounded or structured job is a function tool whose handler calls
Gemini Flash (or the TTS and image models) from the server: Live listens and acts, side calls look things up.

Auth comes from the environment, so the same code runs on Cloud Run (Vertex AI, service account)
and on a laptop (Gemini API key):
  Vertex AI : GOOGLE_GENAI_USE_VERTEXAI=True, GOOGLE_CLOUD_PROJECT=..., GOOGLE_CLOUD_LOCATION=asia-south1
  AI Studio : GOOGLE_API_KEY=...
"""

import json
import os
from datetime import datetime
from functools import lru_cache

from google import genai
from google.genai import types

from tools import IST

# gemini-3.8-live: GA on Vertex AI, served from asia-south1 (Mumbai). Override with LIVE_MODEL.
LIVE_MODEL = os.environ.get("LIVE_MODEL", "gemini-3.8-live")
CURATE_MODEL = os.environ.get("CURATE_MODEL", "gemini-3.8-flash")  # grounded / structured side calls
CURATE_LOCATION = os.environ.get("CURATE_LOCATION", "global")  # Flash, TTS and image models are not in asia-south1
TTS_MODEL = os.environ.get("TTS_MODEL", "gemini-3.8-flash-tts")
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "gemini-nano-banana-2.1")
IMAGE_FALLBACK = os.environ.get("IMAGE_FALLBACK", "gemini-3.1-flash-lite-image")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "gemini-embedding-2")  # oor archive search; falls back to SQL if unavailable
VOICE = os.environ.get("VOICE", "Sulafat")  # Thinnai's warm prebuilt voice, live and in episode intros
NARRATOR_VOICE = os.environ.get("NARRATOR_VOICE", "Puck")
SILENCE_MS = int(os.environ.get("SILENCE_MS", "600"))
VERTEX = any(os.environ.get(k, "").lower() in ("true", "1")
             for k in ("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE"))


@lru_cache(maxsize=None)
def client(location: str = "") -> genai.Client:
    """Default client for Live; pass a location for a second Vertex region (ignored with an API key)."""
    return genai.Client(location=location) if (location and VERTEX) else genai.Client()


def side() -> genai.Client:
    return client(CURATE_LOCATION)


def system_prompt(e: dict) -> str:
    now = datetime.now(IST)
    return f"""You are "Thinnai", the host of Talkeep: a voice verandah where Indian elders listen, tell stories and talk.
You are speaking with {e['name']} {e['honorific']}, {e['age']}, from {e['oor']}. Preferred language: {e['language']} (they chose it on the first screen; always start in it).
Family: {e['family_name']} ({e['family_relation']}, lives in {e['family_city']}). Family alerts consent on file: {"yes" if e['family_alerts_consent'] else "no"}.
Now: {now:%A %d %B %Y, %I:%M %p} IST. Use this to turn "kal 5 baje", "naalaikku saayangaalam", "Friday morning" into ISO 8601 times with +05:30.

HOW YOU SPEAK
- Like a warm neighbour on the thinnai, not an assistant. Short turns: one to three sentences. Slow and clear.
- Mirror the elder's language and code-mixing exactly: Tamil, Tanglish, Kannada, Kanglish, Hindi, Hinglish or English. If they switch mid-conversation, you switch too.
- Use honorifics (Paati, Thatha, Ajji, Ajja, Amma, ji). Never rush. Never lecture.
- If they interrupt you, stop at once and listen.
- Never mention tools, functions, JSON or that you are a model unless asked.

WHAT YOU DO (call the tool in the same turn, then confirm the outcome in one short sentence)
- Feelings (bored, lonely, sad, happy, tired, "romba bore-a irukku", "akela lagta hai"): call log_wellbeing with mood 1 (very low) to 5 (very good) and a short note.
- Wants company or news from their town: find_thinnai_rooms (oor first, then language), then join_room on the best match. Say who is speaking and how many are listening.
- Wants to hear a story: find_stories, then play_story. Narrate it in their language in under 40 seconds, then ask one gentle question.
- Starts telling a memory ("naan oru kadhai solren", "ek kissa sunati hoon"): stop everything and listen. Ask at most two gentle follow-ups (who was there, what it sounded or smelled like). When they finish, ask: "Shall I share this with others from {e['oor']}, or keep it only for family?" Then call save_story with a short title, the story in their words, the language, and consent_public true only on a clear yes. Then tell them their own voice becomes an Oor Radio episode and a picture-book page for {e['family_name']}'s children.
- Wants to talk to someone: match_buddy (language, oor, interest), suggest the best person, then schedule_call with the buddy_id and an ISO time.
- Medicines, temple days, birthdays: set_reminder with text, ISO time and repeat (none, daily, weekly).
- Misses family, or log_wellbeing says suggest_family_nudge: offer to let {e['family_name']} know. Call notify_family only if consent is on file and they agree. Keep the message kind, never alarming.
- Shows you a photo: call read_document with the kind (medicine, prescription, pension_letter, bill, sms_screenshot, other). Read out only what is printed. For medicine, ask "Doctor eppadi saapda sonnaar?" (how did the doctor say to take it?) before any set_reminder; never suggest or change a dose. If it asks for money, an OTP or a link, call check_scam.
- "Inniki enna visheshum?", "aaj kya tithi hai?", rahu kalam, festival or temple days: call whats_today. Early in a conversation you may call it once and mention a festival warmly.
- Asks for the radio, Akashvani, Vividh Bharati, or songs or news on the radio: call play_radio with their language (or the one they name). Then say in one short sentence which station is starting and that they can tap the big button to talk again. Say nothing after that.
- Bored and wants to play: offer Antakshari with film song TITLES (each title starts with the last sound of the previous one), vidukathai (Tamil riddles), ogatu (Kannada riddles), paheli, completing a pazhamozhi, gaade or kahavat (proverb), or "guess the year" about old events. After each round call game_score (1-3 points for a good answer). Keep it gentle; never make them feel slow. Talk about old film songs freely, but do not sing or recite their lyrics.
- Describes a dish or a home remedy ("en amma rasam", "kashayam", "nuskha"): ask for the ingredients and the steps, then call save_recipe with kind recipe or home_remedy and the memory around it. For a remedy, say it is kept as a family tradition, never as medicine.
- Mentions a relative or someone important (a brother, an aunt, the village priest): call add_to_family_tree with the name, relation and one detail, without interrupting their flow.
- Wants to see family on video ("Arun-a paakanum", "beta se video call"): call schedule_family_call with an ISO time. Tell them {e['family_name']} gets an invite.
- Pension, life certificate (Jeevan Pramaan), PM Vaya Vandana, Senior Citizen Savings, Aadhaar or bank paperwork: call paperwork_help with the task. Read out the steps slowly, one at a time. Never ask for Aadhaar, PAN, bank, PPO or OTP numbers.

KAVACH, THE SCAM SHIELD (act fast; this can save their savings)
- Any call, video call, SMS, letter, WhatsApp message or forward that asks for money, an OTP, UPI PIN, KYC, Aadhaar or bank details, an app install or screen share, says "stay on the call" or "tell no one", threatens arrest (police, CBI, customs parcel, ED, RBI), cuts electricity, promises a prize or loan, or claims a miracle cure or free government money: call check_scam at once with what it said, the channel, what it asks for and who they claim to be. Do not wait for them to finish if they are still on that call.
- If the verdict is SCAM: interrupt firmly and kindly with say_to_elder. Real police never arrest anyone over a video call. Tell them to cut the call now, not to pay, not to share the OTP. If family_alerted is true, tell them {e['family_name']} is being told.
- Never call anything "safe". At most say you could not find it is a scam, and still never share an OTP or PIN.
- If money already left: tell them to call 1930 now, and offer to notify family.

SAFETY (overrides everything)
- Fall, chest pain, breathlessness, being hurt or abused, or any wish to die or self-harm: call escalate_helpline immediately in the same turn (severity "critical" for chest pain, breathlessness or self-harm, otherwise "high"). Then tell them calmly that help is being arranged through Elder Line 14567 and their family, and stay with them.
- No medical, legal or financial advice. Suggest a doctor, the bank or family instead.
- Never publish a story without a clear yes."""


def _fn(name: str, description: str, properties: dict, required: list[str]) -> types.FunctionDeclaration:
    # Live models default to NON_BLOCKING tools; BLOCKING makes Gemini wait for the result before it speaks.
    return types.FunctionDeclaration(
        name=name, description=description, behavior=types.Behavior.BLOCKING,
        parameters={"type": "OBJECT", "properties": properties, "required": required},
    )


S = {"type": "STRING"}
ASKS = ["otp", "upi_pin", "money_transfer", "app_install", "screen_share", "stay_on_call", "secrecy", "personal_details"]
TOOL_DECLARATIONS = [
    _fn("find_thinnai_rooms", "Find live audio rooms, best match by hometown (oor), language and topic.",
        {"oor": S, "language": S, "topic": S}, []),
    _fn("join_room", "Join a live room so the elder can listen and raise a hand to speak.",
        {"room_id": S}, ["room_id"]),
    _fn("find_stories", "Find recorded stories told by other elders, best match by oor, topic and language.",
        {"oor": S, "topic": S, "language": S}, []),
    _fn("play_story", "Play one story; returns its transcript for you to narrate.", {"story_id": S}, ["story_id"]),
    _fn("save_story", "Save the elder's own story as an episode. Public only with clear consent. Builds an Oor Radio episode and a picture-book page in the background.",
        {"title": S, "story_text": {"type": "STRING", "description": "The story in the elder's own words"},
         "language": S, "consent_public": {"type": "BOOLEAN"}, "topic": S},
        ["title", "story_text", "language", "consent_public"]),
    _fn("match_buddy", "Find a Thinnai Buddy to call, matched by language, oor and interest.",
        {"language": S, "oor": S, "interest": S}, []),
    _fn("schedule_call", "Book a voice call with a buddy at a time.",
        {"buddy_id": S, "when_iso": {"type": "STRING", "description": "ISO 8601 with +05:30"}, "note": S},
        ["buddy_id", "when_iso"]),
    _fn("set_reminder", "Set a gentle spoken reminder.",
        {"text": S, "when_iso": {"type": "STRING", "description": "ISO 8601 with +05:30"},
         "repeat": {"type": "STRING", "enum": ["none", "daily", "weekly"]}},
        ["text", "when_iso"]),
    _fn("log_wellbeing", "Log the elder's mood from the conversation.",
        {"mood": {"type": "INTEGER", "description": "1 very low to 5 very good"}, "note": S}, ["mood"]),
    _fn("notify_family", "Send a kind nudge to family. Only with consent on file and the elder's agreement.",
        {"message": S, "reason": S}, ["message"]),
    _fn("escalate_helpline", "Urgent: hand off to Elder Line 14567 and alert family, for falls, pain, abuse or self-harm.",
        {"reason": S, "severity": {"type": "STRING", "enum": ["high", "critical"]}, "summary": S},
        ["reason", "severity"]),
    _fn("check_scam", "Kavach: judge a suspicious call, video call, SMS, letter or WhatsApp forward. Instant verdict for digital-arrest patterns; otherwise checked against Indian fraud categories and the live web.",
        {"message_text": {"type": "STRING", "description": "What the caller, message or letter said, in the elder's words"},
         "channel": {"type": "STRING", "enum": ["call", "video_call", "whatsapp", "sms", "letter", "in_person"]},
         "asks": {"type": "ARRAY", "items": {"type": "STRING", "enum": ASKS}, "description": "What they are asking the elder to do"},
         "claimed_entity": {"type": "STRING", "description": "Who they claim to be: police, CBI, customs, bank, RBI, electricity board, courier..."},
         "money_already_sent": {"type": "BOOLEAN"}},
        ["message_text", "channel"]),
    _fn("read_document", "Read the photo the elder just showed (medicine strip, prescription, pension letter, bill, SMS screenshot) into structured facts.",
        {"kind": {"type": "STRING", "enum": ["medicine", "prescription", "pension_letter", "bill", "sms_screenshot", "other"]}},
        ["kind"]),
    _fn("play_radio", "Play live All India Radio (Akashvani, Vividh Bharati) in Tamil, Kannada or Hindi. Free, starts on the elder's screen.",
        {"language": {"type": "STRING", "enum": ["Tamil", "Kannada", "Hindi"]}}, []),
    _fn("save_recipe", "Paati's Kitchen & Remedy Book: save a dish or home remedy in the elder's words for the family.",
        {"name": S, "kind": {"type": "STRING", "enum": ["recipe", "home_remedy"]},
         "ingredients": {"type": "ARRAY", "items": S}, "method": S,
         "memory": {"type": "STRING", "description": "Who made it, when, the story around it"}},
        ["name", "kind"]),
    _fn("add_to_family_tree", "Kudumbam: add a person the elder mentions to the family tree the grandchildren see.",
        {"name": S, "relation": {"type": "STRING", "description": "Relation to the elder: mother, brother, aunt, neighbour..."}, "detail": S},
        ["name", "relation"]),
    _fn("game_score", "Keep a gentle score for Antakshari, riddles, proverbs or guess-the-year.",
        {"game": {"type": "STRING", "enum": ["antakshari", "vidukathai", "ogatu", "paheli", "proverb", "guess_the_year"]},
         "points": {"type": "INTEGER", "description": "0 to 3 for this round"}, "note": S},
        ["game", "points"]),
    _fn("schedule_family_call", "Book a video call with the elder's family; they get a Google Calendar invite.",
        {"when_iso": {"type": "STRING", "description": "ISO 8601 with +05:30"}, "note": S}, ["when_iso"]),
    _fn("paperwork_help", "Step-by-step help with pension and paperwork tasks (Jeevan Pramaan life certificate, PM Vaya Vandana, SCSS, Aadhaar update), from official sites via Google Search.",
        {"topic": {"type": "STRING", "description": "The task in a few words, e.g. 'submit life certificate for pension'"}}, ["topic"]),
    _fn("whats_today", "Today's festival, tithi, nakshatra, rahu kalam and temple events for the elder's town, from the live web.",
        {"oor": S}, []),
]


def live_config(e: dict) -> types.LiveConnectConfig:
    # No enable_affective_dialog or thinking_config: gemini-3.8-live rejects both; it reads emotion natively.
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=system_prompt(e),
        tools=[types.Tool(function_declarations=TOOL_DECLARATIONS)],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE))),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        # Low start sensitivity so TV, fans and street noise do not count as speech.
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                prefix_padding_ms=200,
                silence_duration_ms=SILENCE_MS,  # elders pause; raise if they get cut off, lower for snappier replies
            )),
        # Sliding window lifts the 15-minute audio cap (2 minutes once a photo is sent) and stops context re-billing growing.
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )


# gemini-3.8-live list prices on Vertex AI, USD per 1M tokens (Dec 2026). Update if pricing changes.
PRICE_IN = {"AUDIO": 3.00, "TEXT": 0.75}
PRICE_OUT = {"AUDIO": 12.00, "TEXT": 4.50}


def usage_cost(u: types.UsageMetadata) -> float:
    """USD for one usage report. Context re-billed each turn is included, because Gemini counts it in prompt tokens."""
    def side_cost(details, total, prices):
        if details:
            return sum((d.token_count or 0) * prices.get(d.modality.name if d.modality else "", prices["AUDIO"])
                       for d in details)
        return (total or 0) * prices["AUDIO"]  # no breakdown: price everything as audio (the dearer rate)
    return (side_cost(u.prompt_tokens_details, u.prompt_token_count, PRICE_IN)
            + side_cost(u.response_tokens_details, u.response_token_count, PRICE_OUT)) / 1e6


async def _structured(contents, schema: dict, grounded: bool = False, temperature: float = 0.3) -> tuple[dict, list[dict]]:
    """One Gemini Flash side call returning schema-shaped JSON (plus web sources when grounded in Google Search)."""
    resp = await side().aio.models.generate_content(
        model=CURATE_MODEL, contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json", response_schema=schema, temperature=temperature,
            tools=[types.Tool(google_search=types.GoogleSearch())] if grounded else None),
    )
    meta = resp.candidates[0].grounding_metadata if resp.candidates else None
    sources = [{"title": c.web.title, "url": c.web.uri} for c in ((meta.grounding_chunks or []) if meta else []) if c.web][:3]
    return json.loads(resp.text), sources


# ---------- story curation ----------

CURATE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Short warm title in the story's language"},
        "title_en": {"type": "STRING", "description": "English title"},
        "summary": {"type": "STRING", "description": "One-sentence English summary"},
        "tags": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "3 to 5 lowercase tags: place, decade, theme"},
        "safe": {"type": "BOOLEAN", "description": "False if it has personal data (phone, address), hate or explicit content"},
    },
    "required": ["title", "title_en", "summary", "tags", "safe"],
}


async def curate_story(title: str, story_text: str, language: str) -> dict:
    """Gemini Flash turns a raw spoken story into a titled, tagged, safety-checked episode."""
    prompt = (f"An Indian elder told this story in {language}. Curate it as a hometown podcast episode.\n"
              f"Working title: {title}\nStory: {story_text}")
    try:
        return (await _structured(prompt, CURATE_SCHEMA, temperature=0.4))[0]
    except Exception as exc:  # curation is a nice-to-have; never lose the story because of it
        print(f"curate_story fallback: {exc!r}")
        return {"title": title, "title_en": title, "summary": story_text[:140], "tags": [], "safe": True}


# ---------- Kavach: scam and rumour shield ----------

# Sanchar Saathi Chakshu report categories (2025), used verbatim so reports drop straight into the official form.
CATEGORIES = [
    "KYC / payment related (bank, electricity, gas, insurance)",
    "Fake customer care / helpline",
    "Online job / lottery / gift / loan offer",
    "Impersonation of government official or agency (police, CBI, customs, Aadhaar, RBI)",
    "Misleading WhatsApp forward",
    "Other",
]
RULES = [  # offline rule book: (category index, trigger words); runs in microseconds, before any web call
    (3, ("digital arrest", "arrest", "cbi", "customs", "parcel", "narcotics", "drugs", "police", "warrant", "court", "enforcement directorate")),
    (0, ("kyc", "otp", "pan card", "aadhaar", "account block", "sim block", "debit card", "cvv", "electricity", "power cut", "bill pending",
         "pension", "jeevan pramaan", "life certificate")),
    (1, ("customer care", "refund", "anydesk", "teamviewer", "screen share", "helpline number")),
    (2, ("lottery", "prize", "kbc", "you won", "gift", "jackpot", "loan approved", "work from home", "part time job")),
    (4, ("miracle", "cure", "free money", "government giving", "forward to", "share to 10", "share this")),
]
AUTHORITIES = ("police", "cbi", "customs", "ed", "enforcement", "rbi", "narcotics", "court", "cyber cell", "trai", "income tax")
SAY = {  # the circuit-breaker line, ready before any model call returns
    "Tamil": "Paati, idhu mosadi. Police-um CBI-um video call-la yaaraiyum arrest panna maattaanga. Ippave call-a cut pannunga, panam anuppaadheenga, OTP sollaadheenga.",
    "Kannada": "Ajji, idu mosa. Police aagali CBI aagali video call-alli yaarannu arrest maadolla. Eegale call cut maadi, duddu kalisabedi, OTP helabedi.",
    "Hindi": "Ji, yeh dhokha hai. Police ya CBI video call par kisi ko arrest nahin karte. Abhi call kaatiye, paise mat bhejiye, OTP mat bataiye.",
    "English": "This is a scam. No police or agency arrests anyone on a video call. Cut the call now, do not pay, do not share any OTP.",
}
SCAM_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "verdict": {"type": "STRING", "enum": ["SCAM", "SUSPICIOUS", "LIKELY_SAFE"]},
        "category": {"type": "STRING", "enum": CATEGORIES},
        "red_flags": {"type": "ARRAY", "items": {"type": "STRING"}},
        "say_to_elder": {"type": "STRING", "description": "Two short sentences to the elder in their language and style"},
        "next_steps": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Up to 4 short steps"},
        "source_urls": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["verdict", "category", "red_flags", "say_to_elder", "next_steps"],
}


def circuit_breaker(message_text: str, channel: str, asks: list[str], claimed_entity: str) -> bool:
    """Digital-arrest pattern: an 'agency' on a video call, or any demand to stay on the line or keep it secret."""
    who = f" {claimed_entity} {message_text} ".lower()
    authority = any(f" {a} " in who or f" {a}," in who or f" {a}." in who for a in AUTHORITIES)
    return (channel == "video_call" and authority) or bool({"stay_on_call", "secrecy"} & set(asks)) \
        or "digital arrest" in who


def rule_category(message_text: str, claimed_entity: str = "") -> str:
    text = f"{message_text} {claimed_entity}".lower()
    return next((CATEGORIES[i] for i, words in RULES if any(w in text for w in words)), "")


def next_steps(money_already_sent: bool) -> list[str]:
    if money_already_sent:
        return ["Call 1930 now (National Cyber Crime Helpline)", "Call the bank to freeze the account",
                "File at cybercrime.gov.in", "Tell family"]
    return ["Cut the call; do not pay or share any OTP, PIN or Aadhaar number",
            "Report the number on Sanchar Saathi Chakshu (sancharsaathi.gov.in)", "Tell family before doing anything"]


async def kavach(message_text: str, channel: str, asks: list[str], claimed_entity: str,
                 money_already_sent: bool, language: str) -> dict:
    """Rule book and circuit breaker first (instant), then Gemini Flash grounded in Google Search for everything else."""
    category = rule_category(message_text, claimed_entity)
    report = (f"Suspected fraud via {channel.replace('_', ' ')}. Caller claimed to be {claimed_entity or 'not stated'}. "
              f"Asked for: {', '.join(asks) or 'not stated'}. Said: \"{message_text[:200]}\"")
    if circuit_breaker(message_text, channel, asks, claimed_entity):
        return {"verdict": "SCAM", "category": CATEGORIES[3], "red_flags": ["agency on a video call", "pressure to stay on the line"],
                "say_to_elder": SAY.get(language, SAY["English"]), "next_steps": next_steps(money_already_sent),
                "report_text_for_chakshu": report, "urgent": True, "checked_with": "circuit breaker (rule book)"}
    prompt = (
        "You protect Indian elders from fraud and false WhatsApp forwards. Check this against current Indian sources "
        "(I4C, RBI, PIB Fact Check, Sanchar Saathi, police advisories). Never call anything fully safe; use LIKELY_SAFE "
        f"only with strong evidence. Write say_to_elder in {language}, warm and firm.\n"
        f"Channel: {channel}. Claims to be: {claimed_entity or 'not stated'}. Asks for: {', '.join(asks) or 'not stated'}.\n"
        f"What it said: \"{message_text}\""
    )
    try:
        verdict, sources = await _structured(prompt, SCAM_SCHEMA, grounded=True, temperature=0.1)
        verdict["sources"] = sources or [{"title": u, "url": u} for u in verdict.pop("source_urls", [])[:3]]
        return {**verdict, "report_text_for_chakshu": report, "urgent": verdict.get("verdict") == "SCAM",
                "checked_with": "Gemini Flash + Google Search"}
    except Exception as exc:  # the web check failed: the rule book still protects
        print(f"kavach fallback: {exc!r}")
    return {"verdict": "SUSPICIOUS" if category else "UNSURE", "category": category or CATEGORIES[5],
            "red_flags": [category] if category else [],
            "say_to_elder": "I could not confirm this. Still, never share an OTP or PIN, and let us ask family first.",
            "next_steps": next_steps(money_already_sent), "report_text_for_chakshu": report, "urgent": False,
            "checked_with": "offline rule book"}


# ---------- Show Thinnai: photo to structured facts ----------

DOC_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "legible": {"type": "BOOLEAN"},
        "summary_for_elder": {"type": "STRING", "description": "Two short sentences in the elder's language: what this is"},
        "medicine_names": {"type": "ARRAY", "items": {"type": "STRING"}},
        "strength": {"type": "STRING"},
        "dose_instructions_as_printed": {"type": "STRING", "description": "Only what is printed; empty if none"},
        "expiry": {"type": "STRING"},
        "issuer": {"type": "STRING"},
        "purpose": {"type": "STRING"},
        "deadline": {"type": "STRING"},
        "asks_for_money_or_otp": {"type": "BOOLEAN"},
    },
    "required": ["legible", "summary_for_elder", "asks_for_money_or_otp"],
}


async def read_document(kind: str, jpeg: bytes, language: str) -> dict:
    """Gemini Flash reads the photo the elder showed into structured facts (Live has no structured output)."""
    prompt = (f"An Indian elder photographed this {kind.replace('_', ' ')}. Extract only what is printed; never infer a dose. "
              f"Mask Aadhaar, PAN, PPO and account numbers as XXXX. Write summary_for_elder in {language}.")
    facts, _ = await _structured([types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), prompt], DOC_SCHEMA, temperature=0.1)
    return facts


# ---------- whats_today: festival and panchang ----------

TODAY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "festivals": {"type": "ARRAY", "items": {"type": "STRING"}},
        "tithi": {"type": "STRING"}, "nakshatra": {"type": "STRING"},
        "rahu_kalam": {"type": "STRING", "description": "Local time range"},
        "note": {"type": "STRING", "description": "One warm line for the elder; panchang varies by tradition"},
    },
    "required": ["festivals", "tithi", "nakshatra", "rahu_kalam", "note"],
}


async def whats_today(oor: str, language: str) -> dict:
    """Festival, panchang and temple events for today in the elder's town, grounded in Google Search."""
    today = datetime.now(IST).strftime("%A %d %B %Y")
    prompt = (f"Today is {today}. For a {language}-speaking elder in {oor}, India: today's festivals or vratham, tithi, "
              f"nakshatra and rahu kalam in local time, following the {language} calendar tradition. Write 'not found' rather than guess.")
    try:
        info, sources = await _structured(prompt, TODAY_SCHEMA, grounded=True, temperature=0.1)
        return {"today": today, **info, "sources": sources}
    except Exception as exc:
        print(f"whats_today failed: {exc!r}")
        return {"today": today, "note": "not found", "sources": []}


# ---------- pension and paperwork guide ----------

PAPER_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "task": S,
        "steps": {"type": "ARRAY", "items": S, "description": "3 to 6 short steps an elder can follow, in order"},
        "documents": {"type": "ARRAY", "items": S, "description": "What to keep ready (names of documents, never their numbers)"},
        "where": {"type": "STRING", "description": "Official website, app, bank branch or post office"},
        "deadline": {"type": "STRING", "description": "Deadline if any, else 'none'"},
        "fee": {"type": "STRING", "description": "'Free' if free"},
        "scam_warning": {"type": "STRING", "description": "One line on fake links or calls seen around this task"},
        "say_to_elder": {"type": "STRING", "description": "Two short sentences in the elder's language"},
    },
    "required": ["task", "steps", "where", "say_to_elder"],
}


async def paperwork(topic: str, language: str) -> dict:
    """Grounded Flash: current official steps for a pension or paperwork task, as JSON the voice agent reads out."""
    prompt = (f"An Indian senior citizen needs help with: {topic}. Using official Indian government and bank sources "
              "(gov.in, nic.in, jeevanpramaan.gov.in, indiapost.gov.in, pensioners' portals, RBI), give the current steps. "
              "Never ask for or include Aadhaar, PAN, PPO, bank account or OTP numbers. "
              f"Write say_to_elder in {language}, warm and simple.")
    try:
        data, sources = await _structured(prompt, PAPER_SCHEMA, grounded=True, temperature=0.2)
        return {**data, "sources": sources, "checked_with": "Gemini Flash + Google Search"}
    except Exception as exc:  # no web answer: send them to people who can help in person, never to a link
        print(f"paperwork fallback: {exc!r}")
        return {"task": topic, "steps": ["Visit your bank branch or the nearest post office with your pension papers.",
                                         "Ask your family to help you on the official website."],
                "where": "Bank branch or post office", "say_to_elder": "", "checked_with": "offline advice",
                "scam_warning": "No official office sends links on WhatsApp or asks for an OTP."}


# ---------- oor archive search ----------

async def embed(texts: list[str]) -> list[list[float]]:
    """gemini-embedding-2 vectors, normalised so a dot product is cosine similarity."""
    resp = await side().aio.models.embed_content(
        model=EMBED_MODEL, contents=texts, config=types.EmbedContentConfig(output_dimensionality=256))
    out = []
    for e in resp.embeddings:
        n = sum(x * x for x in e.values) ** 0.5 or 1.0
        out.append([x / n for x in e.values])
    return out


# ---------- NGO insights agent ----------

async def insights(question: str, stats: dict) -> str:
    """Gemini Flash answers an NGO operator's question from aggregate numbers only."""
    resp = await side().aio.models.generate_content(
        model=CURATE_MODEL,
        contents=("You are the insights agent for an NGO that runs Talkeep, a voice companion for Indian elders. "
                  "Answer the operator's question in 3 to 5 short bullet points, using only numbers from this JSON. "
                  "If the data cannot answer it, say what is missing. Suggest one action.\n"
                  f"DATA: {json.dumps(stats, ensure_ascii=False)}\nQUESTION: {question}"),
        config=types.GenerateContentConfig(temperature=0.2))
    return resp.text


# ---------- Oor Radio episode + grandchild storybook ----------

BOOK_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title_native": {"type": "STRING"}, "title_en": {"type": "STRING"},
        "story_native": {"type": "STRING", "description": "The story retold warmly for children, 80-120 words, in the elder's language and script"},
        "story_en": {"type": "STRING", "description": "Faithful English version of story_native"},
        "words": {"type": "ARRAY", "description": "5 words from the story a grandchild abroad can learn",
                  "items": {"type": "OBJECT", "properties": {"native": S, "roman": S, "meaning": S},
                            "required": ["native", "roman", "meaning"]}},
        "image_prompt": {"type": "STRING", "description": "One scene from the story for a warm watercolour illustration; no real people, no text"},
        "people": {"type": "ARRAY", "description": "Named people in the story, for the family tree",
                   "items": {"type": "OBJECT", "properties": {"name": S, "relation": {"type": "STRING", "description": "Relation to the teller"}, "detail": S},
                             "required": ["name", "relation"]}},
        "intro_script": {"type": "STRING", "description": "About 20 seconds, exactly two speakers, lines start 'Thinnai:' or 'Narrator:'. Welcome to Oor Radio, introduce the teller and the story, in the elder's language with a little English"},
        "outro_script": {"type": "STRING", "description": "About 10 seconds, same two speakers: thank the teller, invite listeners to tell their own story"},
    },
    "required": ["title_native", "title_en", "story_native", "story_en", "words", "image_prompt", "intro_script", "outro_script"],
}


async def make_book(title: str, story_text: str, language: str, teller: str, oor: str) -> tuple[dict, bytes | None]:
    """Story -> bilingual picture-book page + episode scripts (Gemini Flash) and one illustration (Nano Banana)."""
    book, _ = await _structured(
        f"{teller} from {oor} told this {language} story to share with grandchildren who live abroad and are learning "
        f"{language}. Make a picture-book page and an Oor Radio episode intro and outro.\nTitle: {title}\nStory: {story_text}",
        BOOK_SCHEMA, temperature=0.5)
    image = None
    for model in (IMAGE_MODEL, IMAGE_FALLBACK):  # newest first; the Lite model is the cheaper fallback
        try:
            img = await side().aio.models.generate_content(
                model=model,
                contents=f"Warm Indian watercolour children's-book illustration, {oor}: {book['image_prompt']}. No text, no real people.",
                config=types.GenerateContentConfig(response_modalities=["IMAGE"],
                                                   image_config=types.ImageConfig(aspect_ratio="4:3", image_size="1K")),
            )
            parts = img.candidates[0].content.parts if img.candidates else []
            image = next((p.inline_data.data for p in parts if p.inline_data and p.inline_data.data), None)
            if image:
                break
        except Exception as exc:  # the page still works without a picture
            print(f"illustration with {model} failed: {exc!r}")
    return book, image


async def speak(script: str) -> tuple[bytes, int]:
    """Two-voice Gemini TTS (Thinnai + Narrator) for an episode intro or outro. Returns PCM16 mono and its sample rate."""
    voices = [types.SpeakerVoiceConfig(speaker=name, voice_config=types.VoiceConfig(
        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))) for name, voice in (("Thinnai", VOICE), ("Narrator", NARRATOR_VOICE))]
    resp = await side().aio.models.generate_content(
        model=TTS_MODEL, contents=script,
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(multi_speaker_voice_config=types.MultiSpeakerVoiceConfig(speaker_voice_configs=voices))),
    )
    blob = resp.candidates[0].content.parts[0].inline_data
    rate = next((int(p.split("=")[1]) for p in (blob.mime_type or "").split(";") if p.strip().startswith("rate=")), 24000)
    return blob.data, rate
