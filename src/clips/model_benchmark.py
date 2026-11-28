# =============================================================
# src/clips/model_benchmark.py — which AI model finds the moments
#                                real audiences proved were good?
#
# The owner asked (2026-11-27) to use whichever model gives the best
# results, Fable and Opus included. This compares models on the
# scout's job (src/clips/scout.py: skim a whole 30-minute recording
# and nominate the moments worth clipping), the step that decides what
# the editor can ever see.
#
# Ground truth: TikTok posts of moments from OUR recordings (collected
# read-only, cache/tiktok_moment_watch.jsonl), matched to our Whisper
# transcripts by src/clips/moment_benchmark.py. A model "finds" a proven
# moment when one of its nominated windows overlaps it by 8+ seconds.
#
# Run:  python -m src.clips.model_benchmark --tiktok cache/tiktok_moment_watch.jsonl \
#           --model claude-sonnet-5-5:low --model claude-fable-5-2:low
# Each model costs real API money (printed at the end); answers are
# cached in cache/llm/, so re-running the same model is free.
# =============================================================

import argparse
import copy
import json
from pathlib import Path

import yaml

from src.clips import moment_benchmark
from src.clips.scout import scout_moments

CHANNEL_FILE = Path("channels") / "twitch_clips.yaml"
MOMENTS_ASKED = 6


def model_settings(text):
    """
    Read a "model:effort" option, e.g. "claude-fable-5-2:low".

    Args:
        text (str): The option.

    Returns:
        tuple: (model, effort or None).
    """
    if ":" in text:
        model, effort = text.split(":", 1)
        return model, effort or None
    return text, None


def display_names(config):
    """
    Map each streamer's login to the name used in prompts.

    Args:
        config (dict): Channel YAML.

    Returns:
        dict: login → display name.
    """
    from src.clips.settings import display_name_for, load_clip_settings

    names = {}
    for streamer in load_clip_settings(config).streamers:
        names[streamer.username] = display_name_for(streamer)
    return names


def found_moments(moments, windows):
    """
    Count the proven moments that a model's nominated windows cover.

    Args:
        moments (list[dict]): Proven moments in one recording ({"start", "end", "views"}).
        windows (list[dict]): The model's nominations ({"start", "end"}).

    Returns:
        list[dict]: The proven moments that were found.

    Example:
        moment 100-130 s and a nomination 110-150 s share 20 s → found.
    """
    found = []
    for moment in moments:
        for window in windows:
            if moment_benchmark.overlap_seconds(moment, window) >= moment_benchmark.MIN_OVERLAP_SECONDS:
                found.append(moment)
                break
    return found


def run_model(model, effort, recordings, moments_by_recording, config, names):
    """
    Run the scout with one model on every recording that has proven moments.

    Args:
        model (str): Model ID.
        effort (str or None): Effort level.
        recordings (list[dict]): From moment_benchmark.live_recordings().
        moments_by_recording (dict): recording id → proven moments.
        config (dict): Channel YAML (copied and changed to use this model).
        names (dict): login → display name.

    Returns:
        dict: {"model", "effort", "found", "total", "found_views", "total_views", "cost", "calls"}.
    """
    from src.generation.llm import LLMClient

    settings = copy.deepcopy(config)
    settings.setdefault("models", {})["clip_scout"] = model
    settings.setdefault("llm", {})["clip_scout_effort"] = effort
    llm = LLMClient(max_calls=200)
    found = 0
    total = 0
    found_views = 0
    total_views = 0
    for recording in recordings:
        moments = moments_by_recording.get(recording["id"], [])
        if not moments:
            continue
        engagement = json.loads(recording.get("engagement_json") or "[]")
        name = names.get(recording["streamer"], recording["streamer"])
        windows = scout_moments(recording["words"], engagement, recording["duration"], name, settings, llm,
                                count=MOMENTS_ASKED)
        hits = found_moments(moments, windows)
        found += len(hits)
        total += len(moments)
        for moment in hits:
            found_views += moment["views"]
        for moment in moments:
            total_views += moment["views"]
    return {"model": model, "effort": effort, "found": found, "total": total, "found_views": found_views,
            "total_views": total_views, "cost": round(llm.total_cost, 3), "calls": llm.calls_made}


