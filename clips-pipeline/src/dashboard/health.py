# =============================================================
# src/dashboard/health.py — is everything still running?
#
# One place that answers "is ShortsEngine healthy right now?" for the
# Health page (/health) and for the warning banner on every page.
#
# It only LOOKS: at the supervisor's heartbeat file, the disk, the jobs
# table, today's spending, the database backups, the connected accounts'
# token dates and the local model files. Nothing here calls a paid
# service or the internet, and nothing is changed.
#
# Each check returns the same small shape:
#   {"name": "Disk space", "status": "ok" | "warn" | "bad",
#    "summary": "133 GB free", "detail": "what to do about it"}
# A "warn" or "bad" check is also shown as an alert in the banner.
# Limits come from config/runtime.yaml (`health:` section).
# =============================================================

import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.storage.database import get_connection

ROOT = Path(__file__).resolve().parents[2]
HEARTBEAT_FILE = ROOT / "output" / "runtime" / "health.json"

DEFAULTS = {"low_disk_warn_gb": 25, "supervisor_stale_seconds": 180, "backup_stale_hours": 36,
            "token_warn_days": 7}

# Platforms whose tokens renew themselves (a refresh token is stored).
SELF_RENEWING = ("tiktok", "youtube")
# A long-lived Instagram token lasts about this many days.
INSTAGRAM_TOKEN_DAYS = 60

# The banner is on every page, so the checks are remembered for a short time.
CACHE_SECONDS = 60
_cache = {"at": 0.0, "report": None}


def health_settings(values=None):
    """
    Combine the defaults with the `health:` section of config/runtime.yaml.

    Args:
        values (dict or None): The YAML section (None = read the file).

    Returns:
        dict: The limits used by the checks.
    """
    if values is None:
        from src.clips.maintenance import runtime_section
        values = runtime_section("health")
    settings = dict(DEFAULTS)
    for key, value in (values or {}).items():
        if key in settings and value is not None:
            settings[key] = float(value)
    return settings


def make_check(name, status, summary, detail=""):
    """
    Build one check result.

    Args:
        name (str): What was checked, e.g. "Disk space".
        status (str): "ok", "warn" or "bad".
        summary (str): The measured value in a few words.
        detail (str): What it means or what to do (shown when not ok).

    Returns:
        dict: {"name", "status", "summary", "detail"}.
    """
    return {"name": name, "status": status, "summary": summary, "detail": detail}


def check_supervisor(settings, now=None, heartbeat_file=None):
    """
    Check that the clip supervisor is alive.

    The supervisor rewrites output/runtime/health.json every few seconds;
    an old file means it stopped (or the Mac was asleep).

    Args:
        settings (dict): From health_settings().
        now (float or None): Current time in seconds (tests pass a fixed value).
        heartbeat_file (Path or None): For tests.

    Returns:
        dict: The check result.
    """
    now = time.time() if now is None else now
    path = Path(heartbeat_file or HEARTBEAT_FILE)
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
        age = now - float(status.get("updated_at", 0))
    except (OSError, ValueError):
        return make_check("Supervisor", "bad", "no heartbeat file",
                          "The clip supervisor has never reported. Start it: python -m src.clips.runtime")
    if age > settings["supervisor_stale_seconds"]:
        return make_check("Supervisor", "bad", f"last reported {age / 60:.0f} min ago",
                          "The clip supervisor stopped or the Mac slept. It restarts at login; to restart now: "
                          "launchctl kickstart -k gui/$UID/com.shortsengine.clips")
    return make_check("Supervisor", "ok", f"running, reported {age:.0f} s ago")


def check_disk(settings, free_gb=None):
    """
    Check the free disk space.

    Args:
        settings (dict): From health_settings().
        free_gb (float or None): For tests; None = measure the project's disk.

    Returns:
        dict: The check result.
    """
    if free_gb is None:
        free_gb = shutil.disk_usage(ROOT).free / 1024 ** 3
    if free_gb < 10:
        return make_check("Disk space", "bad", f"{free_gb:.0f} GB free",
                          "Below 10 GB live recording stops, and below 5 GB all new work pauses. Free up space.")
    if free_gb < settings["low_disk_warn_gb"]:
        return make_check("Disk space", "warn", f"{free_gb:.0f} GB free",
                          f"Below {settings['low_disk_warn_gb']:.0f} GB. Recording stops at 10 GB.")
    return make_check("Disk space", "ok", f"{free_gb:.0f} GB free")


