# =============================================================
# Tests for how a clip ends (src/clips/trimming.py), 2026-12-07.
#
# A frame-by-frame review of the 53 waiting drafts found the biggest
# fixable problem: clips ran on after the punchline (on average 12.8 s,
# up to 51 s: drafts 148, 161, 165) or stopped in the middle of a sentence.
# Now the editor model quotes the punchline word for word, the clip ends
# just after that sentence (plus a quick reply), and an ending never
# lands inside a sentence or on the first word of a new one.
# =============================================================

from src.clips import editor, trimming
from src.clips.settings import TrimSettings


def timed(text, start=0.0, step=0.5):
    """Evenly spaced timed words, e.g. timed("hi there.", 3.0)."""
    words = []
    time = start
    for word in text.split():
        words.append({"word": word, "start": round(time, 2), "end": round(time + step * 0.8, 2)})
        time += step
    return words


def setup_then_punchline_then_chatter():
    """About 12 s of setup, the punchline at about 12-14 s, then 20 s of unrelated talk (draft 148)."""
    words = timed("so this kid joins the call and he says he is thirteen years old right now.", 0.0, 0.8)
    words += timed("You are banned from the stream forever bro.", 12.0, 0.3)
    words += timed("Okay anyway what is your real name and where are you from and how old are you really "
                   "and what games do you play and who is your favourite streamer on the whole site", 15.0, 1.0)
    return words


def test_the_clip_ends_right_after_the_quoted_punchline():
    """Draft 148: it ran 26.8 s past the ban line; now it ends just after it (at the shortest allowed length)."""
    words = setup_then_punchline_then_chatter()
    plan = trimming.plan_trim(0.0, 39.0, words, [], [], None, TrimSettings(), 10,
                              punchline="You are banned from the stream forever bro")
    assert 14.0 <= plan["end"] <= 15.0
    assert "punchline" in plan["notes"][-1] or "trimmed" in plan["notes"][-1]


def test_without_a_quote_the_old_ending_is_kept():
    """No quote from the editor: nothing is cut on a guess."""
    words = setup_then_punchline_then_chatter()
    plan = trimming.plan_trim(0.0, 39.0, words, [], [], None, TrimSettings(), 10)
    assert plan["end"] > 30


def test_a_quote_that_is_not_in_the_clip_changes_nothing():
    """A made-up quote is ignored (at least 60% of its words must be found together)."""
    words = setup_then_punchline_then_chatter()
    plan = trimming.plan_trim(0.0, 39.0, words, [], [], None, TrimSettings(), 10,
                              punchline="pineapple pizza is a crime against humanity")
    assert plan["end"] > 30


def test_short_clips_keep_the_shortest_length_and_end_on_a_finished_sentence():
    """A punchline 12 s in with an 18 s minimum: the clip runs to the first full stop after 18 s, not mid-word."""
    words = timed("setup line one. and the joke is here.", 0.0, 1.0)
    words += timed("Ha ha that was good. Next topic now please. More talk follows here.", 9.0, 1.0)
    plan = trimming.plan_trim(0.0, 30.0, words, [], [], None, TrimSettings(), 18, punchline="and the joke is here")
    assert plan["end"] <= 30.0
    kept = [word for word in words if word["end"] <= plan["end"]]
    assert plan["end"] - plan["start"] >= 18 - 0.5
    assert kept[-1]["word"].endswith(".")


def test_the_punchline_sentence_is_finished_even_past_the_window():
    """The editor's end fell inside the punchline sentence: the ending moves a little later to finish it."""
    words = timed("long setup goes on and on and on.", 0.0, 1.0) + timed("and then he said the funniest thing ever.", 8.0, 0.5)
    plan = trimming.plan_trim(0.0, 10.0, words, [], [], None, TrimSettings(), 5, punchline="he said the funniest thing ever")
    assert plan["end"] > 10.0 and plan["end"] <= 14.0


def test_a_quick_reply_to_the_punchline_is_kept():
    """'LMAO bro what.' right after the punchline is the reaction: it stays."""
    words = timed("setup setup setup setup setup setup.", 0.0, 1.0)
    words += timed("You smell like Chipotle.", 6.0, 0.4) + timed("LMAO bro what.", 7.9, 0.3)
    words += timed("anyway let me tell you about my day at the store it was long.", 12.0, 0.6)
    plan = trimming.plan_trim(0.0, 25.0, words, [], [], None, TrimSettings(), 5, punchline="You smell like Chipotle")
    kept = [word["word"] for word in words if word["end"] <= plan["end"]]
    assert kept[-1] == "what." and "anyway" not in kept


def test_the_tail_never_takes_the_first_word_of_a_new_sentence():
    """Draft 161 would have ended on '... I': the tail stops before the next word starts."""
    words = timed("setup setup setup setup.", 0.0, 1.0) + timed("I got a lawyer.", 5.0, 0.3)
    # The next sentence is too long to be a quick reply, and it starts inside the 1 s tail.
    words += timed("I mean it I really really mean it this time.", 6.5, 0.4)
    plan = trimming.plan_trim(0.0, 20.0, words, [], [], None, TrimSettings(), 3, punchline="I got a lawyer")
    assert plan["end"] < 6.5


def test_an_ending_inside_a_sentence_moves_back_to_the_last_finished_one():
    """Drafts 138, 139, 165 ended mid-sentence; now the cut moves back (at most 6 s)."""
    words = timed("This is the setup. The joke lands right here.", 0.0, 1.0) + timed("and then we went to the", 9.5, 0.5)
    plan = trimming.plan_trim(0.0, 12.0, words, [], [], None, TrimSettings(), 3)
    kept = [word["word"] for word in words if word["end"] <= plan["end"]]
    assert kept[-1] == "here."


def test_punchline_index_tolerates_small_transcription_differences():
    """The editor's quote and Whisper differ a little ('fucking' masked, punctuation)."""
    words = timed("I thought I smelled Chipotle bull it was my f***ing pits, bro. All right chat.", 0.0, 0.4)
    index = trimming.punchline_index(words, "it was my fucking pits bro")
    assert words[index]["word"] == "bro."


def test_the_editor_review_keeps_the_punchline():
    """The model's answer carries the quote through clean_review()."""
    answer = {"reviews": [{"id": 1, "keep": True, "start": 1.0, "end": 9.0, "punchline": "it was my pits bro"}]}
    review = editor.clean_review(answer, 1)[0]
    assert review["punchline"] == "it was my pits bro"
