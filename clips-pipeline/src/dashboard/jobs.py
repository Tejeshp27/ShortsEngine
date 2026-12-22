# =============================================================
# src/dashboard/jobs.py — work started from the browser
#
# Rendering a clip takes minutes, far too long
# for a web page to wait. So the page saves a "job" in the database
# and starts a separate Python process (worker.py) to do the work.
# The page then shows the job's progress.
#
# Job kinds:
#   sync     — collect follower/view statistics (free)
#   publish  — post one approved video to the channel's platforms
#              (free; only started by the "Post now" button)
#   clip_render — cut a clip video again with a new moment or hook
#              title from the review page (heavy, free: no AI call)
#   clip_discovery — public Twitch clip/VOD metadata only (light, free)
#
# Safety rules, all checked together inside one database lock so two
# clicks at the same moment cannot both slip through:
#   - the same form sent twice creates only one job
#   - automatic heavy work (the clips pipeline) waits for a free slot
#     (`max_in_progress` heavy jobs at a time); the owner's re-cuts are
#     never refused for capacity, only one per clip at a time; light jobs
#     may run beside them, one per channel and kind
#   - the job's spending allowance must fit in today's limit
#   - only a "publish" job posts, and only an approved video
# =============================================================

import json
import os
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone

from src.dashboard.settings import PROJECT_ROOT, channel_config, job_settings
from src.storage.database import get_connection
from src.storage.finance import ROUNDING_TOLERANCE, spent_today, utc_now

JOB_KINDS = ("sync", "publish", "clip_render", "clip_pipeline", "clip_discovery",
             "autopilot", "autopilot_weekly")

# Heavy jobs use a lot of memory and CPU (rendering peaked at 1.1 GB),
# so only `max_in_progress` of them may be active at once.
HEAVY_KINDS = ("clip_render", "clip_pipeline")

# A small extra amount added to every paid allowance for rounding.
ALLOWANCE_CUSHION_USD = 0.01


# ---------------------------------------------------------------------------
# Reading jobs
# ---------------------------------------------------------------------------

def job_record(job_id):
    """
    Get one job, with its options, result, spending and progress messages.

    Args:
        job_id (str): The job's ID.

    Returns:
        dict or None: The job (payload and result decoded from JSON, plus
                      "cost_usd" and "events"), or None if not found.
    """
    connection = get_connection()
    try:
        row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        job = dict(row)
        job["payload"] = json.loads(job["payload"])
        job["result"] = json.loads(job["result"])
        job["cost_usd"] = connection.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM cost_events WHERE job_id = ?", (job_id,)
        ).fetchone()[0]

        job["events"] = []
        for event in connection.execute("SELECT * FROM job_events WHERE job_id = ? ORDER BY id", (job_id,)):
            job["events"].append(dict(event))
        return job
    finally:
        connection.close()


def recent_jobs(limit=20, offset=0, failures_first=False):
    """
    List the newest jobs for the jobs page (without their private options).

    Args:
        limit (int): The most jobs to return.
        offset (int): Number of earlier rows to skip.
        failures_first (bool): Put failed and interrupted jobs above routine activity.

    Returns:
        list[dict]: Each with id, channel, kind, status, stage, progress,
                    dry_run and created_at.
    """
    connection = get_connection()
    try:
        rows = []
        for row in connection.execute("""
            SELECT id, channel, kind, status, stage, progress, dry_run, created_at
            FROM jobs
            ORDER BY (? AND status IN ('failed', 'interrupted')) DESC, created_at DESC, rowid DESC
            LIMIT ? OFFSET ?
        """, (failures_first, limit, offset)):
            rows.append(dict(row))
        return rows
    finally:
        connection.close()


