# =============================================================
# tests/test_supply_permissions.py — task 7: permissions, clip supply, duplicates
#
#   - a streamer whose permission is revoked: nothing new is fetched,
#     recorded, rendered or posted (and the YAML edit keeps every comment)
#   - the warning when the pool of approved clips is running low
#   - the same moment is never uploaded to a platform twice
# All offline, in temporary folders.
# =============================================================

import json
from datetime import date

import pytest
import yaml

from src.clips import duplicates, permissions, supply
from src.clips.settings import StreamerNotApproved, find_approved_streamer, load_clip_settings
from src.dashboard import health
from src.publishing import scheduler
from src.storage.queries import approve_video
from tests.test_clips import channel_config, clip_portal  # noqa: F401 (clip_portal is a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------

def config_with_revoked(username):
    """The test channel's config with one streamer's permission revoked."""
    config = channel_config()
    for streamer in config["streamers"]:
        if streamer["username"].lower() == username.lower():
            streamer["permission_revoked"] = True
            streamer["permission_revoked_date"] = "2026-12-01"
            streamer["permission_revoked_note"] = "Asked in a DM to stop"
    return config


def first_streamer():
    """The login of the test channel's first streamer."""
    return channel_config()["streamers"][0]["username"]


def test_a_revoked_streamer_is_switched_off_everywhere():
    """Revoked = not approved (with a message that says so) AND enabled is False for every other check."""
    name = first_streamer()
    assert find_approved_streamer(load_clip_settings(channel_config()), name).username == name
    settings = load_clip_settings(config_with_revoked(name))
    with pytest.raises(StreamerNotApproved) as refused:
        find_approved_streamer(settings, name)
    assert "took their permission back on 2026-12-01" in str(refused.value)
    revoked = [streamer for streamer in settings.streamers if streamer.username == name][0]
    assert revoked.enabled is False and revoked.permission_revoked is True
    # Every place that fetches or records loops over enabled streamers only.
    from src.clips.settings import approved_streamers_to_use
    try:
        names = [streamer.username for streamer in approved_streamers_to_use(settings)]
    except ValueError:
        names = []
    assert name not in names


def test_nothing_is_posted_for_a_revoked_streamer_even_if_already_approved(clip_portal, monkeypatch):
    """An approved clip of a streamer who later revoked is refused at the upload gate."""
    _, root, video_id = clip_portal
    from tests.test_autopilot import make_clip_ready, save_config
    make_clip_ready(video_id, root)
    assert approve_video(video_id)
    streamer = execute("SELECT streamer FROM clips WHERE video_id=?", (video_id,))[0]["streamer"]
    save_config(root, config_with_revoked(streamer))
    with pytest.raises(StreamerNotApproved):
        scheduler.claim_delivery(video_id, "youtube")
    assert execute("SELECT COUNT(*) AS count FROM publishing_deliveries")[0]["count"] == 0
    # With the permission in place the same clip can be claimed.
    save_config(root, channel_config())
    assert scheduler.claim_delivery(video_id, "youtube") is True


def test_tracker_rows_show_dates_notes_proof_and_counts(clip_portal, tmp_path):
    """One row per streamer with the grant date, note, proof file state, status and clip counts."""
    _, root, video_id = clip_portal
    streamer = execute("SELECT streamer FROM clips WHERE video_id=?", (video_id,))[0]["streamer"]
    proof = tmp_path / "proof.png"
    proof.write_bytes(b"png")
    config = config_with_revoked(streamer)
    for entry in config["streamers"]:
        if entry["username"].lower() == streamer.lower():
            entry["permission_proof"] = str(proof)
    rows = permissions.permission_rows("twitch_clips", config)
    row = [item for item in rows if item["username"].lower() == streamer.lower()][0]
    assert row["status"] == "revoked" and row["revoked_date"] == "2026-12-01"
    assert row["revoked_note"] == "Asked in a DM to stop" and row["proof_exists"] is True
    assert row["waiting"] == 1 and row["granted"] and row["note"]
    others = [item for item in rows if item["username"].lower() != streamer.lower()]
    assert all(item["status"] in ("active", "paused") for item in others)


YAML_TEXT = '''# A clips channel (comments must survive an edit)
type: clips
name: "Test clips"   # shown on the dashboard
streamers:
  - username: "first_one"              # the first streamer
    platform: "twitch"
    permission_note: "Said yes in a DM"  # how they agreed
    permission_date: "2026-11-17"       # when
    display_name: "First One"
  - username: "second_one"             # the second streamer
    platform: "kick"
    permission_note: "Said yes by email"
    permission_date: "2026-11-18"
# after the list
platforms: [youtube]
'''


