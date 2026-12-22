# =============================================================
# tests/test_taste_test.py — the frozen taste test (src/clips/taste_test.py)
#
# Uses the clearly marked SAMPLE set (tests/taste/sample_set.json) and a
# fake judge, so nothing here reads the real database or costs money.
# The rule under test: the command FAILS when the judge agrees with the
# owner less often than in the last saved result.
# =============================================================

import json

import pytest

from src.clips import judge, reviews, taste_test
from tests.test_clips import clip_portal, channel_config  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)
from tests.test_judge import FakeLLM


def sample():
    """The made-up sample set."""
    return taste_test.load_set(taste_test.SAMPLE_FILE)


def test_sample_set_is_clearly_marked_as_made_up():
    """Nobody may mistake the sample file for real review data."""
    data = sample()
    assert data["sample"] is True and "made up" in data["note"]
    assert all("SAMPLE" in entry["title"] for entry in data["decisions"])


def test_sample_run_reports_agreement_and_precision(tmp_path):
    """16 made-up decisions: the made-up judge agrees on 13 of them; at 0.8 it approves 4 and 3 are right."""
    code, text, result = taste_test.run_test(sample(), {}, "sample", last_path=tmp_path / "last.json")
    assert code == 0 and "SAMPLE DATA" in text
    assert result["decisions"] == 16 and result["owner_approved"] == 5 and result["judged"] == 16
    # Wrong at 0.5: the approved clip scored 0.44, the rejected clip scored 0.81, and the
    # "approved with edits" clip scored 0.58 (an edited approval is NOT an acceptance).
    assert result["agreement"] == pytest.approx(13 / 16)
    assert result["would_approve"] == 4 and result["precision"] == pytest.approx(3 / 4)
    assert "81%" in text and "75%" in text
    saved = json.loads((tmp_path / "last.json").read_text())
    assert saved["agreement"] == pytest.approx(13 / 16)


def test_run_fails_when_agreement_drops(tmp_path):
    """A worse judge after a saved baseline = exit code 1, and the baseline is NOT overwritten."""
    last = tmp_path / "last.json"
    assert taste_test.run_test(sample(), {}, "sample", last_path=last)[0] == 0
    worse = sample()
    worse["decisions"][0]["sample_probability"] = 0.10      # the judge now says no to an approved clip
    code, text, result = taste_test.run_test(worse, {}, "sample", last_path=last)
    assert code == 1 and "DROPPED" in text and result["agreement"] == pytest.approx(12 / 16)
    assert json.loads(last.read_text())["agreement"] == pytest.approx(13 / 16)
    # The same or a better judge passes, and a better result becomes the new baseline.
    better = sample()
    better["decisions"][3]["sample_probability"] = 0.75     # the missed approval is now found
    code, _, result = taste_test.run_test(better, {}, "sample", last_path=last)
    assert code == 0 and json.loads(last.read_text())["agreement"] == pytest.approx(14 / 16)


def test_tolerance_allows_a_small_fall_only(tmp_path):
    """With --tolerance 0.1 a one-clip fall (6 points) passes; without it, it fails."""
    last = tmp_path / "last.json"
    taste_test.run_test(sample(), {}, "sample", last_path=last)
    worse = sample()
    worse["decisions"][0]["sample_probability"] = 0.10
    assert taste_test.run_test(worse, {}, "sample", last_path=last, save=False, tolerance=0.1)[0] == 0
    assert taste_test.run_test(worse, {}, "sample", last_path=last, save=False)[0] == 1


def test_missing_answers_cannot_hide_a_drop(tmp_path):
    """Fewer judged clips than last time fails; no answers at all cannot run (exit code 2)."""
    last = tmp_path / "last.json"
    taste_test.run_test(sample(), {}, "sample", last_path=last)
    holes = sample()
    holes["decisions"][8]["sample_probability"] = None      # drop the judge's one wrong "yes": agreement would RISE
    code, text, result = taste_test.run_test(holes, {}, "sample", last_path=last)
    assert code == 1 and "fewer clips" in text and result["judged"] == 15
    empty = sample()
    for entry in empty["decisions"]:
        entry["sample_probability"] = None
    assert taste_test.run_test(empty, {}, "sample", last_path=tmp_path / "other.json")[0] == 2


