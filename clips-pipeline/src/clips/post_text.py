# =============================================================
# src/clips/post_text.py — the words that go out with a clip, checked
#
# Every post has four pieces of text:
#   title     the post title (YouTube shows it; on TikTok/Instagram it is
#             the first line of the caption)
#   caption   the title, the owner's caption, then credit and hashtags
#   credit    "🎥 Clip: twitch.tv/name — follow them at https://twitch.tv/name"
#             (every post must credit the streamer: owner rule)
#   hashtags  at most five (the clip's own, then the channel's)
#
# The text itself is built where it always was (metadata.publishing_caption
# and the scheduler); this file puts the pieces side by side for each
# platform exactly as that platform will receive them, and CHECKS them
# against the platform's rules in config/platform_rules.yaml:
#
#   errors    the upload would be refused or the post hidden (too long,
#             a character the platform rejects, too many hashtags, no
#             credit, an unmasked swear word). An error stops the upload.
#   warnings  worth a look, nothing is stopped (title will be shortened,
#             no hashtags, the streamer is not named...).
#
# Nothing here is paid for: the title and caption were already written
# when the clip was made.
#
#   python -m src.clips.post_text --channel twitch_clips --video 178
#   python -m src.clips.post_text --channel twitch_clips --waiting   # a summary of every draft
# =============================================================

import argparse
import re
from pathlib import Path

import yaml

RULES_FILE = Path(__file__).resolve().parents[2] / "config" / "platform_rules.yaml"

HASHTAG = re.compile(r"(?<![\w#])#\w+")
# Rules used when the YAML has no entry for a platform (strict on purpose).
FALLBACK_RULES = {"caption_max_chars": 2200, "max_hashtags": 5, "recommended_hashtags": 5, "title_max_chars": 0,
                  "forbidden_characters": []}

_rules = {}


def load_rules(path=None):
    """
    Read the platform rules file.

    Args:
        path (Path or str or None): The YAML file (None = config/platform_rules.yaml).

    Returns:
        dict: {platform: {"caption_max_chars", "max_hashtags", ...}}.

    Raises:
        ValueError: If the file is missing (text must never go out unchecked
                    because the rules could not be read).
    """
    path = Path(path or RULES_FILE)
    if not path.exists():
        raise ValueError(f"Platform rules not found: {path}")
    key = (str(path), path.stat().st_mtime)
    if key not in _rules:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        _rules[key] = data.get("platforms") or {}
    return _rules[key]


def rules_for(platform, rules=None):
    """
    Get one platform's rules, falling back to strict defaults.

    Args:
        platform (str): "tiktok", "youtube", "instagram" or "facebook".
        rules (dict or None): From load_rules() (None = read the file).

    Returns:
        dict: The platform's limits, every key present.
    """
    rules = load_rules() if rules is None else rules
    combined = dict(FALLBACK_RULES)
    combined.update(rules.get(platform) or {})
    return combined


def hashtags_in(text):
    """
    List the hashtags in a text, in order, lower case.

    Args:
        text (str): A caption.

    Returns:
        list[str]: For example ["#twitch", "#kaicenat"].
    """
    found = []
    for match in HASHTAG.finditer(text or ""):
        found.append(match.group(0).lower())
    return found


def platform_text(platform, video, clip, config):
    """
    Put together a clip's text exactly as one platform will receive it.

    Args:
        platform (str): The destination.
        video (dict): The videos row.
        clip (dict): Its clips row.
        config (dict): The channel YAML.

    Returns:
        dict: {"platform", "title" ("" where the platform has none), "caption",
               "credit", "hashtags"}.
    """
    from src.clips.maker import credit_comment
    from src.clips.metadata import publishing_caption
    from src.publishing import youtube

    caption = publishing_caption(clip, video["story_title"], (config.get("publishing") or {}).get("hashtags", []))
    title = ""
    if platform == "youtube":
        # The same two steps as scheduler.send_to_platform().
        title = youtube.build_title(video["story_title"])
        if "#Shorts" not in caption:
            caption = caption + " #Shorts"
    return {"platform": platform, "title": title, "caption": caption, "credit": credit_comment(clip),
            "hashtags": hashtags_in(caption)}