def test_revoking_in_the_yaml_changes_only_that_streamer_and_keeps_comments(tmp_path):
    """revoke adds three lines to one entry (backup made); restore puts the file back exactly."""
    path = tmp_path / "test_clips.yaml"
    path.write_text(YAML_TEXT)
    message = permissions.change_revocation(path, "second_one", True, 'Said "stop" in a DM', date(2026, 12, 1))
    assert "marked revoked" in message and (tmp_path / "test_clips.yaml.bak").read_text() == YAML_TEXT
    text = path.read_text()
    assert "# the first streamer" in text and "# after the list" in text and "# how they agreed" in text
    settings = load_clip_settings(yaml.safe_load(text))
    first, second = settings.streamers
    assert first.permission_revoked is False and first.enabled is True
    assert second.permission_revoked is True and second.enabled is False
    assert second.permission_revoked_date == date(2026, 12, 1) and "stop" in second.permission_revoked_note
    # Revoking twice does not pile up lines.
    permissions.change_revocation(path, "second_one", True, "again", date(2026, 12, 2))
    assert path.read_text().count("permission_revoked: true") == 1
    permissions.change_revocation(path, "second_one", False)
    assert path.read_text() == YAML_TEXT
    with pytest.raises(ValueError):
        permissions.change_revocation(path, "nobody", True)


def test_the_last_streamer_in_the_file_can_be_revoked_too(tmp_path):
    """The entry at the very end of the list (followed by other sections) is found and changed correctly."""
    path = tmp_path / "test_clips.yaml"
    path.write_text(YAML_TEXT)
    permissions.change_revocation(path, "first_one", True, "", date(2026, 12, 1))
    settings = load_clip_settings(yaml.safe_load(path.read_text()))
    assert settings.streamers[0].permission_revoked and not settings.streamers[1].permission_revoked
    assert yaml.safe_load(path.read_text())["platforms"] == ["youtube"]


# ---------------------------------------------------------------------------
# Clip supply
# ---------------------------------------------------------------------------

def supply_config(recording=True):
    """The test channel posting 5 a day, warning below 2 days."""
    config = channel_config()
    config["supply"] = {"posts_per_day": 5, "warn_below_days": 2}
    config.setdefault("live_recording", {})["enabled"] = recording
    return config


def test_supply_levels():
    """Enough approved = ok; few approved but many drafts = review some; both low = the pipeline is short."""
    enough = supply.supply_status("twitch_clips", supply_config(), {"ready": 12, "waiting": 0, "posted_last_7_days": 30})
    assert enough["status"] == "ok" and enough["days_ready"] == 2.4
    review = supply.supply_status("twitch_clips", supply_config(), {"ready": 1, "waiting": 53, "posted_last_7_days": 5})
    assert review["status"] == "warn" and "review some" in review["detail"] and "0.2 days" in review["summary"]
    dry = supply.supply_status("twitch_clips", supply_config(), {"ready": 1, "waiting": 3, "posted_last_7_days": 5})
    assert dry["status"] == "bad" and "nearly empty" in dry["detail"] and "streamers have been live" in dry["detail"]
    off = supply.supply_status("twitch_clips", supply_config(recording=False),
                               {"ready": 0, "waiting": 2, "posted_last_7_days": 0})
    assert off["status"] == "bad" and "Live recording is switched off" in off["detail"]


def test_pool_counts_come_from_the_database(clip_portal):
    """One draft = one waiting; after approval it is one ready."""
    _, root, video_id = clip_portal
    assert supply.pool_counts("twitch_clips") == {"ready": 0, "waiting": 1, "posted_last_7_days": 0}
    from tests.test_autopilot import make_clip_ready
    make_clip_ready(video_id, root)
    assert approve_video(video_id)
    assert supply.pool_counts("twitch_clips") == {"ready": 1, "waiting": 0, "posted_last_7_days": 0}


# ---------------------------------------------------------------------------
# Duplicates: the same moment is never posted twice
# ---------------------------------------------------------------------------

