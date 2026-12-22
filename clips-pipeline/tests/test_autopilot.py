# =============================================================
# tests/test_autopilot.py — Phase 10.4: shadow mode and autopilot
#
# Thresholds, the bar for "on" (checked in code), the veto window, spot-check
# sampling, the kill switch, every hard rule, and a clip with no permission
# never being posted. No paid calls: the judge's AI client is a fake.
# =============================================================

import json
from datetime import datetime, timedelta, timezone

import pytest

from src.clips import autopilot, reviews
from tests.test_clips import clip_portal, channel_config  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)
from tests.test_judge import FakeLLM

SETTINGS = dict(autopilot.DEFAULTS)


def ready_config(**autopilot_options):
    """A clips channel config whose test clip passes every hard rule; autopilot options as given."""
    config = channel_config()
    config["credit"] = {"enabled": True}
    config["models"]["clip_judge"] = "claude-haiku-4-5"
    config["autopilot"] = {"mode": "on", "bar_min_days": 14, "bar_min_clips": 3, "bar_min_precision": 0.9,
                           "examples": 2, **autopilot_options}
    return config


CLEAR_SAFETY = {"status": "clear", "problems": [], "checks": [
    {"name": "hate_speech", "status": "clear", "detail": "", "evidence": []},
    {"name": "personal_info", "status": "clear", "detail": "", "evidence": []},
    {"name": "music", "status": "clear", "detail": "", "evidence": []},
    {"name": "nsfw", "status": "clear", "detail": "", "evidence": []}]}


def make_clip_ready(video_id, root):
    """Give the test clip a video file, a passed quality gate, a clean safety check and recorded value added."""
    path = root / "output" / "videos" / "twitch_clips" / f"clip{video_id}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    decision = {"output": {"value_added": ["context line on screen", "word-by-word captions"]},
                "framing": {"check_passed": True, "needs_review": []}, "safety": CLEAR_SAFETY}
    execute("UPDATE videos SET video_path=? WHERE id=?", (str(path), video_id))
    execute("UPDATE clips SET quality_json=?, decision_json=?, platform='twitch' WHERE video_id=?",
            (json.dumps({"passed": True, "warnings": []}), json.dumps(decision), video_id))


def save_config(root, config):
    """Write the channel YAML the dashboard and scheduler read."""
    import yaml
    with open(root / "channels" / "twitch_clips.yaml", "w", encoding="utf-8") as file:
        yaml.safe_dump(config, file)


def test_thresholds_decide_approve_queue_discard_and_spot_checks():
    """Low → discard; middle → queue; high → approve, unless a hard rule fails, a spot check or the daily need is met."""
    assert autopilot.choose_action(None, [], SETTINGS, 0, False)[0] == "queue"
    assert autopilot.choose_action(0.1, [], SETTINGS, 0, False)[0] == "discard"
    assert autopilot.choose_action(0.5, [], SETTINGS, 0, False)[0] == "queue"
    assert autopilot.choose_action(0.9, ["no permission"], SETTINGS, 0, False) == ("queue", "hard rule: no permission")
    assert autopilot.choose_action(0.9, [], SETTINGS, 0, True)[0] == "spot_check"
    assert autopilot.choose_action(0.9, [], SETTINGS, 5, False)[0] == "queue"
    assert autopilot.choose_action(0.9, [], SETTINGS, 4, False)[0] == "approve"
    with pytest.raises(ValueError):
        autopilot.autopilot_settings({"autopilot": {"mode": "always"}})
    with pytest.raises(ValueError):
        autopilot.autopilot_settings({"autopilot": {"approve_threshold": 0.3, "discard_threshold": 0.5}})


def test_spot_checks_pick_about_ten_percent_repeatably():
    """The same video always gets the same answer; about 10% of videos are picked."""
    picked = 0
    for video_id in range(1, 3001):
        picked += int(autopilot.is_spot_check(video_id, 0.1))
    assert 240 <= picked <= 360
    assert autopilot.is_spot_check(77, 0.1) == autopilot.is_spot_check(77, 0.1)
    assert not autopilot.is_spot_check(77, 0.0)


