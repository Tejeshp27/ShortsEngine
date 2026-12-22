# =============================================================
# src/analytics/account_health.py — is a channel's account in trouble?
#
# Once a day this asks the platforms' OFFICIAL APIs about the posts the
# app made (no scraping, nothing a logged-out visitor could not be told
# by the API with the account's own token):
#
#   removed      a post the platform no longer has (taken down or deleted)
#   copyright    YouTube rejected the upload for copyright or a claim
#   restricted   YouTube blocks the video in some countries or
#                age-restricted it (often what a claim looks like from the API)
#   reach_drop   the newest posts get far fewer early views than the
#                posts before them (worked out from the statistics the
#                app already collects every day; no extra request)
#
# Any finding PAUSES that channel's posting and shows an alert on the
# Health page and in the banner. Nothing is posted for the channel
# (scheduled, autopilot or "Post now") until the owner presses
# "Resume posting". Pausing is the safe direction: a channel that is
# getting strikes should not keep uploading while nobody is looking.
#
# What the official APIs can NOT tell us (said openly, not guessed):
#   - TikTok's API reports whether a video still exists, but not copyright
#     claims or strikes.
#   - YouTube's Data API shows rejections and country blocks, but not a
#     Content ID claim that only takes the ad money.
#   - Instagram's API answers the same way for "post removed" and "token
#     rejected", so Instagram posts are not checked for removal.
#
# Run by the supervisor once a day (src/clips/maintenance.py), or by hand:
#   python -m src.analytics.account_health            # check every channel
#   python -m src.analytics.account_health --dry-run  # only the reach check (no requests)
# =============================================================

import argparse
import json
import statistics
from datetime import datetime, timedelta, timezone

from src.storage.database import get_connection

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
TIKTOK_API = "https://open.tiktokapis.com/v2"

# YouTube answers for up to 50 videos in one request (one quota unit); TikTok for 20.
YOUTUBE_BATCH = 50
TIKTOK_BATCH = 20

# Only posts from the last 90 days are asked about: older ones change rarely,
# and this keeps the daily check to a handful of requests.
CHECK_POSTS_FROM_DAYS = 90

# upload/rejection words from YouTube that mean a copyright problem.
COPYRIGHT_REASONS = ("copyright", "claim", "trademark")

DEFAULTS = {"enabled": True, "reach_recent_posts": 5, "reach_baseline_posts": 20, "reach_min_baseline": 8,
            "reach_drop_share": 0.3, "reach_measure_after_hours": 36}

KIND_LABELS = {"removed": "post removed", "copyright": "copyright problem", "restricted": "video restricted",
               "reach_drop": "sudden drop in reach"}


def health_monitor_settings(values=None):
    """
    Combine the defaults with the `account_health:` section of config/runtime.yaml.

    Args:
        values (dict or None): The YAML section (None = read the file).

    Returns:
        dict: The settings used by the daily check.
    """
    if values is None:
        from src.clips.maintenance import runtime_section
        values = runtime_section("account_health")
    settings = dict(DEFAULTS)
    for key, value in (values or {}).items():
        if key in settings and value is not None:
            settings[key] = value
    return settings


