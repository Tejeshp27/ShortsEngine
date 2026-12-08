# =============================================================
# tests/test_fast_review.py — the fast review page (/review)
#
# The page is a second way to make the SAME decisions as the normal clip
# page, so the tests check that the same rules hold: a rejection needs a
# reason, the form token is required, an approval after an in-app edit is
# "approved with edits", the Acceptance numbers see the decision, and the
# autopilot judge's score never reaches the page.
# =============================================================

import json
import re

from src.clips import reviews
from tests.test_clips import clip_portal  # noqa: F401 (a fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)


def page_items(page):
    """Read the queue data embedded in the page."""
    block = re.search(r'<script type="application/json" id="review-data">(.*?)</script>', page, re.DOTALL)
    return json.loads(block.group(1))


def give_video_file(root, video_id):
    """Give the test clip a finished video file inside the output folder."""
    path = root / "output" / "videos" / "twitch_clips" / f"clip{video_id}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    execute("UPDATE videos SET video_path=? WHERE id=?", (str(path), video_id))
    return path


def test_page_shows_the_waiting_clip_with_one_tap_reasons(clip_portal):
    """The page carries the queue as data, plays the clip and offers every reject reason as one button."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    quality = {"passed": True, "warnings": ["Needs review: Safety (music): Music plays for about 9 s."]}
    execute("UPDATE clips SET quality_json=? WHERE video_id=?", (json.dumps(quality), video_id))
    page = client.get("/review").text
    items = page_items(page)
    assert len(items) == 1 and items[0]["id"] == video_id
    assert items[0]["video_url"] == f"/media/video/videos/twitch_clips/clip{video_id}.mp4"
    assert items[0]["edit_url"] == f"/video/{video_id}"
    assert items[0]["warnings"] == ["Safety (music): Music plays for about 9 s."]
    # The same reasons as the normal review page (config/review_reasons.yaml), each one a button.
    codes = re.findall(r'data-reason="([a-z_]+)"', page)
    assert codes == [reason["code"] for reason in reviews.load_reason_config()["reasons"]]
    assert "Boring" in page and "data-approve" in page and "playsinline" in page
    assert 'name="viewport"' in page and "/static/review.js" in page and "/static/review.css" in page


def test_a_clip_without_a_video_file_is_not_offered(clip_portal):
    """A clip that is still rendering (no file yet) cannot be reviewed fast; the page says nothing is waiting."""
    client, _, _ = clip_portal
    page = client.get("/review").text
    assert "Nothing is waiting" in page and "review-data" not in page


def test_approve_and_reject_are_saved_like_on_the_normal_page(clip_portal):
    """One tap = one saved decision with its reason; the Acceptance numbers see it."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    form_token = token(client)
    answer = client.post(f"/review/{video_id}/decide", data={"decision": "rejected", "reasons": ["bad_start"],
                                                              "notes": "starts mid-word", "form_token": form_token})
    assert answer.status_code == 200 and answer.json() == {"ok": True, "decision": "rejected"}
    decision = reviews.latest_decision_for(video_id)
    assert decision["decision"] == "rejected" and decision["reasons"] == ["bad_start"]
    assert decision["note"] == "starts mid-word"
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "failed"
    # Changing your mind (the Back button): the same clip can be approved afterwards.
    answer = client.post(f"/review/{video_id}/decide", data={"decision": "approved", "form_token": form_token})
    assert answer.json() == {"ok": True, "decision": "approved"}
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "approved"
    assert reviews.latest_decision_for(video_id)["decision"] == "approved"


def test_a_rejection_without_a_reason_saves_nothing(clip_portal):
    """The 10.1 rule holds here too: reject needs at least one reason; the clip stays in the queue."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    answer = client.post(f"/review/{video_id}/decide", data={"decision": "rejected", "form_token": token(client)})
    assert answer.status_code == 400 and answer.json()["ok"] is False and "reason" in answer.json()["error"].lower()
    assert reviews.latest_decision_for(video_id) is None
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"
    bad = client.post(f"/review/{video_id}/decide", data={"decision": "rejected", "reasons": ["not_a_reason"],
                                                           "form_token": token(client)})
    assert bad.status_code == 400 and reviews.latest_decision_for(video_id) is None


def test_decisions_need_the_form_token_and_a_known_decision(clip_portal):
    """A request without the page's token is refused (403); only approve and reject exist here."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    assert client.post(f"/review/{video_id}/decide", data={"decision": "approved"}).status_code == 403
    odd = client.post(f"/review/{video_id}/decide", data={"decision": "posted", "form_token": token(client)})
    assert odd.status_code == 400 and odd.json()["ok"] is False
    missing = client.post("/review/99999/decide", data={"decision": "approved", "form_token": token(client)})
    assert missing.status_code == 404 and missing.json()["ok"] is False
    assert execute("SELECT status FROM videos WHERE id=?", (video_id,))[0]["status"] == "drafted"