def add_shadow_history(video_ids, probability, owner_decision, days_ago):
    """Save shadow judgements made `days_ago` days ago and the owner's later decisions."""
    judged = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")
    for video_id in video_ids:
        action = "approve" if probability >= 0.8 else "queue"
        execute("""INSERT INTO autopilot_actions (video_id, channel, mode, action, probability, created_at)
            VALUES (?, 'twitch_clips', 'shadow', ?, ?, ?)""", (video_id, action, probability, judged))
        reasons = [] if owner_decision != "rejected" else ["boring"]
        reviews.record_decision(video_id, owner_decision, reasons)


def more_videos(root, count):
    """Save `count` extra clip videos and return their IDs."""
    from src.storage.queries import save_video
    ids = []
    for number in range(count):
        ids.append(save_video("twitch_clips", f"Extra clip number {number}", "u",
                              str(root / "output/twitch_clips/clip.md"), 0))
    return ids


def test_on_is_refused_until_shadow_mode_meets_the_bar(clip_portal):
    """mode: on runs as shadow until 14 days, enough reviewed clips and 90% precision (checked in code)."""
    _, root, _ = clip_portal
    config = ready_config()
    mode, why = autopilot.effective_mode("twitch_clips", config)
    assert mode == "shadow" and "bar is not met" in why
    ids = more_videos(root, 4)
    add_shadow_history(ids[:3], 0.9, "approved", days_ago=3)
    assert autopilot.effective_mode("twitch_clips", config)[0] == "shadow"   # too few days
    execute("UPDATE autopilot_actions SET created_at=?",
            ((datetime.now(timezone.utc) - timedelta(days=15)).isoformat(timespec="seconds"),))
    bar = autopilot.bar_status("twitch_clips", config)
    assert bar["met"] and bar["precision"] == 1.0 and bar["clips"] == 3
    assert autopilot.effective_mode("twitch_clips", config) == ("on", "the bar is met")
    add_shadow_history([ids[3]], 0.95, "rejected", days_ago=0)
    assert autopilot.bar_status("twitch_clips", config)["precision"] == 0.75   # 3 of 4 would-be approvals
    assert autopilot.effective_mode("twitch_clips", config)[0] == "shadow"


def judged_earlier():
    """Move every autopilot judgement one minute back (so an edit made now is clearly after it)."""
    earlier = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    execute("UPDATE autopilot_actions SET created_at=?", (earlier,))


def test_owner_decisions_made_before_the_judge_looked_do_not_count(clip_portal):
    """Only clips the owner reviewed AFTER the shadow judgement count towards the bar (a fair test)."""
    _, root, _ = clip_portal
    ids = more_videos(root, 2)
    for video_id in ids:
        reviews.record_decision(video_id, "approved", [])
    later = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(timespec="seconds")
    for video_id in ids:
        execute("""INSERT INTO autopilot_actions (video_id, channel, mode, action, probability, created_at)
            VALUES (?, 'twitch_clips', 'shadow', 'approve', 0.9, ?)""", (video_id, later))
    assert autopilot.shadow_pairs("twitch_clips") == []


def test_veto_window_blocks_posting_and_the_owner_can_cancel(clip_portal):
    """An auto-approved clip cannot be posted for veto_hours; cancelling sends it back to the review queue."""
    from src.publishing.scheduler import claim_delivery, delivery_block_reason
    client, root, video_id = clip_portal
    config = ready_config()
    save_config(root, config)
    make_clip_ready(video_id, root)
    action = autopilot.apply_action(video_id, "twitch_clips", "on", "approve", 0.92, "judge 0.92", SETTINGS)
    assert action["veto_until"] and execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "approved"
    assert "veto window" in autopilot.posting_block_reason(video_id, config)
    assert claim_delivery(video_id, "tiktok") is False
    assert "veto window" in delivery_block_reason(video_id, "tiktok")
    page = client.get("/acceptance?channel=twitch_clips").text
    assert "Cancel" in page and "posts after" in page
    client.post(f"/autopilot/twitch_clips/cancel/{video_id}", data={"form_token": token(client)})
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"
    assert autopilot.posting_block_reason(video_id, config) == ""   # no live auto-approval any more


def test_after_the_veto_window_hard_rules_are_checked_again(clip_portal):
    """When the window has passed, a failing hard rule still blocks posting and is counted as a violation."""
    _, root, video_id = clip_portal
    config = ready_config()
    make_clip_ready(video_id, root)
    autopilot.apply_action(video_id, "twitch_clips", "on", "approve", 0.92, "judge 0.92", SETTINGS)
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    execute("UPDATE autopilot_actions SET veto_until=?", (past,))
    assert autopilot.posting_block_reason(video_id, config) == ""
    execute("UPDATE clips SET credit_text='' WHERE video_id=?", (video_id,))
    assert "does not credit" in autopilot.posting_block_reason(video_id, config)


