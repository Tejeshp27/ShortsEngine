# =============================================================
# tests/test_reviews.py — Phase 10.1: structured review decisions and the acceptance rate
#
# Checks the new tables, the acceptance-rate maths, reason checks, automatic
# "approved with edits", the import of old decisions and the review/Acceptance pages.
# =============================================================

import json

import pytest

from src.clips import reviews
from tests.test_clips import clip_portal  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)


def decision(kind, streamer="jason", layout="split", decided_at="2026-11-27T10:00:00+00:00", reasons=None):
    """Build a decision dictionary like latest_decisions() returns."""
    return {"decision": kind, "streamer": streamer, "layout": layout, "decided_at": decided_at,
            "reasons": reasons or []}


def test_acceptance_rate_counts_only_approvals_without_edits():
    """Rate = approved without edits ÷ reviewed; nothing reviewed means no rate (not 0%)."""
    assert reviews.acceptance_numbers([])["rate"] is None
    numbers = reviews.acceptance_numbers([decision("approved"), decision("approved_with_edits"),
                                          decision("rejected", reasons=["boring"]), decision("approved")])
    assert numbers == {"reviewed": 4, "accepted": 2, "with_edits": 1, "rejected": 1, "rate": 0.5}


def test_rates_per_streamer_layout_and_week():
    """Groups are counted separately, the most-reviewed first; weeks start on Monday."""
    decisions = [decision("approved", "jason", "split", "2026-11-24T10:00:00+00:00"),
                 decision("rejected", "jason", "stack", "2026-11-27T10:00:00+00:00", ["bad_end"]),
                 decision("approved", "lacy", "split", "2026-11-30T10:00:00+00:00")]
    by_streamer = reviews.rates_by(decisions, "streamer")
    assert by_streamer[0]["name"] == "jason" and by_streamer[0]["rate"] == 0.5
    assert reviews.rates_by(decisions, "layout")[0] == {"name": "split", "reviewed": 2, "accepted": 2,
                                                        "with_edits": 0, "rejected": 0, "rate": 1.0}
    weeks = reviews.weekly_rates(decisions)
    assert [week["week"] for week in weeks] == ["2026-11-23", "2026-11-30"] and weeks[0]["reviewed"] == 2


def test_reasons_are_ranked_and_mapped_to_stages():
    """Each ticked reason counts once per rejected clip; stages add their reasons up."""
    decisions = [decision("rejected", reasons=["boring", "bad_end"]), decision("rejected", reasons=["boring"]),
                 decision("approved_with_edits", reasons=["bad_end"]), decision("rejected", reasons=[])]
    ranking = reviews.reason_ranking(decisions)
    assert ranking[0]["code"] == "boring" and ranking[0]["count"] == 2 and ranking[0]["stage"] == "selection"
    assert ranking[0]["share"] == pytest.approx(2 / 3)
    codes = []
    for row in ranking:
        codes.append(row["code"])
    assert "unknown" in codes   # a rejection with no reason (imported) is counted as unknown
    stages = reviews.stage_ranking(ranking)
    assert stages[0] == {"stage": "selection", "count": 2}


def test_decisions_are_checked_before_saving():
    """A rejection needs a reason; unknown reasons are refused; a plain approval keeps none."""
    with pytest.raises(ValueError, match="at least one reason"):
        reviews.check_decision("rejected", [])
    with pytest.raises(ValueError, match="Unknown reject reason"):
        reviews.check_decision("rejected", ["made_up"])
    with pytest.raises(ValueError):
        reviews.check_decision("maybe", ["boring"])
    assert reviews.check_decision("approved", ["boring"], ["hook"]) == ("approved", [], [])
    assert reviews.check_decision("rejected", ["boring", "boring"]) == ("rejected", ["boring"], [])


