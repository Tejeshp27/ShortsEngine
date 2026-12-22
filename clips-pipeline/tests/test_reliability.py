# =============================================================
# tests/test_reliability.py — running 24/7 without anyone watching
#
# Daily database backups, retries with backoff, recovery after a crash
# (nothing half-finished, nothing posted twice), cleanup of old renders,
# the daily spending cap, and the Health page with its alerts.
#
# Everything runs in pytest's temporary folders with a temporary
# database. One test exists because of a real near miss: the first
# version of the housekeeping reached the real project folder from a
# test run. It now cannot (see test_housekeeping_stays_inside_its_own_folder).
# =============================================================

import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.clips import cleanup, maintenance
from src.dashboard import health, jobs, retries
from src.storage import backups, database
from tests.test_control_center import execute, portal, token  # noqa: F401 (portal is a fixture)

PROJECT = Path(__file__).resolve().parents[1]


def utc(seconds_ago=0):
    """A UTC time text some seconds in the past."""
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat(timespec="seconds")


def add_job(kind, status, seconds_ago=0, channel="variety", attempt=1, payload=None, error="boom", dry_run=0):
    """Insert a finished (or running) job row and return its ID."""
    job_id = f"job-{kind}-{status}-{seconds_ago}-{attempt}-{time.perf_counter_ns()}"
    when = utc(seconds_ago)
    execute("""INSERT INTO jobs (id, channel, kind, status, payload, error, created_at, updated_at, heartbeat_at,
        submission_id, attempt, dry_run) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (job_id, channel, kind, status, json.dumps(payload or {}), error if status != "succeeded" else "",
             when, when, when, job_id, attempt, dry_run))
    return job_id


# ---------------------------------------------------------------------------
# Daily database backups
# ---------------------------------------------------------------------------

def small_database(path):
    """Make a small real SQLite database with one row."""
    connection = sqlite3.connect(str(path))
    connection.execute("CREATE TABLE notes (text TEXT)")
    connection.execute("INSERT INTO notes VALUES ('keep me')")
    connection.commit()
    connection.close()


def test_backup_is_a_complete_checked_copy_and_only_one_is_made_per_day(tmp_path):
    """A backup holds the data, passes SQLite's check, and a second call the same day changes nothing."""
    source = tmp_path / "live.db"
    small_database(source)
    folder = tmp_path / "daily"
    first = backups.backup_database(folder, "2026-11-29", str(source))
    assert first["made"] and first["path"].name == "shortsengine-2026-11-29.db"
    copy = sqlite3.connect(str(first["path"]))
    assert copy.execute("SELECT text FROM notes").fetchone()[0] == "keep me"
    copy.close()
    assert backups.copy_is_healthy(first["path"])
    again = backups.backup_database(folder, "2026-11-29", str(source))
    assert not again["made"] and "already exists" in again["reason"]
    assert not list(folder.glob("*.part"))


def test_only_the_newest_fourteen_daily_backups_are_kept_and_other_files_are_never_touched(tmp_path):
    """Twenty days of backups → the newest 14 stay; a hand-made backup in the same folder is left alone."""
    source = tmp_path / "live.db"
    small_database(source)
    folder = tmp_path / "daily"
    folder.mkdir()
    by_hand = folder / "shortsengine-before-big-change.db"
    by_hand.write_text("made by hand")
    notes = folder / "README.txt"
    notes.write_text("do not delete")
    for day in range(1, 21):
        result = backups.run_daily_backup(folder, 14, f"2026-11-{day:02d}", str(source))
        assert result["made"]
    kept = [item["day"] for item in backups.list_backups(folder)]
    assert len(kept) == 14 and kept[0] == "2026-11-20" and kept[-1] == "2026-11-07"
    assert by_hand.read_text() == "made by hand" and notes.exists()
    assert result["removed"] == ["shortsengine-2026-11-06.db"] and result["kept"] == 14


def test_a_bad_copy_is_removed_and_old_backups_stay(tmp_path, monkeypatch):
    """If the new copy fails its health check it is deleted, and nothing old is thinned out that day."""
    source = tmp_path / "live.db"
    small_database(source)
    folder = tmp_path / "daily"
    backups.run_daily_backup(folder, 1, "2026-11-01", str(source))
    monkeypatch.setattr(backups, "copy_is_healthy", lambda path: False)
    result = backups.run_daily_backup(folder, 1, "2026-11-03", str(source))
    assert not result["made"] and "integrity" in result["reason"] and result["removed"] == []
    assert [item["day"] for item in backups.list_backups(folder)] == ["2026-11-01"]
    assert not list(folder.glob("*.part"))


def test_a_missing_or_broken_database_is_reported_not_copied(tmp_path):
    """No database file → no backup, with a reason; a file that is not a database fails the health check."""
    result = backups.backup_database(tmp_path / "daily", "2026-11-29", str(tmp_path / "nothing.db"))
    assert not result["made"] and "not found" in result["reason"]
    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"this is not a database" * 100)
    assert backups.copy_is_healthy(garbage) is False
    assert backups.newest_backup_age_hours(tmp_path / "daily") is None


