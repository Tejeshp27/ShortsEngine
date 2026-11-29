# =============================================================
# src/dashboard/retries.py — retries with backoff for background jobs
#
# Jobs fail for boring reasons: the Mac went to sleep, FFmpeg hiccupped,
# a site did not answer. Two rules keep the queue healthy without anyone
# watching:
#
# 1. ONE-OFF JOBS that are free and safe to repeat (re-cutting a clip,
#    finding clips, collecting statistics) are started again
#    automatically, at most `max_retries` times, waiting longer each
#    time (1 minute, 2 minutes, 4 minutes...). This waiting pattern is
#    called "exponential backoff": a problem that needs time to clear
#    gets more time with every failure.
#
#    Jobs that could spend money or post something are NEVER repeated
#    automatically: "publish" could post a video twice, and a writing
#    job could pay twice. A person restarts those.
#
# 2. SCHEDULED JOBS (the clip pipeline, discovery, the autopilot judge)
#    are queued again by the supervisor anyway. When they keep failing,
#    the supervisor waits longer between tries instead of failing every
#    two minutes for ever.
#
# Every retry is its own row in the jobs table ("attempt" 2, 3...) that
# points back at the job it repeats ("retry_of"), so the history on the
# Activity page stays complete. Settings: config/runtime.yaml `retries:`.
# =============================================================

import json
from datetime import datetime, timedelta, timezone

from src.storage.database import get_connection

# Job results that count as "it did not work".
FAILED_STATUSES = ("failed", "interrupted")

# Kinds that are free and safe to run twice. Checked again in code so a
# typo in the YAML can never add "publish" or a paid kind to the list.
SAFE_RETRY_KINDS = ("clip_render", "clip_discovery", "sync", "discover")

DEFAULTS = {"kinds": ["clip_render", "clip_discovery", "sync"], "max_retries": 2, "base_seconds": 60,
            "max_seconds": 3600, "retry_window_hours": 24, "scheduled_base_seconds": 120,
            "alert_after_failures": 3}


def retry_settings(values=None):
    """
    Combine the defaults with the `retries:` section of config/runtime.yaml.

    Args:
        values (dict or None): The YAML section (None = read the file).

    Returns:
        dict: The settings, with every kind checked against SAFE_RETRY_KINDS.
    """
    if values is None:
        from src.clips.maintenance import runtime_section
        values = runtime_section("retries")
    settings = dict(DEFAULTS)
    for key, value in (values or {}).items():
        if key in settings and value is not None:
            settings[key] = value
    kinds = []
    for kind in settings["kinds"]:
        if kind in SAFE_RETRY_KINDS:
            kinds.append(kind)
    settings["kinds"] = kinds
    settings["max_retries"] = max(0, min(5, int(settings["max_retries"])))
    return settings


def backoff_seconds(failures, base_seconds, max_seconds):
    """
    Work out how long to wait after a number of failures in a row.

    Args:
        failures (int): How many times in a row it has failed (1 = first failure).
        base_seconds (float): The wait after the first failure.
        max_seconds (float): The longest wait there may ever be.

    Returns:
        float: Seconds to wait. It doubles with each failure up to the limit.

    Example:
        backoff_seconds(1, 60, 3600)  # → 60
        backoff_seconds(3, 60, 3600)  # → 240
        backoff_seconds(9, 60, 3600)  # → 3600
    """
    if failures <= 0:
        return 0.0
    # min(failures, 20) keeps the power small: 2 ** 1000 would be a needlessly huge number.
    return float(min(max_seconds, base_seconds * 2 ** (min(failures, 20) - 1)))


def seconds_since(time_text, now=None):
    """
    Count the seconds since a saved UTC time.

    Args:
        time_text (str): For example "2026-11-29T05:12:00+00:00".
        now (datetime or None): The current time (tests pass a fixed one).

    Returns:
        float: Seconds that have passed (0 when the text cannot be read).
    """
    now = now or datetime.now(timezone.utc)
    try:
        then = datetime.fromisoformat(time_text)
    except (TypeError, ValueError):
        return 0.0
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return max(0.0, (now - then).total_seconds())


def failure_streak(connection, channel, kind):
    """
    Count how many times in a row a kind of job has just failed for a channel.

    Args:
        connection: An open SQLite connection.
        channel (str): The channel.
        kind (str): The job kind, e.g. "clip_pipeline".

    Returns:
        tuple: (failures in a row, time text of the newest failure or "").
               A success ends the streak. Jobs still queued or running are skipped.
    """
    rows = connection.execute("""SELECT status, updated_at FROM jobs WHERE channel=? AND kind=?
        AND status NOT IN ('queued', 'running') ORDER BY created_at DESC LIMIT 30""", (channel, kind)).fetchall()
    streak = 0
    newest = ""
    for row in rows:
        if row["status"] not in FAILED_STATUSES:
            break
        streak += 1
        if not newest:
            newest = row["updated_at"]
    return streak, newest


