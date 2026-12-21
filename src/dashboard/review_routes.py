# =============================================================
# src/dashboard/review_routes.py — Review clips (/review) and posting a draft
#
# Review clips is the owner's main way to review: it opens the newest
# waiting clip on the full clip page (clip_detail.html), with everything
# that page offers (re-cut, title, caption, checks). After Post or Reject
# the next waiting clip opens by itself. The review queue list (/videos)
# is only for looking at the queue.
#
#   GET  /review              open the first waiting clip
#   POST /review/{id}/post    queue the confirmed post of the saved draft
#
# The autopilot judge's score is never shown on the clip page, so it
# cannot sway the owner (shadow-mode rule).
# =============================================================

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from src.dashboard.settings import clip_channel_keys

router = APIRouter()


@router.get("/review")
def review_clips(channel: str = ""):
    """
    Open the newest waiting clip on the full clip page.

    Add ?channel=name when there is more than one clips channel. When nothing is
    waiting, this opens the (empty) review queue instead.
    """
    from src.dashboard.app import next_waiting_clip

    channels = sorted(clip_channel_keys())
    if not channel and channels:
        channel = channels[0]
    first_id = next_waiting_clip(channel) if channel in channels else None
    if first_id is None:
        return RedirectResponse(url="/videos?status=drafted", status_code=303)
    return RedirectResponse(url=f"/video/{first_id}", status_code=303)


@router.post("/review/{video_id}/post")
def post_review(request: Request, video_id: int, revision: str = Form(...), submission_id: str = Form(...),
                confirmed: bool = Form(False), notes: str = Form(""), edit_kinds: list[str] = Form(default=[]),
                next_clip: bool = Form(False), form_token: str = Form("")):
    """
    Queue the explicitly confirmed saved draft for posting.

    Inputs:
        revision: the fingerprint of the clip the owner saw (a changed clip is refused).
        submission_id: a one-time number so a double click starts one job.
        confirmed: must be true.
        notes, edit_kinds: saved with the acceptance once every destination succeeds.
        next_clip: true on the clip page: open the next waiting clip instead of the
            posting progress (that page then links to the progress).

    Returns:
        A redirect to the next waiting clip, or to the posting job's progress page.
    """
    from src.clips.reviews import check_decision
    from src.dashboard.app import ensure_review_available, next_waiting_clip, require_form_token
    from src.dashboard.review_post import require_current
    from src.dashboard.routes import start_job
    from src.storage.queries import get_video_by_id

    require_form_token(request, form_token)
    if not confirmed:
        raise ValueError("Confirm the post and its destinations first.")
    video = get_video_by_id(video_id)
    require_current(video, revision)
    ensure_review_available(video_id)
    check_decision("approved_with_edits", [], edit_kinds)
    payload = {"video_id": video_id, "revision": revision, "notes": notes[:2000], "edit_kinds": edit_kinds}
    job_id = start_job(video["channel"], "publish", payload, False, submission_id)
    if next_clip:
        next_id = next_waiting_clip(video["channel"], video_id)
        if next_id is not None:
            return RedirectResponse(url=f"/video/{next_id}?saved=posting&job={job_id}", status_code=303)
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)
