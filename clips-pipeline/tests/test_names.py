# =============================================================
# tests/test_names.py — correct names, confirmed pronouns and real captions
#
# Owner report (2026-12-20): names were wrong ("Agers", "Lacey"), the
# same group-stream moment was credited to whoever's stream it came from,
# and most captions only repeated the title. These tests cover the fixes.
# =============================================================

from types import SimpleNamespace

from src.clips import names
from src.clips.settings import KnownPerson, TitleSettings
from src.clips.titles import choose_titles, guessed_pronouns
from tests.test_clips import clip_portal  # noqa: F401 (a fixture)
from tests.test_control_center import portal  # noqa: F401 (a fixture)


def streamer(username, display_name, pronouns=""):
    """A stand-in for an ApprovedStreamer with only the fields names.py reads."""
    return SimpleNamespace(username=username, display_name=display_name, pronouns=pronouns)


def sample_people():
    """The people list of a small channel: two approved streamers and two friends."""
    settings = SimpleNamespace(
        streamers=[streamer("lacy", "Lacy", "he"), streamer("jasontheween", "Jason", "he")],
        people=[KnownPerson(name="Lacy", heard_as=["Lacey"], who="streamer"),
                KnownPerson(name="Ajerss", heard_as=["Agers", "Ager"], who="Fortnite pro", confirmed=False),
                KnownPerson(name="Clix", heard_as_capitalized=["Clicks"], who="Fortnite pro"),
                KnownPerson(name="StableRonaldo", heard_as=["Stable Ronald"], who="streamer")])
    return names.people_list(settings)


def test_people_list_adds_every_approved_streamer_once():
    """Lacy is in both lists and appears once; Jason comes from the streamer list."""
    people = sample_people()
    listed = [person["name"] for person in people]
    assert listed.count("Lacy") == 1 and "Jason" in listed
    assert next(person for person in people if person["name"] == "Jason")["streamer"] is True
    assert next(person for person in people if person["name"] == "Ajerss")["streamer"] is False


def test_misheard_names_are_fixed_in_text():
    """Any letter case, possessives kept; a capital-only spelling leaves the ordinary word alone."""
    people = sample_people()
    assert names.fix_names("lacey's teammate agers is ghosting", people) == "Lacy's teammate Ajerss is ghosting"
    assert names.fix_names("Clicks and Peter would win; two clicks", people) == "Clix and Peter would win; two clicks"
    assert names.fix_names("Stable  Ronald said no", people) == "StableRonaldo said no"
    # Part of a longer word is not a name.
    assert names.fix_names("Agersville and Lacey", people) == "Agersville and Lacy"


def test_misheard_names_are_fixed_in_timed_words():
    """Timing is kept; a two-word mishearing becomes one word spanning both."""
    people = sample_people()
    words = [{"word": '"Lacey\'s,', "start": 0.0, "end": 0.4}, {"word": "Stable", "start": 0.5, "end": 0.8},
             {"word": "Ronald.", "start": 0.8, "end": 1.2}, {"word": "clicks", "start": 1.3, "end": 1.5}]
    fixed = names.fix_word_names(words, people)
    assert [word["word"] for word in fixed] == ['"Lacy\'s,', "StableRonaldo.", "clicks"]
    assert (fixed[1]["start"], fixed[1]["end"]) == (0.5, 1.2)
    assert words[0]["word"] == '"Lacey\'s,'   # the input is not changed


def test_other_streamers_named_mark_a_group_stream():
    """Other approved streamers said in the recording are listed; friends and the owner are not."""
    people = sample_people()
    found = names.streamers_named("bro Lacy got chips, Ajerss is offline, Jason laughs", people, "Jason")
    assert found == ["Lacy"]
    note = names.people_note(people, "Jason", found)
    assert "- Ajerss: Fortnite pro" in note and "probably a group stream" in note and "not Jason's" in note
    assert "group stream" not in names.people_note(people, "Jason", [])


