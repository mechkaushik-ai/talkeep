"""Talkeep actions backend: SQLite store + the 11 typed tools Gemini Live can call.

SQLite keeps the prototype to one file and zero setup. On Cloud Run it lives in
/tmp, so data resets when the instance restarts.
shortcut: single-instance SQLite, swap for Firestore before running more than one Cloud Run instance.
"""

import asyncio
import inspect
import json
import os
import re
import secrets
import sqlite3
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

IST = timezone(timedelta(hours=5, minutes=30))
DB_PATH = os.environ.get("DB_PATH", "/tmp/talkeep.db")
MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", "/tmp/talkeep_media"))  # storybook illustrations
STORY_ID = re.compile(r"^[a-z]+-[a-z0-9-]+$")  # ids we generate; anything else never reaches the filesystem
_BACKGROUND: set = set()  # keeps background episode tasks alive until they finish
# shortcut: one live session per server (one demo elder); key these by session id before serving several elders.
LIVE = {"last_image": None, "voice_clip": None}  # set by server.py: latest photo (memory only) and a voice-clip getter
ELDER_ID = 1  # the prototype serves one demo elder

SCHEMA = """
CREATE TABLE IF NOT EXISTS elders (id INTEGER PRIMARY KEY, name TEXT, honorific TEXT, age INTEGER,
  oor TEXT, language TEXT, family_name TEXT, family_relation TEXT, family_city TEXT,
  family_alerts_consent INTEGER);
CREATE TABLE IF NOT EXISTS rooms (id TEXT PRIMARY KEY, title TEXT, oor TEXT, language TEXT, topic TEXT,
  listeners INTEGER, host TEXT, now_speaking TEXT);
CREATE TABLE IF NOT EXISTS stories (id TEXT PRIMARY KEY, title TEXT, title_en TEXT, teller TEXT,
  teller_age INTEGER, oor TEXT, language TEXT, topic TEXT, year TEXT, transcript TEXT, summary TEXT,
  tags TEXT, public INTEGER, plays INTEGER DEFAULT 0, elder_id INTEGER, created_at TEXT, book TEXT, image TEXT, audio TEXT);
CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, kind TEXT,
  facts TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS buddies (id TEXT PRIMARY KEY, name TEXT, age INTEGER, oor TEXT,
  language TEXT, interests TEXT);
CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, buddy_id TEXT,
  buddy_name TEXT, when_iso TEXT, note TEXT, status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, text TEXT,
  when_iso TEXT, repeat TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS wellbeing (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, mood INTEGER,
  note TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, kind TEXT,
  severity TEXT, message TEXT, recipient TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS room_joins (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER,
  room_id TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER,
  started_at TEXT, ended_at TEXT, seconds INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS recipes (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, name TEXT, kind TEXT,
  ingredients TEXT, method TEXT, memory TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS kin (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, name TEXT, relation TEXT,
  detail TEXT, source TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS games (id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, game TEXT, points INTEGER,
  note TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, tool TEXT,
  args TEXT, result TEXT, ms INTEGER);
"""

KIN = [("Arun", "son", "lives in Toronto"), ("Meera", "granddaughter", "Arun's daughter, 9, learning Tamil"),
       ("Raghavan", "husband", "late; ran the cloth shop on East Masi Street")]

ROOMS = [
    ("r-madurai", "Madurai Chithirai memories", "Madurai", "Tamil", "festivals", 14, "Meenakshi (host)",
     "Ramasamy, 84: 1968-la Kallazhagar Vaigai-la irangina naal"),
    ("r-thanjavur", "Thanjavur Pongal stories", "Thanjavur", "Tamil", "festivals", 9, "Saroja (host)",
     "Lakshmi Ammal, 81: kolam at 4 am in Thai maasam"),
    ("r-chennai", "Old Tamil film songs", "Chennai", "Tamil", "music", 22, "Venkat (host)",
     "Group singing MS Viswanathan hits"),
    ("r-kanpur", "Kanpur ki purani yaadein", "Kanpur", "Hindi", "memories", 11, "Shanti (host)",
     "Ram Prasad, 82: 1959 ki pehli train yatra"),
    ("r-varanasi", "Ghat bhajan sandhya", "Varanasi", "Hindi", "devotional", 31, "Savitri (host)",
     "Evening aarti bhajans"),
    ("r-kolkata", "Kolkata adda", "Kolkata", "Bengali", "memories", 8, "Bela (host)",
     "Durga Pujo in Kumartuli, 1960s"),
]