def test_a_failed_hard_rule_is_saved_while_the_scheduler_holds_the_database(clip_portal, monkeypatch):
    """The scheduler's own transaction saves the violation, so posting is refused at once and nothing locks up."""
    import sqlite3
    from src.publishing.scheduler import claim_delivery
    _, root, video_id = clip_portal
    config = ready_config()
    save_config(root, config)
    make_clip_ready(video_id, root)
    autopilot.apply_action(video_id, "twitch_clips", "on", "approve", 0.92, "judge 0.92", SETTINGS)
    execute("UPDATE autopilot_actions SET veto_until='2020-01-01T00:00:00+00:00'")
    execute("UPDATE clips SET credit_text='' WHERE video_id=?", (video_id,))
    # Wait half a second for a lock instead of 30, so a mistake fails quickly.
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda path, **options: real_connect(path, timeout=0.5))
    assert claim_delivery(video_id, "tiktok") is False
    assert autopilot.bar_status("twitch_clips", config)["violations"] == 1


def test_an_approval_is_never_saved_without_its_cancel_window(clip_portal, monkeypatch):
    """If saving the window fails, the approval is undone too, so the clip cannot be posted early."""
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    execute("""CREATE TRIGGER broken_window BEFORE INSERT ON autopilot_actions
        BEGIN SELECT RAISE(ABORT, 'disk full'); END""")
    with pytest.raises(Exception, match="disk full"):
        autopilot.apply_action(video_id, "twitch_clips", "on", "approve", 0.92, "judge 0.92", SETTINGS)
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"


@pytest.mark.parametrize("status", ["rejected", "drafted"])
@pytest.mark.parametrize("action", ["approve", "discard"])
def test_autopilot_never_changes_a_clip_the_owner_rejected(clip_portal, status, action):
    """A rejected clip stays as it is, even after a re-cut put it back in the queue ("drafted")."""
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    reviews.record_decision(video_id, "rejected", ["boring"])
    execute("UPDATE videos SET status=? WHERE id=?", (status, video_id))
    result = autopilot.apply_action(video_id, "twitch_clips", "on", action, 0.92, "judge", SETTINGS)
    assert result["action"] == "queue" and "you rejected" in result["reason"]
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == status
    assert autopilot.latest_approval(video_id) is None


def test_every_hard_rule_is_checked(clip_portal):
    """Permission, post credit, value added, quality gate, AI label, TikTok drafts-only, similar clips."""
    import src.publishing.scheduler as scheduler
    _, root, video_id = clip_portal
    config = ready_config()
    make_clip_ready(video_id, root)
    assert autopilot.hard_rule_failures(video_id, config) == []
    no_permission = ready_config()
    no_permission["streamers"] = [{"username": "someoneelse", "permission_note": "Said yes on Discord", "permission_date": "2026-11-01"}]
    assert "no streamer permission" in autopilot.hard_rule_failures(video_id, no_permission)[0]
    config["credit"]["enabled"] = False
    assert autopilot.hard_rule_failures(video_id, config) == []
    config["credit"]["enabled"] = True
    original_caption = scheduler.clip_caption
    scheduler.clip_caption = lambda video, config: "A caption that forgot the streamer"
    try:
        assert any("does not credit" in item for item in autopilot.hard_rule_failures(video_id, config))
    finally:
        scheduler.clip_caption = original_caption
    execute("UPDATE clips SET decision_json='{}', hook_title='', pick_reason='' WHERE video_id=?", (video_id,))
    assert any("value_added" in item for item in autopilot.hard_rule_failures(video_id, config))
    execute("UPDATE clips SET hook_title='Chat was NOT ready' WHERE video_id=?", (video_id,))
    make_clip_ready(video_id, root)
    execute("UPDATE clips SET quality_json=? WHERE video_id=?",
            (json.dumps({"passed": True, "warnings": ["Needs review: face covered"]}), video_id))
    assert any("quality gate" in item for item in autopilot.hard_rule_failures(video_id, config))
    make_clip_ready(video_id, root)
    execute("UPDATE clips SET metadata_json=? WHERE video_id=?", (json.dumps({"uses_ai_media": True}), video_id))
    assert any("AI-content label" in item for item in autopilot.hard_rule_failures(video_id, config))
    execute("UPDATE clips SET metadata_json='{}' WHERE video_id=?", (video_id,))
    original = scheduler.TIKTOK_DELIVERY_MODE
    scheduler.TIKTOK_DELIVERY_MODE = "direct"
    try:
        assert any("upload-to-drafts" in item for item in autopilot.hard_rule_failures(video_id, config))
    finally:
        scheduler.TIKTOK_DELIVERY_MODE = original
    from src.storage.queries import save_video
    other = save_video("twitch_clips", "Chat was NOT ready at all", "u", str(root / "output/twitch_clips/clip.md"), 0)
    execute("UPDATE videos SET status='approved', approved_at='2026-11-27T10:00:00' WHERE id=?", (other,))
    assert any("too similar" in item for item in autopilot.hard_rule_failures(video_id, config))


