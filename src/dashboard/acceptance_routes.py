# =============================================================
# src/dashboard/acceptance_routes.py — the Acceptance page (Phase 10, docs/AUTOPILOT_PLAN.md)
#
# Shows how often the owner accepts clips WITHOUT edits, per streamer, per
# layout and per week, and which reject reasons (and pipeline stages) cause
# most rejections. Reads only the database (src/clips/reviews.py): free.
# Later steps add the judge-vs-owner comparison and the autopilot digest here.
# =============================================================

from fastapi import APIRouter, Request

from src.clips import reviews
from src.dashboard.settings import channel_config, list_channels

router = APIRouter()

# Width in pixels of a 100% bar on the page.
BAR_WIDTH = 200


def clips_channels():
    """
    List the clips channels (the only ones reviewed for acceptance).

    Returns:
        list[str]: Channel keys, e.g. ["twitch_clips"].
    """
    keys = []
    for item in list_channels():
        try:
            if channel_config(item["key"]).get("type") == "clips":
                keys.append(item["key"])
        except ValueError:
            continue
    return keys


def default_since(channel):
    """
    Return the date the headline numbers start from (the current pipeline).

    Args:
        channel (str or None): The clips channel.

    Returns:
        str: "YYYY-MM-DD" from the channel's autopilot.measure_since, or "" (all time).
    """
    if not channel:
        return ""
    try:
        return str((channel_config(channel).get("autopilot") or {}).get("measure_since") or "")
    except ValueError:
        return ""


def with_bars(rows):
    """
    Add a bar width (the acceptance rate drawn as a bar) to each group row.

    Args:
        rows (list[dict]): Rows with "rate" (0-1 or None).

    Returns:
        list[dict]: The same rows with "bar" in pixels and "percent" text.
    """
    for row in rows:
        rate = row.get("rate")
        row["bar"] = int((rate or 0) * BAR_WIDTH)
        row["percent"] = "—" if rate is None else f"{rate:.0%}"
    return rows


def acceptance_context(channel, since):
    """
    Gather every number the Acceptance page shows.

    Args:
        channel (str or None): The clips channel (None = all clips channels).
        since (str): Only decisions from this date ("" = all time).

    Returns:
        dict: Template values.
    """
    channels = clips_channels()
    decisions = []
    every = []
    for key in channels:
        if channel and key != channel:
            continue
        decisions.extend(reviews.latest_decisions(key, since or None))
        every.extend(reviews.latest_decisions(key))
    numbers = reviews.acceptance_numbers(decisions)
    reasons = reviews.reason_ranking(decisions)
    most = 1
    for reason in reasons:
        most = max(most, reason["count"])
    for reason in reasons:
        reason["bar"] = int(reason["count"] / most * BAR_WIDTH)
        reason["percent"] = f"{reason['share']:.0%}"
    stages = reviews.stage_ranking(reasons)
    unknown = 0
    for reason in reasons:
        if reason["code"] == "unknown":
            unknown = reason["count"]
    return {"channels": channels, "channel": channel or "", "since": since,
            "numbers": numbers, "rate_text": "—" if numbers["rate"] is None else f"{numbers['rate']:.0%}",
            "all_time": reviews.acceptance_numbers(every),
            "streamers": with_bars(reviews.rates_by(decisions, "streamer")),
            "layouts": with_bars(reviews.rates_by(decisions, "layout")),
            "weeks": with_bars(reviews.weekly_rates(decisions)),
            "reasons": reasons, "stages": stages, "unknown_reasons": unknown}


@router.get("/acceptance")
def acceptance_page(request: Request, channel: str = "", since: str = None):
    """
    The Acceptance page: acceptance rate, per streamer/layout/week, and ranked reject reasons.

    Add ?since=YYYY-MM-DD to change the period (empty = all time); by default the
    period starts at the channel's autopilot.measure_since (the current pipeline).
    """
    from src.dashboard.app import render_page

    channels = clips_channels()
    if not channel and len(channels) == 1:
        channel = channels[0]
    if since is None:
        since = default_since(channel)
    return render_page(request, "acceptance.html", acceptance_context(channel or None, since))
