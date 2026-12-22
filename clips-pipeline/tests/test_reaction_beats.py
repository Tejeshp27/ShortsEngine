# =============================================================
# tests/test_reaction_beats.py — a laugh or scream between words is a
#                                "reaction beat", not dead air
#
# Checks src/clips/ranking.py (gap_is_reaction and the pacing part of
# local_components) with made-up words and loudness, no real media.
# =============================================================

from src.clips import ranking


def make_words(times):
    """Build timed words: one word per (start, end) pair."""
    words = []
    for start, end in times:
        words.append({"word": "word", "start": start, "end": end})
    return words


def test_loud_gap_is_a_reaction_quiet_gap_is_not():
    """A gap without words counts as a reaction when it is as loud as the talking, not when it is silent."""
    volume = [-20] * 5 + [-18, -19, -20] + [-55, -55, -55] + [-20] * 5
    assert ranking.gap_is_reaction(5, 8, volume, -20.0, []) is True
    assert ranking.gap_is_reaction(8, 11, volume, -20.0, []) is False


def test_sound_model_laughter_makes_a_reaction_even_when_quieter():
    """Laughter heard by the sound model makes a gap a reaction even when it is quieter than the talking."""
    volume = [-20] * 10 + [-40] * 3
    sounds = [{"laughter": 0.0}] * 10 + [{"laughter": 0.6}, {"laughter": 0.1}, {"laughter": 0.0}]
    assert ranking.gap_is_reaction(10, 13, volume, -20.0, sounds) is True


def test_unknown_talk_level_without_sounds_is_not_a_reaction():
    """With no talking level to compare with and no sound readings, a gap is never called a reaction."""
    assert ranking.gap_is_reaction(0, 3, [-20, -20, -20], None, []) is False


def test_pacing_does_not_punish_a_laughing_gap():
    """A loud gap is counted as a reaction beat (no dead air); a silent gap is dead air and lowers the pacing score."""
    # Talking 0-6 s and 9-15 s; a 3-second gap at 6-9 s.
    words = make_words([(second, second + 0.9) for second in range(0, 6)] +
                       [(second, second + 0.9) for second in range(9, 15)])
    loud_gap = {"volume_db": [-20] * 6 + [-17, -16, -18] + [-20] * 6, "motion": [0.1] * 15}
    quiet_gap = {"volume_db": [-20] * 6 + [-60, -60, -60] + [-20] * 6, "motion": [0.1] * 15}
    loud_parts, loud_evidence = ranking.local_components(0, 15, words, loud_gap, [], [])
    quiet_parts, quiet_evidence = ranking.local_components(0, 15, words, quiet_gap, [], [])
    assert loud_evidence["reaction_beats"] == 1
    assert loud_evidence["dead_air_seconds"] == 0.0
    assert quiet_evidence["reaction_beats"] == 0
    assert quiet_evidence["dead_air_seconds"] > 0
    assert loud_parts["pacing"] > quiet_parts["pacing"]


def test_editor_message_marks_reaction_beats():
    """The editor model's message marks a loud gap without words as a reaction."""
    from src.clips import editor

    words = make_words([(second, second + 0.9) for second in range(0, 6)] +
                       [(second, second + 0.9) for second in range(10, 15)])
    volume = [-20] * 6 + [-16, -15, -17, -18] + [-20] * 5
    beats = editor.reaction_beats(words, 0, 15, volume, [])
    assert beats == [(5.9, 4.1)]
    message = editor.build_user_message([{"start": 0, "end": 15}], words, [], [], 0, 15, volume=volume)
    assert "(no words for 4 s, loud: a reaction)" in message


def test_editor_message_without_volume_has_no_beats():
    """Without sound levels the editor's message has no reaction marks."""
    from src.clips import editor

    words = make_words([(0, 1), (5, 6)])
    message = editor.build_user_message([{"start": 0, "end": 6}], words, [], [], 0, 6)
    assert "no words for" not in message