def unmasked_swear_words(text, word_list_path):
    """
    Find swear words that are spelled out in a text (they should be starred).

    Args:
        text (str): A title or caption.
        word_list_path (str): The channel's bleep list (config/profanity.yaml).

    Returns:
        list[str] or None: The roots that were found unmasked; None when the
        list cannot be read (the caller then says the check did not run,
        instead of pretending the text is clean).
    """
    from src.clips.profanity import find_profanity, load_word_list

    path = Path(word_list_path)
    if not path.is_absolute() and not path.exists():
        # The list is named relative to the project folder; find it from any working folder.
        path = RULES_FILE.parents[1] / word_list_path
    try:
        words = load_word_list(str(path))
    except ValueError:
        return None
    found = []
    for word in re.findall(r"[A-Za-z0-9'*$@!]+", text or ""):
        if "*" in word:
            continue   # already masked
        root = find_profanity(word, words)
        if root and root not in found:
            found.append(root)
    return found


def check_text(text, original_title="", rules=None, streamer_names=(), word_list_path="config/profanity.yaml"):
    """
    Check one platform's post text against that platform's rules.

    Args:
        text (dict): From platform_text().
        original_title (str): The title before any shortening (to say when it will be cut).
        rules (dict or None): From load_rules().
        streamer_names (tuple[str]): Names that count as "the streamer is named" (login, display name).
        word_list_path (str): The bleep list for the swear-word check.

    Returns:
        dict: {"errors": [sentences], "warnings": [sentences]}. An error means
              the text must not be uploaded as it is.
    """
    limits = rules_for(text["platform"], rules)
    name = text["platform"].capitalize()
    errors = []
    warnings = []
    caption = text["caption"] or ""
    title = text["title"] or ""

    if not caption.strip():
        errors.append("The caption is empty.")
    if len(caption) > limits["caption_max_chars"]:
        errors.append(f"The caption is {len(caption)} characters; {name} allows {limits['caption_max_chars']}.")
    if limits["title_max_chars"]:
        if not title.strip():
            errors.append("The title is empty.")
        if len(title) > limits["title_max_chars"]:
            errors.append(f"The title is {len(title)} characters; {name} allows {limits['title_max_chars']}.")
        elif original_title and len(original_title.strip()) > limits["title_max_chars"]:
            warnings.append(f"The title is longer than {limits['title_max_chars']} characters and will be cut with \"...\".")
    for character in limits["forbidden_characters"]:
        if character in title or character in caption:
            errors.append(f"{name} rejects the character {character} in a title or description.")
    tags = text["hashtags"]
    if len(tags) > limits["max_hashtags"]:
        errors.append(f"{len(tags)} hashtags; {name} allows {limits['max_hashtags']}.")
    elif len(tags) > limits["recommended_hashtags"]:
        warnings.append(f"{len(tags)} hashtags; {limits['recommended_hashtags']} or fewer is recommended on {name}.")
    if not tags:
        warnings.append("No hashtags.")
    if len(tags) != len(set(tags)):
        warnings.append("A hashtag is repeated.")
    # Owner rule (CLAUDE.md "Content permissions"): every post credits the streamer.
    if not text["credit"] or text["credit"] not in caption:
        errors.append("The streamer credit is missing from the caption.")
    swears = unmasked_swear_words(title + " " + caption, word_list_path)
    if swears is None:
        warnings.append("The swear-word list could not be read, so the text was not checked for swear words.")
    elif swears:
        errors.append("A swear word is spelled out (it should be starred): " + ", ".join(swears) + ".")
    first_line = (title or caption.split("\n", 1)[0]).lower()
    named = False
    for streamer_name in streamer_names:
        if streamer_name and streamer_name.lower() in first_line:
            named = True
    if streamer_names and not named:
        warnings.append("The title does not name the streamer.")
    letters = [character for character in first_line if character.isalpha()]
    shown = title or caption.split("\n", 1)[0]
    if len(letters) >= 12 and shown.upper() == shown:
        warnings.append("The title is all capitals.")
    return {"errors": errors, "warnings": warnings}


