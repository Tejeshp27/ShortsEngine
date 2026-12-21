# =============================================================
# src/clips/improve.py — find and check fixes for the biggest reject reasons (Phase 10.2)
#
# docs/AUTOPILOT_PLAN.md step 10.2: take the top reject reasons from the
# owner's reviews, show real examples of each (contact sheet + transcript),
# say which pipeline stage caused them, and measure how many old rejections
# the current pipeline would have prevented.
#
#   reasons  (free)  writes output/autopilot/reasons_<date>.md: the top 3
#            reasons (not "unknown"), 3 rejected clips each, the stage and
#            where in the code a fix would go. Fixes need the owner's OK.
#   replay   (paid, ~1-2 cents per recording, cached) runs TODAY's editor
#            and thresholds on the exact moments the owner decided on, and
#            counts how many rejected ones it would now filter out (caught)
#            and how many approved ones it would wrongly drop. The owner's
#            verdicts are NOT shown to the editor here (they would give the
#            answers away).
#
# Run: python -m src.clips.improve reasons
#      python -m src.clips.improve replay
# =============================================================

import argparse
import json
from datetime import date
from pathlib import Path

from src.clips import reviews
from src.storage.database import get_connection

# Where the reports are written.
REPORT_FOLDER = Path("output") / "autopilot"

# For each pipeline stage: where a fix would go (shown in the reasons report).
STAGE_FIXES = {
    "selection": "moment choice: the editor prompt (src/clips/editor.py), the scout (scout.py) and the ranking "
                 "profile thresholds (config/clip_ranking/v4.yaml)",
    "editing": "start/end and length: ranking.apply_boundaries and trimming.py; hook text: titles.py and the "
               "editor prompt",
    "captions": "caption words and timing: caption_check.py, transcribe.py, speaker_filter.py",
    "layout": "framing: facecam.py (boxes), clip_layout.py (layouts), layout_check.py (an automatic check)",
    "audio": "sound: clip_audio.py (clean-up, loudness, bleeps)",
    "other": "read the owner's notes",
}

# decide_candidates() also drops moments for reasons that are not about quality.
NOT_QUALITY = ("Overlaps a better moment", "Recording already has its maximum number of clips")


def clip_for_video(video_id):
    """
    Read a video row and its clip row.

    Args:
        video_id (int): The video.

    Returns:
        tuple: (video dict or None, clip dict or None).
    """
    connection = get_connection()
    try:
        video = connection.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        clip = connection.execute("SELECT * FROM clips WHERE video_id=?", (video_id,)).fetchone()
    finally:
        connection.close()
    return (dict(video) if video else None), (dict(clip) if clip else None)


# Words of each recording already read in this run (reading every transcript
# file again for each clip made the judge test take minutes).
WORDS_READ = {}


def recording_words(recording_id):
    """
    Return a recording's cached Whisper words, or [] when they are gone.

    Args:
        recording_id (int or None): The recording.

    Returns:
        list[dict]: Timed words ({"word", "start", "end"}).
    """
    from src.clips import moment_benchmark

    if recording_id is None:
        return []
    if not WORDS_READ:
        for recording in moment_benchmark.live_recordings():
            WORDS_READ[recording["id"]] = recording["words"]
        WORDS_READ.setdefault(None, [])   # marks "already read" even when nothing is cached
    return WORDS_READ.get(recording_id, [])


def clip_transcript(video, clip, words=None):
    """
    Return the words spoken in a clip, for reading next to its contact sheet.

    Uses the transcript saved next to the video when it still exists, otherwise
    the recording's cached transcript between the clip's start and end.

    Args:
        video (dict): The videos row.
        clip (dict or None): The clips row.
        words (list or None): The recording's words, when already loaded.

    Returns:
        str: The transcript ("" when nothing is left).
    """
    path = None
    if video.get("video_path"):
        path = Path(video["video_path"]).with_suffix(".transcript.json")
    if path is not None and path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        spoken = []
        for word in saved.get("words", saved if isinstance(saved, list) else []):
            spoken.append(str(word.get("word", "")).strip())
        return " ".join(spoken).strip()
    if not clip or clip.get("start_seconds") is None:
        return ""
    if words is None:
        words = recording_words(clip.get("recording_id"))
    spoken = []
    for word in words:
        if clip["start_seconds"] <= word["start"] <= clip["end_seconds"]:
            spoken.append(word["word"].strip())
    return " ".join(spoken).strip()


def contact_sheet(video):
    """
    Return the path of a video's layout contact sheet, or "" when it was never made or was deleted.

    Args:
        video (dict): The videos row.

    Returns:
        str: The PNG path.
    """
    if not video.get("video_path"):
        return ""
    path = Path(video["video_path"]).with_suffix(".layout.png")
    return str(path) if path.exists() else ""


