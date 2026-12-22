"""Exercise the restart safeguards against isolated clips, jobs and mock video files."""

import json
import sqlite3

import pytest

from src.clips import store
from src.clips.capacity import DraftUnavailable, queue_full, reserve_draft
from src.clips.eligibility import review_checks
from src.clips.maker import credit_comment
from src.clips.settings import load_clip_settings
from src.dashboard.review_post import approval_current, post_options
from src.storage.queries import approve_video, get_video_by_id, review_video
from tests.test_clips import channel_config, clip_portal
from tests.test_control_center import execute, portal
from tests.test_review_clips import give_video_file, post_form


def new_cut(key):
    """Insert a separate test upload and return its clip ID."""
    return store.save_found_clip("twitch_clips", {"source": "upload", "source_clip_id": key,
                                 "streamer": "coolstreamer", "credit_text": "twitch.tv/coolstreamer"})


def test_makers_compete_for_one_slot(clip_portal):
    """Another maker cannot claim the same cut or exceed the limit, even before the first file exists."""
    settings = load_clip_settings(channel_config())
    settings.automation.max_waiting_drafts = 2
    first = new_cut("one")
    second = new_cut("two")
    with reserve_draft("twitch_clips", settings, first):
        assert queue_full("twitch_clips", settings)
        for cut, reason in [(first, "claimed"), (second, "full")]:
            with pytest.raises(DraftUnavailable, match=reason):
                with reserve_draft("twitch_clips", settings, cut):
                    pytest.fail("A second renderer entered a full queue.")
    assert not queue_full("twitch_clips", settings)
    execute("UPDATE clips SET maker_pid=123, maker_started='old' WHERE id=?", (first,))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("src.dashboard.jobs.process_start", lambda pid: "new")
        with pytest.raises(RuntimeError, match="stopped"):
            with reserve_draft("twitch_clips", settings, first):
                raise RuntimeError("stopped")
    assert store.get_clip(first)["maker_pid"] is None


@pytest.mark.parametrize("quality", [{}, {"passed": False}, {"passed": True, "qa": {"passed": False}}])
def test_failed_clip_can_only_be_rejected_or_recut(clip_portal, quality):
    """Block failed or missing checks on the detail page and in direct approval calls."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    execute("UPDATE clips SET quality_json=? WHERE video_id=?", (json.dumps(quality), video_id))
    assert not approve_video(video_id)
    assert not post_options(get_video_by_id(video_id))
    page = client.get(f"/video/{video_id}").text
    assert "Posting is blocked" in page
    # The decision panel says why there is no Post button and what to do instead.
    assert "can't be posted until the problem above is fixed" in page
    assert review_video(video_id, "rejected", reasons=["bad_end"])
    assert get_video_by_id(video_id)["status"] == "rejected"


def test_changed_checks_credit_and_unfinished_cuts_block_stale_approval(clip_portal):
    """Reject a stale form, require review of warnings and block delivery after a file change."""
    client, root, video_id = clip_portal
    path = give_video_file(root, video_id)
    original = post_form(client, video_id)
    quality = {"passed": True, "warnings": ["Cannot read frames"] * 3, "qa": {"flagged": True}}
    execute("UPDATE clips SET quality_json=? WHERE video_id=?", (json.dumps(quality), video_id))
    checks = review_checks(store.get_clip_for_video(video_id))
    assert checks["state"] == "flagged" and checks["warnings"][0] == "Cannot read frames (×3)"
    assert not approve_video(video_id)
    assert client.post(f"/review/{video_id}/post", data=original).status_code == 400
    flagged = post_form(client, video_id)
    execute("UPDATE clips SET clipper='editor' WHERE video_id=?", (video_id,))
    execute("UPDATE clips SET clipper='' WHERE video_id=?", (video_id,))
    assert not review_video(video_id, "approved", revision=flagged["revision"])
    assert review_video(video_id, "approved", revision=post_form(client, video_id)["revision"])
    video = get_video_by_id(video_id)
    clip = store.get_clip_for_video(video_id)
    assert approval_current(video, clip)
    path.write_bytes(b"new video")
    assert not approval_current(video, clip)
    store.update_clip(clip["id"], render_unfinished=1)
    assert get_video_by_id(video_id)["status"] == "drafted"
    assert not post_options(get_video_by_id(video_id))


def test_decision_failure_leaves_draft_intact(clip_portal):
    """A failed reason insert must roll back the status change too."""
    _, _, video_id = clip_portal
    execute("""CREATE TRIGGER refuse_reason BEFORE INSERT ON review_decisions
               BEGIN SELECT RAISE(ABORT, 'could not save reason'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="could not save reason"):
        review_video(video_id, "rejected", reasons=["bad_end"])
    assert get_video_by_id(video_id)["status"] == "drafted"