def check_power(battery_text=None):
    """
    Check whether the Mac runs on battery (it then sleeps and jobs stall).

    Args:
        battery_text (str or None): For tests; None = ask macOS (`pmset -g batt`).

    Returns:
        dict or None: The check result, or None on computers without `pmset`
        (a Linux server has no battery to check).
    """
    if battery_text is None:
        if sys.platform != "darwin":
            return None
        try:
            battery_text = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True,
                                          timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
    if "Battery Power" in battery_text:
        return make_check("Power", "warn", "on battery",
                          "On battery the Mac sleeps after a minute and recording, rendering and uploads stall. "
                          "Plug it in.")
    return make_check("Power", "ok", "plugged in")


def check_jobs(hours=24):
    """
    Summarise the background jobs of the last day and flag repeated failures.

    Args:
        hours (float): How far back to count.

    Returns:
        dict: The check result, with extra keys "counts" ({status: number})
              and "repeated" (from retries.repeated_failures()).
    """
    from src.dashboard import retries

    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    connection = get_connection()
    try:
        rows = connection.execute("SELECT status, COUNT(*) AS count FROM jobs WHERE created_at >= ? GROUP BY status",
                                  (since,)).fetchall()
    finally:
        connection.close()
    counts = {}
    for row in rows:
        counts[row["status"]] = row["count"]
    repeated = retries.repeated_failures()
    failed = counts.get("failed", 0) + counts.get("interrupted", 0)
    summary = f"{counts.get('succeeded', 0)} succeeded, {failed} failed or interrupted in {hours:.0f} h"
    if repeated:
        worst = repeated[0]
        detail = (f"{worst['kind']} for {worst['channel']} has failed {worst['failures']} times in a row: "
                  f"{worst['last_error'] or 'no error text'}. The supervisor now waits longer between tries.")
        check = make_check("Background jobs", "bad", summary, detail)
    elif failed:
        check = make_check("Background jobs", "ok", summary,
                           "Some jobs failed but none keeps failing; free ones are retried automatically.")
    else:
        check = make_check("Background jobs", "ok", summary)
    check["counts"] = counts
    check["repeated"] = repeated
    return check


def check_spending():
    """
    Compare today's spending with the daily cap.

    Returns:
        dict: The check result, with extra keys "spent" and "limit" (dollars).
    """
    from src.dashboard.settings import job_settings
    from src.generation.llm import read_out_of_credits
    from src.storage.finance import spent_today

    connection = get_connection()
    try:
        spent = float(spent_today(connection))
    finally:
        connection.close()
    limit = float(job_settings().daily_limit_usd)
    summary = f"${spent:.2f} of ${limit:.2f} today (UTC)"
    if read_out_of_credits():
        check = make_check("Spending", "bad", summary, "The Anthropic account is out of credits: AI steps are skipped.")
    elif spent >= limit:
        check = make_check("Spending", "warn", summary,
                           "Today's cap is reached: every paid call is paused until midnight UTC "
                           "(config/dashboard.yaml jobs.daily_limit_usd). Free local work continues.")
    elif spent >= 0.8 * limit:
        check = make_check("Spending", "ok", summary, "More than 80% of today's cap is used.")
    else:
        check = make_check("Spending", "ok", summary)
    check["spent"] = round(spent, 4)
    check["limit"] = limit
    return check


def check_backups(settings, age_hours="measure"):
    """
    Check that a recent database backup exists.

    Args:
        settings (dict): From health_settings().
        age_hours: For tests (a number or None); "measure" = look at the backup folder.

    Returns:
        dict: The check result.
    """
    from src.clips.maintenance import backup_settings
    from src.storage import backups

    options = backup_settings()
    if age_hours == "measure":
        age_hours = backups.newest_backup_age_hours(ROOT / options["folder"])
    if not options["enabled"]:
        return make_check("Database backups", "warn", "switched off", "backups.enabled is false in config/runtime.yaml.")
    if age_hours is None:
        return make_check("Database backups", "warn", "no daily backup yet",
                          "The supervisor makes one within a day; or run: python -m src.storage.backups")
    if age_hours > settings["backup_stale_hours"]:
        return make_check("Database backups", "bad", f"newest is {age_hours:.0f} h old",
                          "The daily backup has not run. Is the supervisor running?")
    return make_check("Database backups", "ok", f"newest is {age_hours:.0f} h old, keeping {options['keep']}")


