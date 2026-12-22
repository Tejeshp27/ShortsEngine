# =============================================================
# src/clips/production.py — turn a chosen moment into a finished,
#                           quality-checked clip (the new editing path)
#
# Order of work for one clip:
#   1. Trim      — tighten start/end, cut dead air, keep comedic pauses (trimming.py)
#   2. Captions  — remove Whisper mistakes, choose which voices are captioned
#                  (caption_check.py + speaker_filter.py)
#   3. Cut       — join the kept parts into one temporary video (editing.py)
#   4. Bleeps    — find swear words on the final timeline (profanity.py)
#   5. Layout    — find the facecam, choose split / fit / full for each part
#                  of the clip; the whole stream is never cropped (facecam.py)
#   6. Render    — the existing FFmpeg + Pillow renderer (clip_render.py)
#   7. Check     — compare finished frames with the source, save a contact
#                  sheet; any failure marks the clip "needs review" (layout_check.py)
#   8. QA        — measure everything; reject if it fails (qa.py)
#   9. Record    — decision log + review files next to the video (decisions.py)
#
# Used by maker.render_and_save() when the channel YAML turns on
# framing/trimming; older channels keep the previous path unchanged.
# =============================================================

import json
import os
import subprocess
import time
from pathlib import Path

from src.clips.settings import find_approved_streamer
from src.clips.store import get_clip, update_clip


def motion_for(source):
    """
    Read the per-second picture-change list saved during analysis, if any.

    Args:
        source (str): The video file (its <name>.signals.json sits next to it).

    Returns:
        list[float]: Motion per second (empty when not measured).
    """
    path = Path(source).with_suffix(".signals.json")
    if not path.is_file():
        return []
    try:
        return json.loads(path.read_text()).get("motion", [])
    except ValueError:
        return []


def volume_for(source):
    """
    Read the per-second loudness list saved during analysis, if any.

    Args:
        source (str): The video file (its <name>.signals.json sits next to it).

    Returns:
        list[float]: Loudness in dB per second (empty when not measured).
    """
    path = Path(source).with_suffix(".signals.json")
    if not path.is_file():
        return []
    try:
        return json.loads(path.read_text()).get("volume_db", [])
    except ValueError:
        return []


def sounds_for(source):
    """
    Get per-second sound labels (laughter, speech, music...) for a video, never failing.

    Args:
        source (str): The video file.

    Returns:
        list[dict]: Per-second chances, or [] when the sound model is unavailable.
    """
    from src.clips.audio_events import recording_events

    try:
        return recording_events(source)
    except (OSError, ValueError, RuntimeError):
        return []


def payoff_time_for(signals, start, end):
    """
    Estimate when the payoff happens inside a moment.

    Uses the loudest laughter heard (most reliable), else 1.5 s before the
    end chosen by the editor model (it ends just after the reaction).

    Args:
        signals (dict): The clip's saved ranking record.
        start (float): Moment start.
        end (float): Moment end.

    Returns:
        float or None: Seconds in source time.
    """
    laugh = (signals.get("evidence") or {}).get("peak_laughter_time")
    if isinstance(laugh, (int, float)) and start <= laugh <= end:
        return float(laugh)
    if signals.get("review"):
        return max(start, end - 1.5)
    return None


def words_in(words, start, end):
    """
    The words overlapping a window (source time, unchanged).

    Args:
        words (list[dict]): Timed words.
        start (float): Window start.
        end (float): Window end.

    Returns:
        list[dict]: Copies of the overlapping words.
    """
    inside = []
    for word in words:
        if word["end"] > start and word["start"] < end:
            inside.append(dict(word))
    return inside


def pacing_after_edit(words, start, end):
    """
    Measure dead air left inside the edited clip and the quiet tail after the last line.

    Args:
        words (list[dict]): Words on the final timeline.
        start (float): Final start.
        end (float): Final end.

    Returns:
        dict: {"dead_air_left", "tail_after_speech"} in seconds.
    """
    inside = words_in(words, start, end)
    dead = 0.0
    for index in range(len(inside) - 1):
        gap = inside[index + 1]["start"] - inside[index]["end"]
        if gap > 1.5:
            dead += gap - 1.5
    tail = end - inside[-1]["end"] if inside else end - start
    return {"dead_air_left": round(dead, 2), "tail_after_speech": round(max(0.0, tail), 2)}


