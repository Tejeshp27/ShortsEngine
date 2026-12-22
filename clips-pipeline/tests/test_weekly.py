# =============================================================
# tests/test_weekly.py — Phase 10.5: the weekly learning job
#
# Rules proposed from repeated edits, the threshold suggestion, single-change
# A/B suggestions, the taste-guide proposal (never applied without the
# owner's click) and the weekly report. No paid calls: the AI client is a fake.
# =============================================================

from datetime import date

import pytest

from src.clips import judge, reviews, weekly
from tests.test_clips import clip_portal  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)
from tests.test_judge import FakeLLM


def trim(before, after):
    """A trim edit like the re-cut form records."""
    return {"kind": "trim", "before": before, "after": after}


def test_repeated_edits_become_proposed_rules():
    """Starts moved later in most re-cuts → a trim rule; mixed directions → nothing; repeated layouts → a profile rule."""
    decisions = [{"streamer": "lacy", "edits": [trim("10.00-40.00", "13.00-40.00")]},
                 {"streamer": "lacy", "edits": [trim("50.00-80.00", "52.50-80.00")]},
                 {"streamer": "lacy", "edits": [trim("90.00-120.00", "94.00-120.00")]}]
    proposals = weekly.edit_patterns(decisions)
    assert len(proposals) == 1 and "start later" in proposals[0] and "3.0 s" in proposals[0]
    mixed = decisions[:2] + [{"streamer": "lacy", "edits": [trim("90.00-120.00", "85.00-120.00")]},
                             {"streamer": "lacy", "edits": [trim("10.00-40.00", "6.00-40.00")]}]
    assert weekly.edit_patterns(mixed) == []
    layouts = []
    for number in range(3):
        layouts.append({"streamer": "jasontheween", "edits": [{"kind": "layout", "before": "auto", "after": "split"}]})
    assert "streamers/jasontheween.yaml" in weekly.edit_patterns(layouts)[0]
    hooks = []
    for number in range(3):
        hooks.append({"streamer": "x", "edits": [{"kind": "hook", "before": "StableRonaldo CONVINCED car repair is a SCAM",
                                                  "after": "car repair is a scam"}]})
    texts = " ".join(weekly.edit_patterns(hooks))
    assert "shorter" in texts and "lower case" in texts


def test_threshold_is_suggested_only_when_precision_moved():
    """The lowest threshold with ≥5 held-back clips at ≥90% precision is suggested; none when it equals today's."""
    pairs = [(0.72, True)] * 9 + [(0.71, False)] + [(0.65, False)] * 5 + [(0.2, False)] * 3
    suggestion = weekly.suggest_threshold(pairs, 0.8, 0.9)
    assert suggestion == {"threshold": 0.7, "precision": 0.9, "passing": 10}
    assert weekly.suggest_threshold(pairs, 0.7, 0.9) is None
    assert weekly.suggest_threshold([(0.9, False)] * 6, 0.8, 0.9) is None


def test_ab_suggestions_are_single_changes_for_the_top_reasons():
    """One change per top reason, unknown reasons skipped, at most two."""
    ranking = [{"code": "unknown", "label": "Unknown", "count": 50}, {"code": "boring", "label": "Boring", "count": 9},
               {"code": "bad_end", "label": "Bad ending", "count": 4}, {"code": "audio", "label": "Audio", "count": 1}]
    suggestions = weekly.experiments_for(ranking)
    assert len(suggestions) == 2 and suggestions[0].startswith("Boring") and "ab_profile" in suggestions[0]


@pytest.fixture
def guide_files(tmp_path, monkeypatch):
    """Point the taste guide and its proposal at temporary files."""
    guide = tmp_path / "TASTE_GUIDE.md"
    guide.write_text("# Taste guide\n\nI like roasts.\n")
    monkeypatch.setattr(judge, "GUIDE_FILE", guide)
    monkeypatch.setattr(weekly, "PROPOSAL_FILE", tmp_path / "TASTE_GUIDE.proposed.md")
    return guide


