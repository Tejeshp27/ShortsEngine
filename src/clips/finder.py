"""Check permission, fingerprint and cache a video supplied by its owner."""

import hashlib
import os
import re
import shutil

from src.clips.settings import (
    credit_for,
    find_approved_streamer,
    load_clip_settings,
)
from src.clips.store import is_clip_saved, save_found_clip, update_clip

CLIP_CACHE_FOLDER = os.path.join("cache", "clips")

# Video file types accepted by the upload command.
UPLOAD_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm")


def clip_file_path(source, clip_id, extension=".mp4"):
    """
    Decide where a clip's video file is kept.

    Args:
        source (str): "twitch" or "upload".
        clip_id (str): The clip's ID (anything unsafe in a file name is replaced).
        extension (str): The file ending, e.g. ".mp4".

    Returns:
        str: For example "cache/clips/twitch/FunnyClip-abc123.mp4".
    """
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", clip_id)[:120]
    return os.path.join(CLIP_CACHE_FOLDER, source, safe_id + extension)


def file_fingerprint(path):
    """
    Make a fingerprint (SHA-256 hash) of a file's contents.

    Two identical files always get the same fingerprint, so the same
    upload is recognised even under a different name.

    Args:
        path (str): The file.

    Returns:
        str: 64 hexadecimal characters.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        # Read 1 MB at a time so a large video never fills the memory.
        piece = file.read(1024 * 1024)
        while piece:
            digest.update(piece)
            piece = file.read(1024 * 1024)
    return digest.hexdigest()


def add_uploaded_video(channel_key, config, file_path, streamer_name, platform, i_own_this, note=""):
    """
    Add a clip file you were given by an approved streamer (mainly for Kick).

    Kick has no official clip API, so a Kick streamer sends you the
    file and this adds it to the pipeline. It works for an approved
    Twitch streamer's file too (for example a moment they sent you).

    Args:
        channel_key (str): The clips channel.
        config (dict): The channel's YAML settings.
        file_path (str): The video file on this computer.
        streamer_name (str): The approved streamer's login.
        platform (str): "kick" or "twitch" — where that streamer streams.
        i_own_this (bool): Must be True: you confirm the file came from the
                           streamer (or you made it) and you may use it.
        note (str): Optional note, e.g. "sent by DM on 2026-11-18".

    Returns:
        int or None: The new clip's ID, or None if this exact file was added before.

    Raises:
        StreamerNotApproved: If the streamer is not on the approved list.
        ValueError: If the confirmation is missing or the file is unusable.
    """
    from src.video.clip_render import probe_video

    settings = load_clip_settings(config)
    streamer = find_approved_streamer(settings, streamer_name, channel_key, platform)
    if not i_own_this:
        raise ValueError("Uploaded clips need --i-own-this: confirm the file came from the "
                         "streamer (or you made it) and you have permission to use it.")
    if not os.path.isfile(file_path):
        raise ValueError(f"File not found: {file_path}")
    extension = os.path.splitext(file_path)[1].lower()
    if extension not in UPLOAD_EXTENSIONS:
        raise ValueError(f"Use a video file ({', '.join(UPLOAD_EXTENSIONS)}).")

    fingerprint = file_fingerprint(file_path)
    if is_clip_saved("upload", fingerprint):
        return None

    details = probe_video(file_path)
    cached_path = clip_file_path("upload", fingerprint[:32], extension)
    os.makedirs(os.path.dirname(cached_path), exist_ok=True)
    shutil.copyfile(file_path, cached_path)

    ownership = "File added with --i-own-this"
    if note:
        ownership += f": {note}"
    clip_id = save_found_clip(channel_key, {
        "source": "upload",
        "source_clip_id": fingerprint,
        "streamer": streamer.username,
        "platform": streamer.platform,
        "credit_text": credit_for(streamer),
        "title": os.path.splitext(os.path.basename(file_path))[0][:200],
        "duration_seconds": details["duration"],
        "ownership_note": ownership,
    })
    update_clip(clip_id, status="downloaded", file_path=cached_path)
    return clip_id