def test_time_overlap_and_phrase_maths():
    """Overlap is measured against the shorter clip; phrases are runs of three words."""
    assert duplicates.overlap_share((10, 40), (30, 70)) == pytest.approx(1 / 3)
    assert duplicates.overlap_share((10, 40), (15, 35)) == 1.0
    assert duplicates.overlap_share((10, 40), (40, 70)) == 0.0
    assert duplicates.phrases_in("I hate fat people, bro!") == {"i hate fat", "hate fat people", "fat people bro"}
    long_text = duplicates.phrases_in("one two three four five six seven eight nine ten eleven twelve")
    assert duplicates.words_share(long_text, long_text) == 1.0
    assert duplicates.words_share({"a b c"}, {"a b c"}) == 0.0          # too short to judge by words


def clip_row(recording, start, end, source_id="", video_path=None):
    """A minimal clip row and video row for the same-moment check."""
    clip = {"recording_id": recording, "signals_json": json.dumps({"start": start, "end": end}),
            "source_clip_id": source_id, "external_id": ""}
    return {"video_path": video_path, "id": 1, "channel": "twitch_clips", "story_title": "t"}, clip


def write_transcript(path, text):
    """Save a transcript file next to a (possibly missing) video file."""
    words = [{"word": word, "start": index * 0.4, "end": index * 0.4 + 0.3} for index, word in enumerate(text.split())]
    path.with_suffix(".transcript.json").write_text(json.dumps({"text": text, "words": words}))


def test_same_moment_rules(tmp_path):
    """Same recording + overlapping time, or mostly the same words, or the same source clip = the same moment."""
    video, clip = clip_row(89, 1396, 1433)
    other_video, other_clip = clip_row(89, 1400, 1440)
    assert "same recording" in duplicates.same_moment(video, clip, other_video, other_clip)
    apart_video, apart_clip = clip_row(89, 1226, 1263)
    assert duplicates.same_moment(video, clip, apart_video, apart_clip) == ""
    elsewhere_video, elsewhere_clip = clip_row(90, 1396, 1433)        # same seconds, another recording
    assert duplicates.same_moment(video, clip, elsewhere_video, elsewhere_clip) == ""
    # The same words in two different recordings (the overlap between two recorded pieces).
    said = "bro you cannot be serious right now that pizza was the worst thing I have ever tasted in my life"
    first, second = tmp_path / "a.mp4", tmp_path / "b.mp4"
    write_transcript(first, said)
    write_transcript(second, "okay " + said + " for real")
    video, clip = clip_row(89, 100, 130, video_path=str(first))
    other_video, other_clip = clip_row(90, 5, 35, video_path=str(second))
    assert "same words" in duplicates.same_moment(video, clip, other_video, other_clip)
    write_transcript(second, "a completely different conversation about cars and basketball and what to eat tonight okay")
    assert duplicates.same_moment(video, clip, other_video, other_clip) == ""
    # Two downloads of the same Twitch clip.
    video, clip = clip_row(None, 0, 0, source_id="FunnyClipSlug")
    other_video, other_clip = clip_row(None, 0, 0, source_id="FunnyClipSlug")
    assert duplicates.same_moment(video, clip, other_video, other_clip) == "the same source clip"


def second_clip_video(root, first_video_id, start, end, title="Second cut of the moment"):
    """Copy the test clip into a second video of the same recording with its own moment range."""
    clip = dict(execute("SELECT * FROM clips WHERE video_id=?", (first_video_id,))[0])
    video = dict(execute("SELECT * FROM videos WHERE id=?", (first_video_id,))[0])
    execute("""INSERT INTO videos (channel, story_title, story_url, script_path, status, created_at)
        VALUES (?, ?, ?, ?, 'drafted', ?)""", (video["channel"], title, video["story_url"], video["script_path"],
                                               video["created_at"]))
    new_video = execute("SELECT MAX(id) AS id FROM videos")[0]["id"]
    columns = [name for name in clip if name not in ("id", "video_id", "source_clip_id", "external_id", "signals_json")]
    marks = ",".join("?" for _ in columns)
    execute(f"""INSERT INTO clips ({",".join(columns)}, video_id, source_clip_id, external_id, signals_json)
        VALUES ({marks}, ?, ?, ?, ?)""", [clip[name] for name in columns] + [
            new_video, f"copy-{new_video}", f"copy-{new_video}", json.dumps({"start": start, "end": end})])
    return new_video