# ---------------------------------------------------------------------------
# Retries with backoff
# ---------------------------------------------------------------------------

def test_backoff_doubles_up_to_a_limit():
    """1 min, 2 min, 4 min... never longer than the limit; no failures = no wait."""
    assert [retries.backoff_seconds(n, 60, 3600) for n in (0, 1, 2, 3, 4)] == [0.0, 60.0, 120.0, 240.0, 480.0]
    assert retries.backoff_seconds(12, 60, 3600) == 3600.0
    assert retries.backoff_seconds(1000, 60, 3600) == 3600.0


def test_posting_and_paid_kinds_can_never_be_listed_for_retry():
    """Even if the YAML lists them, 'publish' and writing jobs are dropped: they could post or pay twice."""
    settings = retries.retry_settings({"kinds": ["publish", "generate", "render", "clip_render", "autopilot"],
                                       "max_retries": 99})
    assert settings["kinds"] == [] and settings["max_retries"] == 5


def test_failure_streak_ends_at_the_last_success(portal):
    """Three failures after a success = a streak of three; a newer success resets it."""
    add_job("clip_pipeline", "succeeded", 500)
    for seconds_ago in (400, 300, 200):
        add_job("clip_pipeline", "failed", seconds_ago)
    connection = database.get_connection()
    try:
        assert retries.failure_streak(connection, "variety", "clip_pipeline")[0] == 3
        add_job("clip_pipeline", "succeeded", 100)
        assert retries.failure_streak(connection, "variety", "clip_pipeline")[0] == 0
        assert retries.failure_streak(connection, "variety", "sync")[0] == 0
    finally:
        connection.close()


def test_a_failing_scheduled_job_waits_longer_each_time(portal):
    """After 1 failure the supervisor waits ~2 min, after 3 failures ~8 min; a success clears the wait."""
    settings = retries.retry_settings({})
    add_job("clip_pipeline", "failed", 30)
    assert 80 <= retries.scheduled_wait("variety", "clip_pipeline", settings=settings) <= 95      # 120 - 30
    add_job("clip_pipeline", "failed", 20)
    add_job("clip_pipeline", "interrupted", 10)
    assert 460 <= retries.scheduled_wait("variety", "clip_pipeline", settings=settings) <= 475    # 480 - 10
    add_job("clip_pipeline", "succeeded", 0)
    assert retries.scheduled_wait("variety", "clip_pipeline", settings=settings) == 0.0


def test_only_safe_recent_failures_with_retries_left_are_due(portal):
    """Due: a free kind, failed within the window, waited out its backoff, tries left. Everything else is not."""
    settings = retries.retry_settings({})
    due = add_job("clip_discovery", "failed", 90)                      # waited 90 s, backoff 60 s
    add_job("clip_discovery", "failed", 10)                            # too soon
    add_job("publish", "failed", 900)                               # could post twice: never
    add_job("generate", "interrupted", 900)                         # could pay twice: never
    add_job("clip_discovery", "failed", 900, attempt=3)                # already had 2 retries
    add_job("clip_discovery", "failed", 3 * 86400)                     # outside the retry window
    add_job("clip_discovery", "failed", 900, dry_run=1)                # a dry run is not worth repeating
    add_job("clip_discovery", "succeeded", 900)
    connection = database.get_connection()
    try:
        assert [job["id"] for job in retries.jobs_to_retry(connection, settings)] == [due]
    finally:
        connection.close()


