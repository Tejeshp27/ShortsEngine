# =============================================================
# tests/test_safety.py — the content safety filter (src/clips/safety.py)
#
# Each check is tried with deliberately BAD inputs (a slur, an email on
# screen, a long song, a frame the classifier scores high) and with
# look-alikes that must NOT trip it (a raccoon, a viewer count, a version
# number). The rule under test everywhere: a hit or an unsure answer sends
# the clip to the owner's review queue; it is never approved automatically
# and never thrown away.
#
# No paid calls and no network: the AI second opinion is a fake, and the
# tests that use the real local models are skipped when the model files
# are not on this computer.
# =============================================================

import json
from pathlib import Path

import numpy as np
import pytest

from src.clips import autopilot, nsfw, safety, screen_text
from src.clips.settings import SafetySettings, load_clip_settings
from tests.test_autopilot import CLEAR_SAFETY, make_clip_ready, ready_config
from tests.test_clips import clip_portal, channel_config  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)
from tests.test_judge import FakeLLM

# The real lists, by full path: some fixtures move the working folder to a temporary one.
WORD_LIST = str(Path(__file__).resolve().parents[1] / "config" / "safety.yaml")


def said(text, start=0.0):
    """Turn a sentence into timed words, one every half second."""
    words = []
    for number, word in enumerate(text.split()):
        words.append({"word": word, "start": start + number * 0.5, "end": start + number * 0.5 + 0.4})
    return words


def lists():
    """The real word lists from config/safety.yaml."""
    return safety.load_safety_words(WORD_LIST)


# ---------------------------------------------------------------------------
# Hate speech
# ---------------------------------------------------------------------------

def test_a_slur_is_a_hit_even_with_spelling_tricks():
    """A listed slur is found plain, stretched, with number swaps and inside a longer word."""
    for sentence in ("you are such a faggot bro", "what a FAAAGGOT", "he said f4ggot", "total sandnigger energy",
                     "these retards cannot aim"):
        check = safety.check_hate_speech(said(sentence), lists())
        assert check["status"] == "hit", sentence
        assert check["evidence"] and "*" in check["evidence"][0]["word"]   # the record never stores the word itself


def test_look_alike_words_are_not_hits():
    """Ordinary words that contain or resemble a listed word stay clear."""
    for sentence in ("a raccoon got in the trash", "pass the spices please", "he is a tycoon", "that was spicy",
                     "she let out a snigger", "class is in session", "I love this game so much"):
        assert safety.check_hate_speech(said(sentence), lists())["status"] == "clear", sentence


def test_a_bleeped_word_is_checked_by_what_was_really_said():
    """Saved transcripts show masked words; the filter reads the real word kept beside it."""
    words = [{"word": "f*****", "original": "faggot", "start": 3.0, "end": 3.4}]
    check = safety.check_hate_speech(words, lists())
    assert check["status"] == "hit" and check["evidence"][0]["time"] == 3.0


def test_hateful_phrases_match_whole_words_only():
    """A listed phrase is a hit; the same letters across other words are not."""
    assert safety.check_hate_speech(said("Heil, Hitler! he screamed"), lists())["status"] == "hit"
    assert safety.check_hate_speech(said("the skill allows a double jump"), lists())["status"] == "clear"   # "kill all"


def test_casual_words_are_counted_or_reviewed_as_configured(tmp_path):
    """The casual list is only counted by default; `casual_words_are: review` asks for a review instead."""
    check = safety.check_hate_speech(said("my nigga that was crazy"), lists())
    assert check["status"] == "clear" and "1 casual use" in check["detail"]
    strict = tmp_path / "safety.yaml"
    strict.write_text("hate_speech:\n  words: [slurword]\n  casual_words: [nigga]\n  casual_words_are: review\n")
    check = safety.check_hate_speech(said("my nigga that was crazy"), safety.load_safety_words(str(strict)))
    assert check["status"] == "uncertain"


def test_a_missing_word_list_stops_the_filter_instead_of_passing_everything():
    """Without its lists the filter must fail loudly; it may never quietly call a clip clear."""
    with pytest.raises(ValueError):
        safety.load_safety_words("config/no_such_file.yaml")