def post_text_report(video, clip, config, platforms=None, rules=None):
    """
    Build and check a clip's text for every platform it goes to.

    Args:
        video (dict): The videos row.
        clip (dict): Its clips row.
        config (dict): The channel YAML.
        platforms (list[str] or None): The destinations (None = the channel's platforms).
        rules (dict or None): From load_rules().

    Returns:
        list[dict]: One entry per platform: platform_text() plus "errors" and "warnings".
    """
    if platforms is None:
        platforms = config.get("platforms", [])
    names = [clip.get("streamer") or "", clip.get("streamer_display_name") or ""]
    for streamer in config.get("streamers") or []:
        if str(streamer.get("username", "")).lower() == str(clip.get("streamer", "")).lower():
            names.append(streamer.get("display_name") or "")
    word_list = (config.get("bleep") or {}).get("word_list", "config/profanity.yaml")
    report = []
    for platform in platforms:
        text = platform_text(platform, video, clip, config)
        result = check_text(text, video["story_title"], rules, tuple(names), word_list)
        report.append(dict(text, errors=result["errors"], warnings=result["warnings"]))
    return report


def upload_block_reason(video, clip, config, platform):
    """
    Say why a clip's text may not be uploaded to a platform (used by the upload gate).

    Args:
        video (dict): The videos row.
        clip (dict): Its clips row.
        config (dict): The channel YAML.
        platform (str): The destination.

    Returns:
        str: The first error, or "" when the text is fine. If the rules file
             cannot be read, that is itself the reason (unchecked text does not go out).
    """
    try:
        report = post_text_report(video, clip, config, [platform])
    except ValueError as error:
        return str(error)
    if report and report[0]["errors"]:
        return "the post text breaks a platform rule: " + report[0]["errors"][0]
    return ""


def main(arguments=None):
    """
    Command line: show and check one clip's post text, or summarise every waiting draft.

    Args:
        arguments (list[str] or None): For tests.
    """
    from src.clips.store import get_clip_for_video
    from src.config import load_channel_config
    from src.storage.queries import get_video_by_id, get_videos_by_status

    parser = argparse.ArgumentParser(description="Show a clip's post text and check it against the platform rules.")
    parser.add_argument("--channel", required=True)
    parser.add_argument("--video", type=int, help="One video ID")
    parser.add_argument("--waiting", action="store_true", help="Summarise every waiting draft")
    options = parser.parse_args(arguments)
    config = load_channel_config(options.channel)
    if options.video:
        ids = [options.video]
    elif options.waiting:
        ids = [row["id"] for row in get_videos_by_status("drafted", options.channel)]
    else:
        parser.error("Give --video ID or --waiting.")
    problems = 0
    for video_id in ids:
        video = get_video_by_id(video_id)
        clip = get_clip_for_video(video_id)
        if video is None or clip is None:
            continue
        for entry in post_text_report(dict(video), dict(clip), config):
            if options.video:
                print(f"--- {entry['platform']} ---")
                if entry["title"]:
                    print("Title:   " + entry["title"])
                print("Caption:\n" + entry["caption"])
                print("Hashtags: " + " ".join(entry["hashtags"]))
            for error in entry["errors"]:
                problems += 1
                print(f"video {video_id} {entry['platform']}: ERROR {error}")
            for warning in entry["warnings"]:
                print(f"video {video_id} {entry['platform']}: note  {warning}")
    print(f"\nChecked {len(ids)} clip(s); {problems} error(s).")


if __name__ == "__main__":
    main()
