"""Offline checks: every tool writes what it should, declarations match the backend, the HTTP API serves.
No Gemini calls: story curation is stubbed."""

import asyncio
import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def tools(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    import tools as t
    importlib.reload(t)
    t.init_db(reset=True)

    import agent

    async def fake_curate(title, story_text, language):
        return {"title": title, "title_en": "Test title", "summary": "s", "tags": ["madurai", "1960s"], "safe": True}

    monkeypatch.setattr(agent, "curate_story", fake_curate)
    return t


def run(coro):
    return asyncio.run(coro)


def test_declarations_match_backend(tools):
    from agent import TOOL_DECLARATIONS
    assert sorted(d.name for d in TOOL_DECLARATIONS) == sorted(tools.TOOLS)
    assert len(tools.TOOLS) == 20


def test_rooms_rank_hometown_first_and_join_counts(tools):
    rooms = run(tools.run_tool("find_thinnai_rooms", {"oor": "Madurai", "language": "Tamil"}))["rooms"]
    assert rooms[0]["id"] == "r-madurai"
    joined = run(tools.run_tool("join_room", {"room_id": "r-madurai"}))
    assert joined["listeners"] == 15
    assert tools.family()["rooms_joined"] == 1


def test_story_find_play_and_save_with_consent(tools):
    stories = run(tools.run_tool("find_stories", {"oor": "Madurai"}))["stories"]
    assert stories[0]["oor"] == "Madurai"
    played = run(tools.run_tool("play_story", {"story_id": stories[0]["id"]}))
    assert played["transcript"]
    saved = run(tools.run_tool("save_story", {"title": "Chithirai", "story_text": "My father lifted me...",
                                              "language": "Tamil", "consent_public": True}))
    assert saved["public"] and "Madurai" in saved["audience"]
    private = run(tools.run_tool("save_story", {"title": "Amma", "story_text": "...", "language": "Tamil",
                                                "consent_public": False}))
    assert not private["public"] and private["audience"] == "family only"
    assert len(tools.family()["stories"]) == 2


def test_buddy_call_and_reminder(tools):
    buddies = run(tools.run_tool("match_buddy", {"language": "Hindi", "interest": "trains"}))["buddies"]
    assert buddies[0]["id"] == "b-ramprasad"
    call = run(tools.run_tool("schedule_call", {"buddy_id": "b-ramprasad", "when_iso": "2026-12-07T17:00:00+05:30"}))
    assert call["booked"]
    rem = run(tools.run_tool("set_reminder", {"text": "BP tablet", "when_iso": "2026-12-07T08:00:00+05:30", "repeat": "daily"}))
    assert rem["set"]
    fam = tools.family()
    assert fam["calls"][0]["buddy_name"] == "Ram Prasad" and fam["reminders"][0]["repeat"] == "daily"


def test_low_mood_streak_suggests_family_nudge(tools):
    r = run(tools.run_tool("log_wellbeing", {"mood": 2, "note": "romba bore"}))
    assert r["low_mood_streak"] == 1  # seed data ends on a 3
    run(tools.run_tool("log_wellbeing", {"mood": 2}))
    r = run(tools.run_tool("log_wellbeing", {"mood": 1}))
    assert r["suggest_family_nudge"]
    sent = run(tools.run_tool("notify_family", {"message": "Amma would love a call today"}))
    assert sent["sent"] and "Arun" in sent["to"]


def test_escalation_alerts_helpline_and_family(tools):
    r = run(tools.run_tool("escalate_helpline", {"reason": "fall", "severity": "high", "summary": "slipped in bathroom"}))
    assert r["escalated"] and r["ticket"].startswith("EL-")
    kinds = {a["kind"] for a in tools.family()["alerts"]}
    assert {"helpline", "family_alert"} <= kinds


def test_bad_tool_calls_return_errors_not_exceptions(tools):
    assert "error" in run(tools.run_tool("join_room", {"room_id": "nope"}))
    assert "error" in run(tools.run_tool("schedule_call", {"when_iso": "x"}))  # missing buddy_id
    assert "error" in run(tools.run_tool("fly_to_moon", {}))


def test_kavach_circuit_breaker_is_instant_and_alerts_family(tools, monkeypatch):
    import agent

    async def must_not_call(*a, **k):
        raise AssertionError("circuit breaker must not wait for a web call")

    monkeypatch.setattr(agent, "_structured", must_not_call)
    r = run(tools.run_tool("check_scam", {
        "message_text": "Customs officer on video, says my parcel has drugs, stay on the call, tell no one",
        "channel": "video_call", "asks": ["stay_on_call", "money_transfer"], "claimed_entity": "customs"}))
    assert r["verdict"] == "SCAM" and r["family_alerted"] == "Arun" and "circuit breaker" in r["checked_with"]
    assert "video call" in r["say_to_elder"]
    fam = tools.family()
    assert fam["scams_stopped"] == 1
    assert "drugs" not in fam["scam_checks"][0]["message"]  # DPDP: category and channel only, not the message
    assert any(a["kind"] == "family_alert" for a in fam["alerts"])


def test_kavach_uses_grounded_gemini_then_falls_back_to_rule_book(tools, monkeypatch):
    import agent

    async def grounded(contents, schema, grounded=False, temperature=0.3):
        assert grounded and schema is agent.SCAM_SCHEMA
        return ({"verdict": "SUSPICIOUS", "category": agent.CATEGORIES[0], "red_flags": ["urgent bill"],
                 "say_to_elder": "Paati, wait.", "next_steps": ["Call the board"], "source_urls": []},
                [{"title": "PIB Fact Check", "url": "https://pib.gov.in"}])

    monkeypatch.setattr(agent, "_structured", grounded)
    r = run(tools.run_tool("check_scam", {"message_text": "Electricity will be cut tonight, call this number", "channel": "sms"}))
    assert r["checked_with"] == "Gemini Flash + Google Search" and r["sources"][0]["url"].startswith("https://")

    async def offline(*a, **k):
        raise ConnectionError("no network")

    monkeypatch.setattr(agent, "_structured", offline)
    r = run(tools.run_tool("check_scam", {"message_text": "Electricity will be cut tonight, call this number", "channel": "sms"}))
    assert r["verdict"] == "SUSPICIOUS" and r["checked_with"] == "offline rule book"
    assert r["category"].startswith("KYC / payment")


def test_read_document_needs_a_photo_and_stores_facts_not_photo(tools, monkeypatch):
    import agent
    assert "error" in run(tools.run_tool("read_document", {"kind": "medicine"}))

    async def read(kind, jpeg, language):
        assert jpeg == b"jpeg-bytes" and language == "Tamil"
        return {"legible": True, "summary_for_elder": "Idhu BP maathirai.", "medicine_names": ["Amlodipine"],
                "strength": "5 mg", "expiry": "08/2027", "asks_for_money_or_otp": False}

    monkeypatch.setattr(agent, "read_document", read)
    tools.LIVE["last_image"] = b"jpeg-bytes"
    r = run(tools.run_tool("read_document", {"kind": "medicine"}))
    assert r["medicine_names"] == ["Amlodipine"] and "Never suggest a dose" in r["next"]
    assert tools.family()["documents"][0]["kind"] == "medicine"
    tools.LIVE["last_image"] = None


def test_whats_today_is_cached_per_town_per_day(tools, monkeypatch):
    import agent
    calls = []

    async def lookup(oor, language):
        calls.append(oor)
        return {"today": "x", "festivals": ["Karthigai Deepam"], "tithi": "Pournami", "nakshatra": "Krittika",
                "rahu_kalam": "4:30-6:00 PM", "note": "Happy Deepam", "sources": []}

    monkeypatch.setattr(agent, "whats_today", lookup)
    run(tools.run_tool("whats_today", {}))
    r = run(tools.run_tool("whats_today", {"oor": "Madurai"}))
    assert r["festivals"] == ["Karthigai Deepam"] and calls == ["Madurai"]


def test_saved_story_becomes_episode_and_shareable_page(tools, monkeypatch):
    import agent
    from fastapi.testclient import TestClient
    import server

    async def make_book(title, story_text, language, teller, oor):
        return ({"title_native": "சித்திரை திருவிழா", "title_en": "The Chithirai festival", "story_native": "Appa...",
                 "story_en": "Father lifted me...", "words": [{"native": "வீடு", "roman": "veedu", "meaning": "house"}],
                 "image_prompt": "festival", "intro_script": "Thinnai: Vanakkam!", "outro_script": "Narrator: Nandri!"},
                b"\x89PNG fake")

    async def speak(script):
        return b"\x00\x00" * 2400, 24000

    monkeypatch.setattr(agent, "make_book", make_book)
    monkeypatch.setattr(agent, "speak", speak)
    tools.LIVE["voice_clip"] = lambda: b"\x10\x10" * 1600

    async def go():
        r = await tools.run_tool("save_story", {"title": "Chithirai", "story_text": "Appa thol mela...",
                                                "language": "Tamil", "consent_public": True})
        await asyncio.gather(*tools._BACKGROUND)
        return r

    r = run(go())
    s = tools.story(r["storybook"].rsplit("/", 1)[1])
    assert s["book"]["words"][0]["roman"] == "veedu" and len(s["audio"]) == 3  # intro, real voice, outro
    c = TestClient(server.app)
    page = c.get(r["storybook"]).text
    assert 'property="og:image"' in page and "The Chithirai festival" in page and "veedu" in page
    assert c.get(f"/media/{s['image']}").status_code == 200
    assert c.get("/media/..%2Ftools.py").status_code == 404 and c.get("/story/nope").status_code == 404
    tools.LIVE["voice_clip"] = None


def test_voice_recorder_keeps_only_speech():
    import server
    from array import array
    rec = server.VoiceRecorder()
    rec.add(array("h", [0] * 640).tobytes())          # silence
    rec.add(array("h", [3000, -3000] * 320).tobytes())  # speech
    assert len(rec.clip()) == 1280


def test_usage_cost_prices_each_modality():
    from google.genai import types
    from agent import usage_cost
    m = types.ModalityTokenCount
    u = types.UsageMetadata(
        prompt_token_count=1_000_000, response_token_count=1_000_000,
        prompt_tokens_details=[m(modality="AUDIO", token_count=500_000), m(modality="TEXT", token_count=500_000)],
        response_tokens_details=[m(modality="AUDIO", token_count=1_000_000)])
    assert usage_cost(u) == pytest.approx(1.50 + 0.375 + 12.00)
    assert usage_cost(types.UsageMetadata(prompt_token_count=1_000_000)) == pytest.approx(3.00)  # no breakdown


def test_http_api(tools):
    from fastapi.testclient import TestClient
    import server
    importlib.reload(server)
    c = TestClient(server.app)
    assert c.get("/health").json()["ok"]
    assert c.get("/api/home").json()["elder"]["oor"] == "Madurai"
    assert "minutes_with_talkeep" in c.get("/api/family").json()
    assert "Talkeep" in c.get("/").text and "Family view" in c.get("/family").text


def test_language_pick_drives_every_gemini_call(tools):
    assert tools.set_language("kn")["language"] == "Kannada" and tools.elder()["honorific"] == "Ajji"
    assert tools.set_language("xx")["language"] == "Kannada"  # unknown codes change nothing
    from agent import SAY, system_prompt
    assert "Kannada" in SAY and "Preferred language: Kannada" in system_prompt(tools.elder())


def test_radio_picks_air_station_in_elder_language_with_backup(tools):
    r = run(tools.run_tool("play_radio", {}))
    assert r["language"] == "Tamil" and r["playing"] == "Vividh Bharathi Chennai" and len(r["stations"]) == 2
    assert r["stations"][0]["stream"] == "/radio/tamil0/playlist.m3u8"
    assert run(tools.run_tool("play_radio", {"language": "kannada"}))["language"] == "Kannada"
    tools.set_language("en")
    assert tools.play_radio()["language"] == "Hindi"  # English speakers get Vividh Bharati
    assert all(k in tools.RADIO_BASE for k in ("tamil1", "kannada0", "hindi1"))


def test_radio_relay_serves_only_known_stations(tools, monkeypatch):
    from fastapi.testclient import TestClient
    import server
    importlib.reload(server)
    fetched = []
    monkeypatch.setattr(server, "fetch_radio", lambda url: fetched.append(url) or (b"#EXTM3U", "application/vnd.apple.mpegurl"))
    c = TestClient(server.app)
    r = c.get("/radio/tamil0/playlist.m3u8")
    assert r.status_code == 200 and r.text == "#EXTM3U" and r.headers["cache-control"] == "no-cache"
    assert fetched == ["https://air.pc.cdn.bitgravity.com/air/live/pbaudio024/playlist.m3u8"]
    assert c.get("/radio/tamil0/media_53334.ts").headers["cache-control"].startswith("public")
    assert c.get("/radio/evil/playlist.m3u8").status_code == 404
    assert c.get("/radio/tamil0/..%2Fsecret.m3u8").status_code == 404
    assert c.get("/radio/tamil0/index.html").status_code == 404

    def down(url):
        raise OSError("timed out")
    monkeypatch.setattr(server, "fetch_radio", down)
    assert c.get("/radio/tamil0/playlist.m3u8").status_code == 502
    assert c.post("/api/language", json={"lang": "hi"}).json()["elder"]["language"] == "Hindi"
    assert c.post("/api/language", json={"lang": "fr"}).status_code == 400
    assert c.get("/api/radio").json()["language"] == "Hindi"


def test_kitchen_family_tree_games_and_family_call(tools):
    r = run(tools.run_tool("save_recipe", {"name": "Amma's milagu rasam", "kind": "home_remedy",
                                           "ingredients": ["pepper", "jeera", "tamarind"], "memory": "for every cold"}))
    assert r["saved"] and "not as medical advice" in r["note"]
    assert run(tools.run_tool("add_to_family_tree", {"name": "Raghu", "relation": "brother"}))["family_tree_size"] == 4
    assert run(tools.run_tool("game_score", {"game": "antakshari", "points": 50}))["points"] == 10  # clamped
    call = run(tools.run_tool("schedule_family_call", {"when_iso": "2026-12-07T19:00:00+05:30"}))
    assert call["with"] == "Arun" and "dates=20261207T133000Z%2F20261207T140000Z" in call["calendar_link"]
    assert "error" in run(tools.run_tool("schedule_family_call", {"when_iso": "tomorrow evening"}))
    f = tools.family()
    assert f["recipes"][0]["kind"] == "home_remedy" and {k["name"] for k in f["kin"]} >= {"Arun", "Raghu"}
    assert f["games"][0]["points"] == 10 and f["family_calls"][0]["calendar_link"].startswith("https://calendar.google.com/")
    assert f["calls"] == [] and f["oor_map"][0]["map"].startswith("https://www.google.com/maps/search/")
    assert not any(a["kind"] == "family_call" for a in f["alerts"] if a["severity"] != "info")


def test_paperwork_help_grounded_and_offline(tools, monkeypatch):
    import agent

    async def grounded(contents, schema, grounded=False, temperature=0.3):
        assert grounded and "OTP" in contents
        return {"task": "Life certificate", "steps": ["Open Jeevan Pramaan", "Face scan"], "where": "jeevanpramaan.gov.in",
                "say_to_elder": "Paati, ..."}, [{"title": "Jeevan Pramaan", "url": "https://jeevanpramaan.gov.in"}]

    monkeypatch.setattr(agent, "_structured", grounded)
    r = run(tools.run_tool("paperwork_help", {"topic": "life certificate"}))
    assert r["where"] == "jeevanpramaan.gov.in" and r["sources"] and r["checked_with"].startswith("Gemini")

    async def down(*a, **k):
        raise RuntimeError("no network")

    monkeypatch.setattr(agent, "_structured", down)
    r = run(tools.run_tool("paperwork_help", {"topic": "life certificate"}))
    assert r["checked_with"] == "offline advice" and "OTP" in r["scam_warning"]


def test_story_search_by_meaning_with_sql_fallback(tools, monkeypatch):
    import agent

    async def fake_embed(texts):  # "train" query lands on the train story, whatever the SQL order
        return [[1.0, 0.0] if ("train" in t.lower() or "rail" in t.lower()) else [0.0, 1.0] for t in texts]

    monkeypatch.setattr(agent, "embed", fake_embed)
    r = run(tools.run_tool("find_stories", {"topic": "rail journey"}))
    assert "train" in r["stories"][0]["title"].lower() and r["matched_by"].startswith("meaning")

    async def down(texts):
        raise RuntimeError("model not found")

    monkeypatch.setattr(agent, "embed", down)
    tools._STORY_VECTORS.clear()
    assert run(tools.run_tool("find_stories", {"topic": "rail journey"}))["matched_by"] == "hometown and language"


def test_ops_insights_use_aggregates_only(tools, monkeypatch):
    from fastapi.testclient import TestClient
    import server
    importlib.reload(server)
    run(tools.run_tool("game_score", {"game": "ogatu", "points": 2}))
    stats = tools.ops_stats()
    assert stats["game_points_by_game"][0]["points"] == 2 and "Kamala" not in str(stats)
    seen = {}

    async def fake_insights(question, s):
        seen["q"] = question
        return "- 2 game points this week"

    monkeypatch.setattr(server, "insights", fake_insights)
    c = TestClient(server.app)
    assert c.post("/api/ops/ask", json={"question": "How are games going?"}).json()["answer"].startswith("-")
    assert c.post("/api/ops/ask", json={"question": "x" * 400}).status_code == 422
    assert "NGO insights" in c.get("/ops").text and c.get("/api/ops").json()["elders_enrolled"] == 1
