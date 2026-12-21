# =============================================================
# tests/test_post_text.py — task 8: post text rules and posting times
#
# The checker is tried with deliberately bad text for every rule (too
# long, a rejected character, too many hashtags, no credit, a spelled-out
# swear word) and with a normal caption that must pass. The posting-time
# report must refuse to recommend a slot from a handful of posts, and it
# must never change a setting.
# =============================================================

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.analytics import posting_times
from src.clips import post_text
from src.publishing import scheduler
from src.storage.queries import approve_video
from tests.test_clips import channel_config, clip_portal  # noqa: F401 (clip_portal is a fixture)
from tests.test_control_center import draft, execute, portal, token  # noqa: F401 (fixtures)

CREDIT = "twitch.tv/somestreamer"
GOOD = ("Some Streamer cannot believe the score 😭\n\nhe was not ready\n\n"
        f"🎥 Clip: {CREDIT} — follow them at https://{CREDIT}\n\n#somestreamer #twitch")


def text(platform, caption=GOOD, title=""):
    """A platform's post text as the checker receives it."""
    return {"platform": platform, "title": title, "caption": caption, "credit": CREDIT,
            "hashtags": post_text.hashtags_in(caption)}


def problems(platform, caption=GOOD, title="", original_title="", names=("somestreamer", "Some Streamer")):
    """Run the checker with the real rules file and the real bleep list."""
    return post_text.check_text(text(platform, caption, title), original_title, None, names,
                                str(post_text.RULES_FILE.parent / "profanity.yaml"))


def test_a_normal_caption_passes_on_every_platform():
    """Title, caption, credit and two hashtags: no errors and no warnings anywhere."""
    for platform in ("tiktok", "instagram", "facebook"):
        assert problems(platform) == {"errors": [], "warnings": []}, platform
    youtube = problems("youtube", GOOD + " #Shorts", "Some Streamer cannot believe the score 😭")
    assert youtube == {"errors": [], "warnings": []}


def test_each_hard_rule_is_an_error():
    """One deliberately bad text per rule; each gives an error that says what is wrong."""
    too_long = GOOD + " " + "x" * 2300
    assert "2200" in problems("tiktok", too_long)["errors"][0]
    assert problems("youtube", too_long + " #Shorts", "A title")["errors"] == []        # YouTube allows 5,000
    six_tags = GOOD + " #a1 #b2 #c3 #d4"
    assert "6 hashtags; Tiktok allows 5" in problems("tiktok", six_tags)["errors"][0]
    assert problems("youtube", six_tags, "Some Streamer title")["errors"] == []          # 15 allowed there
    assert "rejects the character <" in problems("youtube", GOOD, "Some Streamer <3 this")["errors"][0]
    assert "101 characters" in problems("youtube", GOOD, "Some Streamer " + "y" * 87)["errors"][0]
    assert "title is empty" in " ".join(problems("youtube", GOOD, "  ")["errors"])
    no_credit = "Some Streamer cannot believe the score\n\n#twitch"
    assert "credit is missing" in problems("tiktok", no_credit)["errors"][0]
    assert "caption is empty" in " ".join(problems("instagram", "  ")["errors"])
    swearing = GOOD.replace("he was not ready", "he was not fucking ready")
    assert "spelled out" in problems("tiktok", swearing)["errors"][0]
    starred = GOOD.replace("he was not ready", "he was not f***ing ready")
    assert problems("tiktok", starred)["errors"] == []                                   # a masked word is fine


def test_warnings_do_not_block():
    """No hashtags, a repeated hashtag, a title that will be cut, no streamer name, all capitals: notes only."""
    bare = f"Some Streamer wins\n\n🎥 Clip: {CREDIT} — follow them at https://{CREDIT}"
    assert problems("tiktok", bare) == {"errors": [], "warnings": ["No hashtags."]}
    assert "repeated" in " ".join(problems("tiktok", GOOD + " #twitch")["warnings"])
    long_title = "Some Streamer " + "word " * 30
    cut = problems("youtube", GOOD, long_title[:97] + "...", original_title=long_title)
    assert cut["errors"] == [] and "will be cut" in cut["warnings"][0]
    assert "does not name the streamer" in " ".join(problems("tiktok", GOOD.replace("Some Streamer", "He"))["warnings"])
    shouting = GOOD.replace("Some Streamer cannot believe the score", "SOME STREAMER CANNOT BELIEVE IT")
    assert "all capitals" in " ".join(problems("tiktok", shouting)["warnings"])
    seven = GOOD + " #a1 #b2 #c3 #d4 #e5"
    notes = problems("youtube", seven, "Some Streamer title")
    assert notes["errors"] == [] and "7 hashtags; 5 or fewer is recommended" in notes["warnings"][0]