def to_render_time(source_time, start, ranges):
    """
    Turn a time in the source video into the matching time in the edited clip.

    Args:
        source_time (float): Seconds in the source.
        start (float): The moment's start in the source.
        ranges (list[tuple]): Kept (begin, end) parts, counted from the moment's start.

    Returns:
        float or None: Seconds in the finished clip, or None when that time was cut out.
    """
    relative = source_time - start
    offset = 0.0
    for begin, end in ranges:
        if begin <= relative < end:
            return round(offset + relative - begin, 3)
        offset += end - begin
    return None


def sound_label_spans(sounds, start, end, ranges, words):
    """
    Find seconds of clear laughing or screaming with no speech, as *LAUGHING* / *SCREAMING* labels.

    Args:
        sounds (list[dict]): Per-second sound chances (source time).
        start (float): Moment start in the source.
        end (float): Moment end in the source.
        ranges (list[tuple]): Kept parts (see to_render_time).
        words (list[dict]): Timed words in source time (labels never cover speech).

    Returns:
        list[dict]: {"start", "end", "text"} in finished-clip time.
    """
    labels = []
    for second in range(int(start), int(end) + 1):
        if second >= len(sounds):
            break
        chances = sounds[second]
        text = ""
        if chances.get("laughter", 0) >= 0.35:
            text = "*LAUGHING*"
        elif chances.get("scream", 0) >= 0.45:
            text = "*SCREAMING*"
        if not text:
            continue
        spoken = False
        for word in words:
            if word["end"] > second and word["start"] < second + 1:
                spoken = True
                break
        if spoken:
            continue
        clip_time = to_render_time(max(float(second), start), start, ranges)
        if clip_time is None:
            continue
        if labels and labels[-1]["text"] == text and clip_time - labels[-1]["end"] < 0.1:
            labels[-1]["end"] = clip_time + 1.0
        else:
            labels.append({"start": clip_time, "end": clip_time + 1.0, "text": text})
    return labels


def punch_settings(payoff_time, start, ranges, final_seconds, effects):
    """
    Decide the payoff zoom: when it starts and which part of the screen it zooms.

    Args:
        payoff_time (float or None): Payoff in source time.
        start (float): Moment start in the source.
        ranges (list[tuple]): Kept parts.
        final_seconds (float): Finished clip length.
        effects (EffectSettings): Zoom amount and black-and-white choice.

    Returns:
        dict or None: For clip_render.punch_in(), or None when off/unknown.
    """
    if effects.payoff_zoom <= 1.0 and effects.facecam_zoom <= 1.0 and not effects.payoff_black_white:
        return None
    if payoff_time is None:
        return None
    begin = to_render_time(payoff_time, start, ranges)
    if begin is None or final_seconds - begin < 0.6:
        return None
    top = 0
    bottom = 1920
    # clip_render.punch_in(): the whole-picture zoom only happens in the opt-in face_crop
    # layout; in split only the facecam panel is zoomed (the gameplay always stays whole).
    return {"start": begin, "zoom": effects.payoff_zoom, "facecam_zoom": effects.facecam_zoom,
            "top": int(top), "bottom": int(bottom), "black_white": effects.payoff_black_white}


def choose_caption_words(checked, source, start, end, clip, settings, sounds, other_voices_matter):
    """
    Decide which checked words become captions (the streamer, plus other voices when they matter).

    Args:
        checked (list[dict]): Accuracy-checked words in source time.
        source (str): The source video (for voice recognition).
        start (float): Moment start.
        end (float): Moment end.
        clip (dict): The clip row.
        settings (ClipChannelSettings): Caption settings.
        sounds (list[dict]): Per-second sound labels (source time).
        other_voices_matter (bool): The editor model's judgement.

    Returns:
        tuple: (caption words, note for the report).
    """
    from src.clips.caption_check import choose_other_voices
    from src.clips.speaker_filter import mark_speakers

    if not settings.captions.streamer_voice_only:
        return checked, ""
    try:
        marked, note = mark_speakers(checked, source, start, end, clip["platform"], clip["streamer"],
                                     settings.captions.voice_match_min)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return checked, "Voice check failed; all words captioned."
    kept, kept_other, dropped = choose_other_voices(marked, settings.captions.other_voices, sounds, 0.0,
                                                    other_voices_matter)
    if kept_other:
        note = (note + " " if note else "") + f"Kept {kept_other} word(s) from another voice (part of an exchange)."
    if dropped:
        note = (note + " " if note else "") + f"Left out {dropped} word(s) from other voices (game/video/side talk)."
    return kept, note.strip()