def test_a_due_retry_becomes_one_new_job_linked_to_the_failed_one(portal, monkeypatch):
    """The retry is attempt 2, points at the failed job, is launched once, and is never queued twice."""
    failed = add_job("clip_discovery", "interrupted", 300, payload={"video_id": 7, "config": {"old": "copy"}})
    enqueue = Mock(return_value=("new-job", True))
    monkeypatch.setattr(jobs, "enqueue_job", enqueue)
    execute("""INSERT INTO jobs (id, channel, kind, status, payload, created_at, updated_at, heartbeat_at,
        submission_id) VALUES ('new-job', 'variety', 'clip_discovery', 'queued', '{}', ?, ?, ?, 'x')""",
            (utc(), utc(), utc()))
    assert retries.queue_due_retries() == ["new-job"]
    channel, kind, payload, dry_run, submission = enqueue.call_args[0]
    assert (channel, kind, dry_run) == ("variety", "clip_discovery", False)
    assert payload == {"video_id": 7}                                # the stale settings copy is dropped
    assert submission == f"retry-{failed}-2"                         # the same retry cannot be queued twice
    new = execute("SELECT attempt, retry_of FROM jobs WHERE id='new-job'")[0]
    assert (new["attempt"], new["retry_of"]) == (2, failed)
    assert execute("SELECT retry_state FROM jobs WHERE id=?", (failed,))[0]["retry_state"] == "queued"
    jobs.launch_job.assert_called_once_with("new-job")
    assert retries.queue_due_retries() == []                         # already decided


def test_a_retry_that_is_refused_gives_up_once_with_the_reason(portal, monkeypatch):
    """When the job can no longer run (video deleted...), the reason is saved and it is not tried every tick."""
    failed = add_job("clip_discovery", "failed", 300, payload={"video_id": 999})
    monkeypatch.setattr(jobs, "enqueue_job", Mock(side_effect=ValueError("Choose a draft or approved video.")))
    assert retries.queue_due_retries() == []
    state = execute("SELECT retry_state FROM jobs WHERE id=?", (failed,))[0]["retry_state"]
    assert state.startswith("gave up:") and "Choose a draft" in state
    assert retries.queue_due_retries() == [] and jobs.enqueue_job.call_count == 1


def test_repeated_failures_are_listed_for_the_alert(portal):
    """Three failures in a row of one kind → listed with the last error; two are not enough."""
    for seconds_ago in (300, 200, 100):
        add_job("clip_pipeline", "failed", seconds_ago, error="FFmpeg missing")
    add_job("sync", "failed", 100)
    add_job("sync", "failed", 50)
    found = retries.repeated_failures(retries.retry_settings({}))
    assert len(found) == 1 and found[0]["kind"] == "clip_pipeline" and found[0]["failures"] == 3
    assert found[0]["last_error"] == "FFmpeg missing"


# ---------------------------------------------------------------------------
# Recovery after a crash or reboot
# ---------------------------------------------------------------------------

def test_after_a_crash_nothing_stays_half_running_and_a_post_is_never_repeated(portal, monkeypatch):
    """
    A worker that died leaves 'running' rows. Recovery marks them interrupted; the re-cut and upload
    both wait for human intervention, and its upload reservation stays in place.
    """
    stale = 600   # far beyond the 90-second heartbeat limit
    publish = add_job("publish", "running", stale, payload={"video_id": 5})
    recut = add_job("clip_render", "running", stale, payload={"video_id": 5})
    execute("INSERT INTO videos (id, channel, story_title, story_url, script_path, status, created_at) "
            "VALUES (5, 'variety', 'A clip', '', 'x.md', 'approved', ?)", (utc(),))
    execute("INSERT INTO publishing_deliveries (video_id, platform, status) VALUES (5, 'youtube', 'sending')")
    jobs.recover_stale_jobs()
    statuses = {row["id"]: row["status"] for row in execute("SELECT id, status FROM jobs")}
    assert statuses == {publish: "interrupted", recut: "interrupted"}
    enqueue = Mock(return_value=("retry-job", False))
    monkeypatch.setattr(jobs, "enqueue_job", enqueue)
    retries.queue_due_retries(now=datetime.now(timezone.utc) + timedelta(minutes=5))
    enqueue.assert_not_called()
    delivery = execute("SELECT status FROM publishing_deliveries WHERE video_id=5")[0]
    assert delivery["status"] == "sending"   # still reserved: the scheduler will not send it again by itself
    check = health.check_deliveries()
    assert check["status"] == "warn" and "video 5 on youtube" in check["detail"]