def test_a_missing_swear_word_list_is_said_not_hidden(tmp_path, monkeypatch):
    """If the bleep list cannot be read, the result says the check did not run (it is found from any folder)."""
    result = post_text.check_text(text("tiktok"), "", None, ("somestreamer",), str(tmp_path / "no_list.yaml"))
    assert "not checked for swear words" in " ".join(result["warnings"])
    # Regression: run from another working folder, the project's own list is still found by its relative name.
    monkeypatch.chdir(tmp_path)
    swearing = GOOD.replace("he was not ready", "he was not fucking ready")
    result = post_text.check_text(text("tiktok", swearing), "", None, ("somestreamer",), "config/profanity.yaml")
    assert "spelled out" in " ".join(result["errors"])


def test_unknown_platform_gets_the_strict_defaults_and_a_missing_rules_file_stops_everything(tmp_path):
    """A platform without rules is held to the strict defaults; no rules file = an error, never 'fine'."""
    assert post_text.rules_for("newplatform", {})["max_hashtags"] == 5
    with pytest.raises(ValueError):
        post_text.load_rules(tmp_path / "missing.yaml")


def test_real_clip_text_is_built_as_each_platform_receives_it(clip_portal):
    """The report shows the title for YouTube (+ #Shorts), the same caption elsewhere, and the credit in both."""
    client, root, video_id = clip_portal
    from src.clips.store import get_clip_for_video
    from src.storage.queries import get_video_by_id
    video = dict(get_video_by_id(video_id))
    clip = dict(get_clip_for_video(video_id))
    report = post_text.post_text_report(video, clip, channel_config(), ["tiktok", "youtube"])
    by_platform = {entry["platform"]: entry for entry in report}
    assert by_platform["tiktok"]["title"] == "" and by_platform["youtube"]["title"] == video["story_title"]
    assert "#shorts" in by_platform["youtube"]["hashtags"] and "#shorts" not in by_platform["tiktok"]["hashtags"]
    for entry in report:
        assert clip["credit_text"] in entry["caption"] and entry["errors"] == []
    page = client.get(f"/video/{video_id}").text
    assert "fit the rules of" in page


def test_text_that_breaks_a_platform_rule_is_not_uploaded(clip_portal):
    """A YouTube title with a rejected character is refused at the upload gate with the reason; fixing it allows it."""
    _, root, video_id = clip_portal
    from tests.test_autopilot import make_clip_ready
    make_clip_ready(video_id, root)
    assert approve_video(video_id)
    good_title = execute("SELECT story_title FROM videos WHERE id=?", (video_id,))[0]["story_title"]
    execute("UPDATE videos SET story_title=? WHERE id=?", (good_title + " <3", video_id))
    assert scheduler.claim_delivery(video_id, "youtube") is False
    assert approve_video(video_id)
    assert scheduler.claim_delivery(video_id, "youtube") is False
    reason = scheduler.delivery_block_reason(video_id, "youtube")
    assert "breaks a platform rule" in reason and "<" in reason and "clip's page" in reason
    assert execute("SELECT COUNT(*) AS count FROM publishing_deliveries")[0]["count"] == 0
    execute("UPDATE videos SET story_title=? WHERE id=?", (good_title, video_id))
    assert not scheduler.claim_delivery(video_id, "youtube")
    assert approve_video(video_id)
    assert scheduler.claim_delivery(video_id, "youtube") is True


# ---------------------------------------------------------------------------
# Posting times (suggestions only)
# ---------------------------------------------------------------------------

CHICAGO = ZoneInfo("America/Chicago")