def contact_sheet_path(video_path):
    """
    Where a video's layout contact sheet is saved (next to the video).

    Args:
        video_path (str): The MP4 path.

    Returns:
        str: e.g. "output/videos/x/clip.layout.png".
    """
    return os.path.splitext(video_path)[0] + ".layout.png"


def remove_if_present(*paths):
    """
    Delete files that may or may not exist (temporary render leftovers).

    Args:
        *paths (str): File paths.
    """
    for path in paths:
        if path and os.path.exists(path):
            os.remove(path)


def check_rendered_layout(output_path, source, source_start, layout, details, duration, settings, sheet_path):
    """
    Run the after-render layout checks and save the contact sheet (layout_check.py).

    Args:
        output_path (str): The rendered MP4.
        source (str): The video it was rendered from.
        source_start (float): Where the clip starts in that video.
        layout (dict): From facecam.plan_clip_layout().
        details (dict): From probe_video(source) (width, height).
        duration (float): The finished clip's length.
        settings (ClipChannelSettings): Caption and hook settings (for text positions).
        sheet_path (str): Where to save the contact sheet.

    Returns:
        dict: From layout_check.check_layout().
    """
    from src.clips.layout_check import check_layout
    from src.video.clip_render import positions_for, text_heights

    caption_height, hook_height = text_heights(settings)

    def positions_for_plan(plan):
        """Give the renderer's own text positions for one plan (used by the text check)."""
        return positions_for(plan, settings, caption_height, hook_height)

    return check_layout(output_path, source, source_start, layout, details["width"], details["height"],
                        duration, positions_for_plan, sheet_path, safe_zone_for(settings),
                        (caption_height, hook_height))


def safe_zone_for(settings):
    """
    Read the platform safe zone from the channel's layout settings.

    Args:
        settings (ClipChannelSettings): Channel settings.

    Returns:
        dict: {"top", "bottom", "left", "right"} pixels covered by the apps' buttons and text.
    """
    layout = settings.layout
    return {"top": layout.safe_top, "bottom": layout.safe_bottom, "left": layout.safe_left,
            "right": layout.safe_right}


def value_added_list(signals, hook_text, caption_words, layout, trim, spans, punch, labels):
    """
    List what this clip adds to the raw stream (YouTube's reused-content rules ask for real changes).

    Args:
        signals (dict): The ranking signals (the editor's reason for picking the moment).
        hook_text (str): The context line shown on screen.
        caption_words (list[dict]): The captioned words.
        layout (dict): From facecam.plan_clip_layout().
        trim (dict): From trimming.plan_trim().
        spans (list): Bleeped words.
        punch (dict or None): The payoff push-in settings.
        labels (list): Sound labels shown (*LAUGHING*).

    Returns:
        list[str]: Plain-English items, e.g. ["curation: ...", "context line on screen", ...].
    """
    added = []
    reason = signals.get("reason") or (signals.get("review") or {}).get("why", "")
    if reason:
        added.append("curation: picked from the stream — " + str(reason)[:160])
    else:
        added.append("curation: picked from the stream by the ranking")
    if hook_text:
        added.append("context line on screen")
    if caption_words:
        added.append("word-by-word captions")
    for segment in layout["segments"]:
        if segment["plan"]["mode"] == "split":
            added.append("vertical re-layout: facecam enlarged above the whole stream")
            break
    if len(trim.get("ranges", [])) > 1:
        added.append(f"dead air cut ({len(trim['ranges']) - 1} cuts, {trim.get('removed_seconds', 0)} s removed)")
    if spans:
        added.append(f"{len(spans)} swear words muted")
    if punch and (punch.get("facecam_zoom", 1.0) > 1.0 or punch.get("black_white")):
        added.append("payoff push-in on the reaction")
    if labels:
        added.append("sound labels while nobody talks")
    return added