STORIES = [
    ("s-pongal", "Pongal in 1960s Thanjavur", "Lakshmi Ammal", 81, "Thanjavur", "Tamil", "festivals", "1962",
     "Thai maasam first day we woke at 4 am. Amma drew a kolam the size of the whole street. "
     "The new rice boiled over in the mud pot and all of us shouted 'Pongalo Pongal'. The cows got "
     "turmeric on their horns and we children ran behind them till the canal."),
    ("s-kallazhagar", "The 1968 Kallazhagar festival", "Ramasamy", 84, "Madurai", "Tamil", "festivals", "1968",
     "Lakhs of people on the Vaigai banks. Azhagar came on the golden horse and my father lifted me "
     "on his shoulders. Water sprayers everywhere, jigarthanda for two paise. I lost my slipper and "
     "did not care."),
    ("s-meenakshi", "Meenakshi temple at dawn", "Saroja", 76, "Madurai", "Tamil", "temple", "1958",
     "My grandmother took me through the east tower before sunrise. Jasmine sellers, the smell of "
     "camphor, the elephant who touched my head with its trunk. I still hear the nadaswaram."),
    ("s-train", "My first train journey, 1959", "Ram Prasad", 82, "Kanpur", "Hindi", "memories", "1959",
     "Kanpur Central se Lucknow tak, coal engine, khidki se kaala dhuaan. Maa ne puri-aloo bandha tha. "
     "Har station pe chai wale ki awaaz, 'chai garam'."),
    ("s-pujo", "Durga Pujo in Kumartuli", "Bela", 79, "Kolkata", "Bengali", "festivals", "1965",
     "We watched the artisans give Ma Durga her eyes on Mahalaya. Dhak drums all night, "
     "new saris, and adda on the para steps till morning."),
]

BUDDIES = [
    ("b-lakshmi", "Lakshmi Ammal", 81, "Thanjavur", "Tamil", "kolam, devotional songs, cooking"),
    ("b-sundaram", "Meenakshi Sundaram", 75, "Madurai", "Tamil", "temple history, cricket, old films"),
    ("b-ramprasad", "Ram Prasad", 82, "Kanpur", "Hindi", "trains, old Hindi films, chess"),
    ("b-savitri", "Savitri Devi", 77, "Varanasi", "Hindi", "bhajans, gardening"),
]


def now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db(reset: bool = False) -> None:
    if reset and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    with connect() as con:
        con.executescript(SCHEMA)
        if con.execute("SELECT COUNT(*) FROM elders").fetchone()[0]:
            return
        con.execute("INSERT INTO elders VALUES (1,'Kamala','Paati',78,'Madurai','Tamil','Arun','son','Toronto',1)")
        con.executemany("INSERT INTO rooms VALUES (?,?,?,?,?,?,?,?)", ROOMS)
        con.executemany(
            "INSERT INTO stories (id,title,title_en,teller,teller_age,oor,language,topic,year,transcript,"
            "summary,tags,public,plays,elder_id,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,0,NULL,?)",
            [(s[0], s[1], s[1], *s[2:9], s[8][:140], s[6], now_iso()) for s in STORIES],
        )
        con.executemany("INSERT INTO buddies VALUES (?,?,?,?,?,?)", BUDDIES)
        con.executemany("INSERT INTO kin (elder_id,name,relation,detail,source,created_at) VALUES (1,?,?,?,'family',?)",
                        [(n, r, d, now_iso()) for n, r, d in KIN])
        # three earlier days so the family view has a trend to show
        for days_ago, mood, note in [(3, 2, "Said the house feels empty"), (2, 2, "Missed Arun"), (1, 3, "Enjoyed temple songs")]:
            ts = (datetime.now(IST) - timedelta(days=days_ago)).isoformat(timespec="seconds")
            con.execute("INSERT INTO wellbeing (elder_id,mood,note,created_at) VALUES (1,?,?,?)", (mood, note, ts))


def elder() -> dict:
    with connect() as con:
        return dict(con.execute("SELECT * FROM elders WHERE id=?", (ELDER_ID,)).fetchone())


LANGS = {"ta": ("Tamil", "Paati"), "kn": ("Kannada", "Ajji"), "hi": ("Hindi", "Dadi ji"), "en": ("English", "")}


def set_language(code: str) -> dict:
    """The elder's pick on the language screen. Every Gemini call reads the language from the elder row."""
    if code in LANGS:
        with connect() as con:
            con.execute("UPDATE elders SET language=?, honorific=? WHERE id=?", (*LANGS[code], ELDER_ID))
    return elder()


def _like(value: str) -> str:
    """LIKE pattern for ranking; an empty filter matches nothing so it never boosts a row."""
    value = (value or "").strip()
    return f"%{value}%" if value else "\x00"


# ---------- the 11 tools ----------

def find_thinnai_rooms(oor: str = "", language: str = "", topic: str = "") -> dict:
    """Live rooms, best match first: same oor, then same language, then topic."""
    with connect() as con:
        rows = con.execute(
            "SELECT id,title,oor,language,topic,listeners,now_speaking FROM rooms "
            "ORDER BY (oor LIKE ?) DESC, (language LIKE ?) DESC, (topic LIKE ?) DESC, listeners DESC LIMIT 3",
            (_like(oor), _like(language), _like(topic)),
        ).fetchall()
    return {"rooms": [dict(r) for r in rows]}


