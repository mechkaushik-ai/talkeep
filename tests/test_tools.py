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
    assert len(tools.TOOLS) == 11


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
    assert c.get("/healthz").json()["ok"]
    assert c.get("/api/home").json()["elder"]["oor"] == "Madurai"
    assert "minutes_with_talkeep" in c.get("/api/family").json()
    assert "Talkeep" in c.get("/").text and "Family view" in c.get("/family").text