def test_trimming_keeps_a_loud_gap_and_cuts_a_quiet_one():
    """Trimming shortens a silent gap but leaves a loud (reaction) gap alone."""
    from types import SimpleNamespace

    from src.clips.trimming import plan_trim

    settings = SimpleNamespace(lead_seconds=0.25, max_dead_air_seconds=1.4, keep_gap_seconds=0.5,
                               comedic_pause_seconds=2.5, reaction_tail_seconds=1.0, max_tail_seconds=3.0,
                               max_cuts=3)
    # Talking 0-6 s, 10-16 s and 20-26 s; gaps at 6-10 s (loud) and 16-20 s (quiet).
    words = make_words([(second, second + 0.9) for second in range(0, 6)] +
                       [(second, second + 0.9) for second in range(10, 16)] +
                       [(second, second + 0.9) for second in range(20, 26)])
    volume = [-20] * 6 + [-17] * 4 + [-20] * 6 + [-60] * 4 + [-20] * 6
    trim = plan_trim(0, 26, words, [], [], None, settings, 10, volume=volume)
    assert trim["cuts"] == 1                       # only the quiet gap was shortened
    without_volume = plan_trim(0, 26, words, [], [], None, settings, 10)
    assert without_volume["cuts"] == 2             # old behaviour: both gaps cut


def test_editor_message_shows_face_marks():
    """Face marks such as "laughing hard" appear in the editor's message at their second."""
    from src.clips import editor

    words = make_words([(0, 1), (5, 6)])
    message = editor.build_user_message([{"start": 0, "end": 6}], words, [], [], 0, 6,
                                        faces=[[(3.0, "laughing hard")]])
    assert "[3.0] (face: laughing hard)" in message


def test_candidate_face_tracks_read_the_shown_range(monkeypatch):
    """Faces are read over the same range the editor sees (context before, seconds after) and become marks."""
    from src.clips import expressions, recordings

    seen = []

    def fake_track(source, start, end, step_seconds=1.0):
        """Stand in for the face reader: remember the range asked for and return two laughing readings."""
        seen.append((start, end))
        return [{"time": start + 1, "happiness": 0.95, "surprise": 0}, {"time": start + 2, "happiness": 0.95, "surprise": 0}]

    monkeypatch.setattr(expressions, "read_face_track", fake_track)
    tracks = recordings.candidate_face_tracks("video.mp4", [{"start": 30, "end": 50}], 100, 20)
    marks = recordings.face_marks_for(tracks, [])
    assert seen == [(10, 65)]
    assert marks == [[(11, "laughing hard")]]


def test_people_hashtags_keep_names_and_skip_roles_and_the_streamer():
    """People hashtags keep real names and skip roles ("his friend", "chat") and the streamer."""
    from src.clips import packaging
    tags = packaging.people_hashtags("Kai Cenat, Druski and his friend, chat", "kaicenat", "Kai Cenat")
    assert tags == ["#druski"]
    assert packaging.people_hashtags("", "kaicenat") == []


def test_people_hashtag_option_puts_other_people_after_the_streamer():
    """The "people" hashtag option lists other named people after the streamer; older options are unchanged."""
    from src.clips import packaging
    tags = packaging.styled_hashtags("kaicenat", "twitch", "GTA V", "people", 4,
                                     who="Kai Cenat & Chris Rock", display_name="Kai Cenat")
    assert tags == ["#kaicenat", "#chrisrock", "#twitch"]
    # the older options are unchanged
    assert packaging.styled_hashtags("kaicenat", "twitch", "GTA V", "game", 4) == ["#kaicenat", "#twitch", "#gtav"]


def make_candidate(start, end, surprise, conversation, score):
    """A small candidate dict like the ones propose_candidates() returns."""
    components = {"humor": 0.5, "surprise": surprise, "hook": 0.5, "clarity": 0.5,
                  "pacing": 0.5, "conversation": conversation, "quality": 0.5}
    return {"start": start, "end": end, "components": components, "evidence": {}, "local_score": score}