def test_the_same_moment_is_not_uploaded_twice(clip_portal):
    """Video A is sent to YouTube; video B of the same moment is refused there, but may go to another platform."""
    client, root, first = clip_portal
    from tests.test_autopilot import make_clip_ready
    execute("""INSERT INTO recordings (id, channel, platform, streamer, fingerprint, file_path, duration, created_at)
        VALUES (89, 'twitch_clips', 'twitch', 'someone', 'fingerprint-89', 'chunk.ts', 1800, '2026-11-28')""")
    execute("UPDATE clips SET recording_id=89, signals_json=? WHERE video_id=?",
            (json.dumps({"start": 1396.0, "end": 1433.0}), first))
    second = second_clip_video(root, first, 1400.0, 1438.0)
    third = second_clip_video(root, first, 1700.0, 1735.0, title="A different moment")
    for video_id in (first, second, third):
        make_clip_ready(video_id, root)
        execute("UPDATE clips SET recording_id=89 WHERE video_id=?", (video_id,))
    execute("UPDATE clips SET signals_json=? WHERE video_id=?", (json.dumps({"start": 1396.0, "end": 1433.0}), first))
    execute("UPDATE clips SET signals_json=? WHERE video_id=?", (json.dumps({"start": 1400.0, "end": 1438.0}), second))
    execute("UPDATE clips SET signals_json=? WHERE video_id=?", (json.dumps({"start": 1700.0, "end": 1735.0}), third))
    for video_id in (first, second, third):
        assert approve_video(video_id)
    assert scheduler.claim_delivery(first, "youtube") is True
    assert scheduler.claim_delivery(second, "youtube") is False
    reason = scheduler.delivery_block_reason(second, "youtube")
    assert f"video {first}" in reason and "never posted twice" in reason
    assert scheduler.claim_delivery(third, "youtube") is True          # a different moment is fine
    assert duplicates.find_posted_duplicate(second, "tiktok") is None  # TikTok has not had this moment yet
    # The review page of the second clip says which other video shows the same moment.
    page = client.get(f"/video/{second}").text
    assert "Same moment as another clip" in page and f"/video/{first}" in page


def test_health_page_shows_supply_and_permissions(clip_portal):
    """The Health page has the clip supply line and the permission tracker table."""
    client, root, video_id = clip_portal
    health._cache["report"] = None
    page = client.get("/health").text
    assert "Clip supply" in page and "waiting for review" in page
    assert "Streamer permissions" in page and "Granted" in page
    check = health.check_permissions()
    assert check["status"] == "ok" and check["rows"]
    from tests.test_autopilot import save_config
    streamer = execute("SELECT streamer FROM clips WHERE video_id=?", (video_id,))[0]["streamer"]
    save_config(root, config_with_revoked(streamer))
    check = health.check_permissions()
    assert check["status"] == "warn" and "1 revoked" in check["summary"] and "never be posted" in check["detail"]


def test_revoking_works_whatever_order_the_keys_are_in(tmp_path):
    """Regression: an entry whose first line is not `username:` (as PyYAML writes it) is still found."""
    path = tmp_path / "sorted.yaml"
    config = {"type": "clips", "name": "Sorted", "platforms": ["youtube"], "streamers": [
        {"display_name": "First One", "permission_date": "2026-11-17", "permission_note": "Said yes in a DM",
         "platform": "twitch", "username": "First_One"},
        {"display_name": "Second One", "permission_date": "2026-11-18", "permission_note": "Said yes by email",
         "platform": "kick", "username": "second_one"}]}
    path.write_text(yaml.safe_dump(config))
    permissions.change_revocation(path, "first_one", True, "asked to stop", date(2026, 12, 1))
    settings = load_clip_settings(yaml.safe_load(path.read_text()))
    by_name = {streamer.username: streamer for streamer in settings.streamers}
    assert by_name["First_One"].permission_revoked and not by_name["second_one"].permission_revoked
    permissions.change_revocation(path, "FIRST_ONE", False)
    assert yaml.safe_load(path.read_text()) == config


def test_cross_platform_permission_change_requires_platform(tmp_path):
    """Only revoke the selected platform if two accounts share a login."""
    path = tmp_path / "channel.yaml"
    original = YAML_TEXT.replace("second_one", "first_one")
    path.write_text(original)
    with pytest.raises(ValueError, match="--platform"):
        permissions.change_revocation(path, "first_one", True)
    assert path.read_text() == original
    permissions.change_revocation(path, "first_one", True, platform="kick")
    twitch, kick = load_clip_settings(yaml.safe_load(path.read_text())).streamers
    assert not twitch.permission_revoked and kick.permission_revoked
    permissions.change_revocation(path, "first_one", False, platform="kick")
    assert path.read_text() == original