# ---------------------------------------------------------------------------
# Cleanup of old renders
# ---------------------------------------------------------------------------

def make_file(path, days_old=0, size=10):
    """Create a file of a given age (days) and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    old = time.time() - days_old * 86400
    os.utime(path, (old, old))
    return path


def test_cleanup_moves_only_old_untracked_renders_and_keeps_everything_a_record_points_to(tmp_path):
    """Waiting, approved and posted clips stay whatever their age; an old render nobody tracks goes to the trash."""
    videos = tmp_path / "output" / "videos" / "clips"
    waiting = make_file(videos / "waiting.mp4", 40)
    posted = make_file(videos / "posted.mp4", 400)
    make_file(videos / "waiting.qa.json", 40)
    stray = make_file(videos / "stray.mp4", 30)
    make_file(videos / "stray.qa.json", 30)
    make_file(videos / "stray.layout.png", 30)
    fresh = make_file(videos / "fresh-untracked.mp4", 2)
    fragment = make_file(videos / "half.rendering.mp4", 30)
    tracked = {str(waiting.resolve()), str(posted.resolve())}
    settings = cleanup.cleanup_settings({"trash_folder": str(tmp_path / "trash")})

    preview = cleanup.run_cleanup(apply=False, settings=settings, root=tmp_path, tracked=tracked)
    assert sorted(preview["moved"]) == ["stray.layout.png", "stray.mp4", "stray.qa.json"] and stray.exists()

    done = cleanup.run_cleanup(apply=True, settings=settings, root=tmp_path, tracked=tracked)
    assert sorted(done["moved"]) == ["stray.layout.png", "stray.mp4", "stray.qa.json"]
    assert not stray.exists() and (Path(done["trash"]) / "stray.mp4").exists()     # moved, not deleted
    for kept in (waiting, posted, fresh, fragment, videos / "waiting.qa.json"):
        assert kept.exists(), kept


def test_cleanup_refuses_when_the_database_knows_none_of_the_videos(tmp_path):
    """The wrong database (a test copy, a fresh install) makes every video look untracked: nothing may move."""
    videos = tmp_path / "output" / "videos" / "clips"
    old_clips = [make_file(videos / f"clip{number}.mp4", 60) for number in range(3)]
    settings = cleanup.cleanup_settings({"trash_folder": str(tmp_path / "trash")})
    report = cleanup.run_cleanup(apply=True, settings=settings, root=tmp_path, tracked=set())
    assert report["refused"] and report["moved"] == [] and all(path.exists() for path in old_clips)
    assert not (tmp_path / "trash").exists()


def test_cleanup_never_tidies_files_younger_than_three_days_whatever_the_setting():
    """A typo like untracked_after_days: 0 cannot make the cleaner take today's renders."""
    assert cleanup.cleanup_settings({"untracked_after_days": 0})["untracked_after_days"] == 3.0


def test_orphan_cache_files_are_removed_and_live_ones_kept(tmp_path):
    """Analysis leftovers of a deleted excerpt go; files next to an existing excerpt stay."""
    excerpts = tmp_path / "cache" / "clips" / "excerpts"
    make_file(excerpts / "clip_1.mp4")
    keep = make_file(excerpts / "clip_1.audio_events.json")
    orphan = make_file(excerpts / "clip_2.audio_events.json")
    writing = make_file(excerpts / "clip_3.audio_events.part")
    report = cleanup.run_cleanup(apply=True, settings=cleanup.cleanup_settings({}), root=tmp_path, tracked=set())
    assert report["deleted"] == ["clip_2.audio_events.json"]
    assert keep.exists() and writing.exists() and not orphan.exists()


# ---------------------------------------------------------------------------
# The supervisor's housekeeping
# ---------------------------------------------------------------------------

def test_tasks_run_when_due_and_not_again_the_same_day():
    """Never ran → due; ran an hour ago → not due; ran 25 hours ago → due."""
    now = 1_000_000.0
    assert maintenance.is_due({}, "backup", 24, now)
    assert not maintenance.is_due({"backup": now - 3600}, "backup", 24, now)
    assert maintenance.is_due({"backup": now - 25 * 3600}, "backup", 24, now)


