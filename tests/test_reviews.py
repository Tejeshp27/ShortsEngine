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
    execute("UPDATE videos SET status='failed', reviewer_notes='not funny' WHERE id=?", (video_id,))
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
    assert "Boring or weak moment" in page and "Approve with edits" in page
    form = {"decision": "rejected", "notes": "", "form_token": token(client)}
    refused = client.post(f"/video/{video_id}/decide", data=form)
    assert "at least one reason" in refused.text
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"
    form["reasons"] = ["boring", "too_long"]
    form["notes"] = "drags"
    assert client.post(f"/video/{video_id}/decide", data=form, follow_redirects=False).status_code == 303
    row = execute("SELECT * FROM review_decisions WHERE video_id=?", (video_id,))[0]
    assert row["decision"] == "rejected" and json.loads(row["reasons_json"]) == ["boring", "too_long"]
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "failed"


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
    execute("UPDATE videos SET status='failed' WHERE id=?", (video_id,))
    reviews.import_old_decisions()
    text, covered = reasons_report("twitch_clips")
    assert covered == [] and "No reject reasons recorded yet" in text
    reviews.record_decision(video_id, "rejected", ["bad_end", "boring"], "cut too early")
    text, covered = reasons_report("twitch_clips")
    assert covered == ["bad_end", "boring"] or covered == ["boring", "bad_end"]
    assert "Stage: **editing**" in text and "cut too early" in text and "Contact sheet: not available" in text