def test_edits_make_an_approval_approved_with_edits_and_the_newest_decision_counts(clip_portal):
    """In-app edits wait for the next decision; approving then counts as 'with edits'. A change of mind replaces it."""
    _, _, video_id = clip_portal
    assert reviews.record_edit(video_id, "hook", "Chat was NOT ready", "Chat was NOT ready") is False
    assert reviews.record_edit(video_id, "trim", "5.00-35.00", "8.00-35.00")
    assert len(reviews.pending_edits(video_id)) == 1
    saved = reviews.record_decision(video_id, "approved", [], "good after the trim")
    assert saved["decision"] == "approved_with_edits" and saved["edits"][0]["after"] == "8.00-35.00"
    assert reviews.pending_edits(video_id) == []
    assert saved["streamer"] == "coolstreamer" and saved["channel"] == "twitch_clips"
    reviews.record_decision(video_id, "rejected", ["bad_start"], "actually no")
    latest = reviews.latest_decisions("twitch_clips")
    assert len(latest) == 1 and latest[0]["decision"] == "rejected" and latest[0]["reasons"] == ["bad_start"]


def test_old_decisions_are_imported_once_with_unknown_reasons(clip_portal):
    """Rejected videos become 'rejected' (unknown, note kept); re-cut approvals count as 'with edits'; a re-run adds nothing."""
    _, root, video_id = clip_portal
    from src.storage.queries import save_video
    approved_id = save_video("twitch_clips", "Old good one", "u", str(root / "output/twitch_clips/clip.md"), 0)
    execute("UPDATE videos SET status='rejected', reviewer_notes='not funny' WHERE id=?", (video_id,))
    execute("UPDATE videos SET status='approved', approved_at='2026-11-21T10:00:00' WHERE id=?", (approved_id,))
    execute("""INSERT INTO jobs (id, channel, kind, status, payload, video_id, created_at, updated_at, heartbeat_at,
        submission_id) VALUES ('j1', 'twitch_clips', 'clip_render', 'succeeded', '{}', ?, 'x', 'x', 'x', 's1')""",
            (approved_id,))
    assert reviews.import_old_decisions() == 2
    assert reviews.import_old_decisions() == 0
    by_video = {}
    for item in reviews.latest_decisions():
        by_video[item["video_id"]] = item
    assert by_video[video_id]["decision"] == "rejected" and by_video[video_id]["reasons"] == ["unknown"]
    assert by_video[video_id]["note"] == "not funny" and by_video[video_id]["source"] == "imported"
    assert by_video[approved_id]["decision"] == "approved_with_edits"
    assert by_video[approved_id]["decided_at"] == "2026-11-21T10:00:00+00:00"


def test_review_page_saves_reasons_and_refuses_a_reasonless_reject(clip_portal):
    """The video page's form saves the decision; a reject with no reason changes nothing."""
    client, _, video_id = clip_portal
    page = client.get(f"/video/{video_id}").text
    assert "Boring or weak moment" in page and "Tick any changes before posting" in page and "Approve with edits" not in page
    form = {"decision": "rejected", "notes": "", "form_token": token(client)}
    refused = client.post(f"/video/{video_id}/decide", data=form)
    assert "at least one reason" in refused.text
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"
    form["reasons"] = ["boring", "too_long"]
    form["notes"] = "drags"
    assert client.post(f"/video/{video_id}/decide", data=form, follow_redirects=False).status_code == 303
    row = execute("SELECT * FROM review_decisions WHERE video_id=?", (video_id,))[0]
    assert row["decision"] == "rejected" and json.loads(row["reasons_json"]) == ["boring", "too_long"]
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "rejected"


def test_metadata_and_recut_changes_are_recorded_as_edits(clip_portal):
    """Saving a new title/caption and re-cutting are remembered for the next decision."""
    client, _, video_id = clip_portal
    form = {"title": "Chat was SO not ready", "description": "new caption", "youtube": "true",
            "form_token": token(client)}
    client.post(f"/video/{video_id}/metadata", data=form, follow_redirects=False)
    kinds = []
    for edit in reviews.pending_edits(video_id):
        kinds.append(edit["kind"])
    assert kinds == ["title", "post_caption"]
    from src.dashboard.routes import record_recut_edits
    clip = {"start_seconds": 5.0, "end_seconds": 35.0, "hook_title": "Chat was NOT ready", "metadata_json": "{}"}
    record_recut_edits(video_id, clip, {"start": 7.0, "end": 35.0, "hook_title": "Chat was NOT ready"}, "split")
    kinds = []
    for edit in reviews.pending_edits(video_id):
        kinds.append(edit["kind"])
    assert kinds == ["title", "post_caption", "trim", "layout"]
    assert "approved with edits" in client.get(f"/video/{video_id}").text