def test_housekeeping_stays_inside_its_own_folder(portal, monkeypatch):
    """
    Regression (2026-11-29): the housekeeping must only touch the folder it is given. Run in a
    temporary folder, it makes that folder's backup and state file and leaves the real project alone.
    """
    _, root = portal
    real_state = maintenance.STATE_FILE
    real_state_before = real_state.read_text() if real_state.exists() else None
    real_daily = PROJECT / "cache" / "backups" / "daily"
    real_before = sorted(path.name for path in real_daily.iterdir()) if real_daily.is_dir() else []
    monkeypatch.setattr(retries, "queue_due_retries", lambda: [])
    done = maintenance.run_due_maintenance(root=root)
    assert done["backup"]["made"] and Path(done["backup"]["path"]).is_relative_to(root)
    assert (root / "output" / "runtime" / "maintenance.json").exists()
    assert "cleanup" in done and done["errors"] == {}
    assert (real_state.read_text() if real_state.exists() else None) == real_state_before
    assert (sorted(path.name for path in real_daily.iterdir()) if real_daily.is_dir() else []) == real_before
    # The same day again: nothing is due, nothing is written.
    again = maintenance.run_due_maintenance(root=root)
    assert "backup" not in again and "cleanup" not in again


def test_cleanup_waits_while_a_job_runs_and_one_broken_task_does_not_stop_the_others(portal, monkeypatch):
    """Busy → no cleanup yet (the backup still runs); a crashing backup is reported and retried in an hour."""
    _, root = portal
    monkeypatch.setattr(retries, "queue_due_retries", lambda: [])
    done = maintenance.run_due_maintenance(root=root, busy=True)
    assert "backup" in done and "cleanup" not in done
    (root / "output" / "runtime" / "maintenance.json").unlink()

    def broken(folder, keep):
        """Stand in for a backup that fails because the disk cannot be written."""
        raise OSError("disk is read-only")

    monkeypatch.setattr(backups, "run_daily_backup", broken)
    now = time.time()
    done = maintenance.run_due_maintenance(now=now, root=root)
    assert "disk is read-only" in done["errors"]["backup"] and "cleanup" in done
    state = maintenance.read_state(root / "output" / "runtime" / "maintenance.json")
    assert maintenance.is_due(state, "backup", 24, now + 3700) and not maintenance.is_due(state, "backup", 24, now + 60)


def test_supervisor_tick_runs_the_housekeeping_in_its_own_folder(tmp_path, monkeypatch):
    """The supervisor hands its own project folder to the housekeeping (never the installation's)."""
    from src.clips import runtime
    seen = {}

    def fake_maintenance(now=None, busy=False, root=None):
        """Stand in for the housekeeping: remember the folder and busy flag it was given."""
        seen["root"] = root
        seen["busy"] = busy
        return {"errors": {}, "retries": ["retry-1"]}

    monkeypatch.setattr(maintenance, "run_due_maintenance", fake_maintenance)
    monkeypatch.setattr(runtime, "ROOT", tmp_path)
    monkeypatch.setattr(runtime, "STATE", tmp_path / "output/runtime")
    monkeypatch.setattr(runtime, "snapshot", lambda: {"channels": [], "active_jobs": 0})
    monkeypatch.setattr(runtime, "manage_live_channels", lambda: {})
    monkeypatch.setattr(runtime, "queue_autopilot_jobs", lambda: [])
    monkeypatch.setattr(runtime, "write_status", lambda status: None)
    monkeypatch.setattr(jobs, "recover_stale_jobs", lambda: None)
    from src.clips import automation
    monkeypatch.setattr(automation, "queue_due_channels", lambda only_channel=None: [])
    status = runtime.tick()
    assert seen == {"root": tmp_path, "busy": False} and status["new_jobs"] == ["retry-1"]


# ---------------------------------------------------------------------------
# The daily spending cap pauses every paid call
# ---------------------------------------------------------------------------

def spend(amount):
    """Record a paid call of the given cost today."""
    execute("""INSERT INTO cost_events (channel, purpose, model, cost_usd, created_at, state)
        VALUES ('variety', 'writing', 'claude-haiku-4-5', ?, ?, 'recorded')""", (amount, utc()))


def test_daily_cap_status_follows_todays_spending(portal):
    """Under the cap → not reached; at or over it → reached (the portal's cap is $2)."""
    from src.storage.finance import daily_cap_status
    assert daily_cap_status() == {"spent": 0.0, "limit": 2.0, "reached": False}
    spend(1.25)
    assert daily_cap_status()["reached"] is False
    spend(0.75)
    status = daily_cap_status()
    assert status["reached"] is True and status["spent"] == pytest.approx(2.0)