def test_ai_second_opinion_never_turns_an_unreadable_answer_into_clear():
    """The optional model check: yes → hit, no → clear, garbage or a refused call → uncertain."""
    words = said("some words that were said")
    yes = FakeLLM('{"hate_speech": true, "quote": "the words", "why": "attacks a group"}')
    assert safety.model_hate_check(words, yes, "claude-haiku-4-5")["status"] == "hit"
    no = FakeLLM('Sure! {"hate_speech": false, "quote": "", "why": "friendly banter"}')
    assert safety.model_hate_check(words, no, "claude-haiku-4-5")["status"] == "clear"
    for answer in ("I cannot tell.", '{"hate_speech": "maybe"}', "{broken", ""):
        assert safety.model_hate_check(words, FakeLLM(answer), "claude-haiku-4-5")["status"] == "uncertain", answer

    class RefusingLLM:
        """An AI client whose spending limit is used up."""
        def ask(self, *arguments, **options):
            """Stand in for the AI client when the run's call limit is reached."""
            from src.generation.llm import CallLimitReached
            raise CallLimitReached("limit reached")

    assert safety.model_hate_check(words, RefusingLLM(), "claude-haiku-4-5")["status"] == "uncertain"


def test_the_more_serious_answer_wins_when_two_checks_disagree():
    """Word list clear + model hit = hit; the word list's hit is never softened by the model."""
    clear = safety.make_check("hate_speech", "clear", "nothing")
    hit = safety.make_check("hate_speech", "hit", "found it", [{"time": 1.0, "word": "x"}])
    unsure = safety.make_check("hate_speech", "uncertain", "could not read")
    assert safety.worst_of(clear, hit)["status"] == "hit"
    assert safety.worst_of(hit, clear)["status"] == "hit"
    assert safety.worst_of(unsure, clear)["status"] == "uncertain"
    both = safety.worst_of(unsure, hit)
    assert both["status"] == "hit" and "could not read" in both["detail"]


# ---------------------------------------------------------------------------
# Personal information on screen
# ---------------------------------------------------------------------------

def test_personal_information_patterns_are_found():
    """Emails, phone numbers, street addresses, card numbers and IP addresses are recognised."""
    cases = {"Contact me: john.smith42@gmail.com": "email",
             "Call (555) 867-5309 today": "phone",
             "or 555-123-4567": "phone",
             "+1 555.123.4567": "phone",
             "Ship to 1428 Elm Street, Springfield": "address",
             "742 Evergreen Terrace": "address",
             "card 4111 1111 1111 1111 exp 04/29": "card_number",
             "your IP is 73.162.4.19": "ip_address"}
    for line, kind in cases.items():
        findings = screen_text.find_personal_info([line])
        assert [finding["kind"] for finding in findings] == [kind], line
        assert findings[0]["certain"] and "*" in findings[0]["text"]   # the middle is hidden in the record


def test_ordinary_stream_text_is_not_personal_information():
    """Viewer counts, scores, clocks, version numbers and chat names must not trip the patterns."""
    lines = ["12,876", "43968/44000", "0:17 / 0:42", "ROUND 3-2", "v1.2.3.4", "build 10.0.19045.1", "127.0.0.1",
             "xQcFan123: LMAOOO no way", "@AntiConned what up", "100 gifted subs", "2026-11-28 22:14",
             "13-year-old admits he broke Twitch rules", "BUY PHASE 0:25", "5 kills in a row"]
    assert screen_text.find_personal_info(lines) == []


def test_a_private_message_marker_asks_for_a_look():
    """Words like "Direct Messages" mean a private chat may be showing: unsure, not a definite hit."""
    findings = screen_text.find_personal_info(["Direct Messages", "Friends"], lists()["markers"])
    assert len(findings) == 1 and findings[0]["kind"] == "private_message" and not findings[0]["certain"]