def process_start(pid):
    """Return the OS start time for a process ID, an empty string if gone, or None if unknown."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return ""
    except PermissionError:
        return None
    try:
        result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], capture_output=True,
                                text=True, timeout=3, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() or None


def worker_alive(pid, started):
    """Return whether the original process may still own its slot, even after sleep."""
    if not pid:
        return False
    current = process_start(pid)
    if current == "":
        return False
    # When inspection is unavailable, never start a second worker beside a live one.
    return not current or not started or current == started


def recover_stale_jobs():
    """Mark silent jobs interrupted only after their worker is gone. Return nothing."""
    silent_for = timedelta(seconds=job_settings().stale_after_seconds)
    cutoff = (datetime.now(timezone.utc) - silent_for).isoformat(timespec="seconds")
    connection = get_connection()
    try:
        stale = connection.execute("""
            SELECT id, status, heartbeat_at, worker_pid, worker_started FROM jobs
            WHERE status IN ('queued', 'running') AND heartbeat_at < ?
        """, (cutoff,)).fetchall()
        for job in stale:
            if worker_alive(job["worker_pid"], job["worker_started"]):
                continue
            # A queued worker may have claimed the job since we read the row.
            connection.execute("""
                UPDATE jobs SET status='interrupted', stage='Worker stopped', updated_at=?,
                    error='The worker stopped. Review saved drafts and uncertain spending before retrying.'
                WHERE id=? AND status=? AND heartbeat_at=?
            """, (utc_now(), job["id"], job["status"], job["heartbeat_at"]))
        connection.commit()
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# Spending allowances
# ---------------------------------------------------------------------------

def paid_ai_steps(config, kind, payload):
    """
    List the AI calls a job may make, with each call's worst-case input.

    Args:
        config (dict): The channel's settings.
        kind (str): The job kind.
        payload (dict): The job's options.

    Returns:
        list[tuple]: (purpose, input token ceiling) pairs, e.g. [("clip_pick", 10000)].
    """
    steps = []
    clip_metadata_enabled = (config.get("analysis", {}).get("use_llm", False)
                             or config.get("hook_title", {}).get("use_llm", False))
    if kind == "clip_pipeline" and clip_metadata_enabled:
        from src.clips.settings import load_clip_settings
        settings = load_clip_settings(config)
        count = settings.analysis.max_clips_per_recording * settings.automation.max_recordings_per_run
        count = min(count, config.get("llm", {}).get("max_calls_per_run", 15))
        for index in range(count):
            steps.append(("clip_pick", 10000))
    if kind == "clip_pipeline":
        steps.extend(clip_ranking_steps(config))
    if kind == "autopilot_weekly":
        # The taste-guide proposal, then the held-back test (src/clips/weekly.py).
        steps.append(("taste_guide", 20000))
    if kind in ("autopilot", "autopilot_weekly"):
        # One judge call per clip (src/clips/judge.py): ~6,000 tokens with the contact sheet.
        calls = int((config.get("autopilot") or {}).get("max_judge_calls", 40))
        if payload.get("clips"):
            calls = min(calls, int(payload["clips"]))   # only the clips waiting to be judged
        for index in range(calls):
            steps.append(("clip_judge", 12000))
    return steps


# Worst-case input sizes (UTF-8 bytes, an upper bound on tokens) for the clip
# ranking calls: the editor reads up to ~10 moments with context; the scout
# reads a whole recorded chunk (about 25 KB per 30 minutes of talking).
CLIP_EDITOR_INPUT_CEILING = 40000
CLIP_SCOUT_INPUT_CEILING = 60000

# Paid steps whose model and answer size differ from the job's other steps:
# purpose → (model setting in `models:`, answer token limit or a function of the settings).
CLIP_RANKING_PURPOSES = ("clip_editor", "clip_scout")


def clip_ranking_steps(config):
    """
    List the ranking calls one clip pipeline job may make (editor model and scout).

    Args:
        config (dict): The clips channel's settings.

    Returns:
        list[tuple]: (purpose, input ceiling) pairs; empty when the editor model is off.
    """
    from src.clips.settings import is_clips_channel, load_clip_settings

    if not is_clips_channel(config):
        return []
    ranking = load_clip_settings(config).ranking
    if not ranking.enabled or not ranking.use_editor_model:
        return []
    steps = []
    if ranking.scout_moments:
        steps.append(("clip_scout", CLIP_SCOUT_INPUT_CEILING))
    steps.append(("clip_editor", CLIP_EDITOR_INPUT_CEILING))
    return steps


def clip_ranking_answer_tokens(config, purpose):
    """
    The most tokens a clip ranking call may write (matches editor.py and scout.py).

    Args:
        config (dict): The clips channel's settings.
        purpose (str): "clip_editor" or "clip_scout".

    Returns:
        int: The answer token limit used for that call.
    """
    from src.clips.settings import load_clip_settings

    from src.clips.scout import scout_model_settings

    ranking = load_clip_settings(config).ranking
    if purpose == "clip_scout":
        return scout_model_settings(config, ranking.scout_moments)[2]
    reviewed = ranking.shortlist_size
    if ranking.scout_moments:
        reviewed = ranking.local_moments_with_scout + ranking.scout_moments
    return min(4500, 450 * reviewed + 300)


def estimate_job(config, kind, payload):
    """
    Work out the most a job may spend (its "allowance").

    The worker checks the remaining allowance before every paid call,
    so a job that would go over stops safely instead of overspending.

    Args:
        config (dict): The channel's settings.
        kind (str): A job kind from JOB_KINDS.
        payload (dict): The job's options, e.g. {"clips": 4}.

    Returns:
        float: Dollars, rounded to cents. 0.0 for free jobs.

    Raises:
        ValueError: If a model has no price in config/pricing.yaml.
    """
    # Imported here so this file can be loaded without the anthropic
    # package (the web pages that only read jobs don't need it).
    from src.generation.llm import calculate_cost, load_pricing

    steps = paid_ai_steps(config, kind, payload)
    if not steps:
        return 0.0

    prices = load_pricing()
    total = 0.0
    for purpose, input_ceiling in steps:
        model = config["models"].get(purpose)
        if purpose == "clip_editor":
            model = config["models"].get("clip_pick")
        if purpose == "taste_guide":
            model = config["models"].get("clip_judge") or config["models"].get("clip_pick")
        if purpose == "clip_scout":
            # The scout may use its own (stronger) model; otherwise the clip model.
            model = config["models"].get("clip_scout") or config["models"].get("clip_pick")
        if model not in prices:
            raise ValueError(f"Add {model} to config/pricing.yaml before creating a paid job.")
        max_tokens = config["llm"].get(f"{purpose}_max_tokens", 6000)
        if kind == "clip_pipeline":
            max_tokens = config.get("llm", {}).get("clip_metadata_max_tokens", 400)
        if purpose in CLIP_RANKING_PURPOSES:
            max_tokens = clip_ranking_answer_tokens(config, purpose)
        # Input is priced as a prompt-cache write, the most expensive kind.
        total += calculate_cost(prices, model, 0, max_tokens, cache_write_tokens=input_ceiling)
    return round(total + ALLOWANCE_CUSHION_USD, 2)


# ---------------------------------------------------------------------------
# Creating jobs
# ---------------------------------------------------------------------------

def check_job_request(config, kind, submission_id):
    """
    Refuse a job request that is invalid before touching the database.

    Args:
        config (dict): The channel's settings.
        kind (str): The requested job kind.
        submission_id (str): The form's random ID.

    Raises:
        ValueError: With a message for the page.
    """
    if not config.get("enabled", True):
        raise ValueError("This example channel is disabled. Configure its sources and permissions before enabling it.")
    if kind not in JOB_KINDS:
        raise ValueError("Unknown job type.")
    # Imported here to keep the clips package out of pages that never need it.
    from src.clips.settings import is_clips_channel
    if not is_clips_channel(config):
        raise ValueError("Choose a stream clips channel.")
    if not submission_id or len(submission_id) > 100:
        raise ValueError("Reload the page before submitting this form.")


def check_not_duplicate(active_jobs, channel, kind, payload):
    """
    Refuse a job that repeats one already in progress.

    Args:
        active_jobs (list): Rows of queued or running jobs.
        channel (str): The new job's channel.
        kind (str): The new job's kind.
        payload (dict): The new job's options.

    Raises:
        ValueError: If the same work is already happening.
    """
    for job in active_jobs:
        if job["channel"] != channel or job["kind"] != kind:
            continue
        options = json.loads(job["payload"])
        if kind == "sync":
            raise ValueError("Collecting this channel's statistics is already in progress.")
        if kind == "publish" and options.get("video_id") == payload.get("video_id"):
            raise ValueError("This video is already being posted.")
        if kind == "clip_render" and options.get("video_id") == payload.get("video_id"):
            raise ValueError("This clip is already being re-cut.")
        if kind == "clip_pipeline":
            raise ValueError("This channel already has a clips pipeline running.")
        if kind == "clip_discovery":
            raise ValueError("This channel already has source discovery in progress.")
        if kind == "autopilot":
            raise ValueError("This channel already has an autopilot job running.")
        if kind == "autopilot_weekly":
            raise ValueError("This channel's weekly autopilot report is already being written.")


def check_capacity(active_jobs, kind, settings):
    """
    Refuse a heavy job if too many heavy jobs are already active.

    Light jobs (finding clips, collecting statistics) are not limited
    here, so they still work while a long render is running. The owner's
    re-cuts are not limited either (owner, 2026-12-20): reviewing must never
    wait for another render. They still count against automatic work, so the
    pipeline waits while re-cuts run. The same clip can't be re-cut twice at
    once (check_not_duplicate).

    Args:
        active_jobs (list): Rows of queued or running jobs.
        kind (str): The new job's kind.
        settings (JobSettings): The dashboard limits.

    Raises:
        ValueError: If no heavy-job slot is free.
    """
    if kind not in HEAVY_KINDS or kind == "clip_render":
        return
    heavy_count = 0
    for job in active_jobs:
        if job["kind"] in HEAVY_KINDS:
            heavy_count += 1
    if heavy_count >= settings.max_in_progress:
        raise ValueError("A video is already being rendered. Wait for it to finish before starting another.")


def check_daily_budget(connection, active_jobs, budget, settings):
    """
    Refuse a paid job whose allowance would pass today's spending limit.

    Counts money already spent today PLUS the unspent allowance of every
    active job, since those jobs may still spend it.

    Args:
        connection: An open SQLite connection.
        active_jobs (list): Rows of queued or running jobs.
        budget (float): The new job's allowance.
        settings (JobSettings): The dashboard limits.

    Raises:
        ValueError: If the limit would be passed.
    """
    if budget <= 0:
        return
    reserved = 0.0
    for job in active_jobs:
        spent = connection.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM cost_events WHERE job_id = ?", (job["id"],)
        ).fetchone()[0]
        reserved += max(0.0, job["budget_usd"] - spent)

    if spent_today(connection) + reserved + budget > settings.daily_limit_usd + ROUNDING_TOLERANCE:
        raise ValueError("This job's spending allowance would exceed today's limit. "
                         "Use a dry run or adjust config/dashboard.yaml.")


def check_unpublished_video(connection, channel, video_id):
    """Under the job lock, refuse an unrelated clip, active job or prior upload."""
    video = connection.execute(
        "SELECT * FROM videos WHERE id = ? AND channel = ?", (video_id, channel)
    ).fetchone()
    if not video or video["status"] == "posted":
        raise ValueError("Choose a draft or approved video from this channel.")

    if connection.execute("SELECT 1 FROM jobs WHERE video_id=? AND status IN ('queued','running')", (video_id,)).fetchone():
        raise ValueError("Wait for this clip's active job before changing or posting it.")
    delivery = connection.execute("SELECT 1 FROM publishing_deliveries WHERE video_id = ?", (video_id,)).fetchone()
    public_post = connection.execute("SELECT 1 FROM platform_posts WHERE video_id = ?", (video_id,)).fetchone()
    if delivery or public_post:
        raise ValueError("This video has publishing history. Create a new draft rather than replacing it.")
    return video


def prepare_video_for_render(connection, channel, video_id):
    """
    Take a video back to "drafted" before it is re-rendered.

    A finished video must be reviewed again, so it leaves the scheduler's
    approved queue now — even if the render later fails.

    Args:
        connection: An open SQLite connection (inside the job transaction).
        channel (str): The job's channel.
        video_id (int): The video to render.

    Raises:
        ValueError: If the video is not from this channel or has already
                    been sent to a platform.
    """
    check_unpublished_video(connection, channel, video_id)
    connection.execute("UPDATE videos SET status = 'drafted', approved_at = NULL WHERE id = ?", (video_id,))


def enqueue_job(channel, kind, payload, dry_run, submission_id):
    """
    Save a new job after checking every safety rule.

    Args:
        channel (str): The channel, e.g. "twitch_clips".
        kind (str): A job kind from JOB_KINDS.
        payload (dict): The job's options from the form.
        dry_run (bool): True means no paid calls at all.
        submission_id (str): The form's random ID; sending the same form
                             twice returns the first job instead of a new one.

    Returns:
        tuple: (job_id, newly_created). newly_created is False when this
               form was already submitted.

    Raises:
        ValueError: If any rule refuses the job (message is for the page).
    """
    config = channel_config(channel)
    settings = job_settings()
    check_job_request(config, kind, submission_id)
    recover_stale_jobs()

    if dry_run:
        budget = 0.0
    else:
        budget = estimate_job(config, kind, payload)

    # Save a copy of the channel settings with the job, so editing the
    # YAML while the job waits cannot raise its cost.
    payload = dict(payload)
    payload["config"] = config

    connection = get_connection()
    try:
        # Lock the database for writing until commit. Every check below
        # therefore sees the same state, and no other request can sneak
        # a job in between the checks and the insert.
        connection.execute("BEGIN IMMEDIATE")

        existing = connection.execute("SELECT id FROM jobs WHERE submission_id = ?", (submission_id,)).fetchone()
        if existing:
            return existing["id"], False

        active_jobs = connection.execute("SELECT * FROM jobs WHERE status IN ('queued', 'running')").fetchall()
        check_not_duplicate(active_jobs, channel, kind, payload)
        if kind == "clip_pipeline" and not dry_run:
            from src.clips.capacity import queue_full
            from src.clips.settings import load_clip_settings
            if queue_full(channel, load_clip_settings(config), connection):
                raise ValueError("Review queue full. Review drafts before starting another cycle.")
        check_capacity(active_jobs, kind, settings)
        check_daily_budget(connection, active_jobs, budget, settings)

        video_id = None
        if kind == "publish" and payload.get("revision") and not dry_run:
            video_id = payload["video_id"]
            video = check_unpublished_video(connection, channel, video_id)
            if not video or video["status"] != "drafted":
                raise ValueError("Only waiting drafts can be posted from review.")
        if kind == "clip_render":
            video_id = payload.get("video_id")
            if not dry_run:
                prepare_video_for_render(connection, channel, video_id)

        job_id = uuid.uuid4().hex
        now = utc_now()
        connection.execute("""
            INSERT INTO jobs (id, channel, kind, dry_run, budget_usd, payload, video_id,
                              created_at, updated_at, heartbeat_at, submission_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (job_id, channel, kind, int(dry_run), budget, json.dumps(payload), video_id,
              now, now, now, submission_id))
        connection.commit()
        return job_id, True
    finally:
        # Closing without commit (after an error) cancels every change.
        connection.close()