def token_state(account, settings, now=None):
    """
    Judge one connected account's login token.

    Args:
        account (dict): An accounts row (platform, channel, token_expires_at,
            connected_at, last_error).
        settings (dict): From health_settings().
        now (float or None): Current time in seconds.

    Returns:
        tuple: (status, text). TikTok and YouTube tokens renew themselves, so
               they only warn when the last renewal or sync failed. An
               Instagram token cannot renew itself: it warns `token_warn_days`
               before it ends (estimated from the day it was connected when
               the real date is unknown).
    """
    now = time.time() if now is None else now
    label = f"{account['channel']} / {account['platform']}"
    if account.get("last_error"):
        return "bad", f"{label}: the last sync failed ({account['last_error'][:120]}). Reconnect it on the channel page."
    if account["platform"] in SELF_RENEWING:
        return "ok", f"{label}: renews itself"
    expires = account.get("token_expires_at")
    estimated = ""
    if not expires:
        try:
            connected = datetime.fromisoformat(account["connected_at"])
            if connected.tzinfo is None:
                connected = connected.replace(tzinfo=timezone.utc)
            expires = connected.timestamp() + INSTAGRAM_TOKEN_DAYS * 86400
            estimated = " (estimated: about 60 days after it was connected)"
        except (TypeError, ValueError):
            return "warn", f"{label}: expiry unknown. Reconnect it if posting fails."
    days_left = (float(expires) - now) / 86400
    if days_left <= 0:
        return "bad", f"{label}: the token has expired{estimated}. Reconnect it on the channel page."
    if days_left <= settings["token_warn_days"]:
        return "warn", f"{label}: the token ends in {days_left:.0f} day(s){estimated}. Reconnect it soon."
    return "ok", f"{label}: {days_left:.0f} days left{estimated}"


def check_tokens(settings, now=None):
    """
    Check every connected account's token.

    Args:
        settings (dict): From health_settings().
        now (float or None): For tests.

    Returns:
        dict: The check result, with an extra key "accounts" ([{"status", "text"}]).
    """
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT channel, platform, token_expires_at, connected_at, last_error
            FROM accounts ORDER BY channel, platform""").fetchall()
    finally:
        connection.close()
    from src.dashboard.settings import clip_channel_keys
    configured = clip_channel_keys()
    rows = [row for row in rows if row["channel"] in configured]
    accounts = []
    worst = "ok"
    problems = []
    for row in rows:
        status, text = token_state(dict(row), settings, now)
        accounts.append({"status": status, "text": text})
        if status != "ok":
            problems.append(text)
            if status == "bad" or worst == "ok":
                worst = status
    summary = f"{len(rows)} connected account(s)" if rows else "no connected accounts"
    check = make_check("Account tokens", worst, summary, " ".join(problems))
    check["accounts"] = accounts
    return check


def check_deliveries():
    """
    Look for uploads whose result is unknown (they need a manual look before any retry).

    Returns:
        dict: The check result.
    """
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT video_id, platform, status FROM publishing_deliveries
            WHERE status IN ('sending', 'uncertain') ORDER BY video_id""").fetchall()
    finally:
        connection.close()
    if not rows:
        return make_check("Uploads", "ok", "no upload is stuck or unclear")
    listed = []
    for row in rows[:5]:
        listed.append(f"video {row['video_id']} on {row['platform']} ({row['status']})")
    return make_check("Uploads", "warn", f"{len(rows)} upload(s) with an unknown result",
                      "Check the platform by hand before retrying, so nothing is posted twice: " + ", ".join(listed))


def check_posting():
    """
    Show channels whose posting the account health monitor paused, and its open findings.

    Returns:
        dict: The check result, with extra keys "pauses" (paused channels) and
              "events" (findings the owner has not cleared).
    """
    from src.analytics import account_health

    pauses = account_health.paused_channels()
    events = account_health.open_events()
    if pauses:
        names = []
        for pause in pauses:
            names.append(pause["channel"])
        check = make_check("Posting", "bad", "paused for " + ", ".join(names),
                           pauses[0]["reason"] + " Nothing is posted for this channel until you press "
                           "Resume posting on the Health page.")
    elif events:
        check = make_check("Posting", "warn", f"{len(events)} account finding(s) to look at", events[0]["detail"])
    else:
        check = make_check("Posting", "ok", "no channel is paused; no removed or restricted posts found")
    check["pauses"] = pauses
    check["events"] = events
    return check


def clips_channel_configs():
    """
    Load every clips channel's settings.

    Returns:
        list[tuple]: (channel key, config dict) pairs; channels whose YAML cannot be read are skipped.
    """
    from src.dashboard.settings import channel_config, list_channels

    found = []
    for item in list_channels():
        try:
            config = channel_config(item["key"])
        except ValueError:
            continue
        if config.get("type") == "clips":
            found.append((item["key"], config))
    return found


