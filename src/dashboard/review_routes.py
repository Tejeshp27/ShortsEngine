# =============================================================
# src/dashboard/review_routes.py — the fast review page (/review)
#
# The normal clip page (clip_detail.html) is for looking closely and
# changing a clip. This page is for SPEED, on a phone or a desktop: one
# clip fills the screen and plays; swipe right (or tap Approve) to
# approve, swipe left for the reject reasons, and one tap on a reason
# rejects. The goal is about ten seconds per clip.
#
# How it works:
#   GET  /review                  the page, with the whole waiting queue
#                                 embedded as data (ids, titles, video links)
#   POST /review/{id}/decide      saves one decision and answers with JSON,
#                                 so the page can show the next clip without
#                                 reloading (static/review.js)
#
# A decision made here is saved by the SAME function as on the normal page
# (app.save_review): the same reasons, the same rules (a rejection needs a
# reason; an approval after an in-app edit counts as "approved with
# edits"), the same Acceptance numbers. The autopilot judge's score is
# never sent to this page, so it cannot sway the owner (shadow-mode rule).
# =============================================================

import json

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter()


def clips_channels():
    """
    List the clips channels (the only ones with a review queue of clips).

    Returns:
        list[str]: Channel keys, e.g. ["twitch_clips"].
    """
    from src.dashboard.settings import channel_config, list_channels

    keys = []
    for item in list_channels():
        try:
            if channel_config(item["key"]).get("type") == "clips":
                keys.append(item["key"])
        except ValueError:
            continue
    return keys


def review_item(video, clip):
    """
    Build the small record the fast review page needs for one clip.

    Args:
        video (dict): The videos row.
        clip (dict): Its clips row.

    Returns:
        dict or None: {"id", "title", "hook", "streamer", "seconds", "video_url",
                       "warnings", "edit_url"}; None when the video file is missing
                       (still rendering, or cleaned up).
    """
    from src.clips.maker import on_screen_text
    from src.dashboard.media import relative_video

    relative = relative_video(video["video_path"])
    if not relative:
        return None
    quality = json.loads(clip.get("quality_json") or "{}")
    decision = json.loads(clip.get("decision_json") or "{}")
    warnings = []
    for warning in quality.get("warnings") or []:
        text = str(warning)
        if text.startswith("Needs review: "):
            # Shown under the video so a flagged clip is never approved by reflex.
            warnings.append(text[len("Needs review: "):])
    from src.dashboard.review_post import post_options
    return {"post": post_options(video), "id": video["id"], "title": video["story_title"], "hook": on_screen_text(clip),
            "streamer": clip.get("streamer", ""),
            "seconds": (decision.get("edit") or {}).get("final_seconds"),
            # quote() keeps spaces and odd characters in file names from breaking the link.
            "video_url": "/media/video/" + quote_path(relative),
            "warnings": warnings, "edit_url": f"/video/{video['id']}"}


def quote_path(path):
    """
    Make a file path safe to put in a link.

    Args:
        path (str): For example "videos/twitch_clips/a clip.mp4".

    Returns:
        str: For example "videos/twitch_clips/a%20clip.mp4".
    """
    from urllib.parse import quote
    return quote(path)


def review_items(channel):
    """
    List the clips waiting for review in the queue's own order (newest first).

    Args:
        channel (str): The clips channel.

    Returns:
        list[dict]: One review_item() per waiting clip that has a video file.
    """
    from src.clips.duplicates import same_moment_groups
    from src.clips.store import get_clip_for_video
    from src.storage.queries import get_videos_by_status

    items = []
    for row in get_videos_by_status("drafted", channel):
        video = dict(row)
        clip = get_clip_for_video(video["id"])
        if clip is None:
            continue
        item = review_item(video, dict(clip))
        if item is not None:
            items.append(item)
    # Two drafts of one moment (e.g. the same prank on two streamers' streams):
    # say so on both, so only one of them is approved.
    ids = []
    for item in items:
        ids.append(item["id"])
    groups = same_moment_groups(channel, ids)
    for item in items:
        for other in groups.get(item["id"], []):
            item["warnings"].append(same_moment_warning(other))
    return items


