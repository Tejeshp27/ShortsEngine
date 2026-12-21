# =============================================================
# tests/test_review_clips.py — Review clips (/review) and posting a draft
#
# Review clips opens the waiting clips one after another on the full clip
# page. The tests check that it starts at the newest waiting clip, that
# Post and Reject open the next one (skipping clips a job is working on),
# that posting still needs confirmation and records acceptance only after
# delivery, and that the re-cut form starts at the clip's current times.
# =============================================================

import json

from src.clips import reviews, store
from src.clips.decisions import save_part
from tests.test_clips import clip_portal  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)


def give_video_file(root, video_id):
    """Give the test clip a finished video file inside the output folder."""
    path = root / "output" / "videos" / "twitch_clips" / f"clip{video_id}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    execute("UPDATE videos SET video_path=? WHERE id=?", (str(path), video_id))
    return path


def second_draft(root, first, title):
    """Add another waiting clip (newer than `first`) with its own video file; return its ID."""
    from tests.test_supply_permissions import second_clip_video
    video_id = second_clip_video(root, first, 0.0, 30.0, title=title)
    give_video_file(root, video_id)
    return video_id


def post_form(client, video_id, **extra):
    """The fields the clip page's Post button sends, plus any extra ones."""
    from src.dashboard.review_post import post_options
    from src.storage.queries import get_video_by_id
    options = post_options(get_video_by_id(video_id))
    form = {"revision": options["revision"], "submission_id": options["submission_id"],
            "form_token": token(client), "confirmed": "true"}
    form.update(extra)
    return form


def add_running_job(video_id):
    """Pretend a re-cut of this clip is still running (a fresh heartbeat, so it is not seen as stuck)."""
    from src.storage.finance import utc_now
    now = utc_now()
    execute("""INSERT INTO jobs (id, channel, kind, dry_run, budget_usd, payload, video_id, status,
        created_at, updated_at, heartbeat_at, submission_id) VALUES ('busy', 'twitch_clips', 'clip_render', 0, 0,
        '{}', ?, 'running', ?, ?, ?, 'busy')""", (video_id, now, now, now))


