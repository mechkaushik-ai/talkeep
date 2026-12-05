"""Talkeep actions backend: SQLite store + the 11 typed tools Gemini Live can call.

SQLite keeps the prototype to one file and zero setup. On Cloud Run it lives in
/tmp, so data resets when the instance restarts.
shortcut: single-instance SQLite, swap for Firestore before running more than one Cloud Run instance.
"""

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
DB_PATH = os.environ.get("DB_PATH", "/tmp/talkeep.db")
ELDER_ID = 1  # the prototype serves one demo elder

SCHEMA = """
CREATE TABLE IF NOT EXISTS elders (id INTEGER PRIMARY KEY, name TEXT, honorific TEXT, age INTEGER,
  oor TEXT, language TEXT, family_name TEXT, family_relation TEXT, family_city TEXT,
  family_alerts_consent INTEGER);
CREATE TABLE IF NOT EXISTS rooms (id TEXT PRIMARY KEY, title TEXT, oor TEXT, language TEXT, topic TEXT,
  listeners INTEGER, host TEXT, now_speaking TEXT);
CREATE TABLE IF NOT EXISTS stories (id TEXT PRIMARY KEY, title TEXT, title_en TEXT, teller TEXT,
  teller_age INTEGER, oor TEXT, language TEXT, topic TEXT, year TEXT, transcript TEXT, summary TEXT,
  tags TEXT, public INTEGER, plays INTEGER DEFAULT 0, elder_id INTEGER, created_at TEXT);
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
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, tool TEXT,
  args TEXT, result TEXT, ms INTEGER);
"""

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
        # three earlier days so the family view has a trend to show
        for days_ago, mood, note in [(3, 2, "Said the house feels empty"), (2, 2, "Missed Arun"), (1, 3, "Enjoyed temple songs")]:
            ts = (datetime.now(IST) - timedelta(days=days_ago)).isoformat(timespec="seconds")
            con.execute("INSERT INTO wellbeing (elder_id,mood,note,created_at) VALUES (1,?,?,?)", (mood, note, ts))


def elder() -> dict:
    with connect() as con:
        return dict(con.execute("SELECT * FROM elders WHERE id=?", (ELDER_ID,)).fetchone())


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


def find_stories(oor: str = "", topic: str = "", language: str = "") -> dict:
    with connect() as con:
        rows = con.execute(
            "SELECT id,title,teller,teller_age,oor,language,year,plays FROM stories WHERE public=1 "
            "ORDER BY (oor LIKE ?) DESC, (topic LIKE ?) DESC, (language LIKE ?) DESC, created_at DESC LIMIT 3",
            (_like(oor), _like(topic), _like(language)),
        ).fetchall()
    return {"stories": [dict(r) for r in rows]}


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
    story_id = f"ep-{int(datetime.now().timestamp() * 1000)}"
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
    return {"saved": True, "episode_id": story_id, "title": curated.get("title") or title,
            "title_en": curated.get("title_en"), "tags": tags, "public": public,
            "audience": f"{listeners} listeners from {e['oor']} + family" if public else "family only",
            "held_for_review": bool(consent_public) and not public}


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


TOOLS = {f.__name__: f for f in [
    find_thinnai_rooms, join_room, find_stories, play_story, save_story, match_buddy,
    schedule_call, set_reminder, log_wellbeing, notify_family, escalate_helpline,
]}


async def run_tool(name: str, args: dict) -> dict:
    """Dispatch one tool call and log it. Errors go back to Gemini as data, never crash the session."""
    started = datetime.now()
    fn = TOOLS.get(name)
    try:
        if fn is None:
            result = {"error": f"Unknown tool {name}"}
        elif name == "save_story":
            result = await fn(**args)
        else:
            result = fn(**args)
    except (TypeError, ValueError) as exc:  # wrong or missing arguments from the model
        result = {"error": f"Bad arguments for {name}: {exc}"}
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
            "stories": q("SELECT id,title,title_en,public,tags,created_at FROM stories WHERE elder_id=? ORDER BY created_at DESC", ELDER_ID),
            "calls": q("SELECT buddy_name,when_iso,status FROM calls WHERE elder_id=? ORDER BY id DESC", ELDER_ID),
            "reminders": q("SELECT text,when_iso,repeat FROM reminders WHERE elder_id=? ORDER BY id DESC", ELDER_ID),
            "alerts": q("SELECT kind,severity,message,recipient,created_at FROM alerts WHERE elder_id=? ORDER BY id DESC LIMIT 5", ELDER_ID),
            "events": q("SELECT ts,tool,ms FROM events ORDER BY id DESC LIMIT 12"),
        }