def join_room(room_id: str) -> dict:
    with connect() as con:
        room = con.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
        if not room:
            return {"error": f"No room with id {room_id}. Call find_thinnai_rooms first."}
        con.execute("UPDATE rooms SET listeners = listeners + 1 WHERE id=?", (room_id,))
        con.execute("INSERT INTO room_joins (elder_id,room_id,created_at) VALUES (?,?,?)", (ELDER_ID, room_id, now_iso()))
    return {"joined": True, "room_id": room_id, "title": room["title"], "listeners": room["listeners"] + 1,
            "host": room["host"], "now_speaking": room["now_speaking"],
            "voice_commands": "Say 'naanum pesanum' / 'mujhe bolna hai' to raise a hand, 'niruthu' / 'band karo' to leave."}


_STORY_VECTORS: dict = {}  # story id -> embedding; stories never change once saved


async def find_stories(oor: str = "", topic: str = "", language: str = "") -> dict:
    """Best match by oor and language; with a topic, ranked by meaning across the whole archive (gemini-embedding-2)."""
    cols = "id,title,teller,teller_age,oor,language,year,plays"
    with connect() as con:
        rows = [dict(r) for r in con.execute(
            f"SELECT {cols},title_en,summary,topic,transcript FROM stories WHERE public=1 "
            "ORDER BY (oor LIKE ?) DESC, (topic LIKE ?) DESC, (language LIKE ?) DESC, created_at DESC",
            (_like(oor), _like(topic), _like(language))).fetchall()]
    matched_by = "hometown and language"
    if topic.strip():
        from agent import embed
        try:
            todo = [r for r in rows if r["id"] not in _STORY_VECTORS]
            texts = [f"{r['title']}. {r['title_en']}. {r['summary']}. {r['oor']}. {r['topic']}. {r['transcript'][:400]}" for r in todo]
            vectors = await embed([topic] + texts)
            _STORY_VECTORS.update({r["id"]: v for r, v in zip(todo, vectors[1:])})
            q = vectors[0]
            score = {r["id"]: sum(a * b for a, b in zip(q, _STORY_VECTORS[r["id"]])) for r in rows}
            rows.sort(key=lambda r: (r["oor"].lower() == oor.lower() and score[r["id"]] > 0.5, score[r["id"]]), reverse=True)
            matched_by = "meaning (gemini-embedding-2), same oor first"
        except Exception as exc:  # embeddings are a bonus; the SQL ranking above still answers
            print(f"semantic search fallback: {exc!r}")
    keep = cols.split(",")
    return {"stories": [{k: r[k] for k in keep} for r in rows[:3]], "matched_by": matched_by}


def play_story(story_id: str) -> dict:
    with connect() as con:
        s = con.execute("SELECT * FROM stories WHERE id=? AND public=1", (story_id,)).fetchone()
        if not s:
            return {"error": f"No public story {story_id}. Call find_stories first."}
        con.execute("UPDATE stories SET plays = plays + 1 WHERE id=?", (story_id,))
    return {"playing": True, "story_id": story_id, "title": s["title"], "teller": s["teller"],
            "teller_age": s["teller_age"], "oor": s["oor"], "year": s["year"], "transcript": s["transcript"],
            "instruction": "Narrate this story warmly in the elder's language in under 40 seconds, then ask one gentle question."}


async def save_story(title: str, story_text: str, language: str, consent_public: bool, topic: str = "") -> dict:
    """Store the elder's story; Gemini Flash curates it into a titled, tagged, safety-checked episode."""
    from agent import curate_story  # local import keeps the backend testable without credentials

    e = elder()
    curated = await curate_story(title, story_text, language)
    public = bool(consent_public) and curated.get("safe", True)
    story_id = f"ep-{int(datetime.now().timestamp())}-{secrets.token_hex(4)}"  # unguessable: the link is the share
    tags = curated.get("tags") or []
    with connect() as con:
        con.execute(
            "INSERT INTO stories (id,title,title_en,teller,teller_age,oor,language,topic,year,transcript,summary,"
            "tags,public,plays,elder_id,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
            (story_id, curated.get("title") or title, curated.get("title_en") or title, f"{e['name']} {e['honorific']}",
             e["age"], e["oor"], language, topic or (tags[0] if tags else ""), "", story_text,
             curated.get("summary") or story_text[:140], ",".join(tags), int(public), ELDER_ID, now_iso()),
        )
        listeners = con.execute("SELECT COALESCE(SUM(listeners),0) FROM rooms WHERE oor=?", (e["oor"],)).fetchone()[0]
    # Episode audio and the picture book take ~10-30 s of Gemini calls, so they are built after the elder hears this.
    clip = LIVE["voice_clip"]() if LIVE["voice_clip"] else b""
    task = asyncio.get_running_loop().create_task(build_episode(story_id, clip))
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return {"saved": True, "episode_id": story_id, "title": curated.get("title") or title,
            "title_en": curated.get("title_en"), "tags": tags, "public": public,
            "audience": f"{listeners} listeners from {e['oor']} + family" if public else "family only",
            "held_for_review": bool(consent_public) and not public,
            "storybook": f"/story/{story_id}",
            "tell_elder": f"Your own voice becomes an Oor Radio episode, with a picture-book page for {e['family_name']}'s children."}