def shortlist_for(recording, config, settings, profile, name, llm):
    """
    Build the shortlist the live pipeline would give the editor for one recording.

    Local ranking proposes moments and the scout (the channel's scout model;
    its answers are cached) adds its picks — as in recordings.rank_moments(),
    without the face reading, which needs the deleted video file.

    Args:
        recording (dict): From moment_benchmark.live_recordings() (with "words").
        config (dict): Channel YAML.
        settings (ClipChannelSettings): Checked settings.
        profile (dict): Ranking profile.
        name (str): Streamer display name.
        llm (LLMClient): For the scout call.

    Returns:
        tuple: (shortlist, media, sounds, engagement).
    """
    from src.clips.ranking import add_scout_candidates, propose_candidates

    words = recording["words"]
    duration = recording["duration"]
    media = moment_benchmark.cached_media(recording)
    sounds = moment_benchmark.cached_sounds(recording)
    engagement = json.loads(recording.get("engagement_json") or "[]")
    scouted = scout_moments(words, engagement, duration, name, config, llm, count=settings.ranking.scout_moments)
    keep = settings.ranking.shortlist_size
    if scouted:
        keep = settings.ranking.local_moments_with_scout
    shortlist = propose_candidates(duration, words, media, sounds, engagement, settings, profile, pool_size=keep)
    if scouted:
        shortlist, _ = add_scout_candidates(shortlist, scouted, words, media, sounds, engagement, profile, duration)
    return shortlist, media, sounds, engagement


def run_editor(model, effort, recordings, moments_by_recording, config, names):
    """
    Run the editor with one model on the same shortlists; count the proven moments it keeps.

    Args:
        model (str): Model ID.
        effort (str or None): Effort level.
        recordings (list[dict]): Recordings with words.
        moments_by_recording (dict): recording id → proven moments.
        config (dict): Channel YAML.
        names (dict): login → display name.

    Returns:
        dict: {"model", "effort", "in_shortlist", "kept", "finals", "kept_views", "cost", "calls"}.
    """
    from src.clips.editor import review_candidates
    from src.clips.ranking import decide_candidates, load_profile
    from src.clips.settings import load_clip_settings
    from src.generation.llm import LLMClient

    settings = load_clip_settings(config)
    profile = load_profile(settings.ranking.profile)
    scout_llm = LLMClient(max_calls=200)
    editor_config = copy.deepcopy(config)
    editor_config["models"]["clip_editor"] = model
    editor_config.setdefault("llm", {})["clip_editor_effort"] = effort
    if model != "claude-haiku-4-5":
        editor_config["llm"]["clip_editor_thinking_tokens"] = 16000
    llm = LLMClient(max_calls=200)
    in_shortlist = 0
    kept = 0
    finals = 0
    kept_views = 0
    for recording in recordings:
        moments = moments_by_recording.get(recording["id"], [])
        if not moments:
            continue
        name = names.get(recording["streamer"], recording["streamer"])
        shortlist, media, sounds, engagement = shortlist_for(recording, config, settings, profile, name, scout_llm)
        reviewable = found_moments(moments, shortlist)
        in_shortlist += len(reviewable)
        reviews = review_candidates(shortlist, recording["words"], sounds, engagement, recording["duration"], name,
                                    editor_config, settings, llm, volume=media.get("volume_db", []))
        result = decide_candidates(shortlist, reviews, recording["words"], recording["duration"], settings, profile)
        finals += len(result["selected"])
        for moment in found_moments(reviewable, result["selected"]):
            kept += 1
            kept_views += moment["views"]
    return {"model": model, "effort": effort, "in_shortlist": in_shortlist, "kept": kept, "finals": finals,
            "kept_views": kept_views, "cost": round(llm.total_cost, 3), "calls": llm.calls_made}


def main(arguments=None):
    """
    Command line: compare models on finding TikTok-proven moments.

    Args:
        arguments (list[str] or None): Command-line words.

    Returns:
        int: 0.
    """
    parser = argparse.ArgumentParser(description="Which model finds the moments audiences proved good?")
    parser.add_argument("--tiktok", required=True, help="Collected TikTok posts (.jsonl).")
    parser.add_argument("--model", action="append", required=True, help="model:effort, e.g. claude-fable-5-2:low")
    parser.add_argument("--stage", choices=["scout", "editor"], default="scout", help="Which job to compare models on.")
    options = parser.parse_args(arguments)
    from dotenv import load_dotenv
    load_dotenv()   # the API key lives in .env
    config = yaml.safe_load(CHANNEL_FILE.read_text(encoding="utf-8"))
    recordings = moment_benchmark.live_recordings()
    moments = moment_benchmark.tiktok_moments(moment_benchmark.read_jsonl(options.tiktok), recordings)
    by_recording = {}
    for moment in moments:
        by_recording.setdefault(moment["recording_id"], []).append(moment)
    names = display_names(config)
    print(f"{len(moments)} proven moments in {len(by_recording)} recordings")
    for text in options.model:
        model, effort = model_settings(text)
        if options.stage == "editor":
            result = run_editor(model, effort, recordings, by_recording, config, names)
            print(f"{model} ({effort}): kept {result['kept']}/{result['in_shortlist']} proven moments it was shown "
                  f"({result['kept_views']} views) · {result['finals']} final clips · {result['calls']} paid calls, "
                  f"${result['cost']}", flush=True)
            continue
        result = run_model(model, effort, recordings, by_recording, config, names)
        share = result["found_views"] / max(1, result["total_views"])
        print(f"{model} ({effort}): found {result['found']}/{result['total']} proven moments, "
              f"{share:.0%} of their views · {result['calls']} paid calls, ${result['cost']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
