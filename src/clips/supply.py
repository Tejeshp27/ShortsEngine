# =============================================================
# src/clips/supply.py — is the clip pool running low?
#
# A channel that posts five clips a day needs five approved clips a day.
# This file counts what is in the pool and warns before it runs dry:
#
#   ready     approved clips that are not posted yet (can go out now)
#   waiting   drafts waiting for the owner's review
#   needed    how many the channel posts per day (supply.posts_per_day)
#
# The warning has two levels, because the cure is different:
#   - few ready clips but plenty waiting  → "review some clips"
#   - few ready AND few waiting           → "the pipeline is not making
#     enough": check that recording is on and streamers are live
#
# Reads only the database and the channel YAML. Shown on the Health page.
# =============================================================

from datetime import datetime, timedelta, timezone

from src.storage.database import get_connection


def pool_counts(channel):
    """
    Count a channel's clips by where they are in the flow.

    Args:
        channel (str): The clips channel.

    Returns:
        dict: {"ready": approved and not posted yet, "waiting": drafts,
               "posted_last_7_days": number}.
    """
    connection = get_connection()
    try:
        ready = connection.execute("""SELECT COUNT(*) FROM videos v JOIN clips c ON c.video_id = v.id
            WHERE v.channel=? AND v.status='approved'""", (channel,)).fetchone()[0]
        waiting = connection.execute("""SELECT COUNT(*) FROM videos v JOIN clips c ON c.video_id = v.id
            WHERE v.channel=? AND v.status='drafted'""", (channel,)).fetchone()[0]
        week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
        posted = connection.execute("""SELECT COUNT(*) FROM videos v JOIN clips c ON c.video_id = v.id
            WHERE v.channel=? AND v.status='posted' AND v.posted_at >= ?""", (channel, week_ago)).fetchone()[0]
    finally:
        connection.close()
    return {"ready": ready, "waiting": waiting, "posted_last_7_days": posted}


def supply_status(channel, config, counts=None):
    """
    Judge whether a channel has enough clips to keep posting.

    Args:
        channel (str): The clips channel.
        config (dict): The channel YAML.
        counts (dict or None): From pool_counts() (tests pass their own).

    Returns:
        dict: {"channel", "status": "ok" | "warn" | "bad", "summary", "detail",
               "ready", "waiting", "days_ready", "posts_per_day", "recording_on"}.

    Example:
        5 posts a day, warn below 2 days: 3 ready clips = 0.6 days → a warning.
    """
    from src.clips.settings import load_clip_settings

    settings = load_clip_settings(config)
    counts = counts or pool_counts(channel)
    per_day = settings.supply.posts_per_day
    limit_days = settings.supply.warn_below_days
    days_ready = counts["ready"] / per_day
    days_with_waiting = (counts["ready"] + counts["waiting"]) / per_day
    recording_on = bool(settings.live_recording.enabled)
    summary = (f"{counts['ready']} ready to post ({days_ready:.1f} days at {per_day:g} a day), "
               f"{counts['waiting']} waiting for review")
    result = {"channel": channel, "ready": counts["ready"], "waiting": counts["waiting"],
              "days_ready": round(days_ready, 2), "posts_per_day": per_day, "recording_on": recording_on,
              "status": "ok", "summary": summary, "detail": ""}
    if days_ready >= limit_days:
        return result
    if days_with_waiting >= limit_days:
        result["status"] = "warn"
        result["detail"] = (f"Fewer than {limit_days:g} days of approved clips are ready. "
                            f"{counts['waiting']} drafts are waiting: review some (the Fast review page takes "
                            "about 10 seconds a clip).")
        return result
    result["status"] = "bad"
    detail = (f"The pool is nearly empty: even with the drafts waiting there are fewer than {limit_days:g} "
              "days of clips.")
    if not recording_on:
        detail += " Live recording is switched off (live_recording.enabled: false), so no new clips are being made."
    else:
        detail += " Check on the Stream clips page that the streamers have been live and recordings are processed."
    result["detail"] = detail
    return result
