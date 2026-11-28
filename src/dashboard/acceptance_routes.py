# =============================================================
# src/dashboard/acceptance_routes.py — the Acceptance page (Phase 10, docs/AUTOPILOT_PLAN.md)
#
# Shows how often the owner accepts clips WITHOUT edits, per streamer, per
# layout and per week, and which reject reasons (and pipeline stages) cause
# most rejections. Reads only the database (src/clips/reviews.py): free.
# Later steps add the judge-vs-owner comparison and the autopilot digest here.
# =============================================================

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from src.clips import autopilot, reviews, weekly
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
            "reasons": reasons, "stages": stages, "unknown_reasons": unknown,
            "autopilot": autopilot_context(channel)}


def autopilot_context(channel):
    """
    Gather the autopilot part of the page: mode, bar, digest, judge vs owner, discarded clips.

    Args:
        channel (str or None): The clips channel.

    Returns:
        dict or None: Template values (None when no single channel is chosen).
    """
    if not channel:
        return None
    config = channel_config(channel)
    settings = autopilot.autopilot_settings(config)
    mode, why = autopilot.effective_mode(channel, config)
    comparison = autopilot.agreement_summary(channel, settings["approve_threshold"])
    for pair in comparison["pairs"]:
        pair["probability_text"] = "—" if pair["probability"] is None else f"{pair['probability']:.2f}"
    return {"setting": settings["mode"], "mode": mode, "why": why, "bar": autopilot.bar_status(channel, config),
            "kill_switch": autopilot.forced_shadow(channel), "digest": autopilot.digest(channel),
            "comparison": comparison, "discarded": autopilot.discarded_clips(channel),
            "approve_threshold": settings["approve_threshold"], "veto_hours": settings["veto_hours"],
            "agreement_text": percent_text(comparison["agreement"]),
            "precision_text": percent_text(comparison["precision"]),
            "bar_precision_text": percent_text(autopilot.bar_status(channel, config)["precision"]),
            "weekly_report": weekly.latest_report(channel), "proposal_diff": weekly.proposal_diff()}


def percent_text(share):
    """Write a share as a percentage ("—" when there is none)."""
    return "—" if share is None else f"{share:.0%}"


@router.post("/autopilot/{channel}/cancel/{video_id}")
def cancel_autopilot_approval(request: Request, channel: str, video_id: int, form_token: str = Form("")):
    """
    Cancel an auto-approved clip during its veto window (it goes back to the review queue).

    Inputs:
        channel: the clips channel.
        video_id: the clip's video.
        form_token: the secret token that proves the form came from our page.

    Returns:
        A redirect to the Acceptance page.
    """
    from src.dashboard.app import require_form_token

    require_form_token(request, form_token)
    if not autopilot.cancel_auto_approval(video_id):
        raise ValueError("This clip has no auto-approval to cancel.")
    return RedirectResponse(url=f"/acceptance?channel={channel}", status_code=303)


@router.post("/autopilot/{channel}/clear-kill-switch")
def clear_kill_switch(request: Request, channel: str, form_token: str = Form("")):
    """
    The owner clears a tripped kill switch (autopilot can go "on" again once the bar is met).

    Inputs:
        channel: the clips channel.
        form_token: the secret token that proves the form came from our page.

    Returns:
        A redirect to the Acceptance page.
    """
    from src.dashboard.app import require_form_token

    require_form_token(request, form_token)
    autopilot.clear_forced_shadow(channel)
    return RedirectResponse(url=f"/acceptance?channel={channel}", status_code=303)


@router.post("/autopilot/{channel}/taste-guide/{choice}")
def answer_taste_proposal(request: Request, channel: str, choice: str, form_token: str = Form("")):
    """
    The owner's answer to the weekly taste-guide proposal: "apply" or "discard".

    Nothing in docs/TASTE_GUIDE.md changes without this click (docs/AUTOPILOT_PLAN.md step 10.5).

    Inputs:
        channel: the clips channel (to return to its page).
        choice: "apply" or "discard".
        form_token: the secret token that proves the form came from our page.

    Returns:
        A redirect to the Acceptance page.
    """
    from src.dashboard.app import require_form_token

    require_form_token(request, form_token)
    if choice == "apply":
        changed = weekly.apply_proposal()
    elif choice == "discard":
        changed = weekly.discard_proposal()
    else:
        raise ValueError("Choose apply or discard.")
    if not changed:
        raise ValueError("There is no taste-guide proposal waiting.")
    return RedirectResponse(url=f"/acceptance?channel={channel}", status_code=303)


def autopilot_alerts():
    """
    List tripped kill switches for the banner shown on every page.

    Returns:
        list[dict]: {"channel", "reason"} per channel put back into shadow mode.
    """
    alerts = []
    for key in clips_channels():
        reason = autopilot.forced_shadow(key)
        if reason:
            alerts.append({"channel": key, "reason": reason})
    return alerts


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
