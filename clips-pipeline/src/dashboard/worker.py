# =============================================================
# src/dashboard/worker.py — runs one browser job in its own process
#
# jobs.launch_job() starts this file as:
#     python -m src.dashboard.worker <job_id>
#
# The worker records progress, keeps a heartbeat and runs one clip job.
# Only the explicit publish job may send an approved video.
# =============================================================

import os
import subprocess
import signal
import sys
import threading

from dotenv import load_dotenv

from src.dashboard.jobs import job_record, update_job
from src.dashboard.settings import job_settings
from src.generation.llm import LLMClient
from src.storage.database import create_tables, get_connection
from src.storage.finance import CostTracker, utc_now

HEARTBEAT_SECONDS = 5
# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def heartbeat(job_id, finished):
    """
    Tell the database "still alive" every few seconds until the job ends.

    Runs in a background thread. If these updates stop, the dashboard
    marks the job interrupted (see jobs.recover_stale_jobs).

    Args:
        job_id (str): The running job.
        finished (threading.Event): Set by main() when the job is done.

    Returns:
        Nothing.
    """
    # finished.wait(5) pauses up to 5 seconds and returns True once the
    # job is done, which ends the loop.
    while not finished.wait(HEARTBEAT_SECONDS):
        connection = get_connection()
        try:
            connection.execute(
                "UPDATE jobs SET heartbeat_at = ? WHERE id = ? AND status = 'running'", (utc_now(), job_id)
            )
            connection.commit()
        finally:
            connection.close()


def mark_video_for_review(video_id):
    """
    Put a freshly rendered video back in the review queue.

    Approving a SCRIPT does not approve the finished VIDEO, so it must
    be watched and approved again.

    Args:
        video_id (int): The video.
    """
    connection = get_connection()
    try:
        connection.execute("UPDATE videos SET status = 'drafted', approved_at = NULL WHERE id = ?", (video_id,))
        connection.commit()
    finally:
        connection.close()


def claim_job(job_id):
    """
    Mark a queued job as running, so it can only ever run once.

    Args:
        job_id (str): The job.

    Returns:
        bool: True if this process claimed it; False if it was not queued
              (already run, or marked interrupted).
    """
    from src.dashboard.jobs import process_start

    pid = os.getpid()
    started = process_start(pid)
    connection = get_connection()
    try:
        changed = connection.execute(
            """UPDATE jobs SET status='running', heartbeat_at=?, worker_pid=?, worker_started=?
               WHERE id=? AND status='queued'""",
            (utc_now(), pid, started, job_id),
        ).rowcount
        connection.commit()
    finally:
        connection.close()
    return changed == 1


def publish_saved_video(job):
    """
    Post an approved video to its channel's platforms (the "Post now" button).

    Args:
        job (dict): The job record; its payload holds "video_id".

    Returns:
        dict: The video ID and a message per platform.

    Raises:
        RuntimeError: If any platform did not succeed, so the job page
                      shows it as failed with the reason for each platform.
    """
    from src.publishing.scheduler import channel_platforms, publish_video_now

    video_id = job["payload"]["video_id"]
    config = job["payload"]["config"]
    if job["dry_run"]:
        from src.publishing.scheduler import video_platforms
        from src.storage.queries import get_video_by_id
        video = get_video_by_id(video_id)
        destinations = channel_platforms(config)
        if video:
            destinations = video_platforms(video, config)
        platforms = ", ".join(destinations)
        return {"video_id": video_id, "message": f"Dry run: would post to {platforms}. Nothing was sent."}

    if job["payload"].get("revision"):
        from src.dashboard.review_post import publish_review
        return publish_review(job)

    messages, fully_posted = publish_video_now(job["channel"], config, video_id)
    summary = " ".join(messages)
    if not fully_posted:
        raise RuntimeError(summary)
    return {"video_id": video_id, "message": summary}


def recut_clip(job):
    """
    Save a clip's new moment/title from the review page and render it again.

    No AI call is made, so this job is free. The video was already put
    back to "drafted" when the job was created, so it must be watched
    and approved again.

    Args:
        job (dict): The job record; its payload holds "video_id",
                    "start", "end", "hook_title" and "layout" ("auto" or a
                    layout the owner picked).

    Returns:
        dict: The video ID and a message for the job page.
    """
    from src.clips.maker import rerender_clip, save_new_moment

    payload = job["payload"]
    video_id = payload["video_id"]
    if job["dry_run"]:
        return {"video_id": video_id, "message": "Dry run: nothing was changed."}
    update_job(job["id"], "Saving the new moment", 10, video_id=video_id)
    from src.clips.store import get_clip_for_video
    from src.clips.maker import on_screen_text
    from src.dashboard.routes import record_recut_edits
    previous = get_clip_for_video(video_id)
    save_new_moment(video_id, payload["start"], payload["end"], payload["hook_title"], payload["config"],
                    payload.get("layout", "auto"))
    saved = get_clip_for_video(video_id)
    moment = {"start": saved["start_seconds"], "end": saved["end_seconds"],
              "hook_title": on_screen_text(saved)}
    record_recut_edits(video_id, previous, moment, payload.get("layout", "auto"))
    update_job(job["id"], "Rendering the clip", 30, video_id=video_id)
    rerender_clip(video_id, payload["config"])
    mark_video_for_review(video_id)
    return {"video_id": video_id, "message": "Clip re-cut. It is back in the review queue."}


