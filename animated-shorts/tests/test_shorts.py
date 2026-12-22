"""Offline checks for the animated shorts: the finished-file rules, the music and the story timing."""

import re
import wave
from pathlib import Path

from scripts.make_score import LENGTH_SECONDS, write_score
from scripts.render import find_problems

SHORT = Path(__file__).resolve().parents[1] / "shorts" / "sleepy-moon"


def video_details(width=1080, height=1920, duration="25.0", sound=True):
    """Return made-up ffprobe details for a finished video."""
    streams = [{"codec_type": "video", "width": width, "height": height}]
    if sound:
        streams.append({"codec_type": "audio"})
    return {"streams": streams, "format": {"duration": duration}}


def test_good_video_has_no_problems():
    """A vertical 25-second video with sound passes."""
    assert find_problems(video_details()) == []


def test_each_fault_is_reported():
    """A sideways, silent, two-second video gets one message for every fault."""
    assert len(find_problems(video_details(1920, 1080, "2", sound=False))) == 3


def test_score_is_full_length_and_audible(tmp_path):
    """The music lasts exactly as long as the story and is loud enough to hear, without clipping."""
    with wave.open(str(write_score(tmp_path / "score.wav"))) as score:
        assert score.getnframes() == LENGTH_SECONDS * score.getframerate()
        samples = memoryview(score.readframes(score.getnframes())).cast("h")
    assert 20000 < max(samples) < 32767


def test_story_length_matches_the_score():
    """The page and the music agree on the length, so neither is cut off."""
    page = (SHORT / "index.html").read_text()
    lengths = re.findall(r'data-duration="(\d+)"', page)
    assert lengths == [str(LENGTH_SECONDS)] * 2


def test_story_never_uses_random_numbers_or_the_clock():
    """Random numbers or the real time would make every render different."""
    story = (SHORT / "story.js").read_text()
    for forbidden in ("Math.random", "Date.now", "setTimeout"):
        assert forbidden not in story
