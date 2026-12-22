# =============================================================
# src/clips/retitle.py — write new titles and captions for waiting drafts
#
# Drafts made before the names fix (2026-12-20) can carry misheard names,
# credit a group-stream moment to the wrong streamer, or have a caption
# that only repeats the title. This asks the editor model again for ONE
# moment at a time (the clip's own words, the names list, the other
# streamers named), then picks the texts with the same rules as a new
# clip (titles.choose_titles) and saves the post title and caption.
#
#   python -m src.clips.retitle --channel twitch_clips --dry-run
#   python -m src.clips.retitle --channel twitch_clips            (paid: ~0.5 cent a draft)
#   python -m src.clips.retitle --channel twitch_clips --video 400
#
# What it never does:
#   - change a draft the owner edited (title, caption or on-screen text):
#     saved review edits are kept;
#   - change the words on screen: they are part of the video, so a new
#     on-screen line is only printed (a free re-cut puts it in the video);
#   - make more paid calls than the channel's llm.max_calls_per_run, or any
#     paid call in a dry run.
# =============================================================

import argparse
import json

# Owner edits that mean "leave this draft's texts alone".
OWNER_TEXT_EDITS = ("title", "post_caption", "hook")


def owner_edited_text(video_id):
    """
    Say whether the owner changed this draft's title, caption or on-screen text.

    Args:
        video_id (int): The draft.

    Returns:
        bool: True when any such edit was saved (then the draft is skipped).
    """
    from src.storage.database import get_connection
    connection = get_connection()
    try:
        marks = ",".join("?" for _ in OWNER_TEXT_EDITS)
        row = connection.execute(f"SELECT 1 FROM review_edits WHERE video_id = ? AND kind IN ({marks}) LIMIT 1",
                                 (video_id, *OWNER_TEXT_EDITS)).fetchone()
    finally:
        connection.close()
    return row is not None


def drafts_to_retitle(channel, video_id=None):
    """
    List the waiting drafts to re-title, newest first.

    Args:
        channel (str): The clips channel.
        video_id (int or None): Only this draft.

    Returns:
        list[tuple]: (video row as dict, clip row as dict) pairs.
    """
    from src.clips.store import get_clip_for_video
    from src.storage.queries import get_videos_by_status

    pairs = []
    for row in get_videos_by_status("drafted", channel):
        video = dict(row)
        if video_id is not None and video["id"] != video_id:
            continue
        clip = get_clip_for_video(video["id"])
        if clip is not None:
            pairs.append((video, dict(clip)))
    return pairs


def spoken_between(words, start, end):
    """
    Join the words said between two times.

    Args:
        words (list[dict]): Timed words.
        start (float): Seconds.
        end (float): Seconds.

    Returns:
        str: The words, separated by spaces.
    """
    spoken = []
    for word in words:
        if word["end"] > start and word["start"] < end:
            spoken.append(word["word"])
    return " ".join(spoken)


def earlier_reading(video, decision, people):
    """
    Describe how the moment was understood when it was first chosen, for the editor model.

    The first review saw laugh, scream and chat marks that a re-title cannot rebuild, so
    its summary helps; its names and who-did-what may be wrong, and the note says so.

    Args:
        video (dict): The videos row (its current title).
        decision (dict): The clip's decision log.
        people (list[dict]): From names.people_list() (misheard names are fixed here too).

    Returns:
        str: The note, ending with a blank line ("" when nothing is known).
    """
    from src.clips.names import fix_names
    selection = decision.get("selection") or {}
    parts = []
    if selection.get("what_happened"):
        parts.append("what happened: " + fix_names(selection["what_happened"], people))
    if selection.get("why_funny"):
        parts.append("why it works: " + fix_names(selection["why_funny"], people))
    parts.append("current title: " + fix_names(video["story_title"], people))
    return ("Earlier reading of this moment (made with laugh, scream and chat marks; names and who did "
            "what may be wrong): " + "; ".join(parts) + "\n\n")