def do_job_work(job, llm, tracker):
    """
    Do the work for a job's kind.

    Args:
        job (dict): The job record.
        llm (LLMClient): The AI client.
        tracker (CostTracker): Records spending.

    Returns:
        dict: The result to show on the job page.
    """
    kind = job["kind"]
    if kind == "publish":
        return publish_saved_video(job)
    if kind == "clip_render":
        return recut_clip(job)
    if kind == "clip_discovery":
        from src.clips.discovery import discover_sources
        update_job(job["id"], "Discovering public Twitch clip and VOD metadata", 15)
        return discover_sources(job["channel"], job["payload"]["config"],
                                job["payload"].get("streamer"), bool(job["dry_run"]))
    if kind == "autopilot_weekly":
        from src.clips.weekly import run_weekly
        update_job(job["id"], "Writing the weekly autopilot report", 15)
        result = run_weekly(job["channel"], job["payload"]["config"], llm)
        return {"message": f"Weekly report for {result['week']} saved.", "path": result["path"]}
    if kind == "autopilot":
        from src.clips.autopilot import run_autopilot
        update_job(job["id"], "Judging new clips (autopilot)", 15)
        return run_autopilot(job["channel"], job["payload"]["config"], llm)
    if kind == "clip_pipeline":
        from src.clips.automation import run_pipeline
        update_job(job["id"], "Monitoring sources and preparing highlights", 15)
        return run_pipeline(job["channel"], job["payload"]["config"], llm,
                            bool(job["dry_run"]), job["payload"].get("recording"))

    if kind != "sync":
        raise ValueError("Unsupported job type.")
    from src.analytics.accounts import sync_channel
    return {"message": sync_channel(job["channel"], dry_run=bool(job["dry_run"]))}


def run_job(job_id):
    """
    Run a saved job once and record its result or a clear error.

    Args:
        job_id (str): The job.

    Returns:
        Nothing.
    """
    if not claim_job(job_id):
        return
    job = job_record(job_id)
    config = job["payload"]["config"]

    tracker = CostTracker(job["channel"], job_id=job_id, budget=job["budget_usd"])
    cost_tracker = tracker
    if job["dry_run"]:
        cost_tracker = None
    max_calls = config.get("llm", {}).get("max_calls_per_run", 5)
    if job["kind"] in ("autopilot", "autopilot_weekly"):
        # Judge calls (+1 for the weekly taste-guide proposal), no more than the allowance covers.
        max_calls = int((config.get("autopilot") or {}).get("max_judge_calls", 40))
        if job["payload"].get("clips"):
            max_calls = min(max_calls, int(job["payload"]["clips"]))
        max_calls += 1
    llm = LLMClient(dry_run=bool(job["dry_run"]), max_calls=max_calls, cost_tracker=cost_tracker)

    try:
        result = do_job_work(job, llm, tracker)
        update_job(job_id, "Complete", 100, status="succeeded", result=result)
    except Exception as error:
        # Any failure becomes a message on the job page. safe_error removes
        # web addresses and secrets that an error from a provider may contain.
        from src.dashboard.accounts import safe_error
        progress = job_record(job_id)["progress"]
        update_job(job_id, "Stopped", progress, status="failed", error=safe_error(error))
    finally:
        llm.write_cost_log(job["channel"], note=f"dashboard job {job_id}")


def time_limit_reached(signum, frame):
    """
    Stop a job that has run too long (called by the operating system alarm).

    Args:
        signum: The signal number (unused).
        frame: Where the program was (unused).

    Raises:
        TimeoutError: Always; run_job() turns it into a failed job.
    """
    raise TimeoutError("This job exceeded the configured time limit. Any saved draft remains in the library.")


# Jobs the owner sits and waits for. They run at normal priority even when
# jobs.quiet is on (owner, 2026-12-20: a re-cut should take a minute or two,
# not ten). Automatic work like the clips pipeline stays quiet.
WAITED_FOR_KINDS = ("clip_render",)


def runs_quietly(kind, quiet_setting):
    """
    Decide whether a job of this kind runs in quiet (background) mode.

    Args:
        kind (str): The job's kind, e.g. "clip_render".
        quiet_setting (bool): config/dashboard.yaml jobs.quiet.

    Returns:
        bool: True when the job should lower its priority.
    """
    return quiet_setting and kind not in WAITED_FOR_KINDS


def run_quietly():
    """
    Lower this job's priority so it does not make the computer loud or slow.

    On a Mac, "background" mode (taskpolicy -b) keeps the job on the
    energy-saving cores; every program it starts (FFmpeg, Whisper) inherits
    the mode, so one call covers the whole job. Elsewhere it only lowers the
    priority (nice). Jobs take longer but the fan stays quiet.
    """
    try:
        os.nice(10)
    except OSError:
        pass
    if sys.platform == "darwin":
        subprocess.run(["taskpolicy", "-b", "-p", str(os.getpid())], capture_output=True)


def main():
    """
    Run the job whose ID was given on the command line.

    Also starts the heartbeat thread and an alarm that stops the job
    after `max_job_minutes`. Automatic jobs run at low priority
    (config/dashboard.yaml jobs.quiet) so the computer stays quiet; the
    owner's re-cuts run at normal priority (runs_quietly).
    """
    load_dotenv()
    create_tables()
    job_id = sys.argv[1]
    record = job_record(job_id)
    if record and runs_quietly(record["kind"], job_settings().quiet):
        run_quietly()

    finished = threading.Event()
    threading.Thread(target=heartbeat, args=(job_id, finished), daemon=True).start()

    # SIGALRM is an alarm clock from the operating system (macOS and
    # Linux). When it rings, time_limit_reached() runs and stops the job,
    # even if it is stuck waiting on the network or FFmpeg.
    signal.signal(signal.SIGALRM, time_limit_reached)
    signal.alarm(job_settings().max_job_minutes * 60)
    try:
        run_job(job_id)
    finally:
        finished.set()
        signal.alarm(0)


if __name__ == "__main__":
    main()