def test_acceptance_page_shows_rates_and_reasons(clip_portal):
    """The Acceptance page lists the rate, streamers and ranked reasons."""
    client, _, video_id = clip_portal
    reviews.record_decision(video_id, "rejected", ["bad_end"], "")
    page = client.get("/acceptance?since=").text
    assert "Acceptance rate" in page and "Bad ending" in page and "coolstreamer" in page and "editing" in page
    assert client.get("/acceptance?since=2030-01-01").status_code == 200


def test_replay_sends_overlapping_moments_in_separate_editor_calls():
    """Re-cuts of one moment overlap; together the editor calls the second a duplicate, so they are split."""
    from src.clips.improve import separate_overlaps
    first = ({"video_id": 1}, {"start_seconds": 10.0, "end_seconds": 40.0})
    recut = ({"video_id": 2}, {"start_seconds": 15.0, "end_seconds": 45.0})
    later = ({"video_id": 3}, {"start_seconds": 60.0, "end_seconds": 90.0})
    groups = separate_overlaps([first, recut, later])
    assert groups == [[first, later], [recut]]


def test_reasons_report_waits_for_real_reasons_then_lists_examples(clip_portal):
    """With only 'unknown' reasons the report says so; with ticked reasons it lists them with the stage and fix area."""
    from src.clips.improve import reasons_report
    _, _, video_id = clip_portal
    execute("UPDATE videos SET status='rejected' WHERE id=?", (video_id,))
    reviews.import_old_decisions()
    text, covered = reasons_report("twitch_clips")
    assert covered == [] and "No reject reasons recorded yet" in text
    reviews.record_decision(video_id, "rejected", ["bad_end", "boring"], "cut too early")
    text, covered = reasons_report("twitch_clips")
    assert covered == ["bad_end", "boring"] or covered == ["boring", "bad_end"]
    assert "Stage: **editing**" in text and "cut too early" in text and "Contact sheet: not available" in text


# ---------------------------------------------------------------------------
# Edits on the review page: they must really change the clip, and be learned from
# ---------------------------------------------------------------------------

LONG_TEXT = 'Chat roasts him for his "broken" monitor, Jason shows up with a big gift'


def give_on_screen_text(video_id, text=LONG_TEXT, start=5.04, end=35.27):
    """Make the fixture's clip like a real draft: separate on-screen text and 0.01-second times."""
    from src.clips import store
    clip = store.get_clip_for_video(video_id)
    store.update_clip(clip["id"], start_seconds=start, end_seconds=end,
                      metadata_json=json.dumps({"hook_text": text, "youtube_title": "Chat was NOT ready"}))
    return clip["id"]


def recut_job(video_id, config, text, start=5.04, end=35.27):
    """A re-cut job's payload as the dashboard worker receives it."""
    return {"id": "j1", "dry_run": 0, "payload": {"video_id": video_id, "start": start, "end": end,
                                                  "hook_title": text, "config": config}}


def test_editing_the_on_screen_text_changes_what_is_drawn(clip_portal, monkeypatch):
    """Regression: the form changed hook_title, but newer clips draw metadata hook_text, so nothing changed."""
    from unittest.mock import Mock

    from src.clips import maker, store
    from src.dashboard import worker
    from tests.test_clips import channel_config
    _, _, video_id = clip_portal
    give_on_screen_text(video_id)
    monkeypatch.setattr(maker, "rerender_clip", Mock())
    monkeypatch.setattr(worker, "update_job", Mock())
    worker.recut_clip(recut_job(video_id, channel_config(), "Jason surprises him"))
    clip = store.get_clip_for_video(video_id)
    assert maker.on_screen_text(clip) == "Jason surprises him"
    title = execute("SELECT story_title FROM videos WHERE id=?", (video_id,))[0]["story_title"]
    assert title == "Chat was NOT ready" and clip["hook_title"] == "Chat was NOT ready"   # the post title stays