def new_texts(video, clip, config, settings, llm):
    """
    Ask the editor model again about one draft's moment and pick its new title and caption.

    Args:
        video (dict): The videos row.
        clip (dict): Its clips row.
        config (dict): The channel YAML.
        settings (ClipChannelSettings): The channel settings.
        llm (LLMClient): The metered AI client.

    Returns:
        dict or None: {"youtube_title", "description", "hook_text", "titles", "review"}, or None
        when the model gave nothing usable (dry run, call limit, or no title ideas).
    """
    from src.clips.decisions import shown_clip_bounds
    from src.clips.editor import current_topic_names, review_candidates
    from src.clips.maker import words_for
    from src.clips.metadata import mask_post_text
    from src.clips.names import fix_names, fix_review_names, people_list, people_note, streamers_named
    from src.clips.packaging import apply_packaging
    from src.clips.settings import display_name_for, find_approved_streamer
    from src.clips.titles import choose_titles

    streamer = find_approved_streamer(settings, clip["streamer"], platform=clip["platform"])
    name = display_name_for(streamer)
    words = words_for(clip, settings)   # names already fixed
    decision = json.loads(clip.get("decision_json") or "{}")
    start, end = shown_clip_bounds(clip, decision.get("edit") or {})
    people = people_list(settings)
    # Everything said in the saved footage shows who else is there (a group stream).
    people_text = people_note(people, name, streamers_named(spoken_between(words, 0, 10 ** 9), people, name))
    people_text += earlier_reading(video, decision, people)
    candidate = {"start": start, "end": end}
    # retitle=True: the editor must not judge the moment again, only write its texts.
    reviews = review_candidates([candidate], words, [], [], clip["duration_seconds"], name, config, settings, llm,
                                pronouns=streamer.pronouns, people_text=people_text, retitle=True)
    if not reviews or not reviews[0] or not (reviews[0].get("titles") or {}).get("youtube"):
        return None
    review = fix_review_names(reviews[0], people)
    # The current title (names fixed) competes with the new ideas under the same rules, so a
    # re-title never swaps a good title for a weaker one.
    titles_ideas = dict(review.get("titles") or {})
    current = fix_names(video["story_title"], people)
    titles_ideas["youtube"] = list(titles_ideas.get("youtube") or []) + [current]
    review["titles"] = titles_ideas
    transcript = spoken_between(words, start, end)
    others = []
    for part in str(review.get("who", "")).replace(" and ", ",").split(","):
        if part.strip():
            others.append(part.strip())
    topics = current_topic_names(config)
    titles = choose_titles(review, transcript, name, streamer.username, streamer.platform, others, [],
                           settings.titles, config.get("publishing", {}).get("hashtags", []), topic_names=topics,
                           pronouns=streamer.pronouns)
    old_metadata = json.loads(clip.get("metadata_json") or "{}")
    metadata = {"youtube_title": mask_post_text(titles["youtube_title"]),
                "description": mask_post_text(titles["tiktok_description"]),
                "hashtags": old_metadata.get("hashtags") or titles["hashtags"]}
    # Keep the draft's packaging choice (for example "question" captions) as it was.
    options = (decision.get("packaging") or {}).get("options") or {}
    if options:
        metadata = apply_packaging(metadata, titles, review, streamer, settings, {"options": options},
                                   transcript=transcript, topics=topics)
        metadata["hashtags"] = old_metadata.get("hashtags") or metadata["hashtags"]
    return {"youtube_title": mask_post_text(metadata["youtube_title"]), "description": metadata["description"],
            "hook_text": mask_post_text(titles["hook_text"]), "titles": titles, "review": review}


def metadata_before(clip):
    """
    Read a clip's saved metadata (post title, caption, hashtags...).

    Args:
        clip (dict): The clips row.

    Returns:
        dict: A fresh copy of the metadata ({} when none was saved).
    """
    return json.loads(clip.get("metadata_json") or "{}")


