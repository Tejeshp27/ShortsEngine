# =============================================================
# src/clips/decisions.py — remember every editorial decision
#
# For each clip the system saves (in the clips.decision_json column and
# in a <video>.decision.json file next to the MP4):
#   selection — source, original start/end, category, score and every
#               category score, why it was chosen, ranking profile version,
#               the editor model's reading, the moments it beat;
#   edit      — trimming notes, cuts, final start/end and length;
#   captions  — caption checks and confidence, which voices were kept;
#   framing   — layout of each part, webcam box used, layout check result;
#   titles    — every title idea with its score and problems, final texts;
#   qa        — the quality report and score;
#   output    — file path, render time, AI cost when known.
#
# Each recording's selection (including REJECTED moments and why) is also
# appended to output/clip_decisions/<channel>.jsonl, one JSON line each,
# so the reasoning can be inspected later with any text tool or with
# `python -m src.clips --channel twitch_clips decisions`.
# These records feed the improvement loop in src/clips/feedback.py.
# =============================================================

import json
import time
from pathlib import Path

LOG_FOLDER = Path("output") / "clip_decisions"


def log_event(channel, kind, data):
    """
    Append one decision record to the channel's JSON-lines log.

    Args:
        channel (str): The channel key.
        kind (str): What happened, e.g. "recording_ranked" or "clip_rendered".
        data (dict): The details (must be JSON-friendly).

    Returns:
        str: The log file path.
    """
    LOG_FOLDER.mkdir(parents=True, exist_ok=True)
    path = LOG_FOLDER / f"{channel}.jsonl"
    record = {"time": round(time.time(), 1), "kind": kind}
    record.update(data)
    with open(path, "a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    return str(path)


def save_part(clip_id, part, data):
    """
    Add or replace one section of a clip's decision record in the database.

    Args:
        clip_id (int): The clip.
        part (str): Section name, e.g. "selection", "edit", "qa".
        data (dict): The section's details.

    Returns:
        dict: The clip's whole decision record after the change.
    """
    from src.clips.store import get_clip, update_clip

    clip = get_clip(clip_id)
    record = {}
    if clip is not None:
        try:
            record = json.loads(clip.get("decision_json") or "{}")
        except ValueError:
            record = {}
    record[part] = data
    update_clip(clip_id, decision_json=json.dumps(record, ensure_ascii=False, default=str))
    return record


def write_decision_file(video_path, record):
    """
    Save a clip's decision record next to its video as <video>.decision.json.

    Args:
        video_path (str): The MP4's path.
        record (dict): The whole decision record.

    Returns:
        str: The saved path.
    """
    path = Path(video_path).with_suffix(".decision.json")
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str))
    return str(path)


def selection_record(candidate, recording, profile, rejected_others):
    """
    Build the "selection" section from a ranked candidate.

    Args:
        candidate (dict): A selected candidate (ranking.decide_candidates).
        recording (dict): The recording row (id, streamer, file, source kind).
        profile (dict): The ranking profile used.
        rejected_others (list[dict]): Candidates rejected in the same recording.

    Returns:
        dict: The section.
    """
    review = candidate.get("review") or {}
    others = []
    for other in rejected_others[:8]:
        others.append({"start": other["start"], "end": other["end"], "score": other.get("score"),
                       "reason": other.get("rejected", "")})
    return {"recording_id": recording["id"], "source_kind": recording.get("source_kind", ""),
            "streamer": recording["streamer"], "original_start": candidate["start"],
            "original_end": candidate["end"], "category": candidate.get("category", ""),
            "score": candidate.get("score"), "local_score": candidate.get("local_score"),
            "components": candidate.get("components", {}), "evidence": candidate.get("evidence", {}),
            "reason": candidate.get("reason", ""), "what_happened": review.get("what_happened", ""),
            "why_funny": review.get("why_funny", ""), "who": review.get("who", ""),
            "editor_reviewed": bool(review), "found_by": candidate.get("source", "local"),
            "scout_why": candidate.get("scout_why", ""), "profile_version": profile.get("version", ""),
            "profile_path": profile.get("path", ""), "rejected_in_same_recording": others}


def read_log(channel, limit=200):
    """
    Read the newest records from a channel's decision log.

    Args:
        channel (str): The channel key.
        limit (int): How many of the newest records to return.

    Returns:
        list[dict]: Records, oldest first.
    """
    path = LOG_FOLDER / f"{channel}.jsonl"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    records = []
    for line in lines:
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def clip_value_added(clip):
    """
    List what a clip adds to the raw stream (checked before it may be published).

    YouTube's reused-content rules ask for real changes to someone else's
    video, so every clip records what it adds (production.value_added_list()).
    Clips made before that record existed get their list worked out from
    their saved decisions instead.

    Args:
        clip (dict): A clips row (decision_json, hook_title, pick_reason).

    Returns:
        list[str]: The items, e.g. ["curation: ...", "context line on screen",
                   "word-by-word captions"]; empty when nothing was added.
    """
    record = json.loads(clip.get("decision_json") or "{}")
    recorded = (record.get("output") or {}).get("value_added")
    if recorded:
        return list(recorded)
    added = []
    if clip.get("pick_reason") or record.get("selection"):
        added.append("curation: picked from the stream")
    if clip.get("hook_title") or (record.get("output") or {}).get("hook_text"):
        added.append("context line on screen")
    if (record.get("captions") or {}).get("captioned_words"):
        added.append("word-by-word captions")
    return added


def shown_clip_bounds(clip, edit):
    """
    Work out where the finished video starts and ends, in seconds of the saved footage.

    The clip row keeps the chosen moment, which includes trim room on both sides; the
    render then trims quiet off both ends. The re-cut form shows the finished video's
    own start and end. As in player_time_offset(), the decision log may count from the
    whole recording, so only the amounts trimmed off each end are taken from it.

    Args:
        clip (dict): The clips row.
        edit (dict): The "edit" part of the clip's decision log.

    Returns:
        tuple[float, float]: (start, end) rounded to hundredths of a second. The chosen
        moment itself when the log has no trim record or describes an older moment.

    Example:
        Chosen moment 33.67–68.41 s, render trimmed 5.0 s off each end → (38.67, 63.41).
    """
    start = float(clip.get("start_seconds") or 0)
    end = clip.get("end_seconds")
    if end is None:
        end = clip.get("duration_seconds") or 0
    end = float(end)
    for key in ("chosen_start", "chosen_end", "final_start", "final_end"):
        if edit.get(key) is None:
            return round(start, 2), round(end, 2)
    # A log written for another moment (a re-cut saved but not yet rendered) has a
    # different length; its trim amounts would land in the wrong place.
    logged_length = edit["chosen_end"] - edit["chosen_start"]
    if abs(logged_length - (end - start)) > 0.05:
        return round(start, 2), round(end, 2)
    shown_start = start + max(0.0, edit["final_start"] - edit["chosen_start"])
    shown_end = end - max(0.0, edit["chosen_end"] - edit["final_end"])
    if shown_end <= shown_start:
        return round(start, 2), round(end, 2)
    return round(shown_start, 2), round(shown_end, 2)