def test_paid_calls_are_refused_at_the_cap_but_free_work_continues(portal, monkeypatch):
    """At the cap a real client raises BEFORE contacting the API; dry runs and saved answers still work."""
    from src.generation import llm
    spend(2.0)
    created = Mock(side_effect=AssertionError("the API client must not even be created at the cap"))
    monkeypatch.setattr(llm, "create_anthropic_client", created)
    client = llm.LLMClient(max_calls=5, use_cache=False)
    with pytest.raises(llm.DailyCapReached) as refused:
        client.ask("claude-haiku-4-5", "system", "question", 50, "test")
    assert "paused until midnight UTC" in str(refused.value) and client.calls_made == 0
    assert isinstance(refused.value, llm.LLMError)        # callers treat it like any failed AI step
    dry = llm.LLMClient(dry_run=True, max_calls=5, use_cache=False)
    assert dry.ask("claude-haiku-4-5", "system", "question", 50, "test")          # free: still answers
    created.assert_not_called()


def test_under_the_cap_calls_go_through_and_test_clients_are_never_checked(portal, monkeypatch):
    """Under the cap nothing is refused; a client given a ready-made (fake) API object is not cap-checked."""
    from src.generation import llm
    assert llm.stop_if_daily_cap_reached() is None
    spend(5.0)
    with pytest.raises(llm.DailyCapReached):
        llm.stop_if_daily_cap_reached()
    assert llm.LLMClient(api_client=object()).checks_daily_cap is False
    assert llm.LLMClient().checks_daily_cap is True


# ---------------------------------------------------------------------------
# Health checks and alerts
# ---------------------------------------------------------------------------

SETTINGS = health.health_settings({})


def test_supervisor_heartbeat(tmp_path):
    """Fresh heartbeat = ok; an old one or none = a problem with the command to fix it."""
    heartbeat = tmp_path / "health.json"
    assert health.check_supervisor(SETTINGS, heartbeat_file=heartbeat)["status"] == "bad"
    heartbeat.write_text(json.dumps({"updated_at": 1000.0}))
    assert health.check_supervisor(SETTINGS, now=1020.0, heartbeat_file=heartbeat)["status"] == "ok"
    stale = health.check_supervisor(SETTINGS, now=1000.0 + 3600, heartbeat_file=heartbeat)
    assert stale["status"] == "bad" and "launchctl" in stale["detail"]
    heartbeat.write_text("not json")
    assert health.check_supervisor(SETTINGS, heartbeat_file=heartbeat)["status"] == "bad"


def test_low_disk_and_battery_power_are_alerts():
    """Plenty of space = ok, under 25 GB = look, under 10 GB = problem; battery = look."""
    assert health.check_disk(SETTINGS, free_gb=133)["status"] == "ok"
    assert health.check_disk(SETTINGS, free_gb=18)["status"] == "warn"
    assert health.check_disk(SETTINGS, free_gb=6)["status"] == "bad"
    assert health.check_power("Now drawing from 'AC Power'")["status"] == "ok"
    battery = health.check_power("Now drawing from 'Battery Power'")
    assert battery["status"] == "warn" and "Plug it in" in battery["detail"]


def test_repeated_job_failures_become_a_problem(portal):
    """A kind that failed three times in a row turns the jobs check red; scattered failures do not."""
    add_job("sync", "failed", 100)
    add_job("sync", "succeeded", 50)
    assert health.check_jobs()["status"] == "ok"
    for seconds_ago in (40, 30, 20):
        add_job("clip_pipeline", "failed", seconds_ago, error="cannot import name 'plan_layout'")
    check = health.check_jobs()
    assert check["status"] == "bad" and "3 times in a row" in check["detail"] and "plan_layout" in check["detail"]
    assert check["counts"]["failed"] == 4


def test_spending_check_says_when_paid_calls_are_paused(portal):
    """Under the cap = ok; at the cap = 'every paid call is paused'."""
    assert health.check_spending()["status"] == "ok"
    spend(2.0)
    check = health.check_spending()
    assert check["status"] == "warn" and "paused" in check["detail"] and check["spent"] == 2.0