def write_wav(name: str, pcm: bytes, rate: int) -> str:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    with wave.open(str(MEDIA_DIR / name), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return name


async def build_episode(story_id: str, voice_clip: bytes) -> None:
    """Oor Radio episode (two-voice Gemini TTS intro + the elder's real voice + outro) and a bilingual picture-book page."""
    from agent import make_book, speak

    with connect() as con:
        s = con.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    try:
        book, image = await make_book(s["title"], s["transcript"], s["language"], s["teller"], s["oor"])
    except Exception as exc:  # no book is fine; the story itself is already saved
        print(f"storybook failed for {story_id}: {exc!r}")
        return
    image_name = ""
    if image:
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        image_name = f"{story_id}.png"
        (MEDIA_DIR / image_name).write_bytes(image)
    audio = []  # played in order on /story/<id>; separate files avoid resampling 16 kHz voice to 24 kHz TTS
    for part, script in (("intro", book.get("intro_script")), ("voice", None), ("outro", book.get("outro_script"))):
        if part == "voice":
            if voice_clip:
                audio.append(write_wav(f"{story_id}-voice.wav", voice_clip, 16000))
            continue
        try:
            pcm, rate = await speak(script)
            audio.append(write_wav(f"{story_id}-{part}.wav", pcm, rate))
        except Exception as exc:  # an episode without an intro still plays the elder's voice
            print(f"episode {part} failed for {story_id}: {exc!r}")
    with connect() as con:
        con.execute("UPDATE stories SET book=?, image=?, audio=? WHERE id=?",
                    (json.dumps(book, ensure_ascii=False), image_name, json.dumps(audio), story_id))
        con.executemany("INSERT INTO kin (elder_id,name,relation,detail,source,created_at) VALUES (?,?,?,?,?,?)",
                        [(ELDER_ID, p.get("name", ""), p.get("relation", ""), p.get("detail", ""), story_id, now_iso())
                         for p in book.get("people", []) if p.get("name")])


async def check_scam(message_text: str, channel: str, asks: list | None = None, claimed_entity: str = "",
                     money_already_sent: bool = False) -> dict:
    """Kavach: circuit breaker and rule book first, then Gemini + Google Search. Family is alerted on a confirmed scam."""
    from agent import kavach

    e = elder()
    verdict = await kavach(message_text, channel, list(asks or []), claimed_entity, bool(money_already_sent), e["language"])
    family_alerted = ""
    with connect() as con:
        # DPDP: keep the category and channel, not the message itself
        con.execute("INSERT INTO alerts (elder_id,kind,severity,message,recipient,created_at) VALUES (?,?,?,?,?,?)",
                    (ELDER_ID, "scam_check", verdict["verdict"], f"{verdict['category']} via {channel}", "family view", now_iso()))
        if verdict.get("urgent") and e["family_alerts_consent"]:
            family_alerted = e["family_name"]
            con.execute("INSERT INTO alerts (elder_id,kind,severity,message,recipient,created_at) VALUES (?,?,?,?,?,?)",
                        (ELDER_ID, "family_alert", "critical",
                         f"Kavach: possible {verdict['category'].split(' (')[0].lower()} on a {channel.replace('_', ' ')}. Call now.",
                         e["family_name"], now_iso()))
    return {**verdict, "family_alerted": family_alerted, "helplines": "1930 · cybercrime.gov.in · Chakshu on sancharsaathi.gov.in"}


async def read_document(kind: str) -> dict:
    """Show Thinnai: the photo the elder just showed, read into structured facts by Gemini Flash. The photo is not stored."""
    from agent import read_document as read

    jpeg = LIVE["last_image"]
    if not jpeg:
        return {"error": "No photo yet. Ask the elder to tap 'Show Thinnai' and take a photo."}
    facts = await read(kind, jpeg, elder()["language"])
    with connect() as con:
        con.execute("INSERT INTO documents (elder_id,kind,facts,created_at) VALUES (?,?,?,?)",
                    (ELDER_ID, kind, json.dumps(facts, ensure_ascii=False), now_iso()))
    if facts.get("asks_for_money_or_otp"):
        facts["next"] = "It asks for money or an OTP: call check_scam with what it says."
    elif kind in ("medicine", "prescription"):
        facts["next"] = "Ask how the doctor said to take it, then offer set_reminder. Never suggest a dose."
    return facts


_TODAY: dict = {}  # (date, oor, language) -> answer; one grounded lookup per town per day


async def whats_today(oor: str = "") -> dict:
    from agent import whats_today as lookup

    e = elder()
    key = (datetime.now(IST).date().isoformat(), oor or e["oor"], e["language"])
    if key not in _TODAY:
        answer = await lookup(key[1], key[2])
        if answer.get("note") == "not found":
            return answer  # do not cache a failure
        _TODAY[key] = answer
    return _TODAY[key]


def match_buddy(language: str = "", oor: str = "", interest: str = "") -> dict:
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM buddies ORDER BY (language LIKE ?) DESC, (oor LIKE ?) DESC, (interests LIKE ?) DESC LIMIT 3",
            (_like(language), _like(oor), _like(interest)),
        ).fetchall()
    return {"buddies": [dict(r) for r in rows]}