def reason_examples(channel, code, since=None, limit=3):
    """
    Pick up to `limit` rejected clips with a reason, newest first, with what is needed to judge them.

    Args:
        channel (str): The clips channel.
        code (str): The reason code.
        since (str or None): Only decisions from this date.
        limit (int): How many examples.

    Returns:
        list[dict]: {"video_id", "title", "note", "reasons", "sheet", "transcript"}.
    """
    examples = []
    for decision in reversed(reviews.latest_decisions(channel, since)):
        if decision["decision"] != "rejected" or code not in decision["reasons"]:
            continue
        video, clip = clip_for_video(decision["video_id"])
        if video is None:
            continue
        examples.append({"video_id": decision["video_id"], "title": decision["title"], "note": decision["note"],
                         "reasons": decision["reasons"], "sheet": contact_sheet(video),
                         "transcript": clip_transcript(video, clip)[:1200]})
        if len(examples) >= limit:
            break
    return examples


def reasons_report(channel, since=None, top=3):
    """
    Write the top reject reasons with examples, the stage behind each and where a fix would go.

    Args:
        channel (str): The clips channel.
        since (str or None): Only decisions from this date.
        top (int): How many reasons.

    Returns:
        tuple: (report text in Markdown, list of the reason codes covered).
    """
    decisions = reviews.latest_decisions(channel, since)
    ranking = reviews.reason_ranking(decisions)
    known = []
    for reason in ranking:
        if reason["code"] != "unknown":
            known.append(reason)
    lines = [f"# Top reject reasons — {channel} ({date.today().isoformat()})", ""]
    numbers = reviews.acceptance_numbers(decisions)
    lines.append(f"{numbers['reviewed']} clips reviewed{' since ' + since if since else ''}: "
                 f"{numbers['accepted']} accepted, {numbers['with_edits']} with edits, {numbers['rejected']} rejected.")
    if not known:
        lines += ["", "No reject reasons recorded yet (old decisions are 'unknown'). Review clips with the "
                      "reason checkboxes; this report fills in from those decisions."]
        return "\n".join(lines) + "\n", []
    covered = []
    for reason in known[:top]:
        covered.append(reason["code"])
        lines += ["", f"## {reason['label']} — {reason['count']} rejected clips ({reason['share']:.0%})",
                  f"Stage: **{reason['stage']}**. Where a fix goes: {STAGE_FIXES.get(reason['stage'], '')}.", ""]
        for example in reason_examples(channel, reason["code"], since):
            lines.append(f"- Video {example['video_id']}: {example['title']} (reasons: {', '.join(example['reasons'])})")
            if example["note"]:
                lines.append(f"  - Owner's note: {example['note']}")
            lines.append(f"  - Contact sheet: {example['sheet'] or 'not available'}")
            lines.append(f"  - Transcript: {example['transcript'] or '(not available)'}")
    return "\n".join(lines) + "\n", covered


def window_candidate(start, end, words, media, sounds, engagement, profile, duration):
    """
    Turn one decided moment into a shortlist candidate the editor can review.

    Args:
        start (float): Moment start (recording seconds).
        end (float): Moment end.
        words, media, sounds, engagement: The recording's cached evidence.
        profile (dict): The ranking profile.
        duration (float): Recording length.

    Returns:
        dict or None: The candidate (None when the window has no speech).
    """
    from src.clips.ranking import add_scout_candidates

    window = {"start": start, "end": end, "why": "moment under review"}
    _, added = add_scout_candidates([], [window], words, media, sounds, engagement, profile, duration)
    return added[0] if added else None


def separate_overlaps(items):
    """
    Split decided moments into groups where no two moments overlap.

    Re-cuts of the same moment overlap; shown together, the editor rejects
    the second one as a duplicate, so each group goes to its own editor call.

    Args:
        items (list[tuple]): (decision, clip) pairs; clips have start_seconds/end_seconds.

    Returns:
        list[list[tuple]]: Groups of pairs, in the original order.
    """
    groups = []
    for item in items:
        clip = item[1]
        placed = False
        for group in groups:
            clash = False
            for other in group:
                if clip["start_seconds"] < other[1]["end_seconds"] and other[1]["start_seconds"] < clip["end_seconds"]:
                    clash = True
                    break
            if not clash:
                group.append(item)
                placed = True
                break
        if not placed:
            groups.append([item])
    return groups


