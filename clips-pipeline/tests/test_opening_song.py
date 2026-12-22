# =============================================================
# tests/test_opening_song.py — a clip does not open on a song
#
# Draft 171 (2026-12-07) opened on 24 seconds of a song (speech-to-text
# writes lyrics between "♪" marks) before anyone talked about the pizza.
# trimming.after_opening_song() now starts the clip after such a song.
# The word times below are the real ones from draft 171.
# =============================================================

from src.clips import trimming
from src.clips.settings import TrimSettings


def timed(text_and_times):
    """Turn [("word", start, end), ...] into timed words."""
    words = []
    for text, start, end in text_and_times:
        words.append({"word": text, "start": start, "end": end})
    return words


DRAFT_171 = timed([
    ("Why", 0.0, 0.3), ("you", 0.3, 0.8), ("cutting", 0.8, 1.3), ("them", 1.3, 1.7), ("big", 1.7, 2.0),
    ("pieces?♪", 2.05, 11.0), ("This", 11.0, 11.0), ("kid", 11.0, 11.0), ("come", 11.0, 11.8),
    ("outside♪♪", 11.8, 14.0), ("Lord,", 17.0, 18.0), ("mercy♪♪", 21.0, 22.0), ("That's", 22.0, 23.0),
    ("reverses♪-", 25.0, 25.9),
    ("This", 26.0, 26.3), ("right", 26.3, 27.0), ("here", 27.0, 27.3), ("smells", 27.3, 28.0),
    ("like", 28.0, 28.2), ("dog", 28.2, 28.5), ("food.", 28.5, 29.0),
] + [("talk", 30.0 + step, 30.5 + step) for step in range(28)])


def test_a_song_at_the_start_is_cut():
    """The clip starts just before the first words after the song."""
    assert trimming.song_end_time(DRAFT_171, 0.0) == 26.0
    plan = trimming.plan_trim(0.0, 58.0, DRAFT_171, [], [], None, TrimSettings(), 18)
    assert 25.5 <= plan["start"] < 26.0
    assert any("song" in note for note in plan["notes"])


def test_a_short_song_line_is_kept():
    """A few sung words (under 6 s) are part of the moment."""
    words = timed([("hey", 0.0, 0.5), ("la♪", 1.0, 2.0), ("la♪", 3.0, 4.0), ("okay", 5.0, 5.5)]
                  + [("talk", 6.0 + step, 6.5 + step) for step in range(30)])
    assert trimming.song_end_time(words, 0.0) is None


def test_a_song_later_in_the_clip_is_kept():
    """Only a song near the start is cut; music in the middle may be the moment."""
    words = timed([("talk", step, step + 0.5) for step in range(15)]
                  + [("sing♪", 15.0, 16.0), ("la", 18.0, 19.0), ("end♪", 24.0, 25.0)]
                  + [("talk", 26.0 + step, 26.5 + step) for step in range(20)])
    assert trimming.song_end_time(words, 0.0) is None


def test_the_clip_keeps_its_shortest_length():
    """When too little is left after the song, nothing is cut."""
    words = DRAFT_171[:21] + timed([("talk", 30.0, 30.5)])
    plan = trimming.plan_trim(0.0, 31.0, words, [], [], None, TrimSettings(), 18)
    assert not any("song" in note for note in plan["notes"])