def schedule_call(buddy_id: str, when_iso: str, note: str = "") -> dict:
    with connect() as con:
        b = con.execute("SELECT * FROM buddies WHERE id=?", (buddy_id,)).fetchone()
        if not b:
            return {"error": f"No buddy {buddy_id}. Call match_buddy first."}
        cur = con.execute(
            "INSERT INTO calls (elder_id,buddy_id,buddy_name,when_iso,note,status,created_at) VALUES (?,?,?,?,?,'booked',?)",
            (ELDER_ID, buddy_id, b["name"], when_iso, note, now_iso()),
        )
    return {"booked": True, "call_id": cur.lastrowid, "buddy": b["name"], "when": when_iso,
            "how": "Talkeep will ring both phones at that time."}


def set_reminder(text: str, when_iso: str, repeat: str = "none") -> dict:
    with connect() as con:
        cur = con.execute("INSERT INTO reminders (elder_id,text,when_iso,repeat,created_at) VALUES (?,?,?,?,?)",
                          (ELDER_ID, text, when_iso, repeat, now_iso()))
    return {"set": True, "reminder_id": cur.lastrowid, "text": text, "when": when_iso, "repeat": repeat}


def log_wellbeing(mood: int, note: str = "") -> dict:
    mood = max(1, min(5, int(mood)))
    with connect() as con:
        con.execute("INSERT INTO wellbeing (elder_id,mood,note,created_at) VALUES (?,?,?,?)", (ELDER_ID, mood, note, now_iso()))
        recent = [r[0] for r in con.execute(
            "SELECT mood FROM wellbeing WHERE elder_id=? ORDER BY id DESC LIMIT 7", (ELDER_ID,)).fetchall()]
    streak = 0
    for m in recent:
        if m > 2:
            break
        streak += 1
    return {"logged": True, "mood": mood, "recent_moods": recent[::-1], "low_mood_streak": streak,
            "suggest_family_nudge": streak >= 3}


def notify_family(message: str, reason: str = "") -> dict:
    e = elder()
    if not e["family_alerts_consent"]:
        return {"sent": False, "why": "Elder has not consented to family alerts."}
    recipient = f"{e['family_name']} ({e['family_relation']}, {e['family_city']})"
    with connect() as con:
        con.execute("INSERT INTO alerts (elder_id,kind,severity,message,recipient,created_at) VALUES (?,?,?,?,?,?)",
                    (ELDER_ID, "family_nudge", "info", message, recipient, now_iso()))
    return {"sent": True, "to": recipient, "channel": "family app push (simulated in prototype)", "message": message}


def escalate_helpline(reason: str, severity: str, summary: str = "") -> dict:
    e = elder()
    with connect() as con:
        cur = con.execute(
            "INSERT INTO alerts (elder_id,kind,severity,message,recipient,created_at) VALUES (?,?,?,?,?,?)",
            (ELDER_ID, "helpline", severity, f"{reason}: {summary}" if summary else reason, "Elder Line 14567", now_iso()))
        con.execute("INSERT INTO alerts (elder_id,kind,severity,message,recipient,created_at) VALUES (?,?,?,?,?,?)",
                    (ELDER_ID, "family_alert", severity, f"Urgent: {reason}", e["family_name"], now_iso()))
    return {"escalated": True, "ticket": f"EL-{cur.lastrowid:05d}", "helpline": "Elder Line 14567 (simulated handoff)",
            "family_alerted": e["family_name"],
            "say": "Tell the elder calmly that help is being arranged, keep them talking, do not give medical advice."}


def save_recipe(name: str, kind: str, ingredients: list | None = None, method: str = "", memory: str = "") -> dict:
    """Paati's Kitchen & Remedy Book: a dish or home remedy in the elder's words, kept for the family."""
    with connect() as con:
        con.execute("INSERT INTO recipes (elder_id,name,kind,ingredients,method,memory,created_at) VALUES (?,?,?,?,?,?,?)",
                    (ELDER_ID, name, kind, json.dumps(list(ingredients or []), ensure_ascii=False), method, memory, now_iso()))
        size = con.execute("SELECT COUNT(*) FROM recipes WHERE elder_id=?", (ELDER_ID,)).fetchone()[0]
    out = {"saved": True, "name": name, "kind": kind, "book_size": size, "shared_with": elder()["family_name"]}
    if kind == "home_remedy":
        out["note"] = "Kept as a family tradition, not as medical advice."
    return out