def test_a_different_frozen_set_starts_a_new_baseline(tmp_path):
    """Results are only compared when they were measured on exactly the same clips and decisions."""
    last = tmp_path / "last.json"
    taste_test.run_test(sample(), {}, "sample", last_path=last)
    smaller = sample()
    smaller["decisions"] = smaller["decisions"][:6]          # only the approvals: agreement is lower
    code, text, _ = taste_test.run_test(smaller, {}, "sample", last_path=last)
    assert code == 0 and "First result for this frozen set" in text


def test_ranking_agreement_counts_pairs():
    """Approved above rejected in every pair = 100%; reversed = 0%; a tie counts half; no pairs = no number."""
    assert taste_test.ranking_agreement([(80, True), (60, False), (70, False)])["share"] == 1.0
    assert taste_test.ranking_agreement([(50, True), (60, False)])["share"] == 0.0
    assert taste_test.ranking_agreement([(60, True), (60, False)])["share"] == 0.5
    assert taste_test.ranking_agreement([(60, True), (None, False)])["share"] is None
    mixed = taste_test.ranking_agreement([(80, True), (50, True), (60, False), (70, False)])
    assert mixed["pairs"] == 4 and mixed["share"] == 0.5 and mixed["approved_mean"] == 65.0


def test_frozen_decisions_are_never_shown_to_the_live_judge(clip_portal):
    """Live mode: the example pool leaves out every frozen video, so the judge cannot remember the answer."""
    _, _, video_id = clip_portal
    reviews.record_decision(video_id, "approved", [])
    frozen = taste_test.build_frozen_set("twitch_clips", 1.0)
    assert [entry["video_id"] for entry in frozen["decisions"]] == [video_id] and frozen["sample"] is False
    seen_pools = []

    def fake_judge(video, config, llm, pool, mode="shadow"):
        """Stand in for the judge: remember which examples and mode it was given and always answer 0.9."""
        seen_pools.append(([decision["video_id"] for decision in pool], mode))
        return {"probability": 0.9}

    original = judge.judge_video
    judge.judge_video = fake_judge
    try:
        answers, complete = taste_test.live_answers(frozen, channel_config(), FakeLLM("{}"))
    finally:
        judge.judge_video = original
    assert complete and answers == {video_id: 0.9}
    assert seen_pools == [([], "test")]


def test_saved_mode_uses_only_test_answers(clip_portal, tmp_path):
    """Free mode reads the judge's saved TEST answers; a shadow answer (which saw every example) does not count."""
    _, _, video_id = clip_portal
    reviews.record_decision(video_id, "approved", [])
    frozen = taste_test.build_frozen_set("twitch_clips", 1.0)
    config = channel_config()
    config["models"]["clip_judge"] = "claude-haiku-4-5"
    judge.judge_video(video_id, config, FakeLLM('{"approve_probability": 0.2}'), [], mode="shadow")
    code, _, result = taste_test.run_test(frozen, config, "saved", last_path=tmp_path / "last.json")
    assert code == 2 and result["judged"] == 0                      # no test-mode answer yet
    judge.judge_video(video_id, config, FakeLLM('{"approve_probability": 0.9}'), [], mode="test")
    code, _, result = taste_test.run_test(frozen, config, "saved", last_path=tmp_path / "last.json")
    assert code == 0 and result["agreement"] == 1.0 and result["precision"] == 1.0


def test_command_line_sample_run_and_locked_freeze(tmp_path, monkeypatch, capsys):
    """`run --sample` works without a database and never touches the real baseline; freeze refuses to overwrite."""
    monkeypatch.setattr(taste_test, "LAST_RESULT_FILE", tmp_path / "last.json")
    assert taste_test.main(["run", "--sample"]) == 0
    assert "SAMPLE DATA" in capsys.readouterr().out and not (tmp_path / "last.json").exists()