def test_slots_follow_the_channels_local_time():
    """A Saturday 19:40 post is 'weekend 18:00-21:00'; a Tuesday 02:10 post is 'weekdays 00:00-03:00'."""
    assert posting_times.slot_of(datetime(2026, 11, 28, 19, 40, tzinfo=CHICAGO)) == ("weekend", "18:00-21:00")
    assert posting_times.slot_of(datetime(2026, 11, 24, 2, 10, tzinfo=CHICAGO)) == ("weekdays", "00:00-03:00")
    assert posting_times.slot_of(datetime(2026, 11, 24, 23, 59, tzinfo=CHICAGO)) == ("weekdays", "21:00-24:00")


def test_hand_posted_tiktoks_without_a_real_time_are_left_out():
    """A time the app stamped when LINKING a hand-made post says nothing about when it was posted."""
    assert posting_times.time_is_known("youtube", "2026-11-21T00:07:55.413436+00:00")
    assert posting_times.time_is_known("tiktok", "2026-11-19T21:59:00+00:00")
    assert not posting_times.time_is_known("tiktok", "2026-11-21T06:15:12.630274+00:00")


def posts_at(hours_and_views, day=24):
    """Posts on one weekday at the given local hours with the given early views."""
    return [{"video_id": number, "local_time": datetime(2026, 11, day, hour, 5, tzinfo=CHICAGO), "views": views}
            for number, (hour, views) in enumerate(hours_and_views)]


def test_a_slot_needs_enough_posts_before_it_is_recommended():
    """One lucky post does not make a best time; a slot with 3+ posts and better views does."""
    settings = dict(posting_times.DEFAULTS)
    evening = [(19, 1500), (19, 1700), (20, 1600), (19, 1400)]
    noon = [(12, 500), (12, 600), (13, 450), (12, 550), (12, 520), (13, 480)]
    morning = [(7, 300), (8, 350), (7, 320), (8, 310), (7, 330)]
    lucky = [(3, 90000)]
    table = posting_times.slot_table(posts_at(evening + noon + morning + lucky), settings)
    assert table["enough_overall"] is True and table["usual_views"] == 510
    best = table["slots"][0]
    assert (best["slot"], best["posts"], best["enough"]) == ("18:00-21:00", 4, True) and best["vs_usual"] > 2.5
    lucky_slot = [slot for slot in table["slots"] if slot["slot"] == "03:00-06:00"][0]
    assert lucky_slot["enough"] is False and table["slots"][-1] == lucky_slot     # judged last, never recommended
    few = posting_times.slot_table(posts_at(evening), settings)
    assert few["enough_overall"] is False
    assert posting_times.slot_table([], settings) == {"usual_views": None, "slots": [], "enough_overall": False}


def test_report_says_not_enough_data_and_changes_no_setting(portal):
    """With a handful of posts the report recommends nothing, and the channel YAML is left exactly as it was."""
    client, root = portal
    yaml_before = (root / "channels" / "variety.yaml").read_text()
    posted = datetime(2026, 11, 24, 18, 0, tzinfo=timezone.utc)
    for number in range(4):
        video_id = draft(root, title=f"Story {number}")
        when = (posted + timedelta(days=number)).isoformat(timespec="seconds")
        execute("UPDATE videos SET status='posted', posted_at=? WHERE id=?", (when, video_id))
        execute("INSERT INTO platform_posts (video_id, platform, post_id, confirmed_at) VALUES (?, 'instagram', ?, ?)",
                (video_id, f"ig-{number}", when))
        execute("INSERT INTO metrics (video_id, platform, views, collected_at) VALUES (?, 'instagram', ?, ?)",
                (video_id, 100 * (number + 1), (posted + timedelta(days=number, hours=40)).isoformat(timespec="seconds")))
    from src.dashboard.settings import channel_config as load_config
    report = posting_times.suggest("variety", load_config("variety"))
    instagram = [entry for entry in report["platforms"] if entry["platform"] == "instagram"][0]
    assert instagram["measured"] == 4 and instagram["suggestions"] == [] and "Not enough posts" in instagram["message"]
    assert "Suggestions only" in posting_times.report_text(report)
    page = client.get("/analytics").text
    assert "Best posting times so far" in page and "nothing changes your schedule" in page
    assert (root / "channels" / "variety.yaml").read_text() == yaml_before