def write_qa_file(video_path, qa_record, layout_report, value_added, credit, safety_record=None):
    """
    Save the quality-gate results next to the video as <video>.qa.json.

    Args:
        video_path (str): The final MP4 path.
        qa_record (dict): QA score, checks and failures.
        layout_report (dict): From layout_check.check_layout().
        value_added (list[str]): From value_added_list().
        credit (dict): {"text", "in_caption"}.
        safety_record (dict or None): From safety.run_safety_checks() (None = filter off).

    Returns:
        str: The written path.
    """
    path = os.path.splitext(video_path)[0] + ".qa.json"
    layout_part = {}
    for key in ("passed", "problems", "checks", "frames", "face_timeline"):
        layout_part[key] = layout_report.get(key)
    record = {"qa": qa_record, "layout": layout_part, "value_added": value_added, "credit": credit}
    if safety_record:
        record["safety"] = safety_record
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, ensure_ascii=False, default=str)
    return path


def layout_record(layout, layout_report, video_path):
    """
    Build the decision-log entry about the layout ("Why this clip" panel, decisions CLI).

    Args:
        layout (dict): From facecam.plan_clip_layout().
        layout_report (dict): From layout_check.check_layout().
        video_path (str): The final MP4 path (for the contact sheet's name).

    Returns:
        dict: {"mode", "reason", "segments", "facecam_box", "notes", "needs_review",
               "check_passed", "check_problems", "contact_sheet"}.
    """
    segments = []
    for segment in layout["segments"]:
        segments.append({"start": segment["start"], "end": segment["end"], "mode": segment["plan"]["mode"]})
    timeline = layout_report.get("face_timeline") or {}
    return {"mode": layout["mode"], "reason": layout["reason"], "segments": segments,
            "facecam_box": layout["facecam_box"], "found_by": layout.get("found_by", ""),
            "facecam_type": layout.get("facecam_type", ""), "gameplay_mode": layout.get("gameplay_mode", "full"),
            "confidence": layout.get("confidence"), "scene_cuts": len(layout.get("scene_cuts") or []),
            "notes": layout["notes"], "needs_review": layout["needs_review"],
            "check_passed": layout_report["passed"], "check_problems": layout_report["problems"],
            "face_timeline": timeline.get("detail", ""),
            "contact_sheet": contact_sheet_path(video_path)}


def run_safety_filter(config, settings, clip, source, start, end, words, sounds, trim):
    """
    Run the content safety filter for a clip that is about to be rendered.

    Args:
        config (dict): Channel YAML (for the optional AI second opinion's model name).
        settings (ClipChannelSettings): Checked settings (its `safety` section).
        clip (dict): The clip row.
        source (str): The footage the clip is cut from.
        start (float): The clip's start in the source, after trimming.
        end (float): The clip's end.
        words (list[dict]): The source's timed words (every voice).
        sounds (list[dict]): Per-second sound chances for the source.
        trim (dict): From trimming.plan_trim() (its kept "ranges").

    Returns:
        tuple: (safety record, mute spans). The record is {} when the filter is
               off. Mute spans ({"start", "end", "mute": True}, in the finished
               clip's seconds) are only filled for `safety.music_action: mute`.

    Raises:
        QARejected: For `safety.music_action: skip` when the clip has music.
                    The reason is saved first, so nothing disappears silently.
    """
    from src.clips import safety
    from src.clips.decisions import save_part
    from src.clips.qa import QARejected

    if not settings.safety.enabled:
        return {}, []
    record = safety.run_safety_checks(source, start, end, words_in(words, start, end), sounds, settings.safety,
                                      None, (config.get("models") or {}).get("clip_safety", ""))
    music = None
    for check in record["checks"]:
        if check["name"] == "music" and check["status"] in safety.REVIEW_STATUSES:
            music = check
    if music is None or settings.safety.music_action == "review":
        return record, []
    if settings.safety.music_action == "skip":
        save_part(clip["id"], "safety", record)
        raise QARejected("Skipped by the safety filter (safety.music_action: skip): " + music["detail"])
    # "mute": silence the music in the finished clip. The check then counts as handled.
    spans = []
    for span in safety.music_mute_spans(record, start, trim["ranges"]):
        spans.append(dict(span, mute=True))
    seconds = 0.0
    for span in spans:
        seconds += span["end"] - span["start"]
    music["status"] = "clear"
    music["detail"] = f"Music was muted for {seconds:.0f} s of the clip (safety.music_action: mute)."
    record["problems"] = safety.review_reasons(record)
    record["status"] = "review" if record["problems"] else "clear"
    return record, spans