def test_text_the_owner_left_alone_is_kept_word_for_word(clip_portal, monkeypatch):
    """Regression: a 13-word line with quotes was shortened by the form even when only the timing changed."""
    from unittest.mock import Mock

    from src.clips import maker, store
    from src.dashboard import worker
    from tests.test_clips import channel_config
    _, _, video_id = clip_portal
    give_on_screen_text(video_id)
    monkeypatch.setattr(maker, "rerender_clip", Mock())
    monkeypatch.setattr(worker, "update_job", Mock())
    worker.recut_clip(recut_job(video_id, channel_config(), LONG_TEXT, start=7.0))
    clip = store.get_clip_for_video(video_id)
    assert maker.on_screen_text(clip) == LONG_TEXT and clip["start_seconds"] == 7.0


def test_form_shows_the_real_text_and_accepts_hundredths_of_a_second(clip_portal):
    """The form is filled with what the video shows, and the browser accepts times like 5.04."""
    client, _, video_id = clip_portal
    give_on_screen_text(video_id, "Chat roasts Jason")
    page = client.get(f"/video/{video_id}").text
    assert 'name="hook_title" maxlength="120" value="Chat roasts Jason"' in page
    assert 'name="start" type="number" step="any"' in page and 'name="end" type="number" step="any"' in page


def test_changing_only_the_text_records_only_a_text_edit(clip_portal, monkeypatch):
    """No timing edit is recorded when the times were left alone, and approving keeps the old and new text."""
    client, _, video_id = clip_portal
    give_on_screen_text(video_id, "Chat roasts Jason")
    response = client.post(f"/video/{video_id}/clip", follow_redirects=False, data={
        "start": "5.04", "end": "35.27", "hook_title": "Jason gets cooked", "submission_id": "t1",
        "form_token": token(client)})
    assert response.status_code == 303
    from unittest.mock import Mock
    from src.clips import maker
    from src.dashboard import worker
    from tests.test_clips import channel_config
    assert not reviews.pending_edits(video_id)
    monkeypatch.setattr(maker, "rerender_clip", Mock())
    monkeypatch.setattr(worker, "update_job", Mock())
    worker.recut_clip(recut_job(video_id, channel_config(), "Jason gets cooked"))
    execute("UPDATE jobs SET status='succeeded'")
    execute("UPDATE clips SET render_unfinished=0 WHERE video_id=?", (video_id,))
    client.post(f"/video/{video_id}/decide", follow_redirects=False, data={
        "decision": "approved", "revision": checked_revision(clip_portal), "notes": "better opener", "form_token": token(client)})
    row = execute("SELECT * FROM review_decisions WHERE video_id=?", (video_id,))[0]
    edits = json.loads(row["edits_json"])
    assert row["decision"] == "approved_with_edits" and row["note"] == "better opener"
    assert [(edit["kind"], edit["before"], edit["after"]) for edit in edits] == [
        ("hook", "Chat roasts Jason", "Jason gets cooked")]


def test_edits_are_described_in_words():
    """The models that learn from edits see what changed, not only which part."""
    assert reviews.describe_edit({"kind": "trim", "before": "10.00-40.00", "after": "12.00-36.50"}) == \
        "start 2.0 s later, end 3.5 s earlier"
    assert reviews.describe_edit({"kind": "title", "before": "old", "after": "new"}) == 'title "old" → "new"'
    assert reviews.describe_edit({"kind": "captions", "before": "", "after": ""}) == "captions"


def test_editor_is_told_what_the_owner_changed(clip_portal):
    """An accepted clip's title and timing edits reach the editor model's taste lines."""
    from src.clips import taste
    from src.storage.queries import approve_video
    _, _, video_id = clip_portal
    reviews.record_edit(video_id, "title", "jason's setup failed", "jason's monitor DIED mid match")
    reviews.record_edit(video_id, "trim", "10.00-40.00", "13.00-40.00")
    approve_video(video_id, notes="funny once it starts later")
    reviews.record_decision(video_id, "approved", [], "funny once it starts later")
    line = taste.review_verdicts("twitch_clips")[0]
    assert line.startswith("LIKED") and "jason's monitor DIED mid match" in line
    assert "start 3.0 s later" in line and "funny once it starts later" in line


# ---------------------------------------------------------------------------
# The clip review page (clip_detail.html): moving through the queue and editing
# ---------------------------------------------------------------------------

