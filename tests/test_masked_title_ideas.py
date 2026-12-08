# =============================================================
# tests/test_masked_title_ideas.py — swear words never reach a post title unmasked
#
# Draft 146 (2026-12-07): the chosen title was masked ("f****** r*****"), but
# the clip page's "Other ideas (click to use)" chips came straight from the
# decision log, where the model's ideas are kept as written. One click put
# the unmasked slur in the post title, and typed titles were never masked.
# Now the chips and the saved title/caption are masked with the same word
# list (config/profanity.yaml) as the generated titles.
# =============================================================

import json

from tests.test_clips import clip_portal  # noqa: F401 (fixture)
from tests.test_control_center import execute, portal, token  # noqa: F401 (fixtures)


def test_title_idea_chips_are_masked(clip_portal):
    """The ideas the title step considered are shown masked."""
    client, _, video_id = clip_portal
    ideas = {"titles": {"title_candidates": {"youtube": [
        {"text": "Clix: you're just a fucking idiot", "score": 98.0, "problems": []}]}}}
    execute("UPDATE clips SET decision_json=? WHERE video_id=?", (json.dumps(ideas), video_id))
    page = client.get(f"/video/{video_id}").text
    assert "fucking" not in page
    assert "Clix: you&#39;re just a f****** idiot" in page or "Clix: you're just a f****** idiot" in page


def test_typed_post_title_and_caption_are_masked(clip_portal):
    """A title or caption typed (or picked from a chip) on the clip page is saved masked."""
    client, _, video_id = clip_portal
    form = {"title": "Chat was fucking ready", "description": "what the fuck was that", "youtube": "true",
            "tiktok": "true", "form_token": token(client)}
    assert client.post(f"/video/{video_id}/metadata", data=form, follow_redirects=False).status_code == 303
    row = execute("SELECT story_title FROM videos WHERE id=?", (video_id,))[0]
    assert row["story_title"] == "Chat was f****** ready"
    metadata = json.loads(execute("SELECT metadata_json FROM clips WHERE video_id=?", (video_id,))[0]["metadata_json"])
    assert metadata["youtube_title"] == "Chat was f****** ready"
    assert metadata["description"] == "what the f*** was that"
