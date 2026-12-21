# =============================================================
# src/clips/permissions.py — the permission tracker
#
# Every streamer on a clips channel is there because they agreed. This
# file shows that record in one table: when permission was given, the
# note about how, whether a proof file (your screenshot) exists, and
# whether it has been taken back.
#
# The record itself lives in the channel YAML (channels/<name>.yaml),
# one entry per streamer:
#     permission_note / permission_date / permission_proof
#     permission_revoked: true        ← the streamer said stop
#     permission_revoked_date / permission_revoked_note
#
# What "revoked" does (enforced in src/clips/settings.py, so no part of
# the program can forget it): the streamer counts as switched off.
# Nothing new of theirs is fetched or recorded, no clip of theirs is
# rendered, and no finished clip of theirs is uploaded, including clips
# that were already approved. Clips that are already public stay up
# (taking those down is done on the platform, by hand).
#
# Commands:
#   python -m src.clips.permissions --channel twitch_clips            # the table
#   python -m src.clips.permissions --channel twitch_clips revoke NAME --note "asked in a DM to stop"
#   python -m src.clips.permissions --channel twitch_clips restore NAME
# revoke/restore change only that streamer's lines in the YAML, keep every
# comment, and save the old file next to it as <name>.yaml.bak first.
# =============================================================

import argparse
import fcntl
import tempfile
from contextlib import contextmanager

import yaml
import os
import re
import shutil
from datetime import date
from pathlib import Path

from src.storage.database import get_connection

REVOKE_KEYS = ("permission_revoked", "permission_revoked_date", "permission_revoked_note")


def streamer_status(streamer):
    """
    Describe a streamer's permission in one word.

    Args:
        streamer (ApprovedStreamer): One entry from the channel YAML.

    Returns:
        str: "revoked", "active", or "paused" (permission stands, but the
             entry is switched off with enabled: false).
    """
    if streamer.permission_revoked:
        return "revoked"
    if streamer.enabled:
        return "active"
    return "paused"