def test_review_texts_get_the_right_names():
    """The editor's who, summary and every title idea are corrected."""
    review = {"who": "Lacey, Agers", "what_happened": "Agers ghosts Lacey",
              "titles": {"youtube": ["Lacey paid Agers 50k"], "tiktok": "Lacey is paying Agers", "hook": []}}
    fixed = names.fix_review_names(review, sample_people())
    assert fixed["who"] == "Lacy, Ajerss" and fixed["titles"]["youtube"] == ["Lacy paid Ajerss 50k"]
    assert fixed["titles"]["tiktok"] == "Lacy is paying Ajerss" and review["who"] == "Lacey, Agers"


def test_confirmed_pronouns_are_not_guesses():
    """With "he" confirmed, he/him/his pass; she/her are still guesses."""
    allowed = ("he", "him", "his", "himself", "he's", "he'd", "he'll")
    assert guessed_pronouns("they convince him the pen has a camera", "pen camera") == ["him"]
    assert guessed_pronouns("they convince him the pen has a camera", "pen camera", allowed) == []
    assert guessed_pronouns("she convinced him", "pen", allowed) == ["she"]


def kai_review(tiktok, what_happened="Kai Cenat is handed a pen and told it has a camera"):
    """An editor review of the pen prank (draft 400) with the given caption idea."""
    return {"who": "Kai Cenat", "what_happened": what_happened,
            "titles": {"hook": ["Someone hands Kai Cenat a pen"],
                       "youtube": ["Kai Cenat gets pranked with a hidden camera pen"], "tiktok": tiktok}}


TRANSCRIPT = ("hey you want this pen man yeah dude I'll give it to you the pen has a camera "
              "they listen to the person with the pen say something your tires flat")


def test_caption_with_his_pronoun_is_kept_when_confirmed():
    """Draft 400: the caption sentence was dropped for "him" and the title was repeated instead."""
    review = kai_review("Kai Cenat gets handed a pen and they convince him it has a camera")
    unknown = choose_titles(review, TRANSCRIPT, "Kai Cenat", "kaicenat", "twitch", [], [], TitleSettings(), [])
    confirmed = choose_titles(review, TRANSCRIPT, "Kai Cenat", "kaicenat", "twitch", [], [], TitleSettings(), [],
                              pronouns="he")
    assert confirmed["tiktok_description"] == "Kai Cenat gets handed a pen and they convince him it has a camera"
    assert unknown["tiktok_description"] != confirmed["tiktok_description"]


def test_caption_falls_back_to_the_summary_before_the_title():
    """A caption idea with an invented fact gives way to the editor's summary, not the title."""
    review = kai_review("Kai Cenat gets pranked by Drake with a $500 pen")
    titles = choose_titles(review, TRANSCRIPT, "Kai Cenat", "kaicenat", "twitch", [], [], TitleSettings(), [])
    assert titles["tiktok_description"] == "Kai Cenat is handed a pen and told it has a camera"
    assert titles["tiktok_description"] != titles["youtube_title"]


# --- Re-titling waiting drafts (src/clips/retitle.py) --------------------------------

class FakeLLM:
    """Returns a fixed editor answer and remembers each request (no real AI call)."""

    def __init__(self, answer):
        """Remember the answer and start an empty list of requests."""
        self.answer = answer
        self.dry_run = False
        self.requests = []

    def ask(self, **request):
        """Record the request and return the prepared answer."""
        self.requests.append(request)
        return self.answer


def editor_answer():
    """An editor review of a group-stream moment with a misheard name."""
    import json
    return json.dumps({"reviews": [{
        "id": 1, "keep": True, "category": "story", "who": "CoolStreamer, Agers",
        "what_happened": "CoolStreamer finds out Agers has not logged on in three weeks",
        "start": 6.0, "end": 30.0, "punchline": "three weeks",
        "titles": {"hook": ["CoolStreamer waits on Agers"],
                   "youtube": ["CoolStreamer is still waiting on Agers"],
                   "tiktok": "CoolStreamer paid Agers and he has not logged on in three weeks", "question": ""}}]})