def test_face_evidence_reads_only_inside_the_window():
    """Face evidence uses only the readings inside the moment's window."""
    readings = [{"time": 1, "surprise": 0.9, "faces": 2},
                {"time": 12, "surprise": 0.3, "faces": 1},
                {"time": 14, "surprise": 0.5, "faces": 2}]
    found = ranking.face_evidence(readings, 10, 20)
    assert found == {"peak_surprise": 0.5, "multi_face_share": 0.5, "face_readings": 2}
    assert ranking.face_evidence(readings, 30, 40)["peak_surprise"] is None


def test_profile_without_face_weights_changes_nothing():
    """A profile without face_weights records the face evidence but leaves the scores alone."""
    profile = {"weights": {"humor": 25, "surprise": 25, "hook": 15, "clarity": 15,
                           "pacing": 5, "conversation": 10, "quality": 5}}
    candidate = make_candidate(0, 30, 0.2, 0.2, 40.0)
    ranking.add_face_evidence(candidate, [{"time": 5, "surprise": 0.9, "faces": 3}], profile)
    assert candidate["components"]["surprise"] == 0.2
    assert candidate["local_score"] == 40.0
    assert candidate["evidence"]["peak_surprise"] == 0.9


def test_surprised_face_lifts_a_moment_into_the_shortlist():
    """A clearly surprised face lifts a moment above a slightly higher-scored calm one."""
    profile = {"weights": {"humor": 25, "surprise": 25, "hook": 15, "clarity": 15,
                           "pacing": 5, "conversation": 10, "quality": 5},
               "face_weights": {"surprise_peak": 0.25, "multi_face": 0.15}}
    calm = make_candidate(0, 30, 0.5, 0.5, 0)
    shocked = make_candidate(100, 130, 0.45, 0.5, 0)
    calm_track = [{"time": 10, "surprise": 0.05, "faces": 1}]
    shocked_track = [{"time": 110, "surprise": 0.8, "faces": 2}]
    shortlist, tracks = ranking.rerank_with_faces([calm, shocked], [calm_track, shocked_track], profile, 1)
    assert shortlist == [shocked]
    assert tracks == [shocked_track]
    # 0.75 * 0.45 + 0.25 * min(1, 0.8 / 0.6) = 0.5875
    assert shocked["components"]["surprise"] == 0.588


def test_v3_profile_loads_with_face_weights_and_longer_lengths():
    """Profile v3 loads with its face weights and longer preferred lengths."""
    profile = ranking.load_profile("config/clip_ranking/v3.yaml")
    assert profile["version"] == "v3"
    assert profile["face_weights"]["surprise_peak"] > 0
    assert profile["lengths"]["reaction"][1] >= 50


def steady_words(count):
    """`count` words, one every half second."""
    words = []
    for index in range(count):
        words.append({"word": "word", "start": index * 0.5, "end": index * 0.5 + 0.4})
    return words


def quiet_sounds(seconds):
    """Per-second sound-model chances with nothing heard but speech."""
    sounds = []
    for _ in range(seconds):
        sounds.append({"laughter": 0.0, "speech": 0.8, "scream": 0.0, "cheer": 0.0, "gasp": 0.0, "music": 0.0})
    return sounds


def test_v3_does_not_count_a_scream_as_shock_but_v2_does():
    """Profile v3 no longer counts a scream as shock (v2 does); a gasp still counts."""
    words = steady_words(60)
    sounds = quiet_sounds(40)
    sounds[10]["scream"] = 0.9
    media = {"volume_db": [-30.0] * 40, "motion": [0.02] * 40}
    v2 = ranking.load_profile("config/clip_ranking/v2.yaml")
    v3 = ranking.load_profile("config/clip_ranking/v3.yaml")
    old, _ = ranking.local_components(0, 30, words, media, sounds, [], v2)
    new, _ = ranking.local_components(0, 30, words, media, sounds, [], v3)
    assert old["surprise"] > new["surprise"]
    # A gasp still counts in v3.
    sounds[10]["gasp"] = 0.9
    gasp, _ = ranking.local_components(0, 30, words, media, sounds, [], v3)
    assert gasp["surprise"] > new["surprise"]