def same_moment_warning(other):
    """
    Write the note shown under a clip that shows the same moment as another video.

    Args:
        other (dict): {"video_id", "status", "why"} from duplicates.same_moment_groups().

    Returns:
        str: For example "Same moment as clip 140 (waiting): approve only one".
    """
    states = {"drafted": "waiting", "approved": "approved", "posted": "posted"}
    state = states.get(other["status"], other["status"])
    if other["status"] == "drafted":
        return f"Same moment as clip {other['video_id']} ({state}): approve only one"
    return f"Same moment as clip {other['video_id']} ({state}): it will not be posted twice"


def reason_buttons():
    """
    List the reject reasons for the one-tap buttons (the same reasons as the normal page).

    Returns:
        list[dict]: {"code", "label" (full text), "short" (a few words for the button)}.
    """
    from src.clips.reviews import load_reason_config

    buttons = []
    for reason in load_reason_config()["reasons"]:
        buttons.append({"code": reason["code"], "label": reason["label"],
                        "short": reason.get("short") or reason["label"]})
    return buttons


@router.get("/review")
def fast_review_page(request: Request, channel: str = ""):
    """
    The fast review page: one waiting clip at a time, built for a phone.

    Add ?channel=name when there is more than one clips channel.
    """
    from src.dashboard.app import render_page

    channels = clips_channels()
    if not channel and channels:
        channel = channels[0]
    items = review_items(channel) if channel in channels else []
    return render_page(request, "review.html", {"channel": channel, "channels": channels, "items": items,
                                                "reasons": reason_buttons()})


@router.post("/review/{video_id}/decide")
def fast_decide(request: Request, video_id: int, decision: str = Form(...), notes: str = Form(default=""),
                reasons: list[str] = Form(default=[]), form_token: str = Form(default="")):
    """
    Save one decision from the fast review page and answer with JSON.

    Inputs:
        video_id: the clip's video number.
        decision: "approved" or "rejected".
        notes: an optional short note.
        reasons: reject reason codes (at least one for a rejection).
        form_token: the secret token that proves the request came from our page.

    Returns:
        {"ok": true, "decision": what was saved} or, with status 400,
        {"ok": false, "error": a sentence to show}. Nothing is saved when it fails.
    """
    from src.clips.reviews import latest_decision_for
    from src.dashboard.app import require_form_token, save_review

    require_form_token(request, form_token)
    if decision not in ("approved", "rejected"):
        return JSONResponse({"ok": False, "error": "Choose approve or reject."}, status_code=400)
    try:
        save_review(video_id, decision, reasons, notes, [])
    except ValueError as error:
        return JSONResponse({"ok": False, "error": str(error)}, status_code=400)
    except HTTPException as error:
        return JSONResponse({"ok": False, "error": str(error.detail)}, status_code=error.status_code)
    # An approval after an in-app edit is saved as "approved with edits"; tell the page what was saved.
    saved = latest_decision_for(video_id)
    return {"ok": True, "decision": saved["decision"] if saved else decision}


@router.post("/review/{video_id}/post")
def post_review(request: Request, video_id: int, revision: str = Form(...), submission_id: str = Form(...),
                confirmed: bool = Form(False), notes: str = Form(""), edit_kinds: list[str] = Form(default=[]),
                form_token: str = Form("")):
    """Queue the explicitly confirmed saved draft and redirect to its delivery progress."""
    from src.clips.reviews import check_decision
    from src.dashboard.app import ensure_review_available, require_form_token
    from src.dashboard.review_post import require_current
    from src.dashboard.routes import queue
    from src.storage.queries import get_video_by_id

    require_form_token(request, form_token)
    if not confirmed:
        raise ValueError("Confirm the post and its destinations first.")
    video = get_video_by_id(video_id)
    require_current(video, revision)
    ensure_review_available(video_id)
    check_decision("approved_with_edits", [], edit_kinds)
    payload = {"video_id": video_id, "revision": revision, "notes": notes[:2000], "edit_kinds": edit_kinds}
    return queue(video["channel"], "publish", payload, False, submission_id)
