# =============================================================
# tests/test_same_moment_other_stream.py — one moment, one draft
#
# Streamers who play together are recorded on their own streams, so the
# same funny moment was chosen twice: once from each stream (drafts 131
# and 140, 138 and 139, 156 and 163 on 2026-12-07). Each stream hears the
# other person through a microphone, so only 29-64% of the words matched
# and the old "same words" rule (60%) caught only one of the three pairs.
# src/clips/duplicates.py rule 4 now also counts two live clips that were
# on at the same clock time with at least 20% of their phrases in common.
#
# The tables are a small temporary SQLite file; the times and the share of
# matching words copy the real pairs.
# =============================================================

import json
import sqlite3

import pytest

from src.clips import duplicates

# Both sessions started in the same second (as sessions 24 and 25 did).
SESSION_START = 1795825509.0

# Two people talking about the same prank, as each stream hears it.
STABLE_SAYS = ("bro I got you the monitor for real it is a four k oled you deserve it "
               "no cap I saved up for this one so do not break it this time okay")
JASON_SAYS = ("wait what is this bro you got me the monitor for real it is a four k oled "
              "I cannot believe it chat look at this thing I am actually speechless right now")
OTHER_TALK = ("this pizza has seaweed on it and honestly it tastes like the ocean floor "
              "who would ever order this on purpose I need to know right now")


def make_database(path):
    """Create the few tables the duplicate check reads and return a function that opens them."""
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE live_sessions (id INTEGER PRIMARY KEY, started_at REAL);
        CREATE TABLE live_chunks (session_id INTEGER, part_index INTEGER, recording_id INTEGER, stream_start REAL);
        CREATE TABLE clips (id INTEGER PRIMARY KEY, channel TEXT, recording_id INTEGER, video_id INTEGER,
                            status TEXT, signals_json TEXT);
        CREATE TABLE videos (id INTEGER PRIMARY KEY, status TEXT);
    """)
    connection.executemany("INSERT INTO live_sessions VALUES (?, ?)", [(24, SESSION_START), (25, SESSION_START)])
    # Recording 72 = StableRonaldo's stream, recording 77 = Jason's (a later chunk starting 1500 s in).
    connection.executemany("INSERT INTO live_chunks VALUES (?, ?, ?, ?)", [(24, 0, 72, 0.0), (25, 1, 77, 1500.0)])
    connection.commit()
    connection.close()

    def open_database():
        """Open the temporary database the way get_connection() opens the real one."""
        opened = sqlite3.connect(path)
        opened.row_factory = sqlite3.Row
        return opened
    return open_database


def add_clip(path, clip_id, recording_id, start, end, transcript, video_status="drafted"):
    """Save one clip (and its video, unless video_status is None) in the temporary database."""
    connection = sqlite3.connect(path)
    signals = json.dumps({"start": start, "end": end, "transcript": transcript})
    video_id = None
    if video_status is not None:
        video_id = clip_id + 100
        connection.execute("INSERT INTO videos VALUES (?, ?)", (video_id, video_status))
    status = "rendered" if video_id else "picked"
    connection.execute("INSERT INTO clips VALUES (?, 'twitch_clips', ?, ?, ?, ?)",
                       (clip_id, recording_id, video_id, status, signals))
    connection.commit()
    connection.close()


@pytest.fixture
def database(tmp_path, monkeypatch):
    """A temporary database with StableRonaldo's draft of the monitor prank (clock 1748-1785 s)."""
    path = str(tmp_path / "clips.db")
    monkeypatch.setattr(duplicates, "get_connection", make_database(path))
    add_clip(path, 31, 72, 1748.0, 1785.0, STABLE_SAYS)
    return path


def jason_moment(start=224.0, end=285.0, transcript=JASON_SAYS):
    """Jason's version of the moment: 1724-1785 s on the clock (his chunk starts 1500 s in)."""
    return {"start": start, "end": end, "transcript": transcript}