def test_v3_leans_less_on_heard_laughter_and_scores_stay_in_range():
    """Profile v3 gives heard laughter less weight than v2, and scores stay between 0 and 1."""
    words = steady_words(60)
    sounds = quiet_sounds(40)
    for second in range(10, 14):
        sounds[second]["laughter"] = 0.8
    media = {"volume_db": [-30.0] * 40, "motion": [0.02] * 40}
    old, _ = ranking.local_components(0, 30, words, media, sounds, [], ranking.load_profile("config/clip_ranking/v2.yaml"))
    new, _ = ranking.local_components(0, 30, words, media, sounds, [], ranking.load_profile("config/clip_ranking/v3.yaml"))
    assert 0 < new["humor"] <= old["humor"] <= 1.0
    # Without a profile the original rules apply (same as v2's defaults).
    plain, _ = ranking.local_components(0, 30, words, media, sounds, [])
    assert plain["humor"] == old["humor"]


def test_unknown_shock_sound_is_refused():
    """A profile naming a sound the model does not know is refused with a clear message."""
    try:
        ranking.sound_rules({"shock_sounds": ["explosion"]})
    except ValueError as error:
        assert "explosion" in str(error)
    else:
        raise AssertionError("an unknown sound must be refused")


def test_title_naming_the_other_person_scores_higher():
    """A title that names the other person in the clip scores higher."""
    from src.clips import titles
    transcript = "chris rock just walked in bro what is happening druski"
    plain, _ = titles.title_score("Druski could not believe who walked in", transcript, ["Druski"], [], 12)
    named, _ = titles.title_score("Druski could not believe Chris Rock walked in", transcript,
                                  ["Druski", "Chris Rock"], [], 12, other_names=["Chris Rock"])
    assert named > plain


def test_in_gta_title_gets_a_small_penalty():
    """A title with the flop phrase "in GTA" scores lower and the problem is reported."""
    from src.clips import titles
    transcript = "he stole the police car and drove into the ocean"
    clean, _ = titles.title_score("Jason stole a police car and drove into the ocean", transcript, ["Jason"], [], 12)
    gta, problems = titles.title_score("Jason stole a police car in GTA and drove into the ocean", transcript,
                                       ["Jason"], [], 12)
    assert gta < clean
    assert "flop phrase: in gta" in problems


def test_merge_ranges_joins_overlaps():
    """Overlapping time ranges are joined into one; separate ones stay apart."""
    from src.clips.recordings import merge_ranges
    assert merge_ranges([(10, 20), (0, 5), (15, 30)]) == [(0, 5), (10, 30)]
    assert merge_ranges([]) == []


def test_overlapping_candidates_read_each_stretch_once(monkeypatch):
    """When moments overlap, each stretch of video is face-read only once."""
    from src.clips import expressions, recordings
    calls = []

    def fake_track(source, start, end):
        """Stand in for the face reader: remember the range asked for and return one calm reading per second."""
        calls.append((start, end))
        readings = []
        second = start
        while second < end:
            readings.append({"time": second, "surprise": 0.0, "faces": 1})
            second += 1
        return readings

    monkeypatch.setattr(expressions, "read_face_track", fake_track)
    candidates = [{"start": 30, "end": 50}, {"start": 40, "end": 60}]
    tracks = recordings.candidate_face_tracks("video.mp4", candidates, 300, 10, after_seconds=5)
    assert calls == [(20, 65)]
    assert tracks[0][0]["time"] == 20 and tracks[0][-1]["time"] <= 55
    assert tracks[1][0]["time"] == 30


def test_a_moment_without_a_visible_face_gets_the_typical_face_values():
    """A moment with no visible face gets the pool's typical face values, so it is not favoured."""
    profile = {"weights": {"humor": 25, "surprise": 25, "hook": 15, "clarity": 15,
                           "pacing": 5, "conversation": 10, "quality": 5},
               "face_weights": {"surprise_peak": 0.25, "multi_face": 0.15}}
    calm_face = make_candidate(0, 30, 0.5, 0.5, 0)
    no_face = make_candidate(100, 130, 0.5, 0.5, 0)
    calm_track = [{"time": 10, "surprise": 0.1, "faces": 1}]
    shortlist, _ = ranking.rerank_with_faces([calm_face, no_face], [calm_track, []], profile, 2)
    # With the pool's typical values, the faceless moment scores the same, not higher.
    assert calm_face["local_score"] == no_face["local_score"]
    assert no_face["evidence"]["face_readings"] == 0