def add_to_family_tree(name: str, relation: str, detail: str = "") -> dict:
    """Kudumbam: a person the elder mentions, placed on the family tree the grandchildren see."""
    with connect() as con:
        con.execute("INSERT INTO kin (elder_id,name,relation,detail,source,created_at) VALUES (?,?,?,?,'conversation',?)",
                    (ELDER_ID, name, relation, detail, now_iso()))
        size = con.execute("SELECT COUNT(*) FROM kin WHERE elder_id=?", (ELDER_ID,)).fetchone()[0]
    return {"added": True, "name": name, "relation": relation, "family_tree_size": size}


GAMES = ["antakshari", "vidukathai", "ogatu", "paheli", "proverb", "guess_the_year"]


def game_score(game: str, points: int, note: str = "") -> dict:
    """Memory games and Antakshari: a kind running score, so families and NGOs see minds kept busy."""
    points = max(0, min(int(points), 10))
    today = datetime.now(IST).date().isoformat()
    with connect() as con:
        con.execute("INSERT INTO games (elder_id,game,points,note,created_at) VALUES (?,?,?,?,?)",
                    (ELDER_ID, game, points, note, now_iso()))
        total = con.execute("SELECT COALESCE(SUM(points),0) FROM games WHERE elder_id=? AND created_at>=?",
                            (ELDER_ID, today)).fetchone()[0]
    return {"game": game, "points": points, "today_total": total}


def calendar_link(title: str, when_iso: str, details: str) -> str:
    """Google Calendar 'add event' link: no sign-in or API key, the family taps it and adds Meet in one click."""
    start = datetime.fromisoformat(when_iso).astimezone(timezone.utc)
    end = start + timedelta(minutes=30)
    return "https://calendar.google.com/calendar/render?" + urlencode(
        {"action": "TEMPLATE", "text": title, "dates": f"{start:%Y%m%dT%H%M%SZ}/{end:%Y%m%dT%H%M%SZ}", "details": details})


def schedule_family_call(when_iso: str, note: str = "") -> dict:
    """A video call with family, booked by voice: the family gets a Calendar invite link on their dashboard."""
    e = elder()
    link = calendar_link(f"Video call with {e['name']} {e['honorific']}".strip(), when_iso,
                         (note + "\n\n" if note else "") + "Booked by voice on Talkeep. Add Google Meet video in the event.")
    with connect() as con:
        con.execute("INSERT INTO calls (elder_id,buddy_id,buddy_name,when_iso,note,status,created_at) VALUES (?,?,?,?,?,'family',?)",
                    (ELDER_ID, "family", e["family_name"], when_iso, note, now_iso()))
        con.execute("INSERT INTO alerts (elder_id,kind,severity,message,recipient,created_at) VALUES (?,?,?,?,?,?)",
                    (ELDER_ID, "family_call", "info", f"{e['name']} wants a video call · {when_iso}", e["family_name"], now_iso()))
    return {"booked": True, "with": e["family_name"], "when": when_iso, "calendar_link": link,
            "how": f"{e['family_name']} gets a Google Calendar invite on the family page."}


async def paperwork_help(topic: str) -> dict:
    """Pension and paperwork guide (Jeevan Pramaan, PM Vaya Vandana, Aadhaar update...), from official sites via Google Search."""
    from agent import paperwork

    return await paperwork(topic, elder()["language"])


# Free live All India Radio (Prasar Bharati) HLS streams, two per language, all answering on 6 Dec 2026.
# The browser plays them through /radio/<key>/<file> on our own server, so no CORS settings are needed on the CDN.
RADIO = {
    "Tamil": [("Vividh Bharathi Chennai", "https://air.pc.cdn.bitgravity.com/air/live/pbaudio024/", "playlist.m3u8"),
              ("Akashvani Kodaikanal", "https://radio.wavespb.com/live/eef8fc0421c2cc48/", "eef8fc0421c2cc48.m3u8")],
    "Kannada": [("Vividh Bharati Kannada", "https://airhlspush.pc.cdn.bitgravity.com/httppush/hlspbaudio026/", "hlspbaudio026_Auto.m3u8"),
                ("Akashvani Karnataka", "https://airhlspush.pc.cdn.bitgravity.com/httppush/hlspbaudio030/", "hlspbaudio030_Auto.m3u8")],
    "Hindi": [("Vividh Bharati", "https://air.pc.cdn.bitgravity.com/air/live/pbaudio001/", "playlist.m3u8"),
              ("AIR FM Gold", "https://airhlspush.pc.cdn.bitgravity.com/httppush/hlspbaudio005/", "hlspbaudio005_Auto.m3u8")],
}
RADIO_BASE = {f"{lang.lower()}{i}": base for lang, stations in RADIO.items() for i, (_, base, _) in enumerate(stations)}


def play_radio(language: str = "") -> dict:
    """Pick the live AIR station; the browser starts it as soon as Thinnai finishes its sentence."""
    home_lang = elder()["language"]
    lang = next((k for k in RADIO if k.lower() == language.strip().lower()), home_lang if home_lang in RADIO else "Hindi")
    stations = [{"name": name, "stream": f"/radio/{lang.lower()}{i}/{entry}"}
                for i, (name, _, entry) in enumerate(RADIO[lang])]
    return {"playing": stations[0]["name"], "language": lang, "network": "All India Radio (Akashvani)",
            "stations": stations,
            "say": "Tell them in one short sentence which station is starting. The talk pauses while it plays; "
                   "they tap the big button to talk again."}


