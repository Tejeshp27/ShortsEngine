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
#      (this catches the same moment in two different recordings);
#   4. they come from two different live streams that were on at the same
#      clock time (two streamers playing together), their times overlap by
#      at least 30% and at least 20% of the phrases match. Each stream
#      hears the other person through a microphone, so fewer words match
#      than in rule 3 (real pairs: 29-64%; different moments: 0%).
#
# Where it is used:
#   - scheduler.claim_delivery(): a video is NOT uploaded to a platform
#     when the same moment was already sent or posted there.
#   - the clip review page: a note says "same moment as video N" so the
#     owner approves only one of them.
#   - recordings.make_clips_from_recording(): a moment that another
#     streamer's waiting, approved or posted clip already shows (rule 4)
#     is not made into a second draft.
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
DEFAULT_SAME_TIME_OVERLAP = 0.3
DEFAULT_SAME_TIME_WORDS = 0.2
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
    if "_moment" in clip:
        return clip["_moment"]
    if not clip.get("recording_id"):
        return None
    signals = json.loads(clip.get("signals_json") or "{}")
    start = signals.get("start")
    end = signals.get("end")
    if start is None or end is None or float(end) <= float(start):
        return None
    return clip["recording_id"], float(start), float(end)


def clock_range(clip):
    """
    Get the real clock time (seconds since 1970) when a live clip's moment happened.

    Only clips cut from a live recording have one: the recording session's
    start time plus where the chunk and the moment sit in the stream.

    Args:
        clip (dict): A clips row.

    Returns:
        tuple or None: (session_id, start, end), or None for other clips.
    """
    if "_clock" in clip:
        # Already worked out by same_moment_groups() (it checks a whole queue at once).
        return clip["_clock"]
    if not clip.get("recording_id"):
        return None
    moment = moment_range(clip)
    if moment is None:
        return None
    connection = get_connection()
    try:
        row = connection.execute("""SELECT k.session_id, k.stream_start, s.started_at FROM live_chunks k
            JOIN live_sessions s ON s.id = k.session_id WHERE k.recording_id=?""",
                                 (clip["recording_id"],)).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    # The capture starts when the session starts, so stream time 0 = started_at.
    offset = float(row["started_at"]) + float(row["stream_start"])
    return row["session_id"], offset + moment[1], offset + moment[2]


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