def test_autopilot_refuses_to_post_a_clip_with_no_permission(clip_portal):
    """A confident judge cannot approve a clip whose streamer has no permission on file; posting is refused too."""
    from src.publishing.scheduler import claim_delivery
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    config = ready_config()
    config["streamers"] = [{"username": "someoneelse", "permission_note": "Said yes on Discord", "permission_date": "2026-11-01"}]
    failures = autopilot.hard_rule_failures(video_id, config)
    action, why = autopilot.choose_action(0.99, failures, SETTINGS, 0, False)
    assert action == "queue" and "permission" in why
    save_config(root, config)
    execute("UPDATE videos SET status='approved' WHERE id=?", (video_id,))
    from src.clips.settings import StreamerNotApproved
    with pytest.raises(StreamerNotApproved):
        claim_delivery(video_id, "tiktok")
    assert execute("SELECT COUNT(*) AS n FROM publishing_deliveries")[0]["n"] == 0


def test_kill_switch_falls_back_to_shadow_below_85_percent(clip_portal):
    """30 spot checks with 24 accepted (80%) trip the kill switch; the banner explains it; clearing it works."""
    client, root, _ = clip_portal
    config = ready_config()
    ids = more_videos(root, 30)
    judged = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    for number, video_id in enumerate(ids):
        execute("""INSERT INTO autopilot_actions (video_id, channel, mode, action, probability, created_at)
            VALUES (?, 'twitch_clips', 'on', 'spot_check', 0.9, ?)""", (video_id, judged))
        reviews.record_decision(video_id, "approved" if number < 26 else "rejected", [] if number < 26 else ["boring"])
    assert autopilot.kill_switch("twitch_clips", config)["tripped"] is False   # 26/30 = 87%
    reviews.record_decision(ids[0], "rejected", ["bad_end"])
    reviews.record_decision(ids[1], "rejected", ["bad_end"])
    result = autopilot.kill_switch("twitch_clips", config)
    assert result["tripped"] and result["accepted"] == 24
    mode, why = autopilot.effective_mode("twitch_clips", config)
    assert mode == "shadow" and "Kill switch" in why
    assert "Autopilot is back in shadow mode" in client.get("/").text
    client.post("/autopilot/twitch_clips/clear-kill-switch", data={"form_token": token(client)})
    assert autopilot.forced_shadow("twitch_clips") == ""


def test_shadow_mode_judges_but_changes_nothing(clip_portal, monkeypatch):
    """In shadow mode the judge's would-be action is recorded; the clip stays in the owner's queue."""
    from src.clips import judge
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    config = ready_config(mode="shadow")
    fake = FakeLLM('{"approve_probability": 0.93, "reasons": [], "explanation": "great roast"}')
    summary = autopilot.run_autopilot("twitch_clips", config, fake)
    assert summary["mode"] == "shadow" and summary["judged"] == 1 and summary["actions"] == {"approve": 1}
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"
    assert autopilot.clips_to_judge("twitch_clips") == []          # judged once...
    judged_earlier()
    reviews.record_decision(video_id, "approved", [])
    comparison = autopilot.agreement_summary("twitch_clips")
    assert comparison["agreement"] == 1.0 and comparison["would_approve"] == 1
    assert judge.latest_judgement(video_id)["mode"] == "shadow"
    execute("UPDATE videos SET status='drafted' WHERE id=?", (video_id,))
    reviews.record_edit(video_id, "hook", "old", "new")
    assert autopilot.clips_to_judge("twitch_clips") == [video_id]  # ...and again after an edit


