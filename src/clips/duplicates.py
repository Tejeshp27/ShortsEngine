# =============================================================
# src/clips/duplicates.py — never post the same moment twice
#
# The same moment can end up in two different videos: a moment that sits
# in the overlap of two recorded pieces, a clip that was made again after
# a change to the pipeline, or two clips cut around the same joke. Posting
# both looks like spam to viewers and to the platforms ("reused content").
#
# Two videos count as THE SAME MOMENT when any of these is true:
#   1. they come from the same source clip (the same Twitch clip ID);
#   2. they were cut from the same recording and their time ranges
#      overlap by at least half of the shorter one;
#   3. their words are mostly the same: at least 60% of the shorter
#      transcript's three-word phrases also appear in the other one
#      (this catches the same moment in two different recordings).
#
# Where it is used:
#   - scheduler.claim_delivery(): a video is NOT uploaded to a platform
#     when the same moment was already sent or posted there.
#   - the clip review page: a note says "same moment as video N" so the
#     owner approves only one of them.
# Everything is read from the database and the small transcript files
# saved next to each video. Nothing is paid for.
# =============================================================

import json
import os
import re

from src.storage.database import get_connection

# Delivery states that mean "this platform has (or may have) the video".
SENT_STATUSES = ("sending", "succeeded", "uncertain")

DEFAULT_OVERLAP = 0.5
DEFAULT_WORDS = 0.6
# Transcripts shorter than this many three-word phrases are too short to compare by words.
MIN_PHRASES = 8


def moment_range(clip):
    """
    Get where a clip's moment sits in its recording.

    The clip row's own start/end are counted inside the saved excerpt (they
    change when the footage is cut down), so the original position is read
    from the ranking record made when the moment was chosen.

    Args:
        clip (dict): A clips row.

    Returns:
        tuple or None: (recording_id, start, end) in the recording's seconds,
        or None when the clip did not come from a recording or the position
        was not recorded.
    """
    if not clip.get("recording_id"):
        return None
    signals = json.loads(clip.get("signals_json") or "{}")
    start = signals.get("start")
    end = signals.get("end")
    if start is None or end is None or float(end) <= float(start):
        return None
    return clip["recording_id"], float(start), float(end)


def overlap_share(first, second):
    """
    Work out how much two time ranges overlap, as a share of the shorter one.

    Args:
        first (tuple): (start, end) in seconds.
        second (tuple): (start, end) in seconds.

    Returns:
        float: 0.0 (apart) to 1.0 (the shorter range lies inside the other).

    Example:
        overlap_share((10, 40), (30, 70))  # → 0.33 (10 s shared of the 30 s clip)
    """
    shared = min(first[1], second[1]) - max(first[0], second[0])
    shorter = min(first[1] - first[0], second[1] - second[0])
    if shared <= 0 or shorter <= 0:
        return 0.0
    return shared / shorter


def phrases_in(text):
    """
    Split a transcript into its three-word phrases.

    Args:
        text (str): What was said.

    Returns:
        set[str]: Every run of three words in a row, lower case, no punctuation.

    Example:
        phrases_in("I hate fat people bro")
        # → {"i hate fat", "hate fat people", "fat people bro"}
    """
    words = re.findall(r"[a-z0-9']+", str(text).lower())
    phrases = set()
    for index in range(len(words) - 2):
        phrases.add(" ".join(words[index:index + 3]))
    return phrases


def transcript_phrases(video_path):
    """
    Read a finished clip's three-word phrases from the transcript saved beside it.

    Args:
        video_path (str or None): The finished MP4 (its .transcript.json is kept
            even after the MP4 itself is cleaned up).

    Returns:
        set[str]: The phrases (empty when there is no transcript).
    """
    if not video_path:
        return set()
    path = os.path.splitext(video_path)[0] + ".transcript.json"
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (ValueError, OSError):
        return set()
    spoken = []
    for word in data.get("words", []):
        # A bleeped word is shown masked; compare what was really said.
        spoken.append(str(word.get("original") or word.get("word") or ""))
    return phrases_in(" ".join(spoken))


def words_share(first, second):
    """
    Work out how much two transcripts share, as a share of the shorter one.

    Args:
        first (set[str]): Phrases of one clip.
        second (set[str]): Phrases of the other.

    Returns:
        float: 0.0 to 1.0; 0.0 when either transcript is too short to judge.
    """
    if len(first) < MIN_PHRASES or len(second) < MIN_PHRASES:
        return 0.0
    return len(first & second) / min(len(first), len(second))


