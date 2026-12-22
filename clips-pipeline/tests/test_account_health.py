# =============================================================
# tests/test_account_health.py — the account health monitor
#                                (src/analytics/account_health.py)
#
# Every platform answer in this file is a MOCK: a hand-written copy of
# the shape the official API returns. No test contacts YouTube or TikTok.
# What is tested: reading those answers (removed, copyright, restricted),
# the reach-drop maths, that a finding pauses the channel's posting and
# nothing can be uploaded until the owner resumes, and that "could not
# ask the platform" is never mistaken for "the post was removed".
# =============================================================

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from src.analytics import account_health
from src.dashboard import accounts, health
from src.publishing import scheduler
from src.storage.queries import approve_video
from tests.test_control_center import connect, draft, execute, portal, token  # noqa: F401 (portal is a fixture)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
SETTINGS = account_health.health_monitor_settings({})


def youtube_item(video_id, upload="processed", privacy="public", reason=None, blocked=None, rating=None):
    """One video as YouTube's videos.list returns it (part=status,contentDetails)."""
    status = {"uploadStatus": upload, "privacyStatus": privacy}
    if reason:
        status["rejectionReason"] = reason
    details = {}
    if blocked:
        details["regionRestriction"] = {"blocked": blocked}
    if rating:
        details["contentRating"] = {"ytRating": rating}
    return {"id": video_id, "status": status, "contentDetails": details}