def test_a_bad_judge_answer_never_approves_and_low_scores_are_discarded_only_when_on(clip_portal, monkeypatch):
    """No usable answer → owner's queue; in 'on', a low score is discarded but the owner can still approve it."""
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    config = ready_config()
    monkeypatch.setattr(autopilot, "effective_mode", lambda channel, config: ("on", "test"))
    monkeypatch.setattr(autopilot, "kill_switch", lambda channel, config: {"tripped": False})
    summary = autopilot.run_autopilot("twitch_clips", config, FakeLLM("I think it's great!"))
    assert summary["actions"] == {"queue": 1}
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"
    judged_earlier()
    reviews.record_edit(video_id, "hook", "a", "b")
    summary = autopilot.run_autopilot("twitch_clips", config, FakeLLM('{"approve_probability": 0.05}'))
    assert summary["actions"] == {"discard": 1}
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "discarded"
    from src.storage.queries import approve_video
    assert approve_video(video_id)


def test_a_new_render_is_judged_again(clip_portal):
    """A clip whose video file is newer than its last judgement (re-rendered) goes back to the judge."""
    import os
    import time
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    assert autopilot.clips_to_judge("twitch_clips") == [video_id]
    autopilot.apply_action(video_id, "twitch_clips", "shadow", "queue", 0.5, "unsure", SETTINGS)
    judged_earlier()
    path = execute("SELECT video_path FROM videos WHERE id=?", (video_id,))[0]["video_path"]
    old = time.time() - 600
    os.utime(path, (old, old))
    assert autopilot.clips_to_judge("twitch_clips") == []
    os.utime(path, None)   # re-rendered just now
    assert autopilot.clips_to_judge("twitch_clips") == [video_id]


def test_the_judge_is_measured_on_its_score_even_when_a_hard_rule_blocked(clip_portal):
    """A clip scored 0.9 but queued by a hard rule still counts as the judge's 'yes' for precision."""
    _, root, _ = clip_portal
    ids = more_videos(root, 1)
    execute("""INSERT INTO autopilot_actions (video_id, channel, mode, action, probability, reason, created_at)
        VALUES (?, 'twitch_clips', 'shadow', 'queue', 0.9, 'hard rule: credit off', '2026-11-01T00:00:00+00:00')""",
            (ids[0],))
    reviews.record_decision(ids[0], "approved", [])
    assert autopilot.agreement_summary("twitch_clips", 0.8)["precision"] == 1.0
    assert autopilot.bar_status("twitch_clips", ready_config())["would_approve"] == 1


@pytest.mark.parametrize("credit", ["", "   ", "twitch.tv/anotherstreamer", "kick.com/coolstreamer"])
def test_credit_must_match_the_permitted_streamer(clip_portal, credit):
    """Reject missing and mismatched links even when the overlay is enabled."""
    _, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    execute("UPDATE clips SET credit_text=? WHERE video_id=?", (credit, video_id))
    assert any("does not credit" in reason for reason in autopilot.hard_rule_failures(video_id, ready_config()))


def test_credit_comment_and_caption_include_the_clipper(clip_portal, monkeypatch):
    """Keep both credits available to copy and block a caption that leaves out the clipper."""
    from src.publishing import scheduler
    client, root, video_id = clip_portal
    make_clip_ready(video_id, root)
    execute("UPDATE clips SET clipper='Viewer123' WHERE video_id=?", (video_id,))
    config = ready_config()
    config["credit"]["enabled"] = False
    assert autopilot.hard_rule_failures(video_id, config) == []
    page = client.get(f"/video/{video_id}").text
    comment = page.split('id="post-credit"', 1)[1].split("</textarea>", 1)[0]
    assert "https://twitch.tv/coolstreamer" in comment and "Clipped by Viewer123" in comment
    monkeypatch.setattr(scheduler, "clip_caption", lambda video, config: "🎥 Clip: twitch.tv/coolstreamer — follow them at https://twitch.tv/coolstreamer")
    assert any("clipper" in reason for reason in autopilot.hard_rule_failures(video_id, config))