# ---------------------------------------------------------------------------
# Search hashtags, story tags and the pronoun rule (2026-12-08)
# ---------------------------------------------------------------------------

def test_search_hashtags_go_from_most_specific_to_least():
    """The "search" set: streamer, other people, the story, the game, "<streamer>clips"; the site is dropped first."""
    from src.clips import packaging
    tags = packaging.styled_hashtags("kaicenat", "twitch", "", "search", 5, who="Kai Cenat and Druski",
                                     display_name="Kai Cenat", topics=["GTA 6"],
                                     text="bro GTA 6 is not better than GTA 5")
    assert tags == ["#kaicenat", "#druski", "#gta6", "#kaicenatclips", "#twitch"]
    # With one place fewer, the streaming site is the tag that goes.
    assert "#twitch" not in packaging.styled_hashtags("kaicenat", "twitch", "", "search", 4, who="Kai Cenat and Druski",
                                                      display_name="Kai Cenat", topics=["GTA 6"], text="GTA 6 take")


def test_a_story_is_only_tagged_when_the_clip_is_about_it():
    """The week's story becomes a hashtag only when its name is in the clip's own words."""
    from src.clips import packaging
    assert packaging.topic_hashtags(["GTA 6"], "he fell asleep on stream again") == []
    assert packaging.topic_hashtags(["GTA 6"], "first time playing gta6 tonight") == ["#gta6"]
    assert packaging.topic_hashtags([], "GTA 6") == [] and packaging.topic_hashtags(None, "") == []


def test_finished_stories_are_not_tagged():
    """A story past its "until" date is left out of the hashtag topics, like in the editor's list."""
    from datetime import date
    from src.clips import editor
    config = {"current_topics": [{"name": "GTA 6", "until": "2026-12-20"}, {"name": "Streamer Awards", "until": "2026-11-01"}]}
    assert editor.current_topic_names(config, today=date(2026, 12, 8)) == ["GTA 6"]


def test_a_guessed_pronoun_only_wins_when_no_clean_idea_exists():
    """ "herself" when the clip never says it loses to any clean idea, even a lower-scoring one (draft 151)."""
    from src.clips import titles
    transcript = "ow ow that actually hurt chat I hit my elbow on the desk"
    _, problems = titles.title_score("lacy hurts herself on the desk elbow", transcript, ["Lacy"], [], 12)
    assert any("herself" in problem for problem in problems)
    best, scored = titles.pick_best(["lacy hurts herself on the desk elbow", "lacy and the desk"], transcript,
                                    ["Lacy"], [], 12)
    assert best == "lacy and the desk" and len(scored) == 2
    # With no clean idea, the flagged one is still returned (its lower score then decides the quote fallback).
    only, _ = titles.pick_best(["lacy hurts herself on the desk elbow"], transcript, ["Lacy"], [], 12)
    assert only == "lacy hurts herself on the desk elbow"


def test_a_question_with_a_guessed_pronoun_is_not_used_as_the_caption():
    """The viewer question follows the pronoun rule too: a guessed "she" keeps the normal description."""
    from types import SimpleNamespace
    from src.clips import packaging
    settings = SimpleNamespace(titles=SimpleNamespace(max_hashtags=5))
    streamer = SimpleNamespace(username="lacy", platform="twitch", display_name="Lacy")
    meta = {"youtube_title": "Lacy hit the desk", "description": "Lacy hit the desk way too hard.", "hashtags": []}
    choice = {"options": {"hashtags": "search", "description": "question"}}
    review = {"titles": {"question": "did she deserve that one?"}, "who": "", "game": ""}
    guessed = packaging.apply_packaging(meta, {}, review, streamer, settings, choice, transcript="ow that hurt chat")
    assert guessed["description"] == "Lacy hit the desk way too hard."
    review["titles"]["question"] = "would you have laughed?"
    kept = packaging.apply_packaging(meta, {}, review, streamer, settings, choice, transcript="ow that hurt chat")
    assert kept["description"] == "would you have laughed?" and kept["hashtags"][0] == "#lacy"


