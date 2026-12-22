# =============================================================
# tests/test_overnight_tools.py — the command-line tools and glue added 2026-11-29
#
# The other test files cover the rules of each new feature. This one
# covers what a person actually types: each command runs end to end in a
# temporary folder, prints something useful, and changes only what it says.
# No model is loaded and no network is used (the local models are
# replaced by stand-ins).
# =============================================================

import json

import numpy as np
import pytest
import yaml

from src.analytics import posting_times
from src.clips import cleanup, nsfw, permissions, post_text, safety, screen_text, taste_test
from src.clips import audio_events, reviews
from src.storage import backups
from tests.test_clips import channel_config, clip_portal  # noqa: F401 (clip_portal is a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)
from tests.test_safety import WORD_LIST


@pytest.fixture
def checked_clip(clip_portal, monkeypatch):
    """The test clip with a video file and a transcript, and stand-ins for the local models."""
    client, root, video_id = clip_portal
    config = channel_config()
    config["safety"] = {"enabled": True, "word_list": WORD_LIST}
    with open(root / "channels" / "twitch_clips.yaml", "w", encoding="utf-8") as file:
        yaml.safe_dump(config, file)
    path = root / "output" / "videos" / "twitch_clips" / f"clip{video_id}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    words = [{"word": "what", "start": 0.2, "end": 0.4}, {"word": "a", "start": 0.5, "end": 0.6},
             {"word": "play", "start": 0.7, "end": 1.0}]
    path.with_suffix(".transcript.json").write_text(json.dumps({"text": "what a play", "words": words}))
    path.with_suffix(".qa.json").write_text(json.dumps({"qa": {"score": 95}}))
    execute("UPDATE videos SET video_path=? WHERE id=?", (str(path), video_id))
    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    monkeypatch.setattr(safety, "sample_frames", lambda video, start, end, every: [(0.0, frame), (3.0, frame)])
    monkeypatch.setattr(screen_text, "read_frame_text", lambda picture: ["Welcome to the stream"])
    monkeypatch.setattr(nsfw, "score_frame", lambda picture: 0.03)
    monkeypatch.setattr(audio_events, "read_audio", lambda source: [])
    monkeypatch.setattr(audio_events, "tag_audio", lambda samples: [{"music": 0.02, "speech": 0.8}] * 60)
    from src.video import clip_render
    monkeypatch.setattr(clip_render, "probe_video", lambda source: {"duration": 30.0, "width": 1080, "height": 1920})
    return client, root, video_id, path, config


def test_safety_command_checks_a_draft_and_saves_the_record(checked_clip, capsys):
    """`--video N` prints one line per check and stores the record on the clip and in its .qa.json."""
    _, root, video_id, path, config = checked_clip
    assert safety.waiting_video_ids("twitch_clips") == [video_id]
    safety.main(["--channel", "twitch_clips", "--video", str(video_id)])
    printed = capsys.readouterr().out
    assert f"Video {video_id}: CLEAR" in printed and "hate_speech" in printed and "0 need your review" in printed
    from src.clips.store import get_clip_for_video
    record = safety.saved_record(dict(get_clip_for_video(video_id)))
    assert record["status"] == "clear" and len(record["checks"]) == 4
    assert json.loads(path.with_suffix(".qa.json").read_text())["safety"]["status"] == "clear"
    # Checked drafts are skipped by --waiting unless --again is given.
    assert safety.waiting_video_ids("twitch_clips") == []
    assert safety.waiting_video_ids("twitch_clips", only_unchecked=False) == [video_id]


def test_safety_command_flags_a_bad_draft_and_its_page_says_why(checked_clip, capsys, monkeypatch):
    """A draft whose frames show a phone number is flagged; the note appears on its review page."""
    client, root, video_id, path, config = checked_clip
    monkeypatch.setattr(screen_text, "read_frame_text", lambda picture: ["text me at 555-123-4567"])
    safety.main(["--channel", "twitch_clips", "--waiting"])
    printed = capsys.readouterr().out
    assert f"Video {video_id}: REVIEW" in printed and "1 need your review" in printed
    quality = json.loads(execute("SELECT quality_json FROM clips WHERE video_id=?", (video_id,))[0]["quality_json"])
    assert quality["safety"] == "review"
    assert quality["warnings"] == ["Needs review: Safety (personal information on screen): Readable on screen: phone."]
    assert "Readable on screen: phone." in client.get(f"/video/{video_id}").text
    # Re-checking after the problem is gone replaces the note instead of adding to it.
    monkeypatch.setattr(screen_text, "read_frame_text", lambda picture: [])
    safety.main(["--channel", "twitch_clips", "--waiting", "--again"])
    quality = json.loads(execute("SELECT quality_json FROM clips WHERE video_id=?", (video_id,))[0]["quality_json"])
    assert quality["warnings"] == [] and quality["safety"] == "clear"


def test_safety_command_needs_a_target_and_skips_videos_without_a_file(clip_portal, capsys):
    """No --video/--waiting is an error; a clip with no video file is skipped, not crashed on."""
    _, root, video_id = clip_portal
    with pytest.raises(SystemExit):
        safety.main(["--channel", "twitch_clips"])
    assert safety.check_existing_clip(video_id, channel_config()) is None
    assert safety.check_existing_clip(99999, channel_config()) is None
    assert safety.clip_words(str(root / "nothing.mp4")) == []