def replay(channel, config, since=None, max_calls=200):
    """
    Run today's editor and thresholds on the moments the owner already decided on.

    Args:
        channel (str): The clips channel.
        config (dict): The channel YAML (current models, prompt settings and profile).
        since (str or None): Only decisions from this date.
        max_calls (int): Spending guard (one editor call per recording).

    Returns:
        dict: {"rejected": n, "caught": n, "approved": n, "dropped": n, "skipped": n,
               "cost": dollars, "calls": n, "details": [...]}.
    """
    from src.clips import moment_benchmark
    from src.clips.editor import review_candidates
    from src.clips.model_benchmark import display_names
    from src.clips.ranking import decide_candidates, load_profile
    from src.clips.settings import load_clip_settings
    from src.generation.llm import LLMClient
    from src.storage.finance import CostTracker

    settings = load_clip_settings(config)
    profile = load_profile(settings.ranking.profile)
    names = display_names(config)
    recordings = {}
    for recording in moment_benchmark.live_recordings():
        recordings[recording["id"]] = recording
    by_recording = {}
    skipped = 0
    for decision in reviews.latest_decisions(channel, since):
        video, clip = clip_for_video(decision["video_id"])
        if not clip or clip.get("recording_id") not in recordings or clip.get("start_seconds") is None:
            skipped += 1
            continue
        by_recording.setdefault(clip["recording_id"], []).append((decision, clip))
    llm = LLMClient(cost_tracker=CostTracker(channel), max_calls=max_calls)
    result = {"rejected": 0, "caught": 0, "approved": 0, "dropped": 0, "skipped": skipped, "details": []}
    batches = []
    for recording_id, items in by_recording.items():
        for group in separate_overlaps(items):
            batches.append((recording_id, group))
    for recording_id, items in batches:
        recording = recordings[recording_id]
        media = moment_benchmark.cached_media(recording)
        sounds = moment_benchmark.cached_sounds(recording)
        engagement = json.loads(recording.get("engagement_json") or "[]")
        candidates = []
        kept_items = []
        for decision, clip in items:
            candidate = window_candidate(clip["start_seconds"], clip["end_seconds"], recording["words"], media,
                                         sounds, engagement, profile, recording["duration"])
            if candidate is None:
                result["skipped"] += 1
                continue
            candidates.append(candidate)
            kept_items.append(decision)
        if not candidates:
            continue
        name = names.get(recording["streamer"], recording["streamer"])
        # taste="" on purpose: the owner's verdicts on these very clips would give the answers away.
        found = review_candidates(candidates, recording["words"], sounds, engagement, recording["duration"], name,
                                  config, settings, llm, taste="", volume=media.get("volume_db", []))
        decide_candidates(candidates, found, recording["words"], recording["duration"], settings, profile)
        for decision, candidate in zip(kept_items, candidates):
            reason = candidate.get("rejected", "")
            filtered = bool(reason) and not reason.startswith(NOT_QUALITY)
            owner_rejected = decision["decision"] == "rejected"
            if owner_rejected:
                result["rejected"] += 1
                result["caught"] += int(filtered)
            else:
                result["approved"] += 1
                result["dropped"] += int(filtered)
            result["details"].append({"video_id": decision["video_id"], "owner": decision["decision"],
                                      "pipeline_now": "filtered" if filtered else "kept", "why": reason[:200],
                                      "score": candidate.get("score"), "title": decision["title"][:80]})
    result["cost"] = round(llm.total_cost, 3)
    result["calls"] = llm.calls_made
    llm.write_cost_log(channel, "autopilot replay of decided clips")
    return result


def write_report(name, text):
    """
    Save a report under output/autopilot/ and return its path.

    Args:
        name (str): File name.
        text (str): Contents.

    Returns:
        Path: Where it was saved.
    """
    REPORT_FOLDER.mkdir(parents=True, exist_ok=True)
    path = REPORT_FOLDER / name
    path.write_text(text, encoding="utf-8")
    return path


def main(arguments=None):
    """
    Command line: the reasons report or the replay.

    Args:
        arguments (list[str] or None): Command-line words.

    Returns:
        int: 0.
    """
    from dotenv import load_dotenv

    from src.dashboard.settings import channel_config
    from src.storage.database import create_tables

    parser = argparse.ArgumentParser(description="Phase 10.2: top reject reasons and replaying old decisions.")
    parser.add_argument("command", choices=["reasons", "replay"])
    parser.add_argument("--channel", default="twitch_clips")
    parser.add_argument("--since", help="Only decisions from this date (YYYY-MM-DD).")
    options = parser.parse_args(arguments)
    load_dotenv()
    create_tables()
    today = date.today().isoformat()
    if options.command == "reasons":
        text, _ = reasons_report(options.channel, options.since)
        print(text)
        print(f"Saved: {write_report(f'reasons_{today}.md', text)}")
        return 0
    result = replay(options.channel, channel_config(options.channel), options.since)
    print(f"Owner rejected {result['rejected']}: today's pipeline would filter out {result['caught']}.")
    print(f"Owner approved {result['approved']}: today's pipeline would wrongly drop {result['dropped']}.")
    print(f"Not replayable (transcript gone): {result['skipped']}. Cost ${result['cost']} ({result['calls']} calls).")
    path = write_report(f"replay_{today}.json", json.dumps(result, indent=1))
    print(f"Details: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