def test_an_approval_after_an_edit_counts_as_approved_with_edits(clip_portal):
    """A clip changed in the app and then approved here is NOT a clean acceptance, exactly as on the normal page."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    reviews.record_edit(video_id, "hook", "old words", "new words")
    answer = client.post(f"/review/{video_id}/decide", data={"decision": "approved", "form_token": token(client)})
    assert answer.json() == {"ok": True, "decision": "approved_with_edits"}
    numbers = reviews.acceptance_numbers(reviews.latest_decisions("twitch_clips"))
    assert numbers["reviewed"] == 1 and numbers["accepted"] == 0


def test_the_judges_score_is_never_sent_to_the_page(clip_portal):
    """Shadow-mode rule: nothing about the judge (score, reasons, explanation) is in the page or its data."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    execute("""INSERT INTO judge_results (video_id, channel, model, probability, reasons_json, explanation, mode,
        created_at) VALUES (?, 'twitch_clips', 'claude-haiku-4-5', 0.9137, '["boring"]', 'JUDGE-SECRET-EXPLANATION',
        'shadow', '2026-11-29T00:00:00+00:00')""", (video_id,))
    page = client.get("/review").text
    assert "0.9137" not in page and "JUDGE-SECRET-EXPLANATION" not in page and "probability" not in page
    assert set(page_items(page)[0]) == {"id", "title", "hook", "streamer", "seconds", "video_url", "warnings",
                                        "edit_url"}


def test_page_is_private_and_linked_from_the_queue(clip_portal):
    """The queue page links to it; logged out it redirects to the login like every other page."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    assert 'href="/review"' in client.get("/videos").text
    static = client.get("/static/review.js")
    assert static.status_code == 200 and "ArrowRight" in static.text and "touchend" in static.text
    client.post("/logout", data={"form_token": token(client)})
    assert client.get("/review", follow_redirects=False).status_code == 303
    assert client.post(f"/review/{video_id}/decide", data={"decision": "approved"},
                       follow_redirects=False).status_code in (303, 401, 403)


def test_two_drafts_of_one_moment_say_so(clip_portal):
    """Both drafts of one moment carry 'approve only one'; a different moment carries nothing."""
    from tests.test_supply_permissions import second_clip_video

    client, root, first = clip_portal
    execute("""INSERT INTO recordings (id, channel, platform, streamer, fingerprint, file_path, duration, created_at)
        VALUES (89, 'twitch_clips', 'twitch', 'someone', 'fingerprint-89', 'chunk.ts', 1800, '2026-11-28')""")
    execute("UPDATE clips SET recording_id=89, signals_json=? WHERE video_id=?",
            (json.dumps({"start": 1396.0, "end": 1433.0}), first))
    second = second_clip_video(root, first, 1400.0, 1438.0)
    third = second_clip_video(root, first, 1700.0, 1735.0, title="A different moment")
    for video_id in (first, second, third):
        give_video_file(root, video_id)
    items = {item["id"]: item for item in page_items(client.get("/review").text)}
    assert items[first]["warnings"] == [f"Same moment as clip {second} (waiting): approve only one"]
    assert items[second]["warnings"] == [f"Same moment as clip {first} (waiting): approve only one"]
    assert items[third]["warnings"] == []


def test_the_page_offers_playback_speed_and_jumps(clip_portal):
    """F / the Speed button change the speed; J / L jump 5 seconds (listed under Keys)."""
    client, root, video_id = clip_portal
    give_video_file(root, video_id)
    page = client.get("/review").text
    assert "data-speed" in page and "Speed 1×" in page
    assert "<kbd>F</kbd> speed" in page and "<kbd>J</kbd> / <kbd>L</kbd>" in page
    script = client.get("/static/review.js").text
    assert "defaultPlaybackRate" in script and "key === 'f'" in script and "jump(5)" in script
