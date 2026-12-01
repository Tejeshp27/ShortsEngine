# =============================================================
# src/clips/cleanup.py — tidy away old renders that nothing uses
#
# Rendering leaves files behind. Two kinds are safe to tidy up without
# asking:
#
#   1. UNTRACKED RENDERS: an MP4 in output/videos/<channel>/ that no
#      video record points to (for example what is left of a deleted
#      record or a crashed run), once it is older than
#      `untracked_after_days`. It is MOVED to a trash folder together
#      with its small companion files, never deleted here, so it can be
#      taken back.
#   2. ORPHAN CACHE FILES: analysis leftovers next to a saved excerpt
#      that no longer exists (cache/clips/excerpts/clip_N.audio_events.json
#      without clip_N.mp4). They can be worked out again, so they are deleted.
#
# What is NEVER touched, whatever its age:
#   - any video file a record in the database points to: finished clips,
#     clips waiting for review, approved and posted ones
#   - source recordings and saved excerpts
#   - the database and its backups, the golden test clips, models
#
# (Clips that were rejected or posted everywhere are released by
# src/clips/retention.py, and half-written fragments by
# src/clips/runtime.clean_temporary_files; this file does not repeat them.)
#
# Run by the supervisor once a day when no job is running
# (src/clips/maintenance.py). Preview by hand without changing anything:
#   python -m src.clips.cleanup
#   python -m src.clips.cleanup --apply
# =============================================================

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VIDEO_FOLDER = Path("output") / "videos"
EXCERPT_FOLDER = Path("cache") / "clips" / "excerpts"

DEFAULTS = {"enabled": True, "untracked_after_days": 14, "trash_folder": ""}

# Companion files that sit next to a finished clip and share its name.
COMPANION_ENDINGS = (".transcript.json", ".bleeps.json", ".decision.json", ".qa.json", ".layout.png")


def cleanup_settings(values=None):
    """
    Combine the defaults with the `cleanup:` section of config/runtime.yaml.

    Args:
        values (dict or None): The YAML section (None = read the file).

    Returns:
        dict: {"enabled", "untracked_after_days" (at least 3), "trash_folder"}.
    """
    if values is None:
        from src.clips.maintenance import runtime_section
        values = runtime_section("cleanup")
    settings = dict(DEFAULTS)
    for key, value in (values or {}).items():
        if key in settings and value is not None:
            settings[key] = value
    # Never tidy away something made in the last three days, whatever the YAML says.
    settings["untracked_after_days"] = max(3.0, float(settings["untracked_after_days"]))
    return settings


def trash_folder(settings, today=None, root=None):
    """
    Choose where tidied-away files go.

    Args:
        settings (dict): From cleanup_settings().
        today (str or None): The date used in the folder name (tests pass one).
        root (Path or None): The project folder (for the output/trash fallback).

    Returns:
        Path: The channel's own setting, else the Mac's Trash
              (~/.Trash/shortsengine-cleanup-DATE), else output/trash/DATE
              on computers without a Trash (the Linux server later).
    """
    today = today or time.strftime("%Y-%m-%d")
    if settings.get("trash_folder"):
        return Path(os.path.expanduser(str(settings["trash_folder"]))) / f"shortsengine-cleanup-{today}"
    mac_trash = Path.home() / ".Trash"
    if sys.platform == "darwin" and mac_trash.is_dir():
        return mac_trash / f"shortsengine-cleanup-{today}"
    return Path(root or ROOT) / "output" / "trash" / today


def tracked_video_paths(root=None):
    """
    List every video file a database record points to.

    Args:
        root (Path or None): The project folder the saved paths are relative to.

    Returns:
        set[str]: Full, normalised paths. A file on this list is never moved.
    """
    from src.storage.database import get_connection

    root = Path(root or ROOT)

    connection = get_connection()
    try:
        rows = connection.execute("SELECT video_path FROM videos WHERE video_path IS NOT NULL AND video_path != ''"
                                  ).fetchall()
    finally:
        connection.close()
    tracked = set()
    for row in rows:
        tracked.add(str((root / row["video_path"]).resolve()))
    return tracked


def untracked_renders(tracked, older_than_days, now=None, video_folder=None):
    """
    Find old MP4s in the video folder that no record points to.

    Args:
        tracked (set[str]): From tracked_video_paths().
        older_than_days (float): Only files last changed longer ago than this.
        now (float or None): Current time in seconds (tests pass a fixed value).
        video_folder (Path or None): The folder to look in (tests pass a temporary one).

    Returns:
        list[Path]: The files, oldest name first.
    """
    video_folder = Path(video_folder) if video_folder else ROOT / VIDEO_FOLDER
    now = time.time() if now is None else now
    cutoff = now - older_than_days * 86400
    found = []
    if not video_folder.is_dir():
        return found
    for path in sorted(video_folder.rglob("*.mp4")):
        if path.is_symlink() or path.name.endswith((".rendering.mp4", ".edited.mp4")):
            continue   # links are not ours to move; fragments have their own cleaner
        if str(path.resolve()) in tracked:
            continue
        if path.stat().st_mtime < cutoff:
            found.append(path)
    return found


