# =============================================================
# src/storage/backups.py — a daily copy of the database
#
# The database (shortsengine.db) holds everything that cannot be made
# again: review decisions, costs, which video was posted where. This
# file makes one safe copy per day and keeps the newest 14.
#
# How the copy is made: SQLite's own "online backup" (connection.backup).
# Unlike copying the file, it gives a complete, consistent database even
# while the dashboard or a job is writing to it. The copy is then checked
# with SQLite's integrity check before it replaces nothing and is simply
# added to the backup folder.
#
# Only files this code made (shortsengine-YYYY-MM-DD.db in the daily
# folder) are ever deleted when old ones are thinned out. Backups made by
# hand, with any other name or in any other folder, are never touched.
#
# Run by the supervisor once a day (src/clips/maintenance.py), or by hand:
#   python -m src.storage.backups
# Restore: stop the dashboard and supervisor, then copy a backup file
# over shortsengine.db.
# =============================================================

import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from src.storage import database

DEFAULT_FOLDER = Path("cache") / "backups" / "daily"
DEFAULT_KEEP = 14

# The only file names this code creates, and so the only ones it may delete.
BACKUP_NAME = re.compile(r"^shortsengine-(\d{4}-\d{2}-\d{2})\.db$")


def backup_path(folder, day):
    """
    Build the file name of one day's backup.

    Args:
        folder (Path or str): The backup folder.
        day (str): The date, "YYYY-MM-DD".

    Returns:
        Path: For example cache/backups/daily/shortsengine-2026-11-29.db.
    """
    return Path(folder) / f"shortsengine-{day}.db"


def list_backups(folder=DEFAULT_FOLDER):
    """
    List the daily backups, newest first.

    Args:
        folder (Path or str): The backup folder.

    Returns:
        list[dict]: {"path", "day", "bytes"} for each file whose name matches
                    the daily pattern (other files are ignored).
    """
    folder = Path(folder)
    found = []
    if not folder.is_dir():
        return found
    for path in folder.iterdir():
        match = BACKUP_NAME.match(path.name)
        if match and path.is_file():
            found.append({"path": path, "day": match.group(1), "bytes": path.stat().st_size})
    found.sort(key=lambda item: item["day"], reverse=True)
    return found


def copy_is_healthy(path):
    """
    Ask SQLite to check a database file from end to end.

    Args:
        path (Path or str): The database file to check.

    Returns:
        bool: True when SQLite's integrity check answers "ok".
    """
    try:
        connection = sqlite3.connect(str(path))
        try:
            answer = connection.execute("PRAGMA integrity_check").fetchone()
        finally:
            connection.close()
    except sqlite3.DatabaseError:
        return False
    return answer is not None and answer[0] == "ok"


def backup_database(folder=DEFAULT_FOLDER, day=None, source_path=None):
    """
    Make today's backup (if it does not exist yet).

    Args:
        folder (Path or str): The backup folder (created when missing).
        day (str or None): The date to name it after; None = today (UTC).
        source_path (str or None): The database to copy; None = the live one.

    Returns:
        dict: {"made": bool, "path": Path or None, "reason": str}.
              made is False when today's backup already exists, the database
              file is missing, or the copy failed its health check (a bad
              copy is deleted, never kept).
    """
    folder = Path(folder)
    day = day or datetime.now(timezone.utc).date().isoformat()
    source_path = source_path or database.DB_PATH
    target = backup_path(folder, day)
    if target.exists():
        return {"made": False, "path": target, "reason": "today's backup already exists"}
    if not os.path.exists(source_path):
        return {"made": False, "path": None, "reason": f"database not found: {source_path}"}
    folder.mkdir(parents=True, exist_ok=True)
    # Write under a ".part" name first: a half-written file never looks like a backup.
    partial = target.with_suffix(".db.part")
    partial.unlink(missing_ok=True)
    source = sqlite3.connect(str(source_path), timeout=30)
    try:
        copy = sqlite3.connect(str(partial))
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    if not copy_is_healthy(partial):
        partial.unlink(missing_ok=True)
        return {"made": False, "path": None, "reason": "the copy failed SQLite's integrity check and was removed"}
    os.replace(partial, target)
    return {"made": True, "path": target, "reason": "backup made and checked"}


def prune_backups(folder=DEFAULT_FOLDER, keep=DEFAULT_KEEP):
    """
    Delete the oldest daily backups, keeping the newest `keep`.

    Args:
        folder (Path or str): The backup folder.
        keep (int): How many to keep (never fewer than 1).

    Returns:
        list[Path]: The files that were deleted. Only files named
                    shortsengine-YYYY-MM-DD.db in this folder can be on it.
    """
    keep = max(1, int(keep))
    removed = []
    for item in list_backups(folder)[keep:]:
        item["path"].unlink()
        removed.append(item["path"])
    return removed


def run_daily_backup(folder=DEFAULT_FOLDER, keep=DEFAULT_KEEP, day=None, source_path=None):
    """
    Make today's backup and thin out old ones (the supervisor's daily call).

    Old backups are only deleted after a healthy new one exists, so a day
    on which the backup fails never reduces what is kept.

    Args:
        folder (Path or str): The backup folder.
        keep (int): How many daily backups to keep.
        day (str or None): For tests; None = today (UTC).
        source_path (str or None): For tests; None = the live database.

    Returns:
        dict: backup_database()'s answer plus "removed" (deleted file names)
              and "kept" (how many daily backups exist now).
    """
    result = backup_database(folder, day, source_path)
    removed = []
    if result["made"]:
        for path in prune_backups(folder, keep):
            removed.append(path.name)
    result["removed"] = removed
    result["kept"] = len(list_backups(folder))
    return result


def newest_backup_age_hours(folder=DEFAULT_FOLDER, now=None):
    """
    Say how old the newest daily backup is (for the health page).

    Args:
        folder (Path or str): The backup folder.
        now (float or None): Current time in seconds (tests pass a fixed value).

    Returns:
        float or None: Hours since the newest backup file was written, or
        None when there is no daily backup yet.
    """
    import time

    backups = list_backups(folder)
    if not backups:
        return None
    now = time.time() if now is None else now
    return max(0.0, (now - backups[0]["path"].stat().st_mtime) / 3600)


if __name__ == "__main__":
    answer = run_daily_backup()
    print(f"{answer['reason']}: {answer['path']} (daily backups kept: {answer['kept']}, removed: {answer['removed']})")