TOOLS = {f.__name__: f for f in [
    find_thinnai_rooms, join_room, find_stories, play_story, save_story, match_buddy,
    schedule_call, set_reminder, log_wellbeing, notify_family, escalate_helpline,
    check_scam, read_document, whats_today, play_radio,
    save_recipe, add_to_family_tree, game_score, schedule_family_call, paperwork_help,
]}


async def run_tool(name: str, args: dict) -> dict:
    """Dispatch one tool call and log it. Errors go back to Gemini as data, never crash the session."""
    started = datetime.now()
    fn = TOOLS.get(name)
    try:
        if fn is None:
            result = {"error": f"Unknown tool {name}"}
        elif inspect.iscoroutinefunction(fn):
            result = await fn(**args)
        else:
            result = fn(**args)
    except (TypeError, ValueError, KeyError) as exc:  # wrong or missing arguments from the model
        result = {"error": f"Bad arguments for {name}: {exc}"}
    except Exception as exc:  # a failed side call must not end the elder's conversation
        result = {"error": f"{name} could not finish: {type(exc).__name__}. Tell the elder kindly and carry on."}
    ms = int((datetime.now() - started).total_seconds() * 1000)
    with connect() as con:
        con.execute("INSERT INTO events (ts,tool,args,result,ms) VALUES (?,?,?,?,?)",
                    (now_iso(), name, json.dumps(args, ensure_ascii=False), json.dumps(result, ensure_ascii=False), ms))
    return {**result, "_ms": ms}


# ---------- read models for the UI ----------

def session_start() -> int:
    with connect() as con:
        return con.execute("INSERT INTO sessions (elder_id,started_at) VALUES (?,?)", (ELDER_ID, now_iso())).lastrowid


def session_end(session_id: int, seconds: int) -> None:
    with connect() as con:
        con.execute("UPDATE sessions SET ended_at=?, seconds=? WHERE id=?", (now_iso(), seconds, session_id))


def home() -> dict:
    e = elder()
    with connect() as con:
        room = con.execute(
            "SELECT id,title,listeners FROM rooms ORDER BY (oor=?) DESC, (language=?) DESC, listeners DESC LIMIT 1",
            (e["oor"], e["language"])).fetchone()
        story = con.execute("SELECT id,title,teller FROM stories WHERE public=1 AND language=? "
                            "AND (elder_id IS NULL OR elder_id!=?) ORDER BY (oor=?) DESC, created_at DESC LIMIT 1",
                            (e["language"], ELDER_ID, e["oor"])).fetchone()
        call = con.execute("SELECT buddy_name,when_iso FROM calls WHERE elder_id=? ORDER BY id DESC LIMIT 1",
                           (ELDER_ID,)).fetchone()
    return {"elder": e, "room": dict(room) if room else None, "story": dict(story) if story else None,
            "call": dict(call) if call else None}