def same_moment(video, clip, other_video, other_clip, overlap=DEFAULT_OVERLAP, words=DEFAULT_WORDS, phrases=None):
    """
    Decide whether two clip videos show the same moment.

    Args:
        video, clip (dict): One video and its clips row.
        other_video, other_clip (dict): The other video and its clips row.
        overlap (float): Rule 2's limit (share of the shorter clip's time).
        words (float): Rule 3's limit (share of matching three-word phrases).
        phrases (set or None): The first video's phrases when already read.

    Returns:
        str: Why they are the same moment ("" when they are not).
    """
    source = clip.get("source_clip_id") or clip.get("external_id")
    other_source = other_clip.get("source_clip_id") or other_clip.get("external_id")
    # Recorded chunks get made-up IDs per clip, so only real source clips count for rule 1.
    if source and other_source and source == other_source and not clip.get("recording_id"):
        return "the same source clip"
    first = moment_range(clip)
    second = moment_range(other_clip)
    if first and second and first[0] == second[0]:
        share = overlap_share(first[1:], second[1:])
        if share >= overlap:
            return f"the same part of the same recording ({share:.0%} overlap)"
    if phrases is None:
        phrases = transcript_phrases(video.get("video_path"))
    share = words_share(phrases, transcript_phrases(other_video.get("video_path")))
    if share >= words:
        return f"the same words ({share:.0%} of the phrases match)"
    return ""


def duplicate_limits(channel):
    """
    Read a channel's duplicate limits from its YAML (`supply:` section).

    Args:
        channel (str): The clips channel.

    Returns:
        tuple: (overlap, words); the defaults when the settings cannot be read.
    """
    try:
        from src.clips.settings import load_clip_settings
        from src.dashboard.settings import channel_config
        supply = load_clip_settings(channel_config(channel)).supply
        return supply.duplicate_overlap, supply.duplicate_words
    except ValueError:
        return DEFAULT_OVERLAP, DEFAULT_WORDS


def other_clip_videos(connection, video, where_sql, values):
    """
    Load other clip videos of the same channel that match a condition.

    Args:
        connection: An open SQLite connection.
        video (dict): The video being checked (left out of the result).
        where_sql (str): Extra SQL condition on the videos table alias "v" (fixed text from this file).
        values (tuple): Values for that condition.

    Returns:
        list[tuple]: (video dict, clip dict) pairs, newest first.
    """
    rows = connection.execute(f"""SELECT v.id AS v_id FROM videos v JOIN clips c ON c.video_id = v.id
        WHERE v.channel=? AND v.id != ? AND {where_sql} ORDER BY v.id DESC""",
                              (video["channel"], video["id"]) + tuple(values)).fetchall()
    pairs = []
    for row in rows:
        other_video = connection.execute("SELECT * FROM videos WHERE id=?", (row["v_id"],)).fetchone()
        other_clip = connection.execute("SELECT * FROM clips WHERE video_id=?", (row["v_id"],)).fetchone()
        pairs.append((dict(other_video), dict(other_clip)))
    return pairs


def find_posted_duplicate(video_id, platform):
    """
    Look for an earlier video of the same moment that this platform already has.

    Args:
        video_id (int): The video about to be uploaded.
        platform (str): "youtube", "tiktok"...

    Returns:
        dict or None: {"video_id", "title", "why"} of the earlier video, or None
        when this moment is new to the platform (or the video is not a clip).
    """
    connection = get_connection()
    try:
        video = connection.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        clip = connection.execute("SELECT * FROM clips WHERE video_id=?", (video_id,)).fetchone()
        if video is None or clip is None:
            return None
        video = dict(video)
        clip = dict(clip)
        marks = ",".join("?" for _ in SENT_STATUSES)
        sent = other_clip_videos(connection, video, f"""(
            EXISTS (SELECT 1 FROM publishing_deliveries d WHERE d.video_id = v.id AND d.platform = ?
                    AND d.status IN ({marks}))
            OR EXISTS (SELECT 1 FROM platform_posts p WHERE p.video_id = v.id AND p.platform = ?))""",
                                 (platform,) + SENT_STATUSES + (platform,))
    finally:
        connection.close()
    overlap, words = duplicate_limits(video["channel"])
    phrases = transcript_phrases(video.get("video_path"))
    for other_video, other_clip in sent:
        why = same_moment(video, clip, other_video, other_clip, overlap, words, phrases)
        if why:
            return {"video_id": other_video["id"], "title": other_video["story_title"], "why": why}
    return None


def similar_videos(video_id, limit=3):
    """
    List other live videos of the same moment, for the note on the review page.

    Args:
        video_id (int): The video on the page.
        limit (int): At most this many are returned.

    Returns:
        list[dict]: {"video_id", "title", "status", "why"} for videos that are
                    waiting, approved or posted (rejected ones do not matter).
    """
    connection = get_connection()
    try:
        video = connection.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        clip = connection.execute("SELECT * FROM clips WHERE video_id=?", (video_id,)).fetchone()
        if video is None or clip is None:
            return []
        video = dict(video)
        clip = dict(clip)
        others = other_clip_videos(connection, video, "v.status IN ('drafted', 'approved', 'posted')", ())
    finally:
        connection.close()
    overlap, words = duplicate_limits(video["channel"])
    phrases = transcript_phrases(video.get("video_path"))
    found = []
    for other_video, other_clip in others:
        why = same_moment(video, clip, other_video, other_clip, overlap, words, phrases)
        if why:
            found.append({"video_id": other_video["id"], "title": other_video["story_title"],
                          "status": other_video["status"], "why": why})
            if len(found) >= limit:
                break
    return found