@pytest.mark.parametrize("source_first", [True, False])
def test_linked_recording_credits_clipper_in_both_orders(clip_portal, source_first):
    """An already cut upload and a new cut both inherit the linked Twitch clipper."""
    _, _, video_id = clip_portal
    execute("""INSERT INTO recordings (id,channel,platform,streamer,fingerprint,file_path,duration,created_at)
               VALUES (31,'twitch_clips','twitch','coolstreamer','hash','fake.mp4',60,'today')""")
    cut = new_cut("manual")
    if not source_first:
        store.update_clip(cut, recording_id=31)
    execute("UPDATE clips SET external_id='abc', clipper='creator', recording_id=31 WHERE video_id=?", (video_id,))
    if source_first:
        store.update_clip(cut, recording_id=31)
    assert "Clipped by creator" in credit_comment(store.get_clip(cut))


def test_dashboard_error_pages_keep_api_errors_as_json(portal):
    """Browser links to missing pages show a way back and polling keeps its machine-readable response."""
    client, _ = portal
    headers = {"accept": "text/html"}
    for url in ("/video/93245", "/jobs/missing"):
        response = client.get(url, headers=headers)
        assert response.status_code == 404 and "Back to overview" in response.text
        assert client.get(url).json()["detail"]
    assert client.get("/jobs/missing/status", headers=headers).json()["detail"]


def test_paginated_activity_and_ledger(clip_portal):
    """A failure stays visible and later pages keep the selected channel and the complete totals."""
    from src.storage.finance import add_money_entry
    from tests.test_reliability import add_job

    client, _, _ = clip_portal
    failed_id = add_job("clip_render", "failed", 120)
    for number in range(20):
        add_job("clip_pipeline", "succeeded", number)
    page = client.get("/jobs").text
    assert failed_id in page and "Next page" in page
    assert failed_id not in client.get("/jobs?page=2").text
    for number in range(51):
        add_money_entry("twitch_clips", "other", "income", "1", "2026-11-10",
                        f"Payment {number}", f"test-money-{number}")
        new_cut(str(number))
    money = client.get("/money?channel=twitch_clips").text
    assert "channel=twitch_clips&amp;page=2" in money and "Payment 0" not in money
    second = client.get("/money?channel=twitch_clips&page=2").text
    assert "Payment 0" in second and "51.00" in second and "Previous page" in second
    assert "Next page" in client.get("/clips/twitch_clips").text
    assert "Previous page" in client.get("/clips/twitch_clips?page=2").text


def test_sparse_metrics_do_not_imply_a_reliable_rate(clip_portal):
    """Hold back the headline and view multipliers when the evidence is sparse."""
    from src.analytics import posting_times
    from tests.test_post_text import posts_at

    client, _, video_id = clip_portal
    assert review_video(video_id, "rejected", reasons=["bad_end"])
    assert "Too few decisions yet" in client.get("/acceptance?since=").text
    slots = posting_times.slot_table(posts_at([(5, 1)] * 15 + [(14, 1264)] * 3), posting_times.DEFAULTS)
    assert all(slot["vs_usual"] is None for slot in slots["slots"])


def test_moment_groups_read_each_range_once(clip_portal, monkeypatch):
    """Comparing a queue reuses each range while still grouping only overlapping moments."""
    from src.clips import duplicates
    from tests.test_supply_permissions import second_clip_video

    _, root, first = clip_portal
    execute("""INSERT INTO recordings (id,channel,platform,streamer,fingerprint,file_path,duration,created_at)
               VALUES (77,'twitch_clips','twitch','coolstreamer','unique','fake.mp4',60,'today')""")
    execute("UPDATE clips SET recording_id=77, signals_json=? WHERE video_id=?",
            (json.dumps({"start": 1, "end": 25}), first))
    second = second_clip_video(root, first, 2, 27)
    third = second_clip_video(root, first, 35, 55)
    original = duplicates.moment_range
    computed = []

    def count_ranges(clip):
        """Count uncached calculations and return the real moment range."""
        if "_moment" not in clip:
            computed.append(clip["video_id"])
        return original(clip)

    monkeypatch.setattr(duplicates, "moment_range", count_ranges)
    groups = duplicates.same_moment_groups("twitch_clips", [first, second, third])
    assert sorted(computed) == [first, second, third]
    assert set(groups) == {first, second}
    assert [match["video_id"] for match in groups[first]] == [second]


def test_retitle_cannot_overwrite_a_new_review_edit(clip_portal):
    """When a caption changes mid-request, keep both owner texts intact."""
    from src.clips import retitle

    _, _, video_id = clip_portal
    video, clip = retitle.drafts_to_retitle("twitch_clips", video_id)[0]
    store.update_clip(clip["id"], metadata_json=json.dumps({"description": "owner caption"}))
    result = retitle.save_texts(video, clip, {"youtube_title": "automatic", "description": "automatic", "titles": {}})
    assert not result
    assert get_video_by_id(video_id)["story_title"] == video["story_title"]
    assert "owner caption" in store.get_clip_for_video(video_id)["metadata_json"]


def test_check_warnings_show_commands_as_code():
    """Show `backtick` commands in a check warning as code, and escape everything else."""
    from src.dashboard.app import code_spans

    shown = str(code_spans("Approve it with `layout-approve ddg` <b>now</b>"))
    assert shown == "Approve it with <code>layout-approve ddg</code> &lt;b&gt;now&lt;/b&gt;"
    # A lone backtick has no pair, so it stays as typed.
    assert str(code_spans("one ` only")) == "one ` only"