def family() -> dict:
    e = elder()
    week_ago = (datetime.now(IST) - timedelta(days=7)).isoformat(timespec="seconds")
    with connect() as con:
        def q(sql, *params):
            return [dict(r) for r in con.execute(sql, params).fetchall()]

        seconds = con.execute("SELECT COALESCE(SUM(seconds),0) FROM sessions WHERE elder_id=? AND started_at>=?",
                              (ELDER_ID, week_ago)).fetchone()[0]
        joins = con.execute("SELECT COUNT(*) FROM room_joins WHERE elder_id=? AND created_at>=?",
                            (ELDER_ID, week_ago)).fetchone()[0]
        return {
            "elder": e,
            "moods": q("SELECT mood,note,created_at FROM wellbeing WHERE elder_id=? AND created_at>=? ORDER BY id", ELDER_ID, week_ago),
            "minutes_with_talkeep": round(seconds / 60, 1),
            "rooms_joined": joins,
            "stories": q("SELECT id,title,title_en,public,tags,created_at,(book IS NOT NULL) AS book_ready FROM stories "
                         "WHERE elder_id=? ORDER BY created_at DESC", ELDER_ID),
            "calls": q("SELECT buddy_name,when_iso,status FROM calls WHERE elder_id=? AND status!='family' ORDER BY id DESC", ELDER_ID),
            "reminders": q("SELECT text,when_iso,repeat FROM reminders WHERE elder_id=? ORDER BY id DESC", ELDER_ID),
            "alerts": q("SELECT kind,severity,message,recipient,created_at FROM alerts WHERE elder_id=? AND kind!='scam_check' "
                        "ORDER BY id DESC LIMIT 5", ELDER_ID),
            "scams_stopped": con.execute("SELECT COUNT(*) FROM alerts WHERE elder_id=? AND kind='scam_check' "
                                         "AND severity IN ('SCAM','SUSPICIOUS')", (ELDER_ID,)).fetchone()[0],
            "scam_checks": q("SELECT severity AS verdict,message,created_at FROM alerts WHERE elder_id=? AND kind='scam_check' "
                             "ORDER BY id DESC LIMIT 4", ELDER_ID),
            "documents": q("SELECT kind,facts,created_at FROM documents WHERE elder_id=? ORDER BY id DESC LIMIT 4", ELDER_ID),
            "events": q("SELECT ts,tool,ms FROM events ORDER BY id DESC LIMIT 12"),
            "recipes": q("SELECT name,kind,ingredients,memory,created_at FROM recipes WHERE elder_id=? ORDER BY id DESC", ELDER_ID),
            "kin": q("SELECT name,relation,detail,source FROM kin WHERE elder_id=? GROUP BY lower(name) ORDER BY id", ELDER_ID),
            "words": [w for b in q("SELECT book FROM stories WHERE elder_id=? AND book IS NOT NULL ORDER BY created_at DESC", ELDER_ID)
                      for w in json.loads(b["book"]).get("words", [])][:10],
            "oor_map": [{**r, "map": "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": f"{r['oor']}, India"})}
                        for r in q("SELECT oor,COUNT(*) AS stories,GROUP_CONCAT(title_en,' · ') AS titles FROM stories "
                                   "WHERE public=1 OR elder_id=? GROUP BY oor ORDER BY stories DESC", ELDER_ID)],
            "games": q("SELECT game,SUM(points) AS points,COUNT(*) AS rounds FROM games WHERE elder_id=? AND created_at>=? "
                       "GROUP BY game ORDER BY points DESC", ELDER_ID, week_ago),
            "family_calls": [{**c, "calendar_link": calendar_link(f"Video call with {e['name']} {e['honorific']}".strip(), c["when_iso"],
                                                                  "Booked by voice on Talkeep. Add Google Meet video in the event.")}
                             for c in q("SELECT when_iso,note FROM calls WHERE elder_id=? AND status='family' ORDER BY id DESC LIMIT 3", ELDER_ID)],
        }


def ops_stats() -> dict:
    """Aggregate numbers only (no names, messages or transcripts) for the NGO insights agent and /ops."""
    week_ago = (datetime.now(IST) - timedelta(days=7)).isoformat(timespec="seconds")
    with connect() as con:
        def q(sql, *params):
            return [dict(r) for r in con.execute(sql, params).fetchall()]

        def one(sql, *params):
            return con.execute(sql, params).fetchone()[0]

        return {
            "window": "last 7 days", "elders_enrolled": one("SELECT COUNT(*) FROM elders"),
            "languages": q("SELECT language,COUNT(*) AS elders FROM elders GROUP BY language"),
            "sessions": one("SELECT COUNT(*) FROM sessions WHERE started_at>=?", week_ago),
            "minutes_talking": round(one("SELECT COALESCE(SUM(seconds),0) FROM sessions WHERE started_at>=?", week_ago) / 60, 1),
            "average_mood_1_to_5": one("SELECT ROUND(AVG(mood),1) FROM wellbeing WHERE created_at>=?", week_ago),
            "low_mood_days": one("SELECT COUNT(*) FROM wellbeing WHERE mood<=2 AND created_at>=?", week_ago),
            "scam_checks_by_verdict": q("SELECT severity AS verdict,COUNT(*) AS n FROM alerts WHERE kind='scam_check' GROUP BY severity"),
            "alerts_by_kind": q("SELECT kind,COUNT(*) AS n FROM alerts WHERE kind!='scam_check' GROUP BY kind"),
            "documents_read_by_kind": q("SELECT kind,COUNT(*) AS n FROM documents GROUP BY kind"),
            "stories": {"public": one("SELECT COUNT(*) FROM stories WHERE public=1 AND elder_id IS NOT NULL"),
                        "family_only": one("SELECT COUNT(*) FROM stories WHERE public=0"),
                        "episodes_ready": one("SELECT COUNT(*) FROM stories WHERE book IS NOT NULL")},
            "recipes_and_remedies": q("SELECT kind,COUNT(*) AS n FROM recipes GROUP BY kind"),
            "family_tree_people": one("SELECT COUNT(*) FROM kin"),
            "game_points_by_game": q("SELECT game,SUM(points) AS points,COUNT(*) AS rounds FROM games WHERE created_at>=? GROUP BY game", week_ago),
            "tool_use": q("SELECT tool,COUNT(*) AS calls,CAST(AVG(ms) AS INTEGER) AS avg_ms FROM events GROUP BY tool ORDER BY calls DESC"),
        }


def story(story_id: str) -> dict | None:
    """One story with its picture book and episode files, for /story/<id>. Family-only stories are served too
    (the link is the share); unknown ids return None."""
    if not STORY_ID.match(story_id or ""):
        return None
    with connect() as con:
        s = con.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    if not s:
        return None
    s = dict(s)
    s["book"] = json.loads(s["book"]) if s.get("book") else None
    s["audio"] = json.loads(s["audio"]) if s.get("audio") else []
    return s
