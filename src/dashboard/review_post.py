"""Publish exactly the saved clip the owner reviewed and learn only from completed deliveries."""

import hashlib
import json
import secrets
from contextlib import closing

from src.clips.eligibility import review_checks
from src.storage.database import get_connection
from src.storage.finance import utc_now


def post_options(video, clip=None):
    """Return a one-use form ID, review fingerprint and readable destinations for a saved video."""
    from src.clips.store import get_clip_for_video
    from src.dashboard.app import clip_posting_destinations
    from src.dashboard.media import output_file

    path = video["video_path"]
    file = output_file(path, ".mp4")
    if not file:
        return None
    clip = clip or get_clip_for_video(video["id"])
    destinations = clip_posting_destinations(video)
    if not clip or not destinations:
        return None
    checks = review_checks(clip)
    if checks["state"] == "failed":
        return None
    try:
        info = file.stat()
    except FileNotFoundError:
        return None
    version = [clip["review_version"], clip["id"], info.st_ino, info.st_ctime_ns, video["id"], video["story_title"], path, info.st_mtime_ns, info.st_size,
               clip["metadata_json"], clip["start_seconds"], clip["end_seconds"], destinations]
    labels = {"tiktok": "TikTok inbox", "youtube": "YouTube", "instagram": "Instagram", "facebook": "Facebook"}
    return {"revision": hashlib.sha256(json.dumps(version).encode()).hexdigest(),
            "submission_id": secrets.token_urlsafe(24), "flagged": checks["state"] == "flagged",
            "targets": ", ".join(labels.get(key, key) for key in destinations)}


def require_current(video, revision):
    """Reject stale pages, missing files and clips that have already left the review queue."""
    if not video or video["status"] != "drafted":
        raise ValueError("This clip is no longer waiting for review.")
    options = post_options(video)
    if not options or options["revision"] != revision:
        raise ValueError("The clip or its destinations changed. Reload and check it before posting.")


def publish_review(job):
    """Send a manually confirmed draft through the normal scheduler and save its successful review."""
    from src.publishing.scheduler import current_review_job, publish_video_now
    from src.storage.queries import get_video_by_id

    payload = job["payload"]
    video_id = payload["video_id"]
    # The scheduler requires human authorization. The job lock excludes edits and other senders.
    with closing(get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        require_current(get_video_by_id(video_id), payload["revision"])
        changed = db.execute("""
            UPDATE videos SET status='approved', approved_at=?, reviewer_notes=?, approved_revision=?
            WHERE id=? AND status='drafted' AND EXISTS (
                SELECT 1 FROM jobs WHERE id=? AND video_id=? AND status='running' AND kind='publish'
            )
        """, (utc_now(), payload["notes"], payload["revision"], video_id, job["id"], video_id))
        if not changed.rowcount:
            raise ValueError("The post job or draft changed. Reload the review queue.")

    token = current_review_job.set(job["id"])
    try:
        messages, complete = publish_video_now(job["channel"], payload["config"], video_id)
        if not complete:
            raise RuntimeError(" ".join(messages))
    finally:
        current_review_job.reset(token)
        # Never make partially delivered or uncertain uploads editable or send them twice.
        with closing(get_connection()) as db, db:
            db.execute("""
                UPDATE videos SET status='drafted', approved_at=NULL WHERE id=? AND status='approved'
                AND NOT EXISTS (SELECT 1 FROM publishing_deliveries WHERE video_id=videos.id)
                AND NOT EXISTS (SELECT 1 FROM platform_posts WHERE video_id=videos.id)
            """, (video_id,))
    if get_video_by_id(video_id)["status"] != "posted":
        raise RuntimeError("Delivery could not be verified. Check the clip's posting history.")
    return {"video_id": video_id, "message": " ".join(messages)}


def finish_review(video_id):
    """Credit the original Post action after all destinations finish, including a partial retry."""
    from src.clips.reviews import latest_decision_for, record_decision

    with closing(get_connection()) as db:
        row = db.execute("""
            SELECT payload FROM jobs WHERE kind='publish' AND video_id=? AND dry_run=0
            AND json_extract(payload,'$.revision') IS NOT NULL ORDER BY rowid DESC LIMIT 1
        """, (video_id,)).fetchone()
    if not row:
        return
    previous = latest_decision_for(video_id)
    if previous and previous["decision"] in ("approved", "approved_with_edits"):
        return
    payload = json.loads(row["payload"])
    decision = "approved_with_edits" if payload["edit_kinds"] else "approved"
    record_decision(video_id, decision, note=payload["notes"], edit_kinds=payload["edit_kinds"])


def approval_current(video, clip):
    """Check that the stored approval still covers the file, checks, post text and destinations."""
    checks = review_checks(clip)
    if checks["state"] == "failed":
        return False
    if not video["approved_revision"]:
        return checks["state"] == "clean"
    options = post_options(video, clip)
    return bool(options and options["revision"] == video["approved_revision"])