def companions_of(video_path):
    """
    List the small files that belong to a clip (same name, known endings).

    Args:
        video_path (Path): The MP4.

    Returns:
        list[Path]: The companion files that exist.
    """
    base = str(video_path)[:-len(".mp4")]
    found = []
    for ending in COMPANION_ENDINGS:
        companion = Path(base + ending)
        if companion.is_file():
            found.append(companion)
    return found


def orphan_excerpt_files(excerpt_folder=None):
    """
    Find analysis leftovers whose saved excerpt is gone.

    Args:
        excerpt_folder (Path or None): The excerpt folder (tests pass a temporary one).

    Returns:
        list[Path]: Files such as clip_12784.audio_events.json when
                    clip_12784.mp4 no longer exists.
    """
    excerpt_folder = Path(excerpt_folder) if excerpt_folder else ROOT / EXCERPT_FOLDER
    found = []
    if not excerpt_folder.is_dir():
        return found
    for path in sorted(excerpt_folder.iterdir()):
        if not path.is_file() or path.suffix == ".mp4" or path.name.startswith("."):
            continue
        if path.name.endswith(".part"):
            continue   # being written right now, or handled by the fragment cleaner
        # "clip_12784.audio_events.json" belongs to "clip_12784.mp4".
        excerpt = excerpt_folder / (path.name.split(".")[0] + ".mp4")
        if not excerpt.exists():
            found.append(path)
    return found


def database_knows_this_folder(tracked, video_folder):
    """
    Check that the database and the video folder belong together.

    "Untracked" only means something when the database is the one that made
    these videos. If the folder holds videos and the database points at NONE
    of them, it is the wrong database (a test copy, a fresh install, a broken
    file), and moving "untracked" files would move everything.

    Args:
        tracked (set[str]): From tracked_video_paths().
        video_folder (Path): The folder that is about to be tidied.

    Returns:
        bool: True when the folder has no videos at all, or at least one of
              its videos is known to the database.
    """
    any_video = False
    for path in Path(video_folder).rglob("*.mp4"):
        if path.name.endswith((".rendering.mp4", ".edited.mp4")):
            continue
        any_video = True
        if str(path.resolve()) in tracked:
            return True
    return not any_video


def run_cleanup(apply=False, settings=None, now=None, root=None, tracked=None):
    """
    Find (and, with apply=True, tidy away) old renders and orphan cache files.

    Args:
        apply (bool): False = only report what would happen.
        settings (dict or None): From cleanup_settings().
        now (float or None): For tests.
        root (Path or None): The project folder to tidy (tests pass a temporary
            one). The video and excerpt folders are always inside it.
        tracked (set[str] or None): For tests; None = read the database.

    Returns:
        dict: {"applied", "moved": [names], "deleted": [names], "bytes",
               "trash": folder or "", "refused": why nothing was moved, or ""}.
    """
    settings = settings or cleanup_settings()
    root = Path(root or ROOT)
    video_folder = root / VIDEO_FOLDER
    excerpt_folder = root / EXCERPT_FOLDER
    if tracked is None:
        tracked = tracked_video_paths(root)
    report = {"applied": bool(apply), "moved": [], "deleted": [], "bytes": 0, "trash": "", "refused": ""}
    if video_folder.is_dir() and not database_knows_this_folder(tracked, video_folder):
        # Safety stop: see database_knows_this_folder().
        report["refused"] = ("The database does not point at any video in this folder, so it is not the "
                             "database that made them. Nothing was moved.")
        return report
    renders = untracked_renders(tracked, settings["untracked_after_days"], now, video_folder)
    orphans = orphan_excerpt_files(excerpt_folder)
    target = trash_folder(settings, root=root)
    for render in renders:
        for path in [render] + companions_of(render):
            report["bytes"] += path.stat().st_size
            report["moved"].append(path.name)
            if apply:
                target.mkdir(parents=True, exist_ok=True)
                report["trash"] = str(target)
                shutil.move(str(path), str(target / path.name))
    for orphan in orphans:
        report["bytes"] += orphan.stat().st_size
        report["deleted"].append(orphan.name)
        if apply:
            orphan.unlink()
    return report


def main(arguments=None):
    """
    Command line: preview the cleanup, or do it with --apply.

    Args:
        arguments (list[str] or None): For tests.
    """
    parser = argparse.ArgumentParser(description="Tidy away old untracked renders and orphan cache files.")
    parser.add_argument("--apply", action="store_true", help="really move/delete (default: only show)")
    options = parser.parse_args(arguments)
    report = run_cleanup(apply=options.apply)
    verb = "Moved to the trash" if options.apply else "Would move to the trash"
    print(f"{verb}: {len(report['moved'])} file(s) {report['moved'][:10]}")
    verb = "Deleted" if options.apply else "Would delete"
    print(f"{verb}: {len(report['deleted'])} orphan cache file(s) {report['deleted'][:10]}")
    if report["refused"]:
        print("Refused: " + report["refused"])
        return
    print(f"Size: {report['bytes'] / 1e6:.1f} MB" + (f"; trash folder: {report['trash']}" if report["trash"] else ""))


if __name__ == "__main__":
    main()