def add_drafted_clip(root, name, created_at):
    """Add one more drafted clip video with a chosen creation time (the queue shows the newest first)."""
    from src.clips import store
    from src.storage.queries import save_video
    notes = str(root / "output" / "twitch_clips" / "clip.md")
    video_id = save_video("twitch_clips", f"Clip {name}", "https://clips.twitch.tv/" + name, notes, 0)
    clip_id = store.save_found_clip("twitch_clips", {
        "source": "twitch", "source_clip_id": name, "streamer": "coolstreamer",
        "credit_text": "twitch.tv/coolstreamer", "clip_url": "https://clips.twitch.tv/" + name,
        "duration_seconds": 45.0})
    store.update_clip(clip_id, status="rendered", video_id=video_id, start_seconds=5.0, end_seconds=35.0,
                      hook_title=f"Clip {name}")
    execute("UPDATE videos SET created_at=? WHERE id=?", (created_at, video_id))
    return video_id


def test_clip_page_links_to_the_previous_and_next_clip_in_the_queue(clip_portal):
    """The page says where the clip is in the queue and links to its neighbours (newest first)."""
    client, root, video_id = clip_portal
    newer = add_drafted_clip(root, "newer", "2099-01-01T00:00:00+00:00")
    older = add_drafted_clip(root, "older", "2020-01-01T00:00:00+00:00")
    page = client.get(f"/video/{video_id}").text
    assert "Clip 2 of 3" in page and "Review queue" in page
    assert f'href="/video/{newer}" data-key="k"' in page and f'href="/video/{older}" data-key="j"' in page
    # The queue beside the player lists all three clips and marks the open one.
    queue = page[page.index('class="review-queue"'):page.index('class="clip-player"')]
    assert queue.index(f"/video/{newer}") < queue.index(f"/video/{video_id}") < queue.index(f"/video/{older}")
    assert f'href="/video/{video_id}" aria-current="true"' in queue
    first = client.get(f"/video/{newer}").text
    assert "Clip 1 of 3" in first and 'data-key="k"' not in first


def test_a_decision_opens_the_next_waiting_clip(clip_portal):
    """After approving or rejecting, the next clip in the queue opens; after the last one, the queue."""
    client, root, video_id = clip_portal
    older = add_drafted_clip(root, "older", "2020-01-01T00:00:00+00:00")
    response = client.post(f"/video/{video_id}/decide", follow_redirects=False, data={
        "decision": "approved", "revision": checked_revision(clip_portal), "notes": "", "form_token": token(client)})
    assert response.headers["location"] == f"/video/{older}?saved=approved"
    page = client.get(response.headers["location"]).text
    assert "Saved: you approved the last clip" in page and "Clip 1 of 1" in page
    assert "Saved:" not in client.get(f"/video/{older}?saved=anything-else").text
    last = client.post(f"/video/{older}/decide", follow_redirects=False, data={
        "decision": "rejected", "reasons": ["boring"], "notes": "", "form_token": token(client)})
    assert last.headers["location"] == "/videos"


def test_editing_the_post_title_also_changes_the_caption(clip_portal):
    """Regression: newer clips' captions start with the post title, which kept its OLD words after an edit."""
    from src.clips import store
    client, _, video_id = clip_portal
    give_on_screen_text(video_id, "Chat roasts Jason")
    form = {"title": "jason gets cooked by chat", "description": "he was not ready", "youtube": "true",
            "tiktok": "true", "form_token": token(client)}
    assert client.post(f"/video/{video_id}/metadata", data=form, follow_redirects=False).status_code == 303
    from src.clips.metadata import publishing_caption
    clip = store.get_clip_for_video(video_id)
    final = publishing_caption(clip, "jason gets cooked by chat", [])
    assert final.startswith("jason gets cooked by chat\n\nhe was not ready")
    assert json.loads(clip["metadata_json"])["hook_text"] == "Chat roasts Jason"   # the video's text is untouched


