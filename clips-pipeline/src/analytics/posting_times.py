# =============================================================
# src/analytics/posting_times.py — when do this channel's posts do best?
#
# Looks at the posts the channel already made and at the views each one
# got at the same age (its first statistics reading 36 hours after it
# went up), and groups them by WHEN they were posted, in the channel's
# own time zone:
#
#   day type   weekdays (Mon-Fri) or the weekend
#   time slot  three-hour blocks: 00-03, 03-06 ... 21-24
#
# For each slot it reports how many posts there were and how their usual
# (median) early views compare with the channel's usual. A slot is only
# RECOMMENDED when it has enough posts (3 by default) and the channel
# has enough posts overall (15), because with a handful of posts one
# lucky video would decide everything. Until then the report says
# plainly that there is not enough data and lists what exists.
#
# SUGGESTIONS ONLY. Nothing here changes `schedule.post_times` or any
# other setting; the owner reads the table and decides.
#
#   python -m src.analytics.posting_times --channel twitch_clips
# =============================================================

import argparse
import statistics
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from src.storage.database import get_connection

# A near-zero median can turn a handful of views into a huge, misleading multiplier.
MIN_COMPARISON_VIEWS = 10

DEFAULTS = {"min_posts_per_slot": 3, "min_posts_total": 15, "measure_after_hours": 36, "block_hours": 3}