def test_backup_age_check():
    """No backup yet = look; a fresh one = ok; an old one = problem."""
    assert health.check_backups(SETTINGS, age_hours=None)["status"] == "warn"
    assert health.check_backups(SETTINGS, age_hours=5)["status"] == "ok"
    assert health.check_backups(SETTINGS, age_hours=80)["status"] == "bad"


def test_token_warnings_only_for_tokens_that_cannot_renew_themselves():
    """TikTok/YouTube renew themselves (alert only after a failed sync); Instagram warns before it ends."""
    now = 2_000_000_000.0
    day = 86400

    def account(platform, expires=None, error="", connected_days_ago=1):
        """Build one connected-account row for the token checks."""
        connected = datetime.fromtimestamp(now - connected_days_ago * day, timezone.utc).isoformat()
        return {"channel": "variety", "platform": platform, "token_expires_at": expires, "connected_at": connected,
                "last_error": error}

    assert health.token_state(account("youtube", expires=now - 5 * day), SETTINGS, now)[0] == "ok"
    assert health.token_state(account("tiktok", error="invalid_grant"), SETTINGS, now)[0] == "bad"
    assert health.token_state(account("instagram", expires=now + 30 * day), SETTINGS, now)[0] == "ok"
    status, text = health.token_state(account("instagram", expires=now + 3 * day), SETTINGS, now)
    assert status == "warn" and "3 day(s)" in text
    assert health.token_state(account("instagram", expires=now - day), SETTINGS, now)[0] == "bad"
    # No saved date: estimated as 60 days after connecting.
    assert health.token_state(account("instagram", connected_days_ago=10), SETTINGS, now)[0] == "ok"
    status, text = health.token_state(account("instagram", connected_days_ago=56), SETTINGS, now)
    assert status == "warn" and "estimated" in text
    assert health.token_state(account("instagram", connected_days_ago=70), SETTINGS, now)[0] == "bad"


def test_collect_gathers_alerts_and_survives_a_broken_check(portal, monkeypatch):
    """Every check is listed; warn/bad ones are the alerts; a check that crashes becomes a warning, not a 500."""
    monkeypatch.setattr(health, "check_power", lambda: health.make_check("Power", "warn", "on battery", "Plug it in."))

    def crash():
        """Stand in for a check that fails with a database error."""
        raise RuntimeError("database is locked")

    monkeypatch.setattr(health, "check_deliveries", crash)
    report = health.collect()
    names = [check["name"] for check in report["checks"]]
    assert "Disk space" in names and "Spending" in names and "Account tokens" in names
    alert_names = [alert["name"] for alert in report["alerts"]]
    assert "Power" in alert_names and "Health check" in alert_names
    assert report["status"] in ("warn", "bad")


def test_health_page_and_banner(portal, monkeypatch):
    """The Health page lists the checks and the failed jobs; other pages show the alerts in a banner."""
    client, _ = portal
    add_job("clip_render", "failed", 120, error="FFmpeg could not render the clip")
    page = client.get("/health")
    assert page.status_code == 200
    for text in ("Disk space", "Background jobs", "Daily database backups", "FFmpeg could not render the clip",
                 "Account tokens", "Safety filter"):
        assert text in page.text, text
    alert = health.make_check("Disk space", "bad", "6 GB free", "Free up space.")
    monkeypatch.setattr(health, "banner_alerts", lambda: [alert])
    overview = client.get("/").text
    assert "Disk space: 6 GB free." in overview and 'href="/health"' in overview
    # Logged out, the page is as private as every other page.
    client.post("/logout", data={"form_token": token(client)})
    assert client.get("/health", follow_redirects=False).status_code == 303


@pytest.mark.parametrize("start, expected", [("original", "running"), (None, "running"),
                                             ("new", "interrupted"), ("", "interrupted")])
def test_recovery_checks_worker_identity(portal, monkeypatch, start, expected):
    """Keep silent living workers in their slot and detect a dead or reused process ID."""
    job = add_job("clip_pipeline", "running", 600)
    execute("UPDATE jobs SET worker_pid=123, worker_started='original' WHERE id=?", (job,))
    monkeypatch.setattr(jobs, "process_start", Mock(return_value=start))
    jobs.recover_stale_jobs()
    assert jobs.job_record(job)["status"] == expected
    if expected == "interrupted":
        jobs.update_job(job, "Complete", 100, status="succeeded")
        assert "late" in jobs.job_record(job)["events"][-1]["message"]