def clip_counts(channel):
    """
    Count each streamer's clips by status.

    Args:
        channel (str): The clips channel.

    Returns:
        dict: {(platform, lower-case login): {"waiting", "approved", "posted"}}.
    """
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT lower(c.streamer) AS streamer, c.platform, v.status, COUNT(*) AS count
            FROM clips c JOIN videos v ON v.id = c.video_id WHERE c.channel=? GROUP BY 1, 2, 3""", (channel,)).fetchall()
    finally:
        connection.close()
    names = {"drafted": "waiting", "approved": "approved", "posted": "posted"}
    counts = {}
    for row in rows:
        if row["status"] not in names:
            continue
        entry = counts.setdefault((row["platform"], row["streamer"]), {"waiting": 0, "approved": 0, "posted": 0})
        entry[names[row["status"]]] += row["count"]
    return counts


def permission_rows(channel, config):
    """
    Build the tracker table for one clips channel.

    Args:
        channel (str): The clips channel.
        config (dict): The channel YAML.

    Returns:
        list[dict]: One row per streamer: {"username", "display_name", "platform",
            "status", "granted", "note", "proof" (path or ""), "proof_exists",
            "revoked_date", "revoked_note", "waiting", "approved", "posted",
            "blocked" (approved clips that will not be posted because of a revocation)}.
    """
    from src.clips.settings import load_clip_settings

    settings = load_clip_settings(config)
    counts = clip_counts(channel)
    rows = []
    for streamer in settings.streamers:
        numbers = counts.get((streamer.platform, streamer.username.lower()), {"waiting": 0, "approved": 0, "posted": 0})
        status = streamer_status(streamer)
        rows.append({
            "username": streamer.username, "display_name": streamer.display_name or streamer.username,
            "platform": streamer.platform, "status": status,
            "granted": streamer.permission_date.isoformat(), "note": streamer.permission_note,
            "proof": streamer.permission_proof,
            "proof_exists": bool(streamer.permission_proof) and os.path.exists(streamer.permission_proof),
            "revoked_date": streamer.permission_revoked_date.isoformat() if streamer.permission_revoked_date else "",
            "revoked_note": streamer.permission_revoked_note,
            "waiting": numbers["waiting"], "approved": numbers["approved"], "posted": numbers["posted"],
            "blocked": numbers["approved"] if status == "revoked" else 0,
        })
    return rows


# ---------------------------------------------------------------------------
# Changing the YAML text for one streamer (comments are kept)
# ---------------------------------------------------------------------------

def streamer_block(lines, username, platform=None):
    """
    Find the lines of one streamer's entry in the channel YAML text.

    An entry is one item of the `streamers:` list: it starts at a line
    beginning with "- " and runs until the next item or the end of the list.
    The `username:` line may be anywhere inside it.

    Args:
        lines (list[str]): The file's lines.
        username (str): The streamer's login (upper/lower case does not matter).

    Returns:
        tuple: (first line index, index after the last line, indent of the
               entry's keys), or None when the streamer is not in the file.
    """
    wanted = username.strip().lower()
    # 1. Find where the streamers list starts.
    list_start = None
    for index, line in enumerate(lines):
        if re.match(r"^streamers:\s*(#.*)?$", line):
            list_start = index + 1
            break
    if list_start is None:
        return None
    # 2. Split the list into items: each starts with "<spaces>- ".
    items = []
    item_indent = None
    list_end = len(lines)
    for index in range(list_start, len(lines)):
        line = lines[index]
        if not line.strip() or line.lstrip().startswith("#"):
            continue   # blank lines and comments belong to whatever surrounds them
        dash = re.match(r"^(\s*)-\s", line)
        if dash and (item_indent is None or dash.group(1) == item_indent):
            item_indent = dash.group(1)
            items.append(index)
        elif item_indent is None or len(line) - len(line.lstrip()) <= len(item_indent):
            # A line that is not indented under an item: the list has ended.
            list_end = index
            break
    # 3. Check the platform too, since two creators can share a login.
    matches = []
    for number, start in enumerate(items):
        end = items[number + 1] if number + 1 < len(items) else list_end
        # Comment lines just above the next item belong to that next item, not to this one.
        while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
            end -= 1
        for index in range(start, end):
            match = re.match(r'^\s*(?:-\s+)?username:\s*["\']?([A-Za-z0-9_-]+)["\']?', lines[index])
            if match and match.group(1).lower() == wanted:
                # Keys of the entry line up two spaces in from the dash.
                item = yaml.safe_load("\n".join(lines[start:end]))[0]
                if not platform or item.get("platform", "twitch") == platform:
                    matches.append((start, end, item_indent + "  "))
                break
    if len(matches) > 1:
        raise ValueError("This login appears more than once. Choose --platform twitch, kick or youtube.")
    return matches[0] if matches else None


def without_revocation(lines, block):
    """
    Remove a streamer's revocation lines from the YAML text.

    Args:
        lines (list[str]): The file's lines.
        block (tuple): From streamer_block().

    Returns:
        list[str]: The lines without that entry's permission_revoked* keys.
    """
    start, end, _ = block
    kept = []
    for index, line in enumerate(lines):
        key = line.strip().split(":", 1)[0]
        if start <= index < end and key in REVOKE_KEYS:
            continue
        kept.append(line)
    return kept


@contextmanager
def channel_lock(path):
    """Hold a stable lock across a complete channel read, edit and atomic replacement."""
    with Path(str(path) + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def replace_channel(path, text):
    """Write validated YAML beside the original and replace it atomically. Return nothing."""
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as temp:
        temp.write(text)
    os.replace(temp.name, path)


def change_revocation(yaml_path, username, revoke, note="", when=None, platform=None):
    """Lock a channel file and return a message for the selected platform and streamer."""
    with channel_lock(yaml_path):
        return edit_revocation(yaml_path, username, revoke, note, when, platform)


def edit_revocation(yaml_path, username, revoke, note, when, platform):
    """
    Mark a streamer's permission as revoked (or restore it) in the channel YAML.

    Only that streamer's entry changes; every other line and comment stays
    exactly as it was. The old file is copied to <name>.yaml.bak first, and
    the new text is checked by loading it before it replaces the file.

    Args:
        yaml_path (str or Path): The channel YAML file.
        username (str): The streamer's login.
        revoke (bool): True = revoke, False = restore.
        note (str): How you were told (saved with a revocation).
        when (date or None): The day; None = today.

    Returns:
        str: A sentence saying what was done.

    Raises:
        ValueError: If the streamer is not in the file, or the changed file
                    would not load (the original is then left untouched).
    """
    import yaml

    from src.clips.settings import load_clip_settings

    path = Path(yaml_path)
    lines = path.read_text(encoding="utf-8").split("\n")
    block = streamer_block(lines, username, platform)
    if block is None:
        raise ValueError(f"'{username}' is not in {path.name}.")
    lines = without_revocation(lines, block)
    block = streamer_block(lines, username, platform)
    if revoke:
        start, end, indent = block
        # Put the new lines right after the permission date, where the permission record is.
        position = start + 1
        for index in range(start, end):
            if lines[index].strip().startswith("permission_date:"):
                position = index + 1
        day = (when or date.today()).isoformat()
        safe_note = note.replace('"', "'").replace("\n", " ")[:300]
        added = [f'{indent}permission_revoked: true            # permission taken back: nothing new is fetched or posted',
                 f'{indent}permission_revoked_date: "{day}"   # the day you were told']
        if safe_note:
            added.append(f'{indent}permission_revoked_note: "{safe_note}" # how you were told')
        lines = lines[:position] + added + lines[position:]
    text = "\n".join(lines)
    # Check the result BEFORE writing it: a file that does not load must never replace a good one.
    config = yaml.safe_load(text)
    try:
        load_clip_settings(config)
    except ValueError as error:
        raise ValueError(f"The change was NOT saved because the file would not load afterwards: {error}") from error
    shutil.copyfile(path, str(path) + ".bak")
    replace_channel(path, text)
    if revoke:
        return (f"Permission of '{username}' is marked revoked in {path.name}. Nothing new of theirs will be "
                "fetched, rendered or posted. Also update the permissions table in docs/DECISIONS.md.")
    return f"Permission of '{username}' is restored in {path.name}."


def main(arguments=None):
    """
    Command line: show the tracker, or revoke / restore one streamer.

    Args:
        arguments (list[str] or None): For tests.
    """
    from src.dashboard.settings import CHANNEL_FOLDER, channel_config

    parser = argparse.ArgumentParser(description="Streamer permission tracker.")
    parser.add_argument("--channel", required=True, help="The clips channel, e.g. twitch_clips")
    parser.add_argument("command", nargs="?", choices=["list", "revoke", "restore"], default="list")
    parser.add_argument("streamer", nargs="?", help="revoke/restore: the streamer's login")
    parser.add_argument("--platform", choices=["twitch", "kick", "youtube"])
    parser.add_argument("--note", default="", help="revoke: how you were told")
    options = parser.parse_args(arguments)
    if options.command in ("revoke", "restore"):
        if not options.streamer:
            parser.error("Give the streamer's login.")
        path = Path(CHANNEL_FOLDER) / f"{options.channel}.yaml"
        print(change_revocation(path, options.streamer, options.command == "revoke", options.note, platform=options.platform))
        return
    for row in permission_rows(options.channel, channel_config(options.channel)):
        proof = "proof file found" if row["proof_exists"] else ("proof file MISSING" if row["proof"] else "no proof file")
        line = (f"{row['username']:<18} {row['platform']:<8} {row['status']:<8} granted {row['granted']}  {proof}  "
                f"waiting {row['waiting']}, approved {row['approved']}, posted {row['posted']}")
        if row["status"] == "revoked":
            line += f"  REVOKED {row['revoked_date']} {row['revoked_note']}"
        print(line)


if __name__ == "__main__":
    main()