# ---------------------------------------------------------------------------
# Running jobs
# ---------------------------------------------------------------------------

def update_job(job_id, stage, progress, status=None, result=None, video_id=None, error=""):
    """
    Save a job's progress (and its outcome when it finishes).

    Only active jobs are changed, so a job already marked interrupted
    stays interrupted.

    Args:
        job_id (str): The job.
        stage (str): A short description shown on the page, e.g. "Rendering a clip".
        progress (int): 0 to 100.
        status (str or None): A final status ("succeeded"/"failed"), or None.
        result (dict or None): What the job produced, shown on the page.
        video_id (int or None): The draft the job made or changed.
        error (str): A plain-English failure message, or "".

    Returns:
        Nothing.
    """
    result_text = None
    if result is not None:
        result_text = json.dumps(result)
    now = utc_now()

    connection = get_connection()
    try:
        # COALESCE(?, status) means "use the new value, or keep the old
        # one if the new value is empty (NULL)".
        changed = connection.execute("""
            UPDATE jobs
            SET stage = ?, progress = ?, status = COALESCE(?, status),
                result = COALESCE(?, result), video_id = COALESCE(?, video_id),
                error = ?, updated_at = ?, heartbeat_at = ?
            WHERE id = ? AND status IN ('queued', 'running')
        """, (stage, progress, status, result_text, video_id, error, now, now, job_id))
        if not changed.rowcount and status == "succeeded":
            stage = "Finished late after interruption"
        connection.execute(
            "INSERT INTO job_events (job_id, message, created_at) VALUES (?, ?, ?)", (job_id, stage, now)
        )
        connection.commit()
    finally:
        connection.close()


def launch_job(job_id):
    """
    Start a separate Python process that runs the job (worker.py).

    Only the job ID is passed on the command line; API keys reach the
    worker through its inherited environment, never as visible arguments.

    Args:
        job_id (str): The job to run.

    Returns:
        Nothing.
    """
    from src.storage import database
    environment = os.environ.copy()
    # Make sure the worker uses the same database file as the web app.
    environment["DATABASE_PATH"] = os.path.abspath(database.DB_PATH)
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "src.dashboard.worker", job_id],
            cwd=PROJECT_ROOT, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            # Its own session: stopping the web server does not kill a render.
            start_new_session=True,
        )
    except OSError:
        update_job(job_id, "Could not start", 0, status="failed",
                   error="Could not start the worker. Check the Python environment and try again.")
        return
    # Wait for the process in the background. Without this, each
    # finished worker would linger as a "zombie" process entry.
    threading.Thread(target=process.wait, daemon=True).start()