def test_the_caption_sentence_names_the_streamer():
    """TikTok search matches caption words, so the caption sentence always carries the streamer's name."""
    from src.clips import titles
    from src.clips.settings import TitleSettings
    transcript = "chat told me to spam the kitty so I spammed the kitty and got banned"
    review = {"titles": {"hook": ["Chat told Jason to spam the kitty"], "youtube": ["Jason spammed the kitty and got banned"],
                         "tiktok": "chat told him to spam the kitty and it got banned"}, "game": ""}
    result = titles.choose_titles(review, transcript, "Jason", "jasontheween", "twitch", [], [], TitleSettings(), [])
    assert "jason" in result["tiktok_description"].lower()


# ---------------------------------------------------------------------------
# Titles never state what the clip does not support (review of 53 drafts, 2026-12-08)
# ---------------------------------------------------------------------------

def test_an_invented_place_or_number_loses_to_a_clean_idea():
    """ "Bali" or "9" that nobody said may not win, even with a higher score otherwise (drafts 153, 155)."""
    from src.clips import titles
    transcript = "we are going on the trip next week and I already packed everything chat"
    best, scored = titles.pick_best(["Jason already packed everything for the Bali trip next week",
                                     "Jason packed for the trip"], transcript, ["Jason"], [], 12)
    assert best == "Jason packed for the trip"
    assert any("not in the clip" in problem for problem in scored[0]["problems"])


def test_words_in_quote_marks_must_have_been_said():
    """A "quote" nobody said is a misquote (draft 161); a real one is fine; one quoted word is not a claim."""
    from src.clips import titles
    transcript = "bro I never said that at all, you made that up"
    assert titles.misquotes('Ron: "I never said that"', transcript) == []
    assert titles.misquotes('Ron: "I hate this game"', transcript) == ["I hate this game"]
    assert titles.misquotes('Ron got called "bro"', transcript) == []
    best, _ = titles.pick_best(['Ron: "I hate this game"', "Ron says chat made that up"], transcript, ["Ron"], [], 12)
    assert best == "Ron says chat made that up"


def test_an_unsupported_only_idea_falls_back_to_the_clips_own_words():
    """When every model idea has a wrong fact, the title is a real quote from the clip, never the wrong idea."""
    from src.clips import titles
    from src.clips.settings import TitleSettings
    transcript = "I am going on the trip next week. I already packed everything chat."
    review = {"titles": {"hook": ["Jason is flying to Bali"], "youtube": ["Jason packed everything for the Bali trip"],
                         "tiktok": "Jason packed everything for the Bali trip"}, "game": ""}
    result = titles.choose_titles(review, transcript, "Jason", "jasontheween", "twitch", [], [], TitleSettings(), [])
    assert "Bali" not in result["youtube_title"] and "Bali" not in result["hook_text"]
    assert "Bali" not in result["tiktok_description"]
    assert result["title_method"].startswith("quote from the clip")
    # The fallback does not say WHO spoke: code cannot know (drafts 177, 181, 182).
    assert result["youtube_title"].startswith("On Jason's stream: ")


def test_a_question_with_an_invented_detail_is_not_used_as_the_caption():
    """The viewer question may not add a name or number the clip never mentions."""
    from types import SimpleNamespace
    from src.clips import packaging
    settings = SimpleNamespace(titles=SimpleNamespace(max_hashtags=5))
    streamer = SimpleNamespace(username="jasontheween", platform="twitch", display_name="Jason")
    meta = {"youtube_title": "Jason packed for the trip", "description": "Jason packed for the trip.", "hashtags": []}
    choice = {"options": {"hashtags": "minimal", "description": "question"}}
    review = {"titles": {"question": "would you go to Bali with Jason?"}, "who": "Jason", "game": ""}
    result = packaging.apply_packaging(meta, {}, review, streamer, settings, choice, transcript="I packed for the trip")
    assert result["description"] == "Jason packed for the trip."


