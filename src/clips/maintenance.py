# =============================================================
# src/clips/maintenance.py — the supervisor's housekeeping
#
# The supervisor (src/clips/runtime.py) wakes up every few seconds. On
# each wake-up it calls run_due_maintenance(), which does the slow
# housekeeping only when it is due:
#
#   every wake-up   start retries for failed jobs that are due
#                   (src/dashboard/retries.py)
#   once a day      back up the database and keep the newest 14 copies
#                   (src/storage/backups.py)
#   once a day      tidy away old untracked renders and orphan cache
#                   files, only while no job is running (src/clips/cleanup.py)
#   once a day      ask the platforms' official APIs whether a post was
#                   removed or restricted, and look for a sudden drop in
#                   reach; a finding pauses that channel's posting
#                   (src/analytics/account_health.py)
#
# "When did each task last run" is saved in output/runtime/maintenance.json,
# so a restart or reboot neither skips a day nor repeats one.
# Every task is wrapped so that one failing task never stops the others
# or the supervisor itself. Settings: config/runtime.yaml.
# =============================================================

import json
import os
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
STATE_FILE = ROOT / "output" / "runtime" / "maintenance.json"
RUNTIME_YAML = ROOT / "config" / "runtime.yaml"

BACKUP_DEFAULTS = {"enabled": True, "keep": 14, "folder": "cache/backups/daily"}


def runtime_section(name):
    """
    Read one section of config/runtime.yaml.

    Args:
        name (str): The section, e.g. "retries", "backups" or "cleanup".

    Returns:
        dict: The section's settings ({} when the file or section is missing).
    """
    if not RUNTIME_YAML.exists():
        return {}
    values = yaml.safe_load(RUNTIME_YAML.read_text(encoding="utf-8")) or {}
    section = values.get(name)
    return section if isinstance(section, dict) else {}


def backup_settings(values=None):
    """
    Combine the defaults with the `backups:` section of config/runtime.yaml.

    Args:
        values (dict or None): The YAML section (None = read the file).

    Returns:
        dict: {"enabled", "keep" (1-60), "folder"}.
    """
    settings = dict(BACKUP_DEFAULTS)
    for key, value in (runtime_section("backups") if values is None else values).items():
        if key in settings and value is not None:
            settings[key] = value
    settings["keep"] = max(1, min(60, int(settings["keep"])))
    return settings


def read_state(path=None):
    """
    Read when each housekeeping task last ran.

    Args:
        path (Path or None): The state file (tests pass a temporary one).

    Returns:
        dict: {task name: seconds since 1970}; {} when nothing ran yet or the
              file is unreadable (the tasks then simply run).
    """
    path = Path(path or STATE_FILE)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(state, path=None):
    """
    Save the task times (written to a temporary name first, then renamed,
    so a crash never leaves half a file).

    Args:
        state (dict): {task name: seconds since 1970}.
        path (Path or None): The state file.
    """
    path = Path(path or STATE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".json.part")
    partial.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(partial, path)


def is_due(state, task, every_hours, now):
    """
    Check whether a task should run now.

    Args:
        state (dict): From read_state().
        task (str): The task's name.
        every_hours (float): How often it runs.
        now (float): Current time in seconds.

    Returns:
        bool: True when it never ran, or last ran at least `every_hours` ago.
    """
    last = state.get(task)
    return last is None or now - float(last) >= every_hours * 3600


def run_due_maintenance(now=None, busy=False, root=None):
    """
    Do the housekeeping that is due (called by the supervisor on every wake-up).

    Everything it reads or writes on disk is inside `root`: the state file, the
    backup folder and the folders that are tidied. The supervisor passes its
    own project folder, so a test that runs the supervisor in a temporary
    folder can never reach the real project's files.

    Args:
        now (float or None): Current time in seconds (tests pass a fixed value).
        busy (bool): True while a job or an upload is running; the cleanup then waits.
        root (Path or None): The project folder (None = this installation).

    Returns:
        dict: What happened, by task: {"retries": [job ids], "backup": {...},
              "cleanup": {...}, "errors": {task: message}}. Tasks that were
              not due are simply not in it.
    """
    from src.clips import cleanup
    from src.dashboard import retries
    from src.storage import backups

    now = time.time() if now is None else now
    root = Path(root or ROOT)
    state_path = root / STATE_FILE.relative_to(ROOT)
    state = read_state(state_path)
    done = {"errors": {}}

    try:
        started = retries.queue_due_retries()
        if started:
            done["retries"] = started
    except Exception as error:   # housekeeping must never take the supervisor down
        done["errors"]["retries"] = str(error)[:200]

    settings = backup_settings()
    if settings["enabled"] and is_due(state, "backup", 24, now):
        try:
            done["backup"] = backups.run_daily_backup(root / settings["folder"], settings["keep"])
            done["backup"]["path"] = str(done["backup"]["path"] or "")
            state["backup"] = now
        except Exception as error:
            done["errors"]["backup"] = str(error)[:200]
            # Try again in an hour rather than on every wake-up.
            state["backup"] = now - 23 * 3600

    tidy = cleanup.cleanup_settings()
    if tidy["enabled"] and not busy and is_due(state, "cleanup", 24, now):
        try:
            done["cleanup"] = cleanup.run_cleanup(apply=True, settings=tidy, root=root)
            state["cleanup"] = now
        except Exception as error:
            done["errors"]["cleanup"] = str(error)[:200]
            state["cleanup"] = now - 23 * 3600

    from src.analytics import account_health
    if account_health.health_monitor_settings()["enabled"] and is_due(state, "account_health", 24, now):
        try:
            findings = []
            for summary in account_health.check_all_channels():
                if summary["new_events"] or summary["errors"]:
                    findings.append(summary)
            done["account_health"] = findings
            state["account_health"] = now
        except Exception as error:
            done["errors"]["account_health"] = str(error)[:200]
            state["account_health"] = now - 23 * 3600

    if "backup" in done or "cleanup" in done or "account_health" in done or done["errors"]:
        write_state(state, state_path)
    return done