def test_taste_guide_changes_only_with_the_owners_ok(clip_portal, guide_files):
    """The weekly proposal waits as a separate file; Apply replaces the guide, Discard deletes it; no notes → no call."""
    client, _, video_id = clip_portal
    config = {"models": {"clip_judge": "claude-haiku-4-5"}}
    quiet = FakeLLM("should not be called")
    assert weekly.propose_taste_guide(config, quiet, [{"decision": "rejected", "reasons": ["unknown"], "note": "",
                                                       "edits": [], "title": "x"}]) == ""
    assert quiet.calls == []
    reviews.record_decision(video_id, "rejected", ["too_long"], "drags in the middle")
    decisions = reviews.latest_decisions("twitch_clips")
    fake = FakeLLM("# Taste guide\n\nI like roasts.\nI reject clips that drag in the middle.\n")
    diff = weekly.propose_taste_guide(config, fake, decisions)
    assert "+I reject clips that drag" in diff and "drags in the middle" in fake.calls[0]["message"]
    assert "drag" not in guide_files.read_text()                   # unchanged until the owner says yes
    page = client.get("/acceptance?channel=twitch_clips").text
    assert "Proposed taste-guide update" in page
    client.post("/autopilot/twitch_clips/taste-guide/apply", data={"form_token": token(client)})
    assert "drag in the middle" in guide_files.read_text() and not weekly.PROPOSAL_FILE.exists()
    weekly.PROPOSAL_FILE.write_text("something else")
    assert weekly.discard_proposal() and "drag in the middle" in guide_files.read_text()


def test_weekly_report_is_written_once_per_week(clip_portal, guide_files, tmp_path, monkeypatch):
    """The report covers acceptance, the judge, spot checks, costs, reasons, A/B tests, edits and the audience."""
    from src.clips import improve
    _, _, video_id = clip_portal
    monkeypatch.setattr(improve, "REPORT_FOLDER", tmp_path / "reports")
    execute("UPDATE videos SET status='rejected' WHERE id=?", (video_id,))
    reviews.record_decision(video_id, "rejected", ["boring"], "nothing happens")
    execute("UPDATE review_decisions SET decided_at='2026-11-24T10:00:00+00:00'")
    config = {"models": {"clip_judge": "claude-haiku-4-5"}, "autopilot": {"mode": "shadow"}}
    monday = date(2026, 11, 30)
    assert weekly.due_week("twitch_clips", monday) == "2026-11-23"
    fake = FakeLLM('{"approve_probability": 0.2, "reasons": ["boring"], "explanation": "dull"}')
    result = weekly.run_weekly("twitch_clips", config, fake, today=monday)
    report = result["report"]
    for heading in ("## Acceptance (your taste)", "## Judge", "## Top reject reasons this week",
                    "## Suggested A/B tests", "## Rules proposed from your edits", "## Audience"):
        assert heading in report
    assert "0 of 1 accepted" in report and "Boring or weak moment" in report and "per accepted clip: n/a" in report
    assert weekly.due_week("twitch_clips", monday) == ""
    assert "Weekly autopilot report" in weekly.latest_report("twitch_clips")


def test_weekly_job_has_a_spending_allowance():
    """The job's allowance covers the taste-guide call and the judge calls (priced from pricing.yaml)."""
    from src.dashboard.jobs import estimate_job
    config = {"type": "clips", "models": {"clip_judge": "claude-haiku-4-5", "clip_pick": "claude-haiku-4-5"},
              "llm": {"clip_judge_max_tokens": 400, "taste_guide_max_tokens": 3000},
              "autopilot": {"max_judge_calls": 10}}
    assert 0 < estimate_job(config, "autopilot_weekly", {}) < 1.0


def test_judging_job_reserves_only_for_the_clips_waiting():
    """Three clips waiting → an allowance for three judge calls, not the 40-call maximum."""
    from src.dashboard.jobs import estimate_job
    config = {"type": "clips", "models": {"clip_judge": "claude-haiku-4-5", "clip_pick": "claude-haiku-4-5"},
              "llm": {"clip_judge_max_tokens": 400}, "autopilot": {"max_judge_calls": 40}}
    assert estimate_job(config, "autopilot", {"clips": 3}) < estimate_job(config, "autopilot", {}) / 5


def test_repeated_title_edits_become_a_proposed_rule():
    """Post titles the owner keeps shortening are proposed as a rule, like on-screen hooks already were."""
    decisions = []
    for number in range(3):
        decisions.append({"streamer": "x", "edits": [{"kind": "title", "after": "jason gets caught",
                                                      "before": "jason gets caught lying about the whole thing"}]})
    proposals = weekly.edit_patterns(decisions)
    assert len(proposals) == 1 and proposals[0].startswith("Post title") and "titles shorter" in proposals[0]