def check_supply():
    """
    Check whether each clips channel has enough clips to keep posting (src/clips/supply.py).

    Returns:
        dict: The check result for the worst channel, with an extra key "channels"
              (one supply_status() per clips channel).
    """
    from src.clips.supply import supply_status

    statuses = []
    for channel, config in clips_channel_configs():
        try:
            statuses.append(supply_status(channel, config))
        except ValueError:
            continue
    if not statuses:
        return make_check("Clip supply", "ok", "no clips channel")
    order = {"ok": 0, "warn": 1, "bad": 2}
    worst = statuses[0]
    for status in statuses:
        if order[status["status"]] > order[worst["status"]]:
            worst = status
    check = make_check("Clip supply", worst["status"], f"{worst['channel']}: {worst['summary']}", worst["detail"])
    check["channels"] = statuses
    return check


def check_permissions():
    """
    Summarise the streamers' permissions (src/clips/permissions.py).

    Returns:
        dict: The check result, with an extra key "rows" (the tracker table). It
              warns when a revoked streamer still has approved clips, because
              those will (correctly) never be posted and the owner should know.
    """
    from src.clips.permissions import permission_rows

    rows = []
    for channel, config in clips_channel_configs():
        try:
            for row in permission_rows(channel, config):
                rows.append(dict(row, channel=channel))
        except ValueError:
            continue
    active = 0
    revoked = 0
    blocked = 0
    for row in rows:
        if row["status"] == "active":
            active += 1
        elif row["status"] == "revoked":
            revoked += 1
            blocked += row["blocked"] + row["waiting"]
    summary = f"{len(rows)} streamers: {active} active, {revoked} revoked"
    if blocked:
        check = make_check("Permissions", "warn", summary,
                           f"{blocked} clip(s) of a streamer who took their permission back are still in the "
                           "queue. They will never be posted; reject or delete them.")
    else:
        check = make_check("Permissions", "ok", summary)
    check["rows"] = rows
    return check


def check_safety_filter():
    """
    Check that the content safety filter can run and how many drafts it has not seen.

    Returns:
        dict: The check result.
    """
    from src.clips import nsfw, screen_text

    missing = []
    if not (screen_text.DETECTOR_PATH.is_file() and screen_text.RECOGNISER_PATH.is_file()):
        missing.append("text reading (models/ocr)")
    if not nsfw.MODEL_PATH.is_file():
        missing.append("adult-content classifier (models/nsfw)")
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT c.decision_json FROM videos v JOIN clips c ON c.video_id = v.id
            WHERE v.status='drafted'""").fetchall()
    finally:
        connection.close()
    unchecked = 0
    flagged = 0
    for row in rows:
        record = json.loads(row["decision_json"] or "{}").get("safety") or {}
        if not record.get("checks"):
            unchecked += 1
        elif record.get("status") == "review":
            flagged += 1
    summary = f"{len(rows)} waiting drafts: {flagged} flagged, {unchecked} not checked yet"
    if missing:
        return make_check("Safety filter", "warn", summary,
                          "Model files missing: " + ", ".join(missing) + ". They download on first use; "
                          "until then those checks say 'not available'.")
    return make_check("Safety filter", "ok", summary)


def collect(use_cache=False):
    """
    Run every health check.

    Args:
        use_cache (bool): True = reuse the result of the last minute (the banner).

    Returns:
        dict: {"checked_at", "checks": [...], "alerts": [checks that are warn/bad],
               "status": the worst status of all checks}.
    """
    now = time.time()
    if use_cache and _cache["report"] is not None and now - _cache["at"] < CACHE_SECONDS:
        return _cache["report"]
    settings = health_settings()
    checks = []
    for run in (lambda: check_supervisor(settings), lambda: check_disk(settings), check_power, check_jobs,
                check_spending, lambda: check_backups(settings), lambda: check_tokens(settings),
                check_deliveries, check_posting, check_supply, check_permissions, check_safety_filter):
        try:
            check = run()
        except Exception as error:   # one broken check must not hide the others
            check = make_check("Health check", "warn", "a check could not run", str(error)[:200])
        if check is not None:
            checks.append(check)
    alerts = []
    worst = "ok"
    for check in checks:
        if check["status"] != "ok":
            alerts.append(check)
            if check["status"] == "bad" or worst == "ok":
                worst = check["status"]
    report = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "checks": checks,
              "alerts": alerts, "status": worst}
    _cache["at"] = now
    _cache["report"] = report
    return report


def banner_alerts():
    """
    Give the alerts for the banner on every page (cached for a minute).

    Returns:
        list[dict]: The checks that are "warn" or "bad"; [] when all is well
                    or the checks themselves cannot run (a page must never
                    fail because of its banner).
    """
    try:
        return collect(use_cache=True)["alerts"]
    except Exception:
        return []
