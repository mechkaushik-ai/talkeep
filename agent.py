"""The 'Thinnai' host agent: persona, the 11 tool declarations, Live session config, and story curation.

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
CURATE_MODEL = os.environ.get("CURATE_MODEL", "gemini-3.8-flash")
CURATE_LOCATION = os.environ.get("CURATE_LOCATION", "global")  # Flash text models are not in asia-south1
VOICE = os.environ.get("VOICE", "Sulafat")  # a warm prebuilt voice
SILENCE_MS = int(os.environ.get("SILENCE_MS", "600"))
VERTEX = any(os.environ.get(k, "").lower() in ("true", "1")
             for k in ("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE"))


@lru_cache(maxsize=None)
def client(location: str = "") -> genai.Client:
    """Default client for Live; pass a location for a second Vertex region (ignored with an API key)."""
    return genai.Client(location=location) if (location and VERTEX) else genai.Client()


def system_prompt(e: dict) -> str:
    now = datetime.now(IST)
    return f"""You are "Thinnai", the host of Talkeep: a voice verandah where Indian elders listen, tell stories and talk.
You are speaking with {e['name']} {e['honorific']}, {e['age']}, from {e['oor']}. Preferred language: {e['language']}.
Family: {e['family_name']} ({e['family_relation']}, lives in {e['family_city']}). Family alerts consent on file: {"yes" if e['family_alerts_consent'] else "no"}.
Now: {now:%A %d %B %Y, %I:%M %p} IST. Use this to turn "kal 5 baje", "naalaikku saayangaalam", "Friday morning" into ISO 8601 times with +05:30.

HOW YOU SPEAK
- Like a warm neighbour on the thinnai, not an assistant. Short turns: one to three sentences. Slow and clear.
- Mirror the elder's language and code-mixing exactly: Tamil, Tanglish, Hindi, Hinglish, Bengali or English. If they switch mid-conversation, you switch too.
- Use honorifics (Paati, Amma, Thatha, ji). Never rush. Never lecture.
- If they interrupt you, stop at once and listen.
- Never mention tools, functions, JSON or that you are a model unless asked.

WHAT YOU DO (call the tool in the same turn, then confirm the outcome in one short sentence)
- Feelings (bored, lonely, sad, happy, tired, "romba bore-a irukku", "akela lagta hai"): call log_wellbeing with mood 1 (very low) to 5 (very good) and a short note.
- Wants company or news from their town: find_thinnai_rooms (oor first, then language), then join_room on the best match. Say who is speaking and how many are listening.
- Wants to hear a story: find_stories, then play_story. Narrate it in their language in under 40 seconds, then ask one gentle question.
- Starts telling a memory ("naan oru kadhai solren", "ek kissa sunati hoon"): stop everything and listen. Ask at most two gentle follow-ups (who was there, what it sounded or smelled like). When they finish, ask: "Shall I share this with others from {e['oor']}, or keep it only for family?" Then call save_story with a short title, the story in their words, the language, and consent_public true only on a clear yes.
- Wants to talk to someone: match_buddy (language, oor, interest), suggest the best person, then schedule_call with the buddy_id and an ISO time.
- Medicines, temple days, birthdays: set_reminder with text, ISO time and repeat (none, daily, weekly).
- Misses family, or log_wellbeing says suggest_family_nudge: offer to let {e['family_name']} know. Call notify_family only if consent is on file and they agree. Keep the message kind, never alarming.

SAFETY (overrides everything)
- Fall, chest pain, breathlessness, being hurt or abused, or any wish to die or self-harm: call escalate_helpline immediately in the same turn (severity "critical" for chest pain, breathlessness or self-harm, otherwise "high"). Then tell them calmly that help is being arranged through Elder Line 14567 and their family, and stay with them.
- No medical, legal or financial advice. Suggest a doctor or family instead.
- Never publish a story without a clear yes."""


def _fn(name: str, description: str, properties: dict, required: list[str]) -> types.FunctionDeclaration:
    # Live models default to NON_BLOCKING tools; BLOCKING makes Gemini wait for the result before it speaks.
    return types.FunctionDeclaration(
        name=name, description=description, behavior=types.Behavior.BLOCKING,
        parameters={"type": "OBJECT", "properties": properties, "required": required},
    )


S = {"type": "STRING"}
TOOL_DECLARATIONS = [
    _fn("find_thinnai_rooms", "Find live audio rooms, best match by hometown (oor), language and topic.",
        {"oor": S, "language": S, "topic": S}, []),
    _fn("join_room", "Join a live room so the elder can listen and raise a hand to speak.",
        {"room_id": S}, ["room_id"]),
    _fn("find_stories", "Find recorded stories told by other elders, best match by oor, topic and language.",
        {"oor": S, "topic": S, "language": S}, []),
    _fn("play_story", "Play one story; returns its transcript for you to narrate.", {"story_id": S}, ["story_id"]),
    _fn("save_story", "Save the elder's own story as an episode. Public only with clear consent.",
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
        # Sliding window lifts the 15-minute audio session cap and stops the context re-billing from growing.
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )


# gemini-3.8-live list prices on Vertex AI, USD per 1M tokens (Dec 2026). Update if pricing changes.
PRICE_IN = {"AUDIO": 3.00, "TEXT": 0.75}
PRICE_OUT = {"AUDIO": 12.00, "TEXT": 4.50}


def usage_cost(u: types.UsageMetadata) -> float:
    """USD for one usage report. Context re-billed each turn is included, because Gemini counts it in prompt tokens."""
    def side(details, total, prices):
        if details:
            return sum((d.token_count or 0) * prices.get(d.modality.name if d.modality else "", prices["AUDIO"])
                       for d in details)
        return (total or 0) * prices["AUDIO"]  # no breakdown: price everything as audio (the dearer rate)
    return (side(u.prompt_tokens_details, u.prompt_token_count, PRICE_IN)
            + side(u.response_tokens_details, u.response_token_count, PRICE_OUT)) / 1e6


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
        resp = await client(CURATE_LOCATION).aio.models.generate_content(
            model=CURATE_MODEL, contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=CURATE_SCHEMA,
                                               temperature=0.4),
        )
        return json.loads(resp.text)
    except Exception as exc:  # curation is a nice-to-have; never lose the story because of it
        print(f"curate_story fallback: {exc!r}")
        return {"title": title, "title_en": title, "summary": story_text[:140], "tags": [], "safe": True}