def test_the_editor_is_told_who_said_it_and_only_facts():
    """The title rules in the editor prompt cover the two biggest title errors found in review."""
    from src.clips import editor
    source = open(editor.__file__, encoding="utf-8").read()
    assert "WHO SAID IT" in source and "ONLY FACTS FROM THE LINES" in source


def test_title_fallbacks_prefer_the_context_line_then_the_real_punchline():
    """No usable title idea: a clean context line is used first, then the punchline as said, then the last sentence."""
    from src.clips import titles
    from src.clips.settings import TitleSettings
    transcript = "I am going on the trip next week. Okay so anyway. I packed nine pairs of socks chat."
    review = {"titles": {"hook": ["Jason explains the packing for the trip"],
                         "youtube": ["Jason packed everything for the Bali trip"], "tiktok": ""},
              "punchline": "I packed nine pairs of socks chat", "game": ""}
    with_hook = titles.choose_titles(review, transcript, "Jason", "jasontheween", "twitch", [], [], TitleSettings(), [])
    assert with_hook["youtube_title"] == "Jason explains the packing for the trip"
    assert with_hook["title_method"].startswith("context line")
    review["titles"]["hook"] = ["Jason is flying to Bali"]
    with_punchline = titles.choose_titles(review, transcript, "Jason", "jasontheween", "twitch", [], [], TitleSettings(), [])
    assert with_punchline["youtube_title"] == 'On Jason\'s stream: "I packed nine pairs of socks chat"'
    # A punchline the model changed is not in the clip, so it is never shown as a quote.
    assert titles.punchline_quote("I packed ninety pairs of socks", transcript, 10) == ""
    assert titles.punchline_quote("", transcript, 10) == ""


def test_the_game_on_screen_and_current_stories_are_known_names():
    """A title may name the game or a current story even when nobody says it out loud (drafts 156, 164)."""
    from src.clips import titles
    from src.clips.settings import TitleSettings
    transcript = "GT is pride game of the year chat I am telling you right now it is over for everybody"
    idea = "Jason says GTA 6 already won game of the year"
    review = {"titles": {"hook": [], "youtube": [idea], "tiktok": ""}, "game": "GTA 6"}
    result = titles.choose_titles(review, transcript, "Jason", "jasontheween", "twitch", [], [], TitleSettings(), [])
    assert result["youtube_title"] == idea
    # The same idea with no game named by the editor, but the story on the channel's list.
    review["game"] = ""
    result = titles.choose_titles(review, transcript, "Jason", "jasontheween", "twitch", [], [], TitleSettings(), [],
                                  topic_names=["GTA 6"])
    assert result["youtube_title"] == idea
    # With neither, the "6" nobody said still blocks the idea.
    result = titles.choose_titles(review, transcript, "Jason", "jasontheween", "twitch", [], [], TitleSettings(), [])
    assert result["youtube_title"] != idea


def test_a_title_may_not_call_someone_an_npc_unless_the_clip_does():
    """Friends in voice chat were titled "GTA 6 NPC" (draft 164): the label must be said in the clip."""
    from src.clips import titles
    transcript = "what about your kid what if he comes out like why is my nose not like yours dad"
    assert titles.unsupported_names("This NPC interaction is so awkward", transcript, ["StableRonaldo"]) == ["NPC"]
    assert titles.unsupported_names("This NPC interaction is so awkward", "bro this npc is so awkward",
                                    ["StableRonaldo"]) == []
    best, scored = titles.pick_best(["This GTA 6 NPC interaction is so awkward", "Ron's friend asked about the kid's nose"],
                                    transcript, ["StableRonaldo", "Ron", "GTA 6"], [], 12)
    assert best == "Ron's friend asked about the kid's nose"