def same_moment(video, clip, other_video, other_clip, overlap=DEFAULT_OVERLAP, words=DEFAULT_WORDS, phrases=None,
                same_time=(DEFAULT_SAME_TIME_OVERLAP, DEFAULT_SAME_TIME_WORDS)):
    """
    Decide whether two clip videos show the same moment.

    Args:
        video, clip (dict): One video and its clips row.
        other_video, other_clip (dict): The other video and its clips row.
        overlap (float): Rule 2's limit (share of the shorter clip's time).
        words (float): Rule 3's limit (share of matching three-word phrases).
        phrases (set or None): The first video's phrases when already read.
        same_time (tuple): Rule 4's limits: (share of clock time, share of phrases).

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
        phrases = video.get("_phrases")
    if phrases is None:
        phrases = transcript_phrases(video.get("video_path"))
    # "_phrases" is filled in by same_moment_groups(), which reads each transcript once.
    other_phrases = other_video.get("_phrases")
    if other_phrases is None:
        other_phrases = transcript_phrases(other_video.get("video_path"))
    share = words_share(phrases, other_phrases)
    if share >= words:
        return f"the same words ({share:.0%} of the phrases match)"
    if share >= same_time[1] and same_clock_time(clip, other_clip, same_time[0]):
        return f"the same moment on another stream ({share:.0%} of the phrases match)"
    return ""


def same_clock_time(clip, other_clip, limit):
    """
    Check whether two live clips from different streams happened at the same time.

    Args:
        clip, other_clip (dict): The two clips rows.
        limit (float): The smallest shared share (0-1) of the shorter clip's time.

    Returns:
        bool: True when both are live clips from different sessions that overlap enough.
    """
    first = clock_range(clip)
    second = clock_range(other_clip)
    if first is None or second is None or first[0] == second[0]:
        return False
    return overlap_share(first[1:], second[1:]) >= limit


def duplicate_limits(channel):
    """
    Read a channel's duplicate limits from its YAML (`supply:` section).

    Args:
        channel (str): The clips channel.

    Returns:
        tuple: (overlap, words, same_time) where same_time is (overlap, words)
        for rule 4; the defaults when the settings cannot be read.
    """
    try:
        from src.clips.settings import load_clip_settings
        from src.dashboard.settings import channel_config
        supply = load_clip_settings(channel_config(channel)).supply
        same_time = (supply.duplicate_same_time_overlap, supply.duplicate_same_time_words)
        return supply.duplicate_overlap, supply.duplicate_words, same_time
    except ValueError:
        return DEFAULT_OVERLAP, DEFAULT_WORDS, (DEFAULT_SAME_TIME_OVERLAP, DEFAULT_SAME_TIME_WORDS)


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
    ids = []
    for row in rows:
        ids.append(row["v_id"])
    return clip_videos_by_id(connection, ids)


def clip_videos_by_id(connection, video_ids):
    """
    Load videos and their clips rows, two queries in all (not two per video).

    Args:
        connection: An open SQLite connection.
        video_ids (list[int]): The videos to load, in the order wanted.

    Returns:
        list[tuple]: (video dict, clip dict) pairs in the same order.
    """
    if not video_ids:
        return []
    marks = ",".join("?" for _ in video_ids)
    videos = {}
    for row in connection.execute(f"SELECT * FROM videos WHERE id IN ({marks})", tuple(video_ids)).fetchall():
        videos[row["id"]] = dict(row)
    clips = {}
    for row in connection.execute(f"SELECT * FROM clips WHERE video_id IN ({marks})", tuple(video_ids)).fetchall():
        clips[row["video_id"]] = dict(row)
    pairs = []
    for video_id in video_ids:
        if video_id in videos and video_id in clips:
            pairs.append((videos[video_id], clips[video_id]))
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
    overlap, words, same_time = duplicate_limits(video["channel"])
    phrases = transcript_phrases(video.get("video_path"))
    for other_video, other_clip in sent:
        why = same_moment(video, clip, other_video, other_clip, overlap, words, phrases, same_time)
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
    overlap, words, same_time = duplicate_limits(video["channel"])
    phrases = transcript_phrases(video.get("video_path"))
    found = []
    for other_video, other_clip in others:
        why = same_moment(video, clip, other_video, other_clip, overlap, words, phrases, same_time)
        if why:
            found.append({"video_id": other_video["id"], "title": other_video["story_title"],
                          "status": other_video["status"], "why": why})
            if len(found) >= limit:
                break
    return found


def same_moment_on_another_stream(channel, recording_id, candidate, limits=None):
    """
    Check whether another streamer's clip already shows a new moment (rule 4).

    Streamers who play together are recorded on their own streams, so one
    funny moment can be chosen twice: once from each stream. This is checked
    before a draft is made, so the second copy is never rendered.

    Args:
        channel (str): The clips channel.
        recording_id (int): The live recording the new moment comes from.
        candidate (dict): The chosen moment: "start", "end" (seconds into the
            recording) and "transcript" (its words).
        limits (tuple or None): Rule 4's (share of clock time, share of phrases);
            None reads them from the channel YAML.

    Returns:
        dict or None: {"video_id", "clip_id", "why"} of the other streamer's clip
        (video_id is None while it waits for its render), or None.
    """
    if limits is None:
        limits = duplicate_limits(channel)[2]
    new_clip = {"recording_id": recording_id,
                "signals_json": json.dumps({"start": candidate["start"], "end": candidate["end"]})}
    new_time = clock_range(new_clip)
    if new_time is None:
        return None
    phrases = phrases_in(candidate.get("transcript", ""))
    connection = get_connection()
    try:
        # Clips from other sessions that are a draft, approved or posted (rejected ones do not
        # matter), or that were just chosen and are still waiting for their render.
        rows = connection.execute("""SELECT c.id AS clip_id, c.recording_id, c.signals_json, v.id AS video_id
            FROM clips c LEFT JOIN videos v ON v.id = c.video_id
            JOIN live_chunks k ON k.recording_id = c.recording_id
            WHERE c.channel=? AND k.session_id != ?
            AND (v.status IN ('drafted', 'approved', 'posted') OR (c.video_id IS NULL AND c.status = 'picked'))""",
                                  (channel, new_time[0])).fetchall()
    finally:
        connection.close()
    for row in rows:
        other_time = clock_range(dict(row))
        if other_time is None or overlap_share(new_time[1:], other_time[1:]) < limits[0]:
            continue
        # The words the other moment's own ranking saved (kept even after its files are cleaned up).
        other_words = json.loads(row["signals_json"] or "{}").get("transcript", "")
        share = words_share(phrases, phrases_in(other_words))
        if share >= limits[1]:
            return {"video_id": row["video_id"], "clip_id": row["clip_id"],
                    "why": f"the same moment on another stream ({share:.0%} of the phrases match)"}
    return None


def same_moment_groups(channel, video_ids):
    """
    Find, for each video of a review queue, the other live videos of the same moment.

    The same rules as similar_videos(), but every transcript and clock time is
    read once for the whole queue (checking ~50 clips
    one by one took 12 seconds).

    Args:
        channel (str): The clips channel.
        video_ids (list[int]): The videos to check (usually the waiting ones).

    Returns:
        dict: {video_id: [{"video_id", "title", "status", "why"}, ...]} for the
              videos that share their moment with another waiting, approved or
              posted video; videos without one are left out.
    """
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT v.id FROM videos v JOIN clips c ON c.video_id = v.id
            WHERE v.channel=? AND v.status IN ('drafted', 'approved', 'posted') ORDER BY v.id DESC""",
                                  (channel,)).fetchall()
        live_ids = []
        for row in rows:
            live_ids.append(row["id"])
        pairs = clip_videos_by_id(connection, live_ids)
    finally:
        connection.close()
    overlap, words, same_time = duplicate_limits(channel)
    for video, clip in pairs:
        video["_phrases"] = transcript_phrases(video.get("video_path"))
        clip["_moment"] = moment_range(clip)
        clip["_clock"] = clock_range(clip)
    wanted = set(video_ids)
    groups = {}
    for video, clip in pairs:
        if video["id"] not in wanted:
            continue
        found = []
        for other_video, other_clip in pairs:
            if other_video["id"] == video["id"]:
                continue
            why = same_moment(video, clip, other_video, other_clip, overlap, words, None, same_time)
            if why:
                found.append({"video_id": other_video["id"], "title": other_video["story_title"],
                              "status": other_video["status"], "why": why})
        if found:
            groups[video["id"]] = found
    return groups