def now_text(now=None):
    """Return a UTC time as text, to the second (now when none is given)."""
    return (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")


def create_account_health_tables(connection):
    """
    Add the monitor's two tables if they are missing.

    account_health_events: one row per finding (kept as history; "cleared_at"
        is filled when the owner resumes posting).
    posting_pauses: one row per paused channel, with the reason.

    Args:
        connection: An open SQLite connection owned by the caller.
    """
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS account_health_events (
            id INTEGER PRIMARY KEY,
            channel TEXT NOT NULL,
            platform TEXT NOT NULL,
            kind TEXT NOT NULL,
            video_id INTEGER,
            post_id TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            found_at TEXT NOT NULL,
            cleared_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS account_health_events_channel ON account_health_events(channel, cleared_at);
        CREATE TABLE IF NOT EXISTS posting_pauses (
            channel TEXT PRIMARY KEY,
            reason TEXT NOT NULL,
            paused_at TEXT NOT NULL
        );
    """)


# ---------------------------------------------------------------------------
# Reading the platforms' answers (pure functions: easy to test with saved answers)
# ---------------------------------------------------------------------------

def youtube_findings(post_ids, answer):
    """
    Read YouTube's answer about a batch of videos.

    Args:
        post_ids (list[str]): The video IDs that were asked about.
        answer (dict): The JSON from videos.list (part=status,contentDetails).

    Returns:
        dict: {post_id: (kind, detail)} for the videos with a problem. A video
              that is simply private or still processing is not a problem.

    Example:
        A video missing from the answer → ("removed", "YouTube no longer lists this video.").
    """
    by_id = {}
    for item in answer.get("items", []):
        by_id[item.get("id")] = item
    findings = {}
    for post_id in post_ids:
        item = by_id.get(post_id)
        if item is None:
            findings[post_id] = ("removed", "YouTube no longer lists this video (deleted or taken down).")
            continue
        status = item.get("status", {})
        upload = status.get("uploadStatus", "")
        reason = str(status.get("rejectionReason") or status.get("failureReason") or "")
        if upload == "rejected" and any(word in reason for word in COPYRIGHT_REASONS):
            findings[post_id] = ("copyright", f"YouTube rejected this video: {reason}.")
            continue
        if upload in ("rejected", "deleted", "failed"):
            findings[post_id] = ("removed", f"YouTube marks this video as {upload}" + (f" ({reason})." if reason else "."))
            continue
        details = item.get("contentDetails", {})
        blocked = (details.get("regionRestriction") or {}).get("blocked") or []
        if blocked:
            findings[post_id] = ("restricted", f"Blocked in {len(blocked)} countr{'y' if len(blocked) == 1 else 'ies'} "
                                 "(often the result of a copyright claim).")
            continue
        if (details.get("contentRating") or {}).get("ytRating") == "ytAgeRestricted":
            findings[post_id] = ("restricted", "YouTube age-restricted this video.")
    return findings


def tiktok_findings(post_ids, answer):
    """
    Read TikTok's answer about a batch of videos.

    Args:
        post_ids (list[str]): The video IDs that were asked about.
        answer (dict): The JSON from /v2/video/query/.

    Returns:
        dict: {post_id: (kind, detail)}; a video TikTok does not return is "removed".
    """
    present = set()
    for video in (answer.get("data") or {}).get("videos", []):
        present.add(str(video.get("id")))
    findings = {}
    for post_id in post_ids:
        if str(post_id) not in present:
            findings[post_id] = ("removed", "TikTok no longer returns this video for the account "
                                 "(deleted, taken down, or made private).")
    return findings


def batches(values, size):
    """
    Split a list into pieces of at most `size` items.

    Args:
        values (list): Any list.
        size (int): The largest piece.

    Returns:
        list[list]: The pieces, in order.
    """
    pieces = []
    for start in range(0, len(values), size):
        pieces.append(values[start:start + size])
    return pieces


def check_posts(platform, post_ids, token):
    """
    Ask one platform's official API about a list of posts.

    Args:
        platform (str): "youtube" or "tiktok".
        post_ids (list[str]): The platform's own IDs of posts the app made.
        token (str): The account's access token (sent in a header, never logged).

    Returns:
        dict: {post_id: (kind, detail)} for posts with a problem.

    Raises:
        ValueError: If the platform cannot be reached or refuses (from api_json);
                    the caller then records "could not check", never "removed".
    """
    from src.dashboard.accounts import api_json

    findings = {}
    if platform == "youtube":
        for group in batches(post_ids, YOUTUBE_BATCH):
            answer = api_json("GET", YOUTUBE_API + "/videos", token,
                              params={"part": "status,contentDetails", "id": ",".join(group)})
            findings.update(youtube_findings(group, answer))
    elif platform == "tiktok":
        for group in batches(post_ids, TIKTOK_BATCH):
            answer = api_json("POST", TIKTOK_API + "/video/query/", token, params={"fields": "id"},
                              json={"filters": {"video_ids": [str(post_id) for post_id in group]}})
            findings.update(tiktok_findings(group, answer))
    return findings


# ---------------------------------------------------------------------------
# Reach: are the newest posts getting far fewer early views?
# ---------------------------------------------------------------------------

def early_views(connection, channel, platform, measure_after_hours):
    """
    Get each post's views at about the same age, newest post first.

    Views keep growing for weeks, so comparing today's totals would always
    make new posts look weak. Instead each post is measured by the FIRST
    statistics snapshot taken at least `measure_after_hours` after it was
    posted (about its second day).

    Args:
        connection: An open SQLite connection.
        channel (str): The channel.
        platform (str): "youtube", "tiktok" or "instagram".
        measure_after_hours (float): The age at which a post is measured.

    Returns:
        list[dict]: {"video_id", "posted_at", "views"} for posts old enough to
                    have such a snapshot, newest first.
    """
    posts = connection.execute("""SELECT p.video_id, p.confirmed_at FROM platform_posts p
        JOIN videos v ON v.id = p.video_id WHERE v.channel=? AND p.platform=?
        ORDER BY p.confirmed_at DESC""", (channel, platform)).fetchall()
    measured = []
    for post in posts:
        try:
            posted = datetime.fromisoformat(post["confirmed_at"])
        except (TypeError, ValueError):
            continue
        if posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
        after = (posted + timedelta(hours=measure_after_hours)).isoformat(timespec="seconds")
        row = connection.execute("""SELECT views FROM metrics WHERE video_id=? AND platform=? AND collected_at >= ?
            ORDER BY collected_at LIMIT 1""", (post["video_id"], platform, after)).fetchone()
        if row is not None and row["views"] is not None:
            measured.append({"video_id": post["video_id"], "posted_at": post["confirmed_at"], "views": row["views"]})
    return measured


def reach_drop(measured, settings):
    """
    Decide whether the newest posts' early views dropped sharply.

    Args:
        measured (list[dict]): From early_views(), newest first.
        settings (dict): reach_recent_posts, reach_baseline_posts,
            reach_min_baseline, reach_drop_share.

    Returns:
        dict: {"dropped": bool, "detail": str, "recent_median", "baseline_median"}.
              With too few posts to compare, dropped is False and the detail says so.

    Example:
        Baseline posts got about 1,000 early views, the newest five about 150,
        and the limit is 30% → dropped (150 is 15% of 1,000).
    """
    recent_count = int(settings["reach_recent_posts"])
    recent = measured[:recent_count]
    baseline = measured[recent_count:recent_count + int(settings["reach_baseline_posts"])]
    if len(recent) < recent_count or len(baseline) < int(settings["reach_min_baseline"]):
        return {"dropped": False, "recent_median": None, "baseline_median": None,
                "detail": f"Not enough posts to compare yet ({len(measured)} measured; "
                          f"{recent_count + int(settings['reach_min_baseline'])} needed)."}
    # The median (the middle value) is used so that one viral post or one dud does not decide the answer.
    recent_median = statistics.median(post["views"] for post in recent)
    baseline_median = statistics.median(post["views"] for post in baseline)
    if baseline_median <= 0:
        return {"dropped": False, "recent_median": recent_median, "baseline_median": baseline_median,
                "detail": "The earlier posts have no views to compare with."}
    share = recent_median / baseline_median
    dropped = share < float(settings["reach_drop_share"])
    detail = (f"The newest {recent_count} posts got about {recent_median:.0f} early views; the "
              f"{len(baseline)} before them about {baseline_median:.0f} ({share:.0%}).")
    return {"dropped": dropped, "recent_median": recent_median, "baseline_median": baseline_median,
            "detail": detail}


# ---------------------------------------------------------------------------
# Pausing and resuming a channel's posting
# ---------------------------------------------------------------------------

def posting_pause(channel):
    """
    Read a channel's posting pause.

    Args:
        channel (str): The channel.

    Returns:
        dict or None: {"channel", "reason", "paused_at"} while posting is
        paused; None when the channel may post.
    """
    connection = get_connection()
    try:
        create_account_health_tables(connection)
        row = connection.execute("SELECT * FROM posting_pauses WHERE channel=?", (channel,)).fetchone()
    finally:
        connection.close()
    return dict(row) if row else None


def pause_posting(channel, reason, now=None):
    """
    Pause a channel's posting (it stays paused until the owner resumes it).

    A channel that is already paused keeps its first reason and time: the
    owner should see what started it.

    Args:
        channel (str): The channel.
        reason (str): Why, in a sentence for the owner.
        now (datetime or None): For tests.

    Returns:
        bool: True when this call paused it, False when it was paused already.
    """
    connection = get_connection()
    try:
        create_account_health_tables(connection)
        cursor = connection.execute("INSERT OR IGNORE INTO posting_pauses (channel, reason, paused_at) VALUES (?, ?, ?)",
                                    (channel, reason[:500], now_text(now)))
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def resume_posting(channel, now=None):
    """
    Let a channel post again and mark its open findings as seen (owner's button).

    Args:
        channel (str): The channel.
        now (datetime or None): For tests.

    Returns:
        bool: True when a pause was lifted.
    """
    connection = get_connection()
    try:
        create_account_health_tables(connection)
        cursor = connection.execute("DELETE FROM posting_pauses WHERE channel=?", (channel,))
        connection.execute("UPDATE account_health_events SET cleared_at=? WHERE channel=? AND cleared_at=''",
                           (now_text(now), channel))
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def open_events(channel=None):
    """
    List the findings the owner has not cleared yet.

    Args:
        channel (str or None): Only this channel; None = all.

    Returns:
        list[dict]: Event rows, newest first.
    """
    connection = get_connection()
    try:
        create_account_health_tables(connection)
        if channel:
            rows = connection.execute("""SELECT * FROM account_health_events WHERE cleared_at='' AND channel=?
                ORDER BY id DESC""", (channel,)).fetchall()
        else:
            rows = connection.execute("SELECT * FROM account_health_events WHERE cleared_at='' ORDER BY id DESC"
                                      ).fetchall()
    finally:
        connection.close()
    events = []
    for row in rows:
        events.append(dict(row))
    return events


def paused_channels():
    """
    List every channel whose posting is paused.

    Returns:
        list[dict]: {"channel", "reason", "paused_at"} rows.
    """
    connection = get_connection()
    try:
        create_account_health_tables(connection)
        rows = connection.execute("SELECT * FROM posting_pauses ORDER BY channel").fetchall()
    finally:
        connection.close()
    pauses = []
    for row in rows:
        pauses.append(dict(row))
    return pauses


def record_event(connection, channel, platform, kind, video_id, post_id, detail, now=None):
    """
    Save one finding, unless the same one is already open.

    Args:
        connection: An open SQLite connection (the caller commits).
        channel, platform (str): Where it was found.
        kind (str): "removed", "copyright", "restricted" or "reach_drop".
        video_id (int or None): Our video, when the finding is about one post.
        post_id (str): The platform's ID of that post ("" for a reach drop).
        detail (str): A sentence for the owner.
        now (datetime or None): For tests.

    Returns:
        bool: True when a new row was saved (a repeat of an open finding is not).
    """
    existing = connection.execute("""SELECT 1 FROM account_health_events WHERE channel=? AND platform=? AND kind=?
        AND post_id=? AND cleared_at=''""", (channel, platform, kind, post_id or "")).fetchone()
    if existing:
        return False
    connection.execute("""INSERT INTO account_health_events (channel, platform, kind, video_id, post_id, detail,
        found_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                       (channel, platform, kind, video_id, post_id or "", detail[:500], now_text(now)))
    return True


# ---------------------------------------------------------------------------
# The daily check
# ---------------------------------------------------------------------------

def posts_to_check(connection, channel, platform, now=None):
    """
    List a channel's recent public posts on one platform.

    Args:
        connection: An open SQLite connection.
        channel (str): The channel.
        platform (str): The platform.
        now (datetime or None): For tests.

    Returns:
        list[dict]: {"video_id", "post_id"} for posts confirmed in the last
                    CHECK_POSTS_FROM_DAYS days, minus posts already reported
                    as removed (asking again every day would be pointless).
    """
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=CHECK_POSTS_FROM_DAYS)).isoformat(timespec="seconds")
    rows = connection.execute("""SELECT p.video_id, p.post_id FROM platform_posts p
        JOIN videos v ON v.id = p.video_id WHERE v.channel=? AND p.platform=? AND p.confirmed_at >= ?
        AND NOT EXISTS (SELECT 1 FROM account_health_events e WHERE e.platform = p.platform
                        AND e.post_id = p.post_id AND e.kind = 'removed')
        ORDER BY p.confirmed_at DESC""", (channel, platform, since)).fetchall()
    posts = []
    for row in rows:
        posts.append(dict(row))
    return posts


def check_channel(channel, dry_run=False, now=None, settings=None, check=None, token_for=None):
    """
    Run the daily check for one channel and pause its posting on any new finding.

    Args:
        channel (str): The channel.
        dry_run (bool): True = no API requests (only the reach check, which
            uses statistics already in the database).
        now (datetime or None): For tests.
        settings (dict or None): From health_monitor_settings().
        check (function or None): (platform, post_ids, token) → findings;
            defaults to check_posts. Tests pass a stand-in.
        token_for (function or None): account row → access token; defaults to
            the dashboard's access_token (which renews tokens when needed).

    Returns:
        dict: {"channel", "new_events": [...], "errors": [...], "paused": bool,
               "checked_posts": number}.
    """
    from src.analytics.accounts import load_accounts
    from src.dashboard.accounts import access_token, safe_error

    settings = settings or health_monitor_settings()
    check = check or check_posts
    token_for = token_for or access_token
    summary = {"channel": channel, "new_events": [], "errors": [], "paused": False, "checked_posts": 0}
    connection = get_connection()
    try:
        create_account_health_tables(connection)
        for account in load_accounts(channel):
            platform = account["platform"]
            # 1. Removed, rejected or restricted posts (official API; YouTube and TikTok only).
            if not dry_run and platform in ("youtube", "tiktok"):
                posts = posts_to_check(connection, channel, platform, now)
                if posts:
                    by_post = {}
                    for post in posts:
                        by_post[post["post_id"]] = post["video_id"]
                    try:
                        findings = check(platform, list(by_post), token_for(account))
                    except Exception as error:
                        # "Could not ask" is never treated as "removed".
                        summary["errors"].append(f"{platform}: {safe_error(error)}")
                        findings = {}
                    else:
                        summary["checked_posts"] += len(posts)
                    for post_id, (kind, detail) in findings.items():
                        if record_event(connection, channel, platform, kind, by_post.get(post_id), post_id, detail, now):
                            summary["new_events"].append({"platform": platform, "kind": kind, "post_id": post_id,
                                                          "video_id": by_post.get(post_id), "detail": detail})
            # 2. A sudden drop in reach (statistics the app already has).
            reach = reach_drop(early_views(connection, channel, platform, settings["reach_measure_after_hours"]),
                               settings)
            if reach["dropped"]:
                if record_event(connection, channel, platform, "reach_drop", None, "", reach["detail"], now):
                    summary["new_events"].append({"platform": platform, "kind": "reach_drop", "post_id": "",
                                                  "video_id": None, "detail": reach["detail"]})
        connection.commit()
    finally:
        connection.close()
    if summary["new_events"]:
        first = summary["new_events"][0]
        reason = (f"{len(summary['new_events'])} account health finding(s): "
                  f"{KIND_LABELS.get(first['kind'], first['kind'])} on {first['platform']}. {first['detail']}")
        pause_posting(channel, reason, now)
    summary["paused"] = posting_pause(channel) is not None
    return summary


def check_all_channels(dry_run=False, now=None):
    """
    Run the daily check for every channel that has a connected account.

    Args:
        dry_run (bool): True = no API requests.
        now (datetime or None): For tests.

    Returns:
        list[dict]: One check_channel() summary per channel.
    """
    from src.analytics.accounts import load_accounts

    channels = []
    for account in load_accounts():
        if account["channel"] not in channels:
            channels.append(account["channel"])
    summaries = []
    for channel in channels:
        summaries.append(check_channel(channel, dry_run=dry_run, now=now))
    return summaries


def main(arguments=None):
    """
    Command line: run the check now.

    Args:
        arguments (list[str] or None): For tests.
    """
    from dotenv import load_dotenv

    from src.storage.database import create_tables

    parser = argparse.ArgumentParser(description="Check the connected accounts for removed posts, copyright "
                                                 "problems and a sudden drop in reach (official APIs only).")
    parser.add_argument("--dry-run", action="store_true", help="no API requests: only the reach check")
    options = parser.parse_args(arguments)
    load_dotenv()
    create_tables()
    for summary in check_all_channels(dry_run=options.dry_run):
        print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