def test_text_decoding_merges_repeats_and_keeps_doubled_letters():
    """The recogniser's step-by-step output becomes text: repeats merge, a 'nothing' step splits doubles."""
    def step(number):
        """Build one output row of the fake text reader with a single character scored high."""
        row = np.zeros(97, dtype=np.float32)
        row[number] = 0.9
        return row
    letter_l = screen_text.CHARACTERS.index("l") + 1
    letter_o = screen_text.CHARACTERS.index("o") + 1
    scores = np.stack([step(letter_l), step(letter_l), step(0), step(letter_l), step(letter_o), step(96), step(0)])
    text, confidence = screen_text.decode_line(scores)
    assert text == "llo" and confidence == pytest.approx(0.9)
    assert screen_text.decode_line(np.stack([step(0), step(0)])) == ("", 0.0)


def test_detector_size_fits_the_model():
    """The detector's input keeps the picture's shape with sides in multiples of 32."""
    assert screen_text.detector_size(1920, 1080) == (1280, 736)
    width, height = screen_text.detector_size(1080, 1920)
    assert width % 32 == 0 and height % 32 == 0 and height == 1280


def test_real_text_reader_finds_an_email_and_a_phone_number_drawn_on_a_frame():
    """End to end with the real local models: a frame showing an email and a phone number is a hit."""
    if not (screen_text.DETECTOR_PATH.is_file() and screen_text.RECOGNISER_PATH.is_file()):
        pytest.skip("the text-reading models are not on this computer (models/ocr)")
    import cv2
    frame = np.full((1080, 1920, 3), 28, dtype=np.uint8)
    cv2.putText(frame, "mail: john.smith42@gmail.com", (120, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (240, 240, 240), 3)
    cv2.putText(frame, "Call (555) 867-5309 now", (120, 400), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (240, 240, 240), 3)
    cv2.putText(frame, "Just chatting with chat", (120, 600), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (240, 240, 240), 3)
    lines = screen_text.read_frame_text(frame)
    kinds = sorted(finding["kind"] for finding in screen_text.find_personal_info(lines))
    assert kinds == ["email", "phone"], lines
    # ...and a frame with only harmless text is clear.
    plain = np.full((1080, 1920, 3), 28, dtype=np.uint8)
    cv2.putText(plain, "Welcome to the stream", (120, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (240, 240, 240), 3)
    assert screen_text.find_personal_info(screen_text.read_frame_text(plain)) == []


# ---------------------------------------------------------------------------
# Frames: personal information and adult content together
# ---------------------------------------------------------------------------

def frames(count):
    """A few small stand-in frames with their times."""
    return [(index * 3.0, np.zeros((90, 160, 3), dtype=np.uint8)) for index in range(count)]


def test_frame_checks_flag_bad_frames_and_report_each_finding_once():
    """An email that stays on screen is one finding; the highest adult-content score decides."""
    settings = SafetySettings(enabled=True)
    scores = iter([0.05, 0.95, 0.10])
    personal, adult = safety.scan_frames(frames(3), settings, [], read_text=lambda frame: ["mail me a.b@site.com"],
                                         score_frame=lambda frame: next(scores))
    assert personal["status"] == "hit" and len(personal["evidence"]) == 1 and personal["evidence"][0]["time"] == 0.0
    assert adult["status"] == "hit" and adult["evidence"][0] == {"time": 3.0, "score": 0.95}


def test_adult_content_score_levels():
    """Below the review level = clear; between the two levels = please look; at the hit level = hit."""
    settings = SafetySettings(enabled=True, nsfw_review_at=0.7, nsfw_hit_at=0.9)
    for score, status in ((0.2, "clear"), (0.69, "clear"), (0.7, "uncertain"), (0.86, "uncertain"), (0.9, "hit")):
        _, adult = safety.scan_frames(frames(2), settings, [], read_text=lambda frame: [],
                                      score_frame=lambda frame, value=score: value)
        assert adult["status"] == status, score


def test_missing_models_are_reported_not_hidden():
    """No model file → "not available" (said openly); no readable frame → unsure, never clear."""
    settings = SafetySettings(enabled=True)
    personal, adult = safety.scan_frames(frames(2), settings, [], read_text=lambda frame: None,
                                         score_frame=lambda frame: None)
    assert personal["status"] == "not_available" and adult["status"] == "not_available"
    personal, adult = safety.scan_frames([], settings, [], read_text=lambda frame: [], score_frame=lambda frame: 0.0)
    assert personal["status"] == "uncertain" and adult["status"] == "uncertain"
    off = SafetySettings(enabled=True, personal_info=False, nsfw=False)
    personal, adult = safety.scan_frames(frames(2), off, [])
    assert personal["status"] == "off" and adult["status"] == "off"


def test_real_classifier_scores_a_plain_picture_low():
    """Smoke test of the real local classifier: a flat grey picture is nowhere near adult content."""
    if not nsfw.MODEL_PATH.is_file():
        pytest.skip("the picture classifier is not on this computer (models/nsfw)")
    score = nsfw.score_frame(np.full((720, 1280, 3), 120, dtype=np.uint8))
    assert score is not None and 0.0 <= score < 0.5


def test_sample_frames_reads_a_real_video(tmp_path):
    """Frames are taken every few seconds from a real (generated) video file."""
    import shutil
    import subprocess
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg is not installed")
    path = tmp_path / "bars.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=5:size=320x180:rate=10",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    taken = list(safety.sample_frames(str(path), 1.0, 5.0, 2.0))
    assert [moment for moment, _ in taken] == [0.0, 2.0] and taken[0][1].shape == (180, 320, 3)


# ---------------------------------------------------------------------------
# Music
# ---------------------------------------------------------------------------

def sound(seconds_with_music, total=60, chance=0.8):
    """Per-second sound chances with music at the given seconds."""
    events = []
    for second in range(total):
        events.append({"music": chance if second in seconds_with_music else 0.05, "speech": 0.6})
    return events


def test_sustained_music_is_found_and_short_music_is_ignored():
    """Twelve seconds of music is one range; a 3-second sting is ignored; one quiet second does not split a song."""
    events = sound(set(range(20, 32)) | {40, 41, 42})
    assert safety.music_ranges(events, 10, 50, 0.5, 5) == [(20.0, 32.0)]
    with_gap = sound(set(range(20, 25)) | set(range(26, 32)))       # second 25 is quiet
    assert safety.music_ranges(with_gap, 10, 50, 0.5, 5) == [(20.0, 32.0)]
    assert safety.music_ranges(sound(set(range(0, 60))), 30.5, 40.5, 0.5, 5) == [(30.5, 40.5)]   # stays inside the clip
    assert safety.music_ranges(sound(set()), 10, 50, 0.5, 5) == []


def test_music_check_statuses():
    """Music → please look (it may be copyrighted); none → clear; no sound data → not available; off → off."""
    settings = SafetySettings(enabled=True)
    check = safety.check_music(sound(set(range(20, 35))), 10, 50, settings)
    assert check["status"] == "uncertain" and check["evidence"][0]["from"] == 10.0 and check["evidence"][0]["to"] == 25.0
    assert safety.check_music(sound(set()), 10, 50, settings)["status"] == "clear"
    assert safety.check_music([], 10, 50, settings)["status"] == "not_available"
    assert safety.check_music(sound(set(range(60))), 10, 50, SafetySettings(music=False))["status"] == "off"


def test_muted_music_follows_the_dead_air_cuts():
    """Mute spans are in the FINISHED clip's time: a part that was cut out of the clip is not muted."""
    settings = SafetySettings(enabled=True)
    record = {"checks": [safety.check_music(sound(set(range(20, 30))), 10, 50, settings)]}
    # Uncut clip starting at second 10: the music at 20-30 is 10-20 s into the clip.
    spans = safety.music_mute_spans(record, 10, [(0.0, 40.0)])
    assert len(spans) == 1 and spans[0]["start"] == 10.0 and spans[0]["end"] == pytest.approx(20.0, abs=0.3)
    # Seconds 12-16 of the clip were cut out as dead air: the music after the cut moves 4 s earlier.
    spans = safety.music_mute_spans(record, 10, [(0.0, 12.0), (16.0, 40.0)])
    assert [round(span["start"]) for span in spans] == [10, 12] and round(spans[1]["end"]) == 16


def test_a_mute_span_is_silent_even_when_bleeps_beep():
    """Music is muted with no beep, whatever the channel's bleep volume is."""
    from src.video.clip_audio import apply_bleeps
    samples = np.full((48000, 2), 0.25, dtype=np.float32)
    muted, levels = apply_bleeps(samples, [{"start": 0.2, "end": 0.8, "mute": True}], 1000, 0.8)
    assert levels == [None] and float(np.abs(muted[20000:30000]).max()) < 0.001
    beeped, levels = apply_bleeps(samples, [{"start": 0.2, "end": 0.8}], 1000, 0.8)
    assert levels[0] is not None and float(np.abs(beeped[20000:30000]).max()) > 0.1


# ---------------------------------------------------------------------------
# The whole filter, its record and the quality gate
# ---------------------------------------------------------------------------

def run_filter(monkeypatch, words, events, settings=None, lines=None, score=0.05):
    """Run the whole filter with stand-ins for the frames and the local models."""
    monkeypatch.setattr(safety, "sample_frames", lambda path, start, end, every: frames(3))
    settings = settings or SafetySettings(enabled=True, word_list=WORD_LIST)
    return safety.run_safety_checks("clip.mp4", 0.0, 9.0, words, events, settings,
                                    read_text=lambda frame: lines or [], score_frame=lambda frame: score)


def test_a_clean_clip_is_clear_and_every_bad_input_asks_for_review(monkeypatch):
    """One clean clip, then one bad input per check: each one flips the clip to "review"."""
    clean = run_filter(monkeypatch, said("that was a crazy play bro"), sound(set(), total=10))
    assert clean["status"] == "clear" and clean["problems"] == []
    assert [check["name"] for check in clean["checks"]] == ["hate_speech", "personal_info", "music", "nsfw"]
    bad_inputs = [
        dict(words=said("what a faggot"), events=sound(set(), total=10)),
        dict(words=said("fine words"), events=sound(set(), total=10), lines=["my number is 555-123-4567"]),
        dict(words=said("fine words"), events=sound(set(range(0, 10)), total=10)),
        dict(words=said("fine words"), events=sound(set(), total=10), score=0.97),
    ]
    for number, bad in enumerate(bad_inputs):
        record = run_filter(monkeypatch, **bad)
        assert record["status"] == "review" and len(record["problems"]) == 1, number
        assert record["problems"][0].startswith("Safety (")
        assert safety.autopilot_block(record) != ""


def test_a_clip_that_was_never_checked_is_blocked():
    """"Not checked" is never "safe": autopilot may not act on a clip without a safety record."""
    assert "has not checked" in safety.autopilot_block({})
    assert "has not checked" in safety.autopilot_block(None)
    assert safety.autopilot_block(CLEAR_SAFETY) == ""


def test_safety_rows_join_the_quality_gate_without_changing_the_score(monkeypatch):
    """The gate lists each safety check; they carry no points and never reject, only ask for review."""
    from src.clips import qa
    record = run_filter(monkeypatch, said("what a faggot"), sound(set(), total=10))
    rows = safety.qa_checks(record)
    assert [row["name"] for row in rows] == ["hate_speech", "personal_info", "music", "nsfw"]
    assert [row["passed"] for row in rows] == [False, True, True, True]
    assert all(row["group"] == "safety" and not row["critical"] for row in rows)
    assert "safety" not in qa.GROUP_WEIGHTS


def test_notes_are_replaced_not_piled_up():
    """A re-check swaps the old safety notes for the new ones and leaves other notes alone."""
    old = ["Needs review: face cut at 3 s", "Needs review: Safety (music): Music plays for about 9 s; it may be copyrighted."]
    assert safety.with_safety_notes(old, CLEAR_SAFETY, "Needs review: ") == ["Needs review: face cut at 3 s"]
    flagged = {"checks": [safety.make_check("nsfw", "hit", "A frame scored 0.95.")]}
    notes = safety.with_safety_notes(old, flagged, "Needs review: ")
    assert notes == ["Needs review: face cut at 3 s", "Needs review: Safety (adult content): A frame scored 0.95."]


def test_settings_refuse_an_unknown_music_action():
    """A typo in safety.music_action is an error with a readable message, not a silent default."""
    config = channel_config()
    config["safety"] = {"enabled": True, "music_action": "delete"}
    with pytest.raises(ValueError):
        load_clip_settings(config)
    config["safety"]["music_action"] = "mute"
    assert load_clip_settings(config).safety.music_action == "mute"


# ---------------------------------------------------------------------------
# Rendering: what music_action does
# ---------------------------------------------------------------------------

def render_time_filter(monkeypatch, clip_portal, action):
    """Call production.run_safety_filter for the test clip with 10 s of music and the given action."""
    from src.clips import production, store
    _, _, video_id = clip_portal
    clip = store.get_clip_for_video(video_id)
    config = channel_config()
    config["safety"] = {"enabled": True, "music_action": action, "word_list": WORD_LIST}
    settings = load_clip_settings(config)
    monkeypatch.setattr(safety, "sample_frames", lambda path, start, end, every: frames(3))
    monkeypatch.setattr(screen_text, "read_frame_text", lambda frame: [])
    monkeypatch.setattr(nsfw, "score_frame", lambda frame: 0.02)
    trim = {"ranges": [(0.0, 40.0)]}
    return clip, production.run_safety_filter(config, settings, clip, "source.mp4", 10.0, 50.0,
                                               said("nothing bad here", start=12.0),
                                               sound(set(range(20, 30))), trim)


def test_music_action_review_flags_the_clip(monkeypatch, clip_portal):
    """The default: music keeps the clip in the review queue and nothing is muted."""
    _, (record, spans) = render_time_filter(monkeypatch, clip_portal, "review")
    assert record["status"] == "review" and spans == []
    assert "Music plays" in record["problems"][0]


def test_music_action_mute_silences_the_music_and_clears_the_flag(monkeypatch, clip_portal):
    """mute: the music's seconds become mute spans and the music check counts as handled."""
    _, (record, spans) = render_time_filter(monkeypatch, clip_portal, "mute")
    assert record["status"] == "clear" and len(spans) == 1 and spans[0]["mute"] is True
    assert spans[0]["start"] == 10.0
    music = [check for check in record["checks"] if check["name"] == "music"][0]
    assert "muted" in music["detail"]


def test_music_action_skip_refuses_the_clip_but_keeps_the_reason(monkeypatch, clip_portal):
    """skip: the clip is not made, and the safety record with the reason is saved first (nothing silent)."""
    from src.clips import store
    from src.clips.qa import QARejected
    with pytest.raises(QARejected) as refused:
        render_time_filter(monkeypatch, clip_portal, "skip")
    assert "music" in str(refused.value).lower()
    _, _, video_id = clip_portal
    saved = safety.saved_record(store.get_clip_for_video(video_id))
    assert saved["status"] == "review"


def test_filter_off_means_no_record_and_no_mute(monkeypatch, clip_portal):
    """A channel without the filter gets no record (autopilot then refuses to act: see below)."""
    from src.clips import production, store
    _, _, video_id = clip_portal
    settings = load_clip_settings(channel_config())
    assert settings.safety.enabled is False
    clip = store.get_clip_for_video(video_id)
    assert production.run_safety_filter(channel_config(), settings, clip, "s.mp4", 0, 9, [], [], {"ranges": []}) == ({}, [])


# ---------------------------------------------------------------------------
# Autopilot: a hit is never approved, never discarded, and never costs a judge call
# ---------------------------------------------------------------------------

def give_safety_record(video_id, record):
    """Replace the test clip's saved safety record."""
    row = execute("SELECT decision_json FROM clips WHERE video_id=?", (video_id,))[0]
    decision = json.loads(row["decision_json"] or "{}")
    decision["safety"] = record
    execute("UPDATE clips SET decision_json=? WHERE video_id=?", (json.dumps(decision), video_id))


def test_a_safety_hit_or_a_missing_check_is_a_hard_rule_failure(clip_portal):
    """Hard rule 8: flagged or unchecked clips fail; a clean record passes."""
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    config = ready_config()
    assert autopilot.hard_rule_failures(video_id, config) == []
    flagged = {"status": "review", "checks": [safety.make_check("personal_info", "hit", "Readable on screen: email.")]}
    give_safety_record(video_id, flagged)
    failures = autopilot.hard_rule_failures(video_id, config)
    assert len(failures) == 1 and failures[0].startswith("content safety:") and "email" in failures[0]
    give_safety_record(video_id, {})
    assert "has not checked" in autopilot.hard_rule_failures(video_id, config)[0]


def test_a_flagged_clip_goes_to_the_queue_without_paying_the_judge(clip_portal, monkeypatch):
    """In "on" mode a flagged clip is queued for the owner: not approved, not discarded, and the judge is not asked."""
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    give_safety_record(video_id, {"status": "review", "checks": [
        safety.make_check("hate_speech", "hit", "1 slur(s) or hateful phrase(s) in the words.")]})
    monkeypatch.setattr(autopilot, "effective_mode", lambda channel, config: ("on", "test"))
    monkeypatch.setattr(autopilot, "kill_switch", lambda channel, config: {"tripped": False})
    # This judge would approve (0.99) AND a second answer would discard (0.01): neither may happen.
    for answer in ('{"approve_probability": 0.99}', '{"approve_probability": 0.01}'):
        fake = FakeLLM(answer)
        execute("DELETE FROM autopilot_actions")
        summary = autopilot.run_autopilot("twitch_clips", ready_config(), fake)
        assert summary["actions"] == {"queue": 1} and summary["judged"] == 0 and summary["safety_blocked"] == 1
        assert fake.calls == []
        assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"
        action = execute("SELECT action, reason, probability FROM autopilot_actions")[0]
        assert action["action"] == "queue" and action["reason"].startswith("content safety:")
        assert action["probability"] is None


def test_an_unchecked_clip_is_checked_before_the_judge_and_a_crash_blocks_it(clip_portal, monkeypatch):
    """A clip with no record is run through the filter first; if the filter breaks, the clip is NOT let through."""
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    give_safety_record(video_id, {})
    config = ready_config()
    config["safety"] = {"enabled": True}
    monkeypatch.setattr(safety, "check_existing_clip", lambda video, config, llm=None: dict(CLEAR_SAFETY))
    assert autopilot.safety_block(video_id, config) == ""

    def broken(video, config, llm=None):
        """Stand in for a safety check whose model file is damaged."""
        raise RuntimeError("model file damaged")

    monkeypatch.setattr(safety, "check_existing_clip", broken)
    assert "failed" in autopilot.safety_block(video_id, config)
    # With the filter switched off for the channel, an unchecked clip stays blocked.
    assert "has not checked" in autopilot.safety_block(video_id, ready_config())


# ---------------------------------------------------------------------------
# The review page
# ---------------------------------------------------------------------------

def test_clip_page_lists_the_safety_checks_and_the_reason_to_look(clip_portal):
    """The owner sees each safety check's result, and a flagged clip says why at the top of the page."""
    from src.clips import store
    client, _, video_id = clip_portal
    page = client.get(f"/video/{video_id}").text
    assert "not run on this clip yet" in page
    clip = store.get_clip_for_video(video_id)
    record = {"status": "review", "checks": [
        safety.make_check("hate_speech", "clear", "No listed slur or hateful phrase in the words."),
        safety.make_check("personal_info", "hit", "Readable on screen: email.", [{"kind": "email", "time": 6.0,
                                                                                    "text": "joh***com", "certain": True}])]}
    safety.save_record(clip, "no-such-file.mp4", record)
    page = client.get(f"/video/{video_id}").text
    assert "✗ found" in page and "Readable on screen: email." in page and "at 6.0 s" in page
    assert "Needs review: check these before approving" in page
    assert "Safety (personal information on screen)" in page