def save_texts(video, clip, texts):
    """
    Save a draft's new post title and caption (the on-screen words stay as rendered).

    Args:
        video (dict): The videos row.
        clip (dict): Its clips row.
        texts (dict): From new_texts().

    Returns:
        bool: False when the draft changed or a job began while the model ran.
    """
    from contextlib import closing
    from src.storage.database import get_connection

    metadata = metadata_before(clip)
    metadata["youtube_title"] = texts["youtube_title"]
    metadata["description"] = texts["description"]
    metadata["method"] = "re-titled with the names list (src/clips/retitle.py)"
    titles = dict(texts["titles"])
    titles["retitled"] = True
    # Keep the texts this replaced (the first ones only), so a re-title can be undone by hand.
    earlier = (json.loads(clip.get("decision_json") or "{}").get("titles") or {})
    titles["before_retitle"] = earlier.get("before_retitle") or {
        "youtube_title": video["story_title"], "description": metadata_before(clip).get("description", "")}
    decision = json.loads(clip.get("decision_json") or "{}")
    decision["titles"] = titles
    with closing(get_connection()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if owner_edited_text(video["id"]):
            return False
        saved = connection.execute("""
            UPDATE clips SET metadata_json=?, decision_json=?
            WHERE id=? AND review_version=? AND render_unfinished=0 AND video_id=?
              AND EXISTS (SELECT 1 FROM videos WHERE id=clips.video_id AND status='drafted')
              AND NOT EXISTS (SELECT 1 FROM jobs WHERE video_id=clips.video_id AND status IN ('queued','running'))
        """, (json.dumps(metadata), json.dumps(decision), clip["id"], clip["review_version"], video["id"]))
        if not saved.rowcount:
            return False
        connection.execute("UPDATE videos SET story_title=? WHERE id=?", (texts["youtube_title"], video["id"]))
        return True


def retitle_channel(channel, video_id=None, dry_run=False, llm=None):
    """
    Re-title the channel's waiting drafts and print what changed.

    Args:
        channel (str): The clips channel.
        video_id (int or None): Only this draft.
        dry_run (bool): True = print the plan; no paid call, nothing saved.
        llm (LLMClient or None): A ready client (tests); None makes a metered one.

    Returns:
        dict: {"changed": [video IDs], "skipped": {video ID: reason}}.
    """
    from src.clips.maker import on_screen_text
    from src.clips.settings import load_clip_settings
    from src.dashboard.settings import channel_config
    from src.generation.llm import LLMClient
    from src.storage.finance import CostTracker

    config = channel_config(channel)
    settings = load_clip_settings(config)
    max_calls = int(config.get("llm", {}).get("max_calls_per_run", 15))
    result = {"changed": [], "skipped": {}}
    calls = 0
    for video, clip in drafts_to_retitle(channel, video_id):
        if owner_edited_text(video["id"]):
            result["skipped"][video["id"]] = "you edited its text"
            continue
        titles = json.loads(clip.get("decision_json") or "{}").get("titles") or {}
        if titles.get("retitled") and video_id is None:
            result["skipped"][video["id"]] = "already re-titled (name it with --video to redo it)"
            continue
        if dry_run:
            print(f"  {video['id']}: would ask for new texts (now: {video['story_title']})")
            continue
        if calls >= max_calls:
            result["skipped"][video["id"]] = f"call limit ({max_calls} per run): run again"
            continue
        calls += 1
        # One tracker per draft, so each draft's AI cost is linked to that draft.
        client = llm or LLMClient(cost_tracker=CostTracker(channel, video_id=video["id"]), max_calls=1)
        texts = new_texts(video, clip, config, settings, client)
        if texts is None:
            result["skipped"][video["id"]] = "the model gave no usable title"
            continue
        if not save_texts(video, clip, texts):
            result["skipped"][video["id"]] = "the draft changed during re-titling"
            continue
        result["changed"].append(video["id"])
        print(f"  {video['id']}: {video['story_title']}\n      → title:   {texts['youtube_title']}"
              f"\n      → caption: {texts['description']}")
        if texts["hook_text"] and texts["hook_text"] != on_screen_text(clip):
            print(f"      on screen now: {on_screen_text(clip)}\n      suggested:     {texts['hook_text']}"
                  " (re-cut the clip with this text to change the video)")
    for skipped, reason in result["skipped"].items():
        print(f"  {skipped}: skipped ({reason})")
    return result


def main(arguments=None):
    """Command line: re-title waiting drafts (see the top of this file)."""
    from dotenv import load_dotenv
    load_dotenv()   # the API key is in .env (never printed or logged)
    parser = argparse.ArgumentParser(description="Write new titles and captions for waiting drafts.")
    parser.add_argument("--channel", required=True)
    parser.add_argument("--video", type=int, default=None, help="only this draft")
    parser.add_argument("--dry-run", action="store_true", help="show the plan; no paid call, nothing saved")
    options = parser.parse_args(arguments)
    retitle_channel(options.channel, options.video, options.dry_run)


if __name__ == "__main__":
    main()