def test_review_opens_the_newest_waiting_clip_on_the_full_page(clip_portal):
    """/review opens the full clip page (re-cut form included) of the newest waiting clip."""
    client, root, first = clip_portal
    give_video_file(root, first)
    newer = second_draft(root, first, "Newer clip")
    response = client.get("/review", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == f"/video/{newer}"
    page = client.get("/review").text
    assert "Change the video: timing, text on screen, layout" in page and "Your decision" in page


def test_review_skips_a_clip_that_is_being_recut(clip_portal):
    """A clip with a running job shows an old video, so Review clips starts at the next one."""
    client, root, first = clip_portal
    give_video_file(root, first)
    newer = second_draft(root, first, "Newer clip")
    add_running_job(newer)
    assert client.get("/review", follow_redirects=False).headers["location"] == f"/video/{first}"


def test_review_with_nothing_waiting_opens_the_queue(clip_portal):
    """No waiting clip: the (empty) review queue opens instead."""
    client, _, video_id = clip_portal
    execute("UPDATE videos SET status='failed' WHERE id=?", (video_id,))
    response = client.get("/review", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/videos?status=drafted"


def test_reject_opens_the_next_waiting_clip(clip_portal):
    """Reject saves the reason and opens the next clip, skipping one a job is working on."""
    client, root, first = clip_portal
    give_video_file(root, first)
    middle = second_draft(root, first, "Middle clip")
    newest = second_draft(root, first, "Newest clip")
    add_running_job(middle)
    response = client.post(f"/video/{newest}/decide", follow_redirects=False, data={
        "decision": "rejected", "reasons": ["bad_start"], "form_token": token(client)})
    assert response.headers["location"] == f"/video/{first}?saved=rejected"
    assert reviews.latest_decision_for(newest)["reasons"] == ["bad_start"]


def test_post_opens_the_next_clip_and_links_to_its_progress(clip_portal):
    """Post from the clip page queues the post, opens the next clip and links to the posting job."""
    client, root, first = clip_portal
    give_video_file(root, first)
    newer = second_draft(root, first, "Newer clip")
    page = client.get(f"/video/{newer}").text
    assert 'name="next_clip" value="true"' in page and "then the next waiting clip opens." in page
    response = client.post(f"/review/{newer}/post", data=post_form(client, newer, next_clip="true"),
                           follow_redirects=False)
    job_id = execute("SELECT id FROM jobs WHERE kind='publish'")[0]["id"]
    assert response.headers["location"] == f"/video/{first}?saved=posting&job={job_id}"
    next_page = client.get(response.headers["location"]).text
    assert "Posting the last clip." in next_page and f'href="/jobs/{job_id}"' in next_page
    # Nothing is accepted until delivery succeeds.
    assert reviews.latest_decision_for(newer) is None


def test_post_of_the_last_clip_shows_the_progress(clip_portal):
    """With no other waiting clip (or from the queue list) Post opens the posting progress."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    response = client.post(f"/review/{video_id}/post", data=post_form(client, video_id, next_clip="true"),
                           follow_redirects=False)
    assert response.headers["location"].startswith("/jobs/")


def test_the_judges_score_is_never_on_the_clip_page(clip_portal):
    """Shadow-mode rule: nothing about the judge (score, explanation) reaches the review page."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    execute("""INSERT INTO judge_results (video_id, channel, model, probability, reasons_json, explanation, mode,
        created_at) VALUES (?, 'twitch_clips', 'claude-haiku-4-5', 0.9137, '["boring"]', 'JUDGE-SECRET-EXPLANATION',
        'shadow', '2026-11-29T00:00:00+00:00')""", (video_id,))
    page = client.get("/review").text
    assert "0.9137" not in page and "JUDGE-SECRET-EXPLANATION" not in page


def test_review_is_private_and_linked_from_the_queue(clip_portal):
    """The queue links to Review clips; logged out it redirects to the login like every other page."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    assert 'href="/review"' in client.get("/videos?status=drafted").text
    assert client.get("/static/review.js").status_code == 404
    client.post("/logout", data={"form_token": token(client)})
    response = client.get("/review", follow_redirects=False)
    assert response.status_code == 303 and "login" in response.headers["location"]


# --- The re-cut form starts at the clip's current times ------------------------------

def trim_log(video_id, chosen, final):
    """Save a render's trim record: chosen (start, end) and final (start, end), on the recording's clock."""
    clip = store.get_clip_for_video(video_id)
    save_part(clip["id"], "edit", {"chosen_start": chosen[0], "chosen_end": chosen[1], "final_start": final[0],
                                   "final_end": final[1], "final_seconds": final[1] - final[0], "cuts": 0})


def test_recut_form_shows_where_the_finished_clip_starts_and_ends(clip_portal):
    """The saved moment is 5–35 s with trim room; the render trimmed 1.5 s and 2 s, so the form shows 6.5–33."""
    client, _, video_id = clip_portal
    # The log counts from the whole recording (1000 s in); only the trimmed amounts are used.
    trim_log(video_id, (1000.0, 1030.0), (1001.5, 1028.0))
    page = client.get(f"/video/{video_id}").text
    assert 'id="clip-start" name="start" type="number" step="any" min="0" max="45.0" value="6.5"' in page
    assert 'id="clip-end" name="end" type="number" step="any" min="0" max="45.0" value="33.0"' in page


def test_recut_form_falls_back_to_the_saved_moment(clip_portal):
    """No trim record, or one for another moment: the form shows the saved moment."""
    from src.clips.decisions import shown_clip_bounds
    client, _, video_id = clip_portal
    assert 'value="5.0" required' in client.get(f"/video/{video_id}").text
    clip = store.get_clip_for_video(video_id)
    # A 20-second log for a 30-second moment (a re-cut saved but not rendered yet).
    stale = {"chosen_start": 0.0, "chosen_end": 20.0, "final_start": 2.0, "final_end": 18.0}
    assert shown_clip_bounds(clip, stale) == (5.0, 35.0)


def test_recut_with_untouched_times_keeps_the_saved_moment(clip_portal, monkeypatch):
    """Sending the shown times back unchanged keeps the trim room and records no trim edit."""
    from unittest.mock import Mock

    from src.clips import maker
    from src.dashboard import worker
    from tests.test_clips import channel_config
    client, _, video_id = clip_portal
    trim_log(video_id, (5.0, 35.0), (6.5, 33.0))
    client.post(f"/video/{video_id}/clip", follow_redirects=False, data={
        "start": "6.5", "end": "33.0", "hook_title": "Chat was NOT ready", "layout": "fit",
        "submission_id": "s1", "form_token": token(client)})
    payload = json.loads(execute("SELECT payload FROM jobs")[0]["payload"])
    assert (payload["start"], payload["end"]) == (5.0, 35.0)
    # A layout-only re-cut: the layout is an edit, the timing is not.
    monkeypatch.setattr(maker, "rerender_clip", Mock())
    monkeypatch.setattr(worker, "update_job", Mock())
    worker.recut_clip({"id": "j1", "dry_run": 0, "payload": dict(payload, config=channel_config())})
    kinds = [edit["kind"] for edit in reviews.pending_edits(video_id)]
    assert kinds == ["layout"]
    # Changing only the end keeps the saved start (the first job is cleared: one render per clip at a time).
    execute("DELETE FROM jobs")
    client.post(f"/video/{video_id}/clip", follow_redirects=False, data={
        "start": "6.5", "end": "30.0", "hook_title": "Chat was NOT ready", "submission_id": "s2",
        "form_token": token(client)})
    payload = json.loads(execute("SELECT payload FROM jobs WHERE submission_id='s2'")[0]["payload"])
    assert (payload["start"], payload["end"]) == (5.0, 30.0)


# --- Posting: confirmation, stale pages and delivery-based acceptance ----------------

def test_post_records_acceptance_only_after_delivery(clip_portal, monkeypatch):
    """Posting needs confirmation and successful delivery, and edits still teach the next cut."""
    from src.dashboard import jobs, worker
    from src.publishing import scheduler
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    reviews.record_edit(video_id, "title", "Before", "After")
    form = post_form(client, video_id, notes="Good ending")
    form.pop("confirmed")
    url = f"/review/{video_id}/post"
    assert client.post(url, data=form).status_code == 400
    form["confirmed"] = "true"
    response = client.post(url, data=form, follow_redirects=False)
    assert response.status_code == 303, response.text
    job_id = response.headers["location"].split("/")[-1]
    assert not reviews.latest_decision_for(video_id)
    assert client.post(url, data=form).status_code == 400
    assert worker.claim_job(job_id)
    monkeypatch.setattr(scheduler, "get_credentials", lambda *args: {})
    monkeypatch.setattr(scheduler, "send_to_platform", lambda *args: {"public": False, "id": "inbox"})
    worker.publish_saved_video(jobs.job_record(job_id))
    assert reviews.latest_decision_for(video_id)["decision"] == "approved_with_edits"
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "posted"


def test_review_post_refuses_stale_and_failed_uploads(clip_portal, monkeypatch):
    """A stale page cannot send an edited clip and a blocked upload stays in review."""
    import pytest
    from src.dashboard import jobs, worker
    from src.publishing import scheduler

    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    form = post_form(client, video_id)
    url = f"/review/{video_id}/post"
    execute("UPDATE videos SET story_title='Changed' WHERE id=?", (video_id,))
    assert client.post(url, data=form).status_code == 400
    form = post_form(client, video_id)
    response = client.post(url, data=form, follow_redirects=False)
    job_id = response.headers["location"].split("/")[-1]
    assert worker.claim_job(job_id)
    monkeypatch.setattr(scheduler, "publish_video_now", lambda *args: (["Blocked"], False))
    with pytest.raises(RuntimeError, match="Blocked"):
        worker.publish_saved_video(jobs.job_record(job_id))
    assert not reviews.latest_decision_for(video_id)
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"


def test_partial_review_post_learns_only_once_after_retry(clip_portal, monkeypatch):
    """A second destination can finish later without repeating an earlier delivery."""
    import pytest
    from src.dashboard import jobs, worker
    from src.publishing import scheduler
    from src.publishing.errors import NothingPublishedError
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    result = client.post(f"/review/{video_id}/post", data=post_form(client, video_id), follow_redirects=False)
    job_id = result.headers["location"].split("/")[-1]
    assert worker.claim_job(job_id)
    job = jobs.job_record(job_id)
    attempts = []

    def fake_send(platform, video, config, credentials):
        """Refuse the first YouTube attempt before upload and return a fake ID otherwise."""
        attempts.append(platform)
        if platform == "youtube" and attempts.count(platform) == 1:
            raise NothingPublishedError("Unavailable")
        return {"public": False, "id": "fake"}

    monkeypatch.setattr(scheduler, "get_credentials", lambda *args: {})
    monkeypatch.setattr(scheduler, "send_to_platform", fake_send)
    monkeypatch.setattr(scheduler, "video_platforms", lambda *args: ["tiktok", "youtube"])
    from src.dashboard.review_post import post_options
    from src.storage.queries import get_video_by_id
    job["payload"]["revision"] = post_options(get_video_by_id(video_id))["revision"]
    with pytest.raises(RuntimeError, match="Unavailable"):
        worker.publish_saved_video(job)
    assert not reviews.latest_decision_for(video_id)
    jobs.update_job(job_id, "Failed", 100, status="failed")
    retry = {"channel": job["channel"], "dry_run": False,
             "payload": {"video_id": video_id, "config": job["payload"]["config"]}}
    worker.publish_saved_video(retry)
    assert attempts == ["tiktok", "youtube", "youtube"]
    assert reviews.latest_decision_for(video_id)["decision"] == "approved"
    assert len(execute("SELECT * FROM review_decisions WHERE video_id=?", (video_id,))) == 1