def plan_clip_trim(settings, moment, words, sounds, motion, payoff, punchline, source=None):
    """
    Decide which part of the moment the clip keeps.

    A moment the owner set by hand in review is kept as set: the automatic
    trimmer once cut a 46-second re-cut down to 21 seconds because it found a
    punchline early on (owner, 2026-12-20). Its end may only move a few
    seconds later, to finish a sentence the owner's end cut into. Other
    moments are tightened by trimming.plan_trim when trimming is on.

    Args:
        settings (ClipSettings): The channel's clip settings.
        moment (dict): {"start", "end", "hand_picked", ...} in source seconds.
        words (list[dict]): Timed words (source time).
        sounds (list[dict]): Per-second sound chances (may be empty).
        motion (list[float]): Per-second picture change (may be empty).
        payoff (float or None): When the payoff happens.
        punchline (str or None): The editor's quoted punchline.
        source (str or None): The source video, for loudness; None skips it.

    Returns:
        dict: {"start", "end", "ranges", "removed_seconds", "cuts", "notes"}.
    """
    from src.clips.trimming import finish_on_sentence, plan_trim
    start, end = moment["start"], moment["end"]
    longest = settings.clips.moment_max_seconds
    if settings.trimming.enabled and not moment.get("hand_picked"):
        volume = volume_for(source) if source else None
        # The editor's quoted punchline: the clip ends right after it (trimming.punchline_end).
        return plan_trim(start, end, words, sounds, motion, payoff, settings.trimming,
                         settings.clips.moment_min_seconds, volume=volume, punchline=punchline,
                         maximum_length=longest)
    notes = []
    if moment.get("hand_picked"):
        notes = ["Kept as set in review (no automatic trimming)"]
        finished_end, note = finish_on_sentence(start, end, words, settings.trimming.reaction_tail_seconds,
                                                earliest_end=end, latest_end=start + longest,
                                                allow_shorten=False)
        if note:
            end = finished_end
            notes.append(note)
    return {"start": start, "end": end, "ranges": [(0.0, round(end - start, 3))], "removed_seconds": 0.0,
            "cuts": 0, "notes": notes}