def scheduled_wait(channel, kind, now=None, settings=None):
    """
    Say how long the supervisor should still wait before queuing a scheduled job again.

    Args:
        channel (str): The channel.
        kind (str): "clip_pipeline", "clip_discovery", "autopilot"...
        now (datetime or None): For tests.
        settings (dict or None): From retry_settings().

    Returns:
        float: Seconds left to wait; 0 = go ahead (the last run worked, or
               enough time has passed since the latest failure).
    """
    settings = settings or retry_settings()
    connection = get_connection()
    try:
        streak, newest = failure_streak(connection, channel, kind)
    finally:
        connection.close()
    if streak == 0:
        return 0.0
    wait = backoff_seconds(streak, settings["scheduled_base_seconds"], settings["max_seconds"])
    return max(0.0, wait - seconds_since(newest, now))


def jobs_to_retry(connection, settings, now=None):
    """
    Find failed one-off jobs that are due for an automatic retry.

    Args:
        connection: An open SQLite connection.
        settings (dict): From retry_settings().
        now (datetime or None): For tests.

    Returns:
        list[dict]: Job rows (oldest first) that failed recently, are of a safe
                    kind, have retries left, were not retried yet, and have
                    waited out their backoff.
    """
    if not settings["kinds"] or settings["max_retries"] == 0:
        return []
    marks = ",".join("?" for _ in settings["kinds"])
    rows = connection.execute(f"""SELECT * FROM jobs WHERE status IN ('failed', 'interrupted') AND dry_run=0
        AND retry_state='' AND kind IN ({marks}) ORDER BY created_at""", settings["kinds"]).fetchall()
    due = []
    for row in rows:
        job = dict(row)
        waited = seconds_since(job["updated_at"], now)
        if waited > settings["retry_window_hours"] * 3600:
            continue   # an old failure is history, not something to wake up
        if job["attempt"] > settings["max_retries"]:
            continue
        if waited < backoff_seconds(job["attempt"], settings["base_seconds"], settings["max_seconds"]):
            continue
        due.append(job)
    return due


def mark_retry(job_id, state):
    """
    Remember what happened to a failed job's retry, so it is decided only once.

    Args:
        job_id (str): The failed job.
        state (str): "queued" or "gave up: <why>".
    """
    connection = get_connection()
    try:
        connection.execute("UPDATE jobs SET retry_state=? WHERE id=?", (state[:300], job_id))
        connection.commit()
    finally:
        connection.close()


def queue_due_retries(now=None, settings=None):
    """
    Start a new attempt for every failed job that is due (the supervisor calls this each tick).

    Args:
        now (datetime or None): For tests.
        settings (dict or None): From retry_settings().

    Returns:
        list[str]: The IDs of the new jobs.
    """
    from src.dashboard import jobs

    settings = settings or retry_settings()
    connection = get_connection()
    try:
        due = jobs_to_retry(connection, settings, now)
    finally:
        connection.close()
    started = []
    for job in due:
        payload = json.loads(job["payload"] or "{}")
        # enqueue_job saves a fresh copy of the channel settings itself.
        payload.pop("config", None)
        attempt = job["attempt"] + 1
        try:
            # The submission ID is built from the failed job and the attempt number, so the
            # same retry can never be queued twice (enqueue_job returns the first one instead).
            new_id, created = jobs.enqueue_job(job["channel"], job["kind"], payload, False,
                                               f"retry-{job['id']}-{attempt}")
        except ValueError as error:
            # For example: the video was deleted, or another job for it is already running.
            mark_retry(job["id"], f"gave up: {error}")
            continue
        connection = get_connection()
        try:
            connection.execute("UPDATE jobs SET attempt=?, retry_of=? WHERE id=?", (attempt, job["id"], new_id))
            connection.commit()
        finally:
            connection.close()
        mark_retry(job["id"], "queued")
        if created:
            jobs.launch_job(new_id)
            started.append(new_id)
    return started


def repeated_failures(settings=None):
    """
    List the kinds of job that have failed several times in a row (for alerts).

    Args:
        settings (dict or None): From retry_settings().

    Returns:
        list[dict]: {"channel", "kind", "failures", "last_error"} for every
                    channel and kind whose streak reached `alert_after_failures`.
    """
    settings = settings or retry_settings()
    connection = get_connection()
    found = []
    try:
        # Only kinds that ran in the last week: an old, abandoned kind of job is not news.
        week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
        pairs = connection.execute("SELECT DISTINCT channel, kind FROM jobs WHERE created_at >= ?",
                                   (week_ago,)).fetchall()
        for pair in pairs:
            streak, _ = failure_streak(connection, pair["channel"], pair["kind"])
            if streak >= settings["alert_after_failures"]:
                last = connection.execute("""SELECT error FROM jobs WHERE channel=? AND kind=?
                    AND status IN ('failed', 'interrupted') ORDER BY created_at DESC LIMIT 1""",
                    (pair["channel"], pair["kind"])).fetchone()
                found.append({"channel": pair["channel"], "kind": pair["kind"], "failures": streak,
                              "last_error": (last["error"] if last else "")[:200]})
    finally:
        connection.close()
    return found