def retitle_setup(clip_portal, monkeypatch):
    """Give the test channel a names list and confirmed pronouns, and fake the clip's words."""
    import yaml
    from src.clips import maker
    from tests.test_clips import channel_config
    client, root, video_id = clip_portal
    config = channel_config()
    config["streamers"][0]["pronouns"] = "he"
    config["people"] = [{"name": "Ajerss", "heard_as": ["Agers"], "who": "Fortnite pro"}]
    (root / "channels" / "twitch_clips.yaml").write_text(yaml.safe_dump(config))
    words = []
    for index, text in enumerate("so agers has not logged on in three weeks bro".split()):
        words.append({"word": text, "start": 10.0 + index, "end": 10.5 + index})
    monkeypatch.setattr(maker, "words_for", lambda clip, settings: names.fix_word_names(
        words, names.people_list(settings)))
    return video_id


def test_retitle_writes_a_real_caption_with_the_right_names(clip_portal, monkeypatch):
    """The model sees the names list; the saved title and caption use "Ajerss" and keep "he"."""
    import json
    from src.clips import retitle, store
    from src.storage.queries import get_video_by_id
    video_id = retitle_setup(clip_portal, monkeypatch)
    llm = FakeLLM(editor_answer())
    result = retitle.retitle_channel("twitch_clips", llm=llm)
    assert result["changed"] == [video_id]
    request = llm.requests[0]
    assert "- Ajerss: Fortnite pro" in request["user_message"] and "so Ajerss has not logged on" in request["user_message"]
    assert "he/him/his is right" in request["system_prompt"] and "Set \"keep\": true" in request["system_prompt"]
    metadata = json.loads(store.get_clip_for_video(video_id)["metadata_json"])
    assert get_video_by_id(video_id)["story_title"] == "CoolStreamer is still waiting on Ajerss"
    assert metadata["description"] == "CoolStreamer paid Ajerss and he has not logged on in three weeks"


def test_retitle_keeps_drafts_the_owner_edited_and_dry_runs_call_nothing(clip_portal, monkeypatch):
    """Saved review edits are never overwritten; a dry run makes no call and saves nothing."""
    from src.clips import retitle, reviews
    from src.storage.queries import get_video_by_id
    video_id = retitle_setup(clip_portal, monkeypatch)
    llm = FakeLLM(editor_answer())
    assert retitle.retitle_channel("twitch_clips", dry_run=True, llm=llm)["changed"] == []
    assert llm.requests == []
    reviews.record_edit(video_id, "title", "Chat was NOT ready", "My own title")
    result = retitle.retitle_channel("twitch_clips", llm=llm)
    assert result["skipped"] == {video_id: "you edited its text"} and llm.requests == []
    assert get_video_by_id(video_id)["story_title"] == "Chat was NOT ready"


def test_clip_page_warns_about_a_group_stream(clip_portal):
    """Another approved streamer named in what is said: the page asks to check who is credited."""
    from tests.test_control_center import execute
    client, root, video_id = clip_portal
    notes = root / "output" / "twitch_clips" / "clip.md"
    notes.write_text("# Kickstar got chips\n\n## What is said in this moment\n\nbro kickstar got chips and a book\n")
    page = client.get(f"/video/{video_id}").text
    assert "Group stream: check who the title and caption credit" in page and "kickstar is named" in page
    # The title in the notes is not "what is said": a solo stream shows no notice.
    notes.write_text("# Kickstar got chips\n\n## What is said in this moment\n\nI got chips and a book\n")
    assert "Group stream" not in client.get(f"/video/{video_id}").text
    assert execute("SELECT 1 FROM videos WHERE id=?", (video_id,))