def slot_of(moment, block_hours=3):
    """
    Name the slot a local time falls in.

    Args:
        moment (datetime): The posting time in the channel's time zone.
        block_hours (int): Length of a slot in hours.

    Returns:
        tuple: (day type, slot label), e.g. ("weekdays", "18:00-21:00").

    Example:
        A post on a Saturday at 19:40 → ("weekend", "18:00-21:00").
    """
    day_type = "weekend" if moment.weekday() >= 5 else "weekdays"
    start = (moment.hour // block_hours) * block_hours
    return day_type, f"{start:02d}:00-{start + block_hours:02d}:00"


def time_is_known(platform, confirmed_at):
    """
    Decide whether a saved post time is the real posting time.

    The app stamps a post it uploaded itself with the upload time. A TikTok
    posted by hand is linked later: when TikTok told us its creation time,
    that time (whole seconds) was saved; when it did not, the time of
    LINKING was saved (with fractions of a second), which says nothing
    about when it was posted.

    Args:
        platform (str): "youtube", "tiktok" or "instagram".
        confirmed_at (str): The saved time text.

    Returns:
        bool: True when the time can be used for this analysis.
    """
    if platform != "tiktok":
        return True
    return "." not in str(confirmed_at)


def measured_posts(channel, platform, time_zone, measure_after_hours):
    """
    List a channel's posts on one platform with their local posting time and early views.

    Args:
        channel (str): The channel.
        platform (str): The platform.
        time_zone (str): For example "America/Chicago" (the channel's schedule.timezone).
        measure_after_hours (float): The age at which views are compared.

    Returns:
        dict: {"posts": [{"video_id", "local_time", "views"}], "unknown_time": number
               of posts left out because their real posting time is not known,
               "too_young": posts without a reading at that age yet}.
    """
    from src.analytics.account_health import early_views

    zone = ZoneInfo(time_zone)
    connection = get_connection()
    try:
        views_by_video = {}
        for row in early_views(connection, channel, platform, measure_after_hours):
            views_by_video[row["video_id"]] = row["views"]
        rows = connection.execute("""SELECT p.video_id, p.confirmed_at FROM platform_posts p
            JOIN videos v ON v.id = p.video_id WHERE v.channel=? AND p.platform=?""", (channel, platform)).fetchall()
    finally:
        connection.close()
    result = {"posts": [], "unknown_time": 0, "too_young": 0}
    for row in rows:
        if not time_is_known(platform, row["confirmed_at"]):
            result["unknown_time"] += 1
            continue
        if row["video_id"] not in views_by_video:
            result["too_young"] += 1
            continue
        try:
            posted = datetime.fromisoformat(row["confirmed_at"])
        except (TypeError, ValueError):
            result["unknown_time"] += 1
            continue
        if posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
        result["posts"].append({"video_id": row["video_id"], "local_time": posted.astimezone(zone),
                                "views": views_by_video[row["video_id"]]})
    return result


def slot_table(posts, settings):
    """
    Group posts by slot and compare each slot with the channel's usual views.

    Args:
        posts (list[dict]): From measured_posts()["posts"].
        settings (dict): min_posts_per_slot, min_posts_total, block_hours.

    Returns:
        dict: {"usual_views": the median of all posts (None without posts),
               "slots": [{"day_type", "slot", "posts", "median_views",
                          "vs_usual" (1.0 = the channel's usual), "enough": bool}]
                        best first,
               "enough_overall": bool}.
    """
    if not posts:
        return {"usual_views": None, "slots": [], "enough_overall": False}
    usual = statistics.median(post["views"] for post in posts)
    groups = {}
    for post in posts:
        key = slot_of(post["local_time"], int(settings["block_hours"]))
        groups.setdefault(key, []).append(post["views"])
    slots = []
    for (day_type, slot), views in groups.items():
        median_views = statistics.median(views)
        slots.append({"day_type": day_type, "slot": slot, "posts": len(views), "median_views": median_views,
                      "vs_usual": round(median_views / usual, 2) if usual >= MIN_COMPARISON_VIEWS else None,
                      "enough": len(views) >= int(settings["min_posts_per_slot"])})
    # Slots with enough posts come first, then the better ones.
    slots.sort(key=lambda item: (not item["enough"], -(item["vs_usual"] or 0), -item["posts"]))
    return {"usual_views": usual, "slots": slots, "enough_overall": len(posts) >= int(settings["min_posts_total"])}


def suggest(channel, config, settings=None):
    """
    Build the posting-time report for one channel (suggestions only).

    Args:
        channel (str): The channel.
        config (dict): The channel YAML (for its platforms, time zone and current times).
        settings (dict or None): Overrides for DEFAULTS.

    Returns:
        dict: {"channel", "time_zone", "current_times": schedule.post_times,
               "platforms": [{"platform", "measured", "unknown_time", "too_young",
                              "usual_views", "slots", "enough_overall",
                              "suggestions": [slot dicts], "message"}]}.
    """
    options = dict(DEFAULTS)
    options.update(settings or {})
    schedule = config.get("schedule") or {}
    time_zone = schedule.get("timezone", "UTC")
    report = {"channel": channel, "time_zone": time_zone, "current_times": schedule.get("post_times", []),
              "platforms": []}
    for platform in config.get("platforms", []):
        measured = measured_posts(channel, platform, time_zone, options["measure_after_hours"])
        table = slot_table(measured["posts"], options)
        suggestions = []
        if table["enough_overall"]:
            for slot in table["slots"]:
                if slot["enough"] and slot["vs_usual"] and slot["vs_usual"] > 1.0 and len(suggestions) < 3:
                    suggestions.append(slot)
        count = len(measured["posts"])
        if not table["enough_overall"]:
            message = (f"Not enough posts to suggest a time yet: {count} measured, {options['min_posts_total']} "
                       f"needed (and {options['min_posts_per_slot']} in a slot). The table shows what exists so far.")
        elif table["usual_views"] < MIN_COMPARISON_VIEWS:
            message = "Not enough posts to compare reliably. Typical early views are below ten."
        elif not suggestions:
            message = "No slot with enough posts did better than the channel's usual. Keep the current times."
        else:
            best = suggestions[0]
            message = (f"Best so far: {best['day_type']} {best['slot']} ({best['posts']} posts, "
                       f"{best['vs_usual']:.1f}x the usual early views). A suggestion, not a setting.")
        report["platforms"].append({"platform": platform, "measured": count,
                                    "unknown_time": measured["unknown_time"], "too_young": measured["too_young"],
                                    "usual_views": table["usual_views"], "slots": table["slots"],
                                    "enough_overall": table["enough_overall"], "suggestions": suggestions,
                                    "message": message})
    return report


def report_text(report):
    """
    Write a posting-time report as plain text.

    Args:
        report (dict): From suggest().

    Returns:
        str: The report.
    """
    lines = [f"Posting times for {report['channel']} (times in {report['time_zone']}; "
             f"currently set: {', '.join(report['current_times']) or 'none'}). Suggestions only."]
    for platform in report["platforms"]:
        lines.append("")
        lines.append(f"{platform['platform']}: {platform['measured']} posts measured"
                     + (f", {platform['unknown_time']} left out (real posting time unknown)" if platform["unknown_time"] else "")
                     + (f", {platform['too_young']} too new" if platform["too_young"] else ""))
        lines.append("  " + platform["message"])
        for slot in platform["slots"]:
            mark = "" if slot["enough"] else "  (too few posts to judge)"
            comparison = "not enough posts to compare"
            if slot["vs_usual"] is not None:
                comparison = f"{slot['vs_usual']}x"
            lines.append(f"  {slot['day_type']:<9} {slot['slot']}  {slot['posts']} post(s), usual early views "
                         f"{slot['median_views']:.0f} · {comparison}{mark}")
    return "\n".join(lines)


def main(arguments=None):
    """
    Command line: print a channel's posting-time report.

    Args:
        arguments (list[str] or None): For tests.
    """
    from src.config import load_channel_config

    parser = argparse.ArgumentParser(description="Suggest posting times from past posts (suggestions only).")
    parser.add_argument("--channel", required=True)
    options = parser.parse_args(arguments)
    print(report_text(suggest(options.channel, load_channel_config(options.channel))))


if __name__ == "__main__":
    main()