def test_taste_test_commands_freeze_once_and_run(clip_portal, tmp_path, monkeypatch, capsys):
    """freeze locks the decisions (and refuses to overwrite); run without judge answers cannot pass."""
    _, root, video_id = clip_portal
    monkeypatch.setattr(taste_test, "FROZEN_FILE", tmp_path / "taste" / "frozen_set.json")
    monkeypatch.setattr(taste_test, "LAST_RESULT_FILE", tmp_path / "taste" / "last_result.json")
    assert taste_test.main(["run"]) == 2 and "No frozen set yet" in capsys.readouterr().out
    assert taste_test.main(["freeze"]) == 2 and "no review decisions" in capsys.readouterr().out.lower()
    reviews.record_decision(video_id, "approved", [])
    assert taste_test.main(["freeze", "--share", "1.0"]) == 0
    frozen = json.loads((tmp_path / "taste" / "frozen_set.json").read_text())
    assert frozen["sample"] is False and [entry["video_id"] for entry in frozen["decisions"]] == [video_id]
    assert taste_test.main(["freeze"]) == 2 and "locked on purpose" in capsys.readouterr().out
    assert taste_test.main(["run"]) == 2                     # no saved test answer for the clip yet
    assert not (tmp_path / "taste" / "last_result.json").exists()
    assert taste_test.main(["freeze", "--force", "--share", "1.0"]) == 0


def test_cleanup_command_previews_without_changing_anything(tmp_path, monkeypatch, capsys):
    """Without --apply the command only reports; the files are still there afterwards."""
    monkeypatch.setattr(cleanup, "ROOT", tmp_path)
    monkeypatch.setattr(cleanup, "tracked_video_paths", lambda root=None: set())
    orphan = tmp_path / "cache" / "clips" / "excerpts" / "clip_9.audio_events.json"
    orphan.parent.mkdir(parents=True)
    orphan.write_text("[]")
    cleanup.main([])
    printed = capsys.readouterr().out
    assert "Would delete: 1 orphan cache file(s)" in printed and orphan.exists()
    cleanup.main(["--apply"])
    assert "Deleted: 1 orphan cache file(s)" in capsys.readouterr().out and not orphan.exists()


def test_permissions_command_lists_and_revokes(clip_portal, capsys):
    """The table prints one line per streamer; revoke edits the channel file and the table then says REVOKED."""
    _, root, _ = clip_portal
    permissions.main(["--channel", "twitch_clips"])
    printed = capsys.readouterr().out
    name = channel_config()["streamers"][0]["username"]
    assert name in printed and "active" in printed and "granted" in printed
    permissions.main(["--channel", "twitch_clips", "revoke", name, "--note", "asked in a DM to stop"])
    assert "marked revoked" in capsys.readouterr().out
    assert (root / "channels" / "twitch_clips.yaml.bak").exists()
    permissions.main(["--channel", "twitch_clips"])
    assert "REVOKED" in capsys.readouterr().out
    permissions.main(["--channel", "twitch_clips", "restore", name])
    permissions.main(["--channel", "twitch_clips"])
    assert "REVOKED" not in capsys.readouterr().out.split("restored")[-1]
    with pytest.raises(SystemExit):
        permissions.main(["--channel", "twitch_clips", "revoke"])


def test_post_text_command_shows_the_text_and_counts_errors(clip_portal, capsys):
    """`--video N` prints the caption per platform; `--waiting` gives a count; a broken title is an ERROR line."""
    _, root, video_id = clip_portal
    post_text.main(["--channel", "twitch_clips", "--video", str(video_id)])
    printed = capsys.readouterr().out
    platform = channel_config()["platforms"][0]
    assert f"--- {platform} ---" in printed and "twitch.tv/coolstreamer" in printed and "0 error(s)" in printed
    # The caption builder already stars swear words and trims hashtags, so those cannot go wrong here.
    execute("UPDATE clips SET hook_title='coolstreamer says fuck this play' WHERE video_id=?", (video_id,))
    post_text.main(["--channel", "twitch_clips", "--waiting"])
    printed = capsys.readouterr().out
    assert "0 error(s)" in printed and "ERROR" not in printed
    # A clip that lost its credit is exactly what the checker is for: an ERROR line and a count.
    execute("UPDATE clips SET credit_text='' WHERE video_id=?", (video_id,))
    post_text.main(["--channel", "twitch_clips", "--waiting"])
    printed = capsys.readouterr().out
    assert f"video {video_id} {platform}: ERROR The streamer credit is missing" in printed
    assert "0 error(s)" not in printed
    with pytest.raises(SystemExit):
        post_text.main(["--channel", "twitch_clips"])


def test_posting_times_command_prints_a_report(clip_portal, capsys):
    """The command prints the channel, its time zone and, with no posts yet, 'not enough'."""
    posting_times.main(["--channel", "twitch_clips"])
    printed = capsys.readouterr().out
    assert "Posting times for twitch_clips" in printed and "Suggestions only" in printed
    assert "Not enough posts" in printed


def test_backup_listing_ignores_other_files_and_reports_age(tmp_path):
    """Only shortsengine-YYYY-MM-DD.db files count as daily backups; the newest one's age is reported."""
    (tmp_path / "shortsengine-2026-11-28.db").write_text("a")
    (tmp_path / "shortsengine-2026-11-29.db").write_text("b")
    (tmp_path / "shortsengine-before-migration.db").write_text("c")
    (tmp_path / "notes.txt").write_text("d")
    assert [item["day"] for item in backups.list_backups(tmp_path)] == ["2026-11-29", "2026-11-28"]
    newest = (tmp_path / "shortsengine-2026-11-29.db").stat().st_mtime
    assert backups.newest_backup_age_hours(tmp_path, now=newest + 7200) == pytest.approx(2.0)
    assert backups.backup_path(tmp_path, "2026-12-01").name == "shortsengine-2026-12-01.db"
