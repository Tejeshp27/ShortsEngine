# =============================================================
# tests/test_judge.py — Phase 10.3: the owner judge
#
# The judge's JSON is read safely, a bad or missing answer never approves a
# clip, held-back decisions never become examples, and the precision table
# counts correctly. No paid calls: the AI client is replaced by a fake.
# =============================================================

import pytest

from src.clips import judge
from tests.test_clips import clip_portal  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)

CODES = ["boring", "bad_end", "layout"]


def test_judge_answers_are_read_safely():
    """Good JSON is read; garbage, missing or out-of-range probabilities give None (→ owner's queue)."""
    good = judge.parse_answer('{"approve_probability": 0.72, "reasons": ["boring", "made_up", "boring"], '
                              '"explanation": "funny roast"}', CODES)
    assert good == {"probability": 0.72, "reasons": ["boring"], "explanation": "funny roast"}
    for bad in ("not json at all", "", '{"reasons": []}', '{"approve_probability": 1.7}',
                '{"approve_probability": "high"}', '{"approve_probability": NaN}', "[0.9]"):
        assert judge.parse_answer(bad, CODES)["probability"] is None, bad


def decision(video_id, kind, day, reasons=None, note=""):
    """Build a decision like reviews.latest_decisions() returns."""
    return {"video_id": video_id, "decision": kind, "decided_at": f"2026-11-{day:02d}T10:00:00+00:00",
            "reasons": reasons or [], "note": note, "title": f"clip {video_id}", "layout": "split"}


def test_held_back_decisions_never_become_examples():
    """The newest 30% are held back; examples come only from the older pool and never include the judged clip."""
    decisions = []
    for number in range(1, 21):
        decisions.append(decision(number, "approved" if number % 4 == 0 else "rejected", number))
    pool, held_back = judge.split_decisions(decisions, 0.3)
    assert len(held_back) == 6 and held_back[0]["video_id"] == 15 and pool[-1]["video_id"] == 14
    pool_ids = set()
    for item in pool:
        pool_ids.add(item["video_id"])
    for item in held_back:
        examples = judge.choose_examples(pool, 10, exclude_video=item["video_id"])
        for example in examples:
            assert example["video_id"] in pool_ids
    examples = judge.choose_examples(pool, 10, exclude_video=12)
    kinds = []
    for example in examples:
        kinds.append(example["decision"])
        assert example["video_id"] != 12
    assert kinds.count("approved") == 2 and len(examples) == 10   # only 3 approvals exist; one is excluded


def test_examples_prefer_decisions_with_reasons_or_notes():
    """Among rejections, ones with real reasons or a note come first (newest edge cases)."""
    pool = [decision(1, "rejected", 1, ["unknown"]), decision(2, "rejected", 2, ["boring"]),
            decision(3, "rejected", 3, ["unknown"], "too long"), decision(4, "rejected", 4, ["unknown"])]
    chosen = judge.choose_examples(pool, 2)
    ids = []
    for item in chosen:
        ids.append(item["video_id"])
    assert ids == [3, 2]


def test_precision_table_and_agreement():
    """Precision = owner-approved ÷ clips at or above the threshold; unknown probabilities never pass."""
    pairs = [(0.95, True), (0.85, False), (0.75, True), (0.65, False), (None, True), (0.2, False)]
    table = judge.precision_table(pairs)
    assert table[0] == {"threshold": 0.6, "passing": 4, "owner_approved": 2, "precision": 0.5}
    assert table[3] == {"threshold": 0.9, "passing": 1, "owner_approved": 1, "precision": 1.0}
    assert judge.precision_table([(0.1, False)])[0]["precision"] is None
    assert judge.agreement(pairs) == pytest.approx(3 / 5)


class FakeLLM:
    """A stand-in for LLMClient that returns a fixed answer (or raises) and remembers the question."""

    def __init__(self, answer=None, error=None):
        """Prepare the answer (or error) the fake AI client gives, and an empty call list."""
        self.answer = answer
        self.error = error
        self.total_cost = 0.0
        self.calls = []

    def ask(self, model, system_prompt, user_message, max_tokens, purpose, effort=None, images=None):
        """Record what the judge sent (prompt, message, pictures) and return the prepared answer or raise the error."""
        self.calls.append({"system": system_prompt, "message": user_message, "images": images or []})
        if self.error:
            raise self.error
        return self.answer


def test_judge_video_saves_the_answer_and_a_failed_call_gives_no_probability(clip_portal):
    """A readable answer is saved; an API error is saved as 'no probability' (never an approval)."""
    from src.generation.llm import LLMError
    _, _, video_id = clip_portal
    config = {"models": {"clip_judge": "claude-haiku-4-5"}, "autopilot": {"examples": 4}}
    fake = FakeLLM('{"approve_probability": 0.81, "reasons": [], "explanation": "real roast"}')
    result = judge.judge_video(video_id, config, fake, [], mode="shadow")
    assert result["probability"] == 0.81 and "TASTE" not in fake.calls[0]["system"]
    assert "Owner's taste guide" in fake.calls[0]["message"] and "Chat was NOT ready" in fake.calls[0]["message"]
    assert judge.latest_judgement(video_id)["probability"] == 0.81
    broken = judge.judge_video(video_id, config, FakeLLM(error=LLMError("down")), [], mode="shadow")
    assert broken["probability"] is None and "No answer" in broken["explanation"]
    assert judge.latest_judgement(video_id)["probability"] is None