def produce_clip(config, settings, clip, moment, words, video_path, notes_path):
    """
    Make one finished clip with the new editing path; save it and its records.

    Args:
        config (dict): Channel YAML.
        settings (ClipChannelSettings): Checked settings.
        clip (dict): The clip row.
        moment (dict): {"start", "end", "hook_title", "reason"}.
        words (list[dict]): The source's timed words.
        video_path (str): Final MP4 path.
        notes_path (str): Notes Markdown path.

    Returns:
        dict: The QA report.

    Raises:
        QARejected: When the finished clip fails quality control.
        ValueError: When the technical gate fails (as before).
    """
    from src.clips import facecam as facecam_module
    from src.clips import safety as safety_module
    from src.clips.caption_check import check_captions
    from src.clips.decisions import save_part, write_decision_file
    from src.clips.editing import cut_and_join, remap_words
    from src.clips.maker import prepare_bleeps, save_review_files, word_list_path, write_notes
    from src.clips.profanity import load_word_list, mark_profanity
    from src.clips.qa import QARejected, evaluate
    from src.clips.quality import check_export
    from src.clips.ranking import DEFAULT_PROFILE, load_profile
    from src.video.clip_render import probe_video, render_clip_video

    began = time.time()
    metadata_options = json.loads(clip.get("metadata_json") or "{}").get("packaging") or {}
    if metadata_options:
        # This clip's packaging experiment: its caption style and context-line time.
        from src.clips.packaging import render_overrides
        settings = render_overrides(settings, metadata_options)
    # The permission check: this raises (and stops the render) when the streamer is not approved.
    find_approved_streamer(settings, clip["streamer"], platform=clip["platform"])
    source = clip["file_path"]
    signals = json.loads(clip.get("signals_json") or "{}")
    metadata = json.loads(clip.get("metadata_json") or "{}")
    decision = json.loads(clip.get("decision_json") or "{}")
    review = signals.get("review") or {}
    try:
        profile = load_profile(settings.ranking.profile)
    except ValueError:
        profile = dict(DEFAULT_PROFILE)
    sounds = sounds_for(source)
    motion = motion_for(source)

    # 1. Trim.
    payoff = payoff_time_for(signals, moment["start"], moment["end"])
    trim = plan_clip_trim(settings, moment, words, sounds, motion, payoff, review.get("punchline") or None,
                          source=source)
    start, end = trim["start"], trim["end"]

    # 2. Captions (source time).
    moment_words = words_in(words, start, end)
    caption_report = {"confidence": 1.0, "notes": ["accuracy check off"]}
    checked = moment_words
    if settings.captions.check_accuracy:
        checked, caption_report = check_captions(moment_words, sounds)
    caption_words, voice_note = choose_caption_words(checked, source, start, end, clip, settings, sounds,
                                                     review.get("other_voices_matter", False))

    # 3. Cut dead air (one temporary file) and move every word onto the new timeline.
    edited_path = os.path.splitext(video_path)[0] + ".edited.mp4"
    render_source, render_start, render_end = source, start, end
    all_words = words
    cleanup = None
    if len(trim["ranges"]) > 1:
        try:
            render_source, render_start, render_end, all_words, cleanup = cut_and_join(
                source, start, end, trim["ranges"], words, edited_path)
            caption_words = remap_words(caption_words, start, trim["ranges"])
        except (subprocess.CalledProcessError, OSError):
            trim["notes"].append("Dead-air cuts failed; the uncut moment was used.")
            trim["ranges"] = [(0.0, round(end - start, 3))]

    # 4. Bleeps on the final timeline; mask the same words in the captions.
    all_marked, spans = prepare_bleeps(all_words, render_start, render_end, settings.bleep,
                                       render_source, settings.transcription)
    if settings.bleep.enabled:
        caption_words = mark_profanity(caption_words, load_word_list(word_list_path(settings.bleep)),
                                       settings.bleep.mask_captions)

    # 5. Layout: find the facecam and decide split / fit / full for each part (facecam.py).
    details = probe_video(render_source)
    layout = facecam_module.plan_clip_layout(render_source, render_start, render_end, details["width"],
                                             details["height"], clip["streamer"], settings,
                                             metadata.get("layout_override"))

    # 5b. Content safety filter (safety.py): slurs, personal information on screen, music and
    # adult pictures. It looks at the footage the clip is cut from (full size, so small text is
    # readable) and at every voice's words, before the render because music can change the render.
    safety_record, mute_spans = run_safety_filter(config, settings, clip, source, start, end, words, sounds, trim)

    # 6. Render (to a temporary name), then check the layout on the finished frames.
    hook_text = metadata.get("hook_text") or moment["hook_title"]
    temporary_path = os.path.splitext(video_path)[0] + ".rendering.mp4"
    temporary_sheet = os.path.splitext(temporary_path)[0] + ".layout.png"
    os.makedirs(os.path.dirname(video_path) or ".", exist_ok=True)
    titles = decision.get("titles", {})
    try:
        labels = []
        if settings.captions.sound_labels:
            labels = sound_label_spans(sounds, start, end, trim["ranges"], words)
        punch = punch_settings(payoff, start, trim["ranges"], render_end - render_start, settings.effects)
        render_info = render_clip_video(render_source, render_start, render_end, caption_words, hook_text,
                                        clip["credit_text"], settings, temporary_path, layout=layout,
                                        bleep_spans=spans + mute_spans, sound_labels=labels, punch=punch)
        final_seconds = render_end - render_start
        layout_report = check_rendered_layout(temporary_path, render_source, render_start, layout, details,
                                              final_seconds, settings, temporary_sheet)
        export_report = check_export(temporary_path, final_seconds)
        pacing = pacing_after_edit(all_words, render_start, render_end)
        trim_for_qa = dict(trim)
        trim_for_qa.update(pacing)
        shown_words = words_in(caption_words, render_start, render_end)
        from src.clips.metadata import publishing_caption
        caption = publishing_caption(clip, moment["hook_title"], config.get("publishing", {}).get("hashtags", []))
        qa = evaluate(temporary_path, export_report, render_info, layout_report, signals, caption_report,
                      shown_words, trim_for_qa, titles, final_seconds, profile, settings.qa,
                      post_caption=caption, credit_text=clip["credit_text"], safety_record=safety_record)
    finally:
        if cleanup and os.path.exists(cleanup):
            os.remove(cleanup)

    # 7. Record everything, whatever the result.
    needs_review = list(layout["needs_review"]) + list(layout_report["problems"])
    from src.clips.facecam import load_profile
    profile = load_profile(settings.framing.profiles_directory, clip["streamer"])
    if profile and not profile["approved"]:
        needs_review.append(f"The layout for {clip['streamer']} has not been approved.")
    # A safety hit never rejects the clip: it goes to the owner with the reason written on it.
    needs_review += safety_module.review_reasons(safety_record)
    report = dict(export_report)
    report["render"] = render_info
    report["render"]["path"] = video_path
    report["warnings"] = report.get("warnings", []) + render_info.get("warnings", [])
    report["bleeps"] = len(spans)
    report["qa"] = {"score": qa["score"], "passed": qa["passed"], "flagged": qa["flagged"],
                    "critical_failures": qa["critical_failures"]}
    report["needs_review"] = needs_review
    if safety_record:
        report["safety"] = safety_record["status"]
        save_part(clip["id"], "safety", safety_record)
    for reason in needs_review:
        # Autopilot accepts only clips with no review warnings.
        report["warnings"].append("Needs review: " + reason)
    if voice_note:
        report["voice_check"] = voice_note
    if qa["flagged"]:
        report["warnings"].append(f"QA score {qa['score']} is below {settings.qa.flag_below}; review carefully.")
    update_clip(clip["id"], quality_json=json.dumps(report))
    save_part(clip["id"], "edit", {"chosen_start": moment["start"], "chosen_end": moment["end"],
                                   "final_start": start, "final_end": end, "final_seconds": round(final_seconds, 2),
                                   "cuts": len(trim["ranges"]) - 1, "removed_seconds": trim["removed_seconds"],
                                   "notes": trim["notes"], "payoff_time": payoff,
                                   "sound_labels": len(labels), "payoff_zoom": bool(punch)})
    save_part(clip["id"], "captions", dict(caption_report, voice_note=voice_note,
                                           style=settings.captions.style,
                                           other_voices=settings.captions.other_voices,
                                           captioned_words=len(caption_words)))
    save_part(clip["id"], "framing", layout_record(layout, layout_report, video_path))
    qa_record = {}
    for key in ("score", "passed", "flagged", "group_scores", "checks", "critical_failures"):
        qa_record[key] = qa[key]
    save_part(clip["id"], "qa", qa_record)
    value_added = value_added_list(signals, hook_text, caption_words, layout, trim, spans, punch, labels)
    record = save_part(clip["id"], "output", {"path": video_path, "render_seconds": round(time.time() - began, 1),
                                              "hook_text": hook_text, "title": moment["hook_title"],
                                              "value_added": value_added})
    if not export_report["passed"]:
        remove_if_present(temporary_path, temporary_sheet)
        raise ValueError("Clip failed quality checks: " + " ".join(export_report["errors"]))
    if not qa["passed"]:
        remove_if_present(temporary_path, temporary_sheet)
        reasons = qa["critical_failures"] or [f"QA score {qa['score']} below {settings.qa.minimum_score}"]
        raise QARejected("Rejected by quality control: " + ", ".join(reasons))
    os.replace(temporary_path, video_path)
    if os.path.exists(temporary_sheet):
        os.replace(temporary_sheet, contact_sheet_path(video_path))
    save_review_files(video_path, all_marked, render_start, render_end, spans, settings, render_info)
    write_decision_file(video_path, record)
    write_qa_file(video_path, qa_record, layout_report, value_added,
                  {"text": clip["credit_text"], "in_caption": clip["credit_text"] in caption,
                   "on_screen": settings.credit.enabled}, safety_record)
    caption = publishing_caption(get_clip(clip["id"]), moment["hook_title"],
                                 config.get("publishing", {}).get("hashtags", []))
    notes_moment = dict(moment)
    notes_moment["reason"] = (signals.get("reason") or moment.get("reason") or "")
    write_notes(notes_path, clip, notes_moment, words, caption, settings)
    return qa