def test_clock_range_adds_the_session_and_chunk_start(database):
    """A live clip's moment is placed on the real clock."""
    clip = {"recording_id": 77, "signals_json": json.dumps({"start": 224.0, "end": 285.0})}
    assert duplicates.clock_range(clip) == (25, SESSION_START + 1724.0, SESSION_START + 1785.0)
    assert duplicates.clock_range({"recording_id": None}) is None


def test_the_same_moment_from_the_other_stream_is_not_drafted_again(database):
    """Draft 140 (Jason) repeated draft 131 (StableRonaldo); now the second one is found before it is made."""
    found = duplicates.same_moment_on_another_stream("twitch_clips", 77, jason_moment(), (0.3, 0.2))
    assert found is not None and found["clip_id"] == 31 and found["video_id"] == 131
    assert "another stream" in found["why"]


def test_the_rule_also_sees_a_moment_still_waiting_for_its_render(tmp_path, monkeypatch):
    """Both streams are processed in the same cycle: the first pick has no video yet."""
    path = str(tmp_path / "clips.db")
    monkeypatch.setattr(duplicates, "get_connection", make_database(path))
    add_clip(path, 31, 72, 1748.0, 1785.0, STABLE_SAYS, video_status=None)
    found = duplicates.same_moment_on_another_stream("twitch_clips", 77, jason_moment(), (0.3, 0.2))
    assert found is not None and found["clip_id"] == 31 and found["video_id"] is None


def test_different_talk_at_the_same_time_is_a_different_moment(database):
    """Seven real pairs were live at the same time but showed different moments (0% of words match)."""
    assert duplicates.same_moment_on_another_stream("twitch_clips", 77, jason_moment(transcript=OTHER_TALK),
                                                     (0.3, 0.2)) is None


def test_the_same_words_at_another_time_are_left_to_the_other_rules(database):
    """Rule 4 needs the clock times to overlap (a story retold later is not caught by it)."""
    later = jason_moment(start=900.0, end=960.0)
    assert duplicates.same_moment_on_another_stream("twitch_clips", 77, later, (0.3, 0.2)) is None


def test_a_rejected_draft_does_not_block_the_other_stream(tmp_path, monkeypatch):
    """When the owner rejected one version, the other stream's version may still be drafted."""
    path = str(tmp_path / "clips.db")
    monkeypatch.setattr(duplicates, "get_connection", make_database(path))
    add_clip(path, 31, 72, 1748.0, 1785.0, STABLE_SAYS, video_status="failed")
    assert duplicates.same_moment_on_another_stream("twitch_clips", 77, jason_moment(), (0.3, 0.2)) is None


def test_the_same_session_is_never_compared(database):
    """Two moments of one stream are handled by the same-recording and neighbouring-chunk rules."""
    moment = {"start": 1748.0, "end": 1785.0, "transcript": STABLE_SAYS}
    assert duplicates.same_moment_on_another_stream("twitch_clips", 72, moment, (0.3, 0.2)) is None


def test_the_review_page_note_names_the_other_stream(database, tmp_path):
    """same_moment() (used by the review note and the upload check) knows rule 4 too."""
    video = {"video_path": None}
    clip = {"recording_id": 72, "signals_json": json.dumps({"start": 1748.0, "end": 1785.0})}
    other_clip = {"recording_id": 77, "signals_json": json.dumps({"start": 224.0, "end": 285.0})}
    other_path = tmp_path / "jason.mp4"
    words = [{"word": word} for word in JASON_SAYS.split()]
    other_path.with_suffix(".transcript.json").write_text(json.dumps({"words": words}))
    phrases = duplicates.phrases_in(STABLE_SAYS)
    why = duplicates.same_moment(video, clip, {"video_path": str(other_path)}, other_clip, phrases=phrases)
    assert "another stream" in why
    # The same words alone are not enough for rule 4 when the clock times are apart.
    apart = {"recording_id": 77, "signals_json": json.dumps({"start": 900.0, "end": 960.0})}
    assert duplicates.same_moment(video, clip, {"video_path": str(other_path)}, apart, phrases=phrases) == ""