def test_player_time_buttons_are_offered_only_when_no_pauses_were_cut(clip_portal):
    """The player's clock matches the saved footage only when nothing was cut out of the clip."""
    from src.clips import store
    client, _, video_id = clip_portal
    clip = store.get_clip_for_video(video_id)
    # The log's times count from the start of the whole RECORDING (1000 s in); the form's
    # count in the saved footage. Regression: the buttons used the recording's clock, so
    # they filled in times far outside the footage for every clip that was never re-cut.
    whole = {"edit": {"cuts": 0, "chosen_start": 1000.0, "final_start": 1001.5, "final_seconds": 29.5}}
    store.update_clip(clip["id"], decision_json=json.dumps(whole), start_seconds=5.5)
    page = client.get(f"/video/{video_id}").text
    assert 'data-player-offset="7.0"' in page and "Start where the video is paused" in page
    assert "30 seconds" in page   # the finished length, rounded, in the heading line
    with_cuts = {"edit": {"cuts": 2, "final_start": 5.5, "final_seconds": 24.0}}
    store.update_clip(clip["id"], decision_json=json.dumps(with_cuts))
    page = client.get(f"/video/{video_id}").text
    assert "data-player-offset" not in page and "2 s earlier" in page


def test_clip_page_puts_the_decision_first_and_folds_the_rest(clip_portal):
    """The decision comes before the edit forms; the notes and the delete form are folded away."""
    client, _, video_id = clip_portal
    page = client.get(f"/video/{video_id}").text
    assert page.index("Your decision") < page.index("Post title and caption") < page.index("Change the video")
    assert page.index("Change the video") < page.index("Notes and what was said") < page.index("Delete this video")
    assert "Public posts" not in page   # nothing to post until the clip is approved
    assert "data-reason-error" in page and "Recorded cost" not in page


def test_streamer_preferences_exclude_segment_swaps_and_count_each_clip_once():
    """Large jumps and other streamers must not skew typical timing."""
    from src.clips.taste import edit_guidance
    edits = [{"kind": "trim", "before": "1-20", "after": "2-20"},
             {"kind": "trim", "before": "2-20", "after": "4-20"}]
    row = {"streamer": "a", "decision": "approved_with_edits", "edits": edits}
    switch = dict(row, edits=[{"kind": "trim", "before": "1-20", "after": "50-80"}])
    rows = [row, row, switch, dict(row, streamer="b"), dict(row, decision="rejected")]
    assert "Prefer" not in str(edit_guidance(rows, "a"))
    result = str(edit_guidance(rows + [row], "a"))
    assert "3.00s later" in result and "entire moment 1" in result


def test_review_capacity_recovers_after_approval(clip_portal):
    """A full channel resumes as soon as a draft leaves review."""
    from src.clips.capacity import queue_full
    from src.clips.settings import load_clip_settings
    from tests.test_clips import channel_config
    _, _, video_id = clip_portal
    settings = load_clip_settings(channel_config())
    assert settings.automation.max_waiting_drafts == 40
    settings.automation.max_waiting_drafts = 1
    assert queue_full("twitch_clips", settings)
    execute("UPDATE videos SET status='approved' WHERE id=?", (video_id,))
    assert not queue_full("twitch_clips", settings)


def checked_revision(clip_portal):
    """Give the fixture a rendered file and return the revision shown to the reviewer."""
    from src.dashboard.review_post import post_options
    from src.storage.queries import get_video_by_id
    from tests.test_review_clips import give_video_file

    _, root, video_id = clip_portal
    give_video_file(root, video_id)
    return post_options(get_video_by_id(video_id))["revision"]


def test_clip_length_prefers_the_finished_video():
    """The list shows the finished length, then the chosen moment's length, then nothing."""
    from src.dashboard.data import clip_length
    row = {"decision_json": '{"edit": {"final_seconds": 21.5}}', "start_seconds": 5, "end_seconds": 45}
    assert clip_length(row) == 21.5
    assert clip_length(dict(row, decision_json=None)) == 40
    assert clip_length({"decision_json": "", "start_seconds": None, "end_seconds": None}) is None


def test_clip_list_shows_only_one_status_with_its_streamer(clip_portal):
    """The queue list and the menu number count waiting clips only."""
    from src.dashboard.data import clip_list, waiting_clips
    _, root, video_id = clip_portal
    other = add_drafted_clip(root, "other", "2099-01-01T00:00:00+00:00")
    execute("UPDATE videos SET status='rejected' WHERE id=?", (other,))
    rows = clip_list("drafted")
    assert [row["id"] for row in rows] == [video_id] and waiting_clips() == 1
    assert rows[0]["streamer"] and rows[0]["relative"] is None