def posted_video(root, channel="variety", platform="youtube", post_id="yt-1", days_ago=3, title="A clip"):
    """Save a video that was posted to a platform some days ago; return its ID."""
    video_id = draft(root, channel=channel, title=title)
    posted = (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")
    execute("UPDATE videos SET status='posted', posted_at=? WHERE id=?", (posted, video_id))
    execute("INSERT INTO platform_posts (video_id, platform, post_id, confirmed_at) VALUES (?, ?, ?, ?)",
            (video_id, platform, post_id, posted))
    return video_id


# ---------------------------------------------------------------------------
# Reading the platforms' answers (mocked API responses)
# ---------------------------------------------------------------------------

def test_youtube_answer_is_read_for_removed_copyright_and_restricted_videos():
    """Each kind of trouble in a mocked videos.list answer is recognised; healthy videos are left alone."""
    answer = {"items": [
        youtube_item("fine"),
        youtube_item("private-by-owner", privacy="private"),
        youtube_item("still-processing", upload="uploaded"),
        youtube_item("claimed", upload="rejected", reason="copyright"),
        youtube_item("claim2", upload="rejected", reason="claim"),
        youtube_item("too-long", upload="rejected", reason="length"),
        youtube_item("blocked", blocked=["DE", "FR"]),
        youtube_item("adult", rating="ytAgeRestricted"),
    ]}
    asked = ["fine", "private-by-owner", "still-processing", "claimed", "claim2", "too-long", "blocked", "adult",
             "gone"]
    findings = account_health.youtube_findings(asked, answer)
    kinds = {post_id: kind for post_id, (kind, _) in findings.items()}
    assert kinds == {"claimed": "copyright", "claim2": "copyright", "too-long": "removed", "blocked": "restricted",
                     "adult": "restricted", "gone": "removed"}
    assert "2 countries" in findings["blocked"][1] and "no longer lists" in findings["gone"][1]


def test_tiktok_answer_marks_missing_videos_as_removed():
    """A video TikTok's video/query does not return is gone; returned ones are fine (ids compared as text)."""
    answer = {"data": {"videos": [{"id": "7301"}, {"id": 7302}]}, "error": {"code": "ok"}}
    findings = account_health.tiktok_findings(["7301", "7302", "7303"], answer)
    assert list(findings) == ["7303"] and findings["7303"][0] == "removed"
    assert account_health.tiktok_findings(["7301"], {"data": {"videos": []}})["7301"][0] == "removed"


def test_requests_go_to_the_official_endpoints_in_batches_with_the_token_in_a_header(monkeypatch):
    """YouTube is asked 50 videos at a time, TikTok 20; the token travels as an argument, never in the address."""
    calls = []

    def fake_api(method, url, token=None, **options):
        """Stand in for the platform API: remember the call and say every asked video still exists."""
        calls.append((method, url, token, options))
        if "youtube" in url:
            return {"items": [youtube_item(video_id) for video_id in options["params"]["id"].split(",")]}
        return {"data": {"videos": [{"id": video_id} for video_id in options["json"]["filters"]["video_ids"]]}}

    monkeypatch.setattr(accounts, "api_json", fake_api)
    assert account_health.check_posts("youtube", [f"v{number}" for number in range(120)], "secret-token") == {}
    assert account_health.check_posts("tiktok", [str(number) for number in range(45)], "secret-token") == {}
    youtube_calls = [call for call in calls if "googleapis.com/youtube/v3/videos" in call[1]]
    tiktok_calls = [call for call in calls if "open.tiktokapis.com/v2/video/query" in call[1]]
    assert [len(call[3]["params"]["id"].split(",")) for call in youtube_calls] == [50, 50, 20]
    assert [len(call[3]["json"]["filters"]["video_ids"]) for call in tiktok_calls] == [20, 20, 5]
    assert all(call[2] == "secret-token" and "secret-token" not in call[1] for call in calls)
    assert youtube_calls[0][3]["params"]["part"] == "status,contentDetails"


# ---------------------------------------------------------------------------
# Reach drop
# ---------------------------------------------------------------------------

def measured(views):
    """Posts with the given early views, newest first."""
    return [{"video_id": number, "posted_at": "", "views": value} for number, value in enumerate(views)]


def test_reach_drop_needs_a_clear_fall_and_enough_posts():
    """Newest 5 at ~15% of the earlier posts = a drop; a mild dip is not; too few posts = no verdict."""
    baseline = [1000, 900, 1200, 1100, 950, 1050, 980, 1020, 990, 1010]
    drop = account_health.reach_drop(measured([150, 120, 180, 160, 140] + baseline), SETTINGS)
    assert drop["dropped"] and drop["recent_median"] == 150 and "15%" in drop["detail"]
    mild = account_health.reach_drop(measured([700, 650, 800, 720, 690] + baseline), SETTINGS)
    assert not mild["dropped"]
    # One dud among the newest posts does not decide it (the median is used).
    one_dud = account_health.reach_drop(measured([5, 900, 950, 1000, 980] + baseline), SETTINGS)
    assert not one_dud["dropped"]
    few = account_health.reach_drop(measured([10, 10, 10, 10, 10, 1000, 1000]), SETTINGS)
    assert not few["dropped"] and "Not enough posts" in few["detail"]
    assert not account_health.reach_drop(measured([0] * 5 + [0] * 10), SETTINGS)["dropped"]


def test_posts_are_compared_at_the_same_age(portal):
    """Each post is measured by its first statistics reading 36+ hours after posting, not by today's total."""
    _, root = portal
    video_id = posted_video(root, post_id="yt-age", days_ago=10)
    posted = NOW - timedelta(days=10)
    for hours, views in ((12, 80), (40, 300), (200, 5000)):
        execute("INSERT INTO metrics (video_id, platform, views, collected_at) VALUES (?, 'youtube', ?, ?)",
                (video_id, views, (posted + timedelta(hours=hours)).isoformat(timespec="seconds")))
    young = posted_video(root, post_id="yt-young", days_ago=0, title="Posted today")
    execute("INSERT INTO metrics (video_id, platform, views, collected_at) VALUES (?, 'youtube', 20, ?)",
            (young, NOW.isoformat(timespec="seconds")))
    from src.storage.database import get_connection
    connection = get_connection()
    try:
        rows = account_health.early_views(connection, "variety", "youtube", 36)
    finally:
        connection.close()
    assert [(row["video_id"], row["views"]) for row in rows] == [(video_id, 300)]   # too-young post left out


# ---------------------------------------------------------------------------
# The daily check: findings pause posting
# ---------------------------------------------------------------------------

def test_a_removed_post_pauses_the_channel_once_and_is_not_asked_about_again(portal):
    """A mocked 'video gone' answer → one finding, posting paused; the next day's run adds nothing new."""
    _, root = portal
    connect("variety", "youtube", "channel-1")
    gone = posted_video(root, post_id="yt-gone")
    posted_video(root, post_id="yt-fine", title="Another clip")
    asked = []

    def fake_check(platform, post_ids, access):
        """Stand in for one platform check: remember the post IDs and report only "yt-fine" as found."""
        asked.append(sorted(post_ids))
        return account_health.youtube_findings(post_ids, {"items": [youtube_item("yt-fine")]})

    summary = account_health.check_channel("variety", now=NOW, check=fake_check, token_for=lambda account: "t")
    assert summary["paused"] and summary["checked_posts"] == 2 and summary["errors"] == []
    assert [(event["kind"], event["post_id"], event["video_id"]) for event in summary["new_events"]] == [
        ("removed", "yt-gone", gone)]
    pause = account_health.posting_pause("variety")
    assert "post removed on youtube" in pause["reason"]
    again = account_health.check_channel("variety", now=NOW + timedelta(days=1), check=fake_check,
                                         token_for=lambda account: "t")
    assert again["new_events"] == [] and again["paused"]
    assert asked == [["yt-fine", "yt-gone"], ["yt-fine"]]            # the removed post is not asked about twice
    assert len(account_health.open_events("variety")) == 1


def test_a_copyright_rejection_and_a_restriction_are_recorded_with_their_kind(portal):
    """Mocked answers for a claimed and a blocked video give two findings of the right kinds."""
    _, root = portal
    connect("variety", "youtube", "channel-1")
    posted_video(root, post_id="yt-claimed")
    posted_video(root, post_id="yt-blocked", title="Second")
    answer = {"items": [youtube_item("yt-claimed", upload="rejected", reason="copyright"),
                        youtube_item("yt-blocked", blocked=["US"])]}
    summary = account_health.check_channel(
        "variety", now=NOW, token_for=lambda account: "t",
        check=lambda platform, post_ids, access: account_health.youtube_findings(post_ids, answer))
    assert sorted(event["kind"] for event in summary["new_events"]) == ["copyright", "restricted"]
    assert summary["paused"]


def test_a_failed_request_is_never_treated_as_a_removed_post(portal):
    """The platform cannot be reached → an error is noted, nothing is 'removed', posting is not paused."""
    _, root = portal
    connect("variety", "youtube", "channel-1")
    posted_video(root, post_id="yt-1")

    def unreachable(platform, post_ids, access):
        """Stand in for a platform that cannot be reached."""
        raise ValueError("The platform could not be reached. Try again later.")

    summary = account_health.check_channel("variety", now=NOW, check=unreachable, token_for=lambda account: "t")
    assert summary["new_events"] == [] and not summary["paused"] and summary["checked_posts"] == 0
    assert len(summary["errors"]) == 1 and summary["errors"][0].startswith("youtube:")
    # An expired token (the token lookup itself fails) is handled the same way.
    def no_token(account):
        """Stand in for an account whose token has expired."""
        raise ValueError("This account token has expired. Reconnect it on the channel page.")
    summary = account_health.check_channel("variety", now=NOW, check=unreachable, token_for=no_token)
    assert summary["new_events"] == [] and not summary["paused"]


def test_a_dry_run_and_instagram_make_no_requests(portal):
    """--dry-run asks nothing; Instagram posts are not asked about (its API cannot tell removed from rejected)."""
    _, root = portal
    connect("variety", "youtube", "channel-1")
    connect("weekly", "instagram", "insta-1")
    posted_video(root, post_id="yt-1")
    posted_video(root, channel="weekly", platform="instagram", post_id="ig-1")
    check = Mock(side_effect=AssertionError("no request may be made"))
    assert account_health.check_channel("variety", dry_run=True, now=NOW, check=check)["checked_posts"] == 0
    assert account_health.check_channel("weekly", now=NOW, check=check, token_for=lambda a: "t")["checked_posts"] == 0
    check.assert_not_called()


def test_a_reach_drop_pauses_the_channel(portal):
    """Fifteen posts with early views: the newest five far below the rest → a finding and a pause."""
    _, root = portal
    connect("variety", "youtube", "channel-1")
    views = [100, 120, 90, 110, 105] + [1000] * 10            # newest first
    for number, early in enumerate(views):
        video_id = posted_video(root, post_id=f"yt-{number}", days_ago=3 + number, title=f"Clip {number}")
        measured_at = (NOW - timedelta(days=3 + number) + timedelta(hours=40)).isoformat(timespec="seconds")
        execute("INSERT INTO metrics (video_id, platform, views, collected_at) VALUES (?, 'youtube', ?, ?)",
                (video_id, early, measured_at))
    summary = account_health.check_channel("variety", dry_run=True, now=NOW)
    assert [event["kind"] for event in summary["new_events"]] == ["reach_drop"] and summary["paused"]
    assert "sudden drop in reach" in account_health.posting_pause("variety")["reason"]


# ---------------------------------------------------------------------------
# A paused channel uploads nothing until the owner resumes it
# ---------------------------------------------------------------------------

def test_a_paused_channel_cannot_upload_and_resuming_allows_it_again(portal):
    """claim_delivery (the one gate every upload passes) refuses while paused and says why; resume lifts it."""
    client, root = portal
    video_id = draft(root)
    assert approve_video(video_id)
    other = draft(root, channel="weekly", title="Other channel")
    assert approve_video(other)
    account_health.pause_posting("variety", "1 account health finding(s): post removed on youtube.", NOW)
    assert scheduler.claim_delivery(video_id, "youtube") is False
    reason = scheduler.delivery_block_reason(video_id, "youtube")
    assert "posting is paused for variety" in reason and "Resume posting" in reason
    assert execute("SELECT COUNT(*) AS count FROM publishing_deliveries")[0]["count"] == 0   # nothing was reserved
    assert scheduler.claim_delivery(other, "youtube") is True          # other channels are not affected
    # The Health page shows the pause and its resume button; the banner would show it too.
    health._cache["report"] = None
    page = client.get("/health").text
    assert "Posting is paused for variety" in page and "resume posting" in page
    check = health.check_posting()
    assert check["status"] == "bad" and "paused for variety" in check["summary"]
    # Resuming needs the page's form token.
    assert client.post("/health/resume-posting", data={"channel": "variety"}).status_code == 403
    assert account_health.posting_pause("variety") is not None
    answer = client.post("/health/resume-posting", data={"channel": "variety", "form_token": token(client)},
                         follow_redirects=False)
    assert answer.status_code == 303 and account_health.posting_pause("variety") is None
    assert scheduler.claim_delivery(video_id, "youtube") is True
    assert health.check_posting()["status"] == "ok"


def test_pausing_twice_keeps_the_first_reason_and_resume_clears_the_findings(portal):
    """The owner sees what STARTED the pause; resuming marks the open findings as seen."""
    _, root = portal
    assert account_health.pause_posting("variety", "first reason", NOW) is True
    assert account_health.pause_posting("variety", "second reason", NOW + timedelta(hours=1)) is False
    assert account_health.posting_pause("variety")["reason"] == "first reason"
    from src.storage.database import get_connection
    connection = get_connection()
    try:
        assert account_health.record_event(connection, "variety", "youtube", "removed", None, "yt-9", "gone", NOW)
        assert not account_health.record_event(connection, "variety", "youtube", "removed", None, "yt-9", "gone", NOW)
        connection.commit()
    finally:
        connection.close()
    assert len(account_health.open_events()) == 1
    assert account_health.resume_posting("variety", NOW) is True
    assert account_health.open_events() == [] and account_health.paused_channels() == []
    assert account_health.resume_posting("variety", NOW) is False


def test_the_daily_housekeeping_runs_the_check_once_a_day(portal, monkeypatch):
    """The supervisor's housekeeping calls the monitor when due and reports only channels with findings."""
    from src.clips import maintenance
    from src.dashboard import retries
    _, root = portal
    monkeypatch.setattr(retries, "queue_due_retries", lambda: [])
    quiet = {"channel": "weekly", "new_events": [], "errors": [], "paused": False, "checked_posts": 3}
    loud = {"channel": "variety", "new_events": [{"kind": "removed"}], "errors": [], "paused": True, "checked_posts": 2}
    run = Mock(return_value=[quiet, loud])
    monkeypatch.setattr(account_health, "check_all_channels", run)
    done = maintenance.run_due_maintenance(root=root)
    assert done["account_health"] == [loud] and run.call_count == 1
    assert "account_health" not in maintenance.run_due_maintenance(root=root) and run.call_count == 1
