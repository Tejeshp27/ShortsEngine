# =============================================================
# src/clips/trimming.py — tighten a chosen moment like a human editor
#
# What it does (all decisions are measured, then explained in the clip's
# decision log):
#   - Opening: starts just before the first spoken line, skipping a lone
#     filler word ("um", "okay so") followed by a pause.
#   - Dead air: a silent gap between lines longer than `max_dead_air_seconds`
#     is shortened to `keep_gap_seconds` — UNLESS something is happening in
#     it (laughter, a scream, big on-screen motion) or it is the pause right
#     before the payoff (comedic timing), which may stay up to
#     `comedic_pause_seconds`. At most `max_cuts` jump cuts per clip, so it
#     never feels over-edited.
#   - Ending: ends `reaction_tail_seconds` after the payoff line; if people
#     are still laughing, keeps the laugh (up to `max_tail_seconds`).
#     When the editor model quoted the punchline, the clip ends at the end of
#     that sentence plus a quick reply to it (drafts ran 8-40 s past the
#     punchline: 148, 161, 159). It never ends mid-sentence: a cut that would
#     land inside a sentence moves back to the last finished one.
#
# Research (research/VIRAL_CONTENT_RESEARCH.md): good clips open on the setup
# line and end on the reaction within about a second; editors cut silence
# but "never inside a laugh". auto-editor-style loudness cutting was rejected
# because it removes comedic pauses.
# =============================================================

FILLER_OPENERS = {"um", "uh", "so", "okay", "ok", "alright", "like", "yeah", "anyway", "and", "but"}
# A pause this long between two words also ends a sentence (speech-to-text
# often leaves out the full stop in fast talk).
SENTENCE_PAUSE_SECONDS = 0.6
# A short answer right after the punchline ("bro", "LMAO what") is part of the
# reaction and is kept when it starts this soon and has at most this many words.
REPLY_GAP_SECONDS = 1.0
REPLY_MAX_WORDS = 6
# An ending is moved back to the last finished sentence only when that loses
# at most this many seconds (otherwise the long sentence is kept whole).
MAX_SENTENCE_BACKTRACK_SECONDS = 6.0
# ...and only when at least this share of the moment's talking is kept.
MIN_KEPT_SPEECH_SHARE = 0.7
# The ending may run this far past the editor's end to finish the punchline's sentence.
MAX_PUNCHLINE_EXTENSION_SECONDS = 4.0
# How far ahead a full stop is looked for before a pause is taken as the sentence's end.
SENTENCE_SEARCH_SECONDS = 8.0
# A clip may run this much past its planned end to finish the sentence being said.
MAX_FINISH_SENTENCE_SECONDS = 4.0
# Music near the start: speech-to-text writes sung lyrics between "♪" marks.
# A song this long that begins this soon after the start is cut off the opening
# (draft 171 opened on 24 s of a song before anyone talked about the pizza).
MUSIC_MARK = "♪"
MIN_OPENING_SONG_SECONDS = 6.0
OPENING_SONG_WITHIN_SECONDS = 8.0


def plain(text):
    """
    Lower-case a word and remove punctuation around it.

    Args:
        text (str): A word, e.g. "Okay,".

    Returns:
        str: "okay".
    """
    return text.strip(" .,!?\"'…-").lower()


def words_inside(words, start, end):
    """
    Return the words that lie inside a window.

    Args:
        words (list[dict]): Timed words.
        start (float): Window start.
        end (float): Window end.

    Returns:
        list[dict]: The words, in time order.
    """
    inside = []
    for word in words:
        if word["end"] > start and word["start"] < end:
            inside.append(word)
    return inside


def something_happens(sounds, motion, gap_start, gap_end, volume=None, talk_level=None):
    """
    Check whether a gap without speech still contains a laugh, scream or big action.

    Args:
        sounds (list[dict]): Per-second sound chances (may be empty).
        motion (list[float]): Per-second picture change (may be empty).
        gap_start (float): Gap start, in source seconds.
        gap_end (float): Gap end.
        volume (list[float]): Per-second loudness in dB (may be empty or None).
        talk_level (float or None): Typical loudness while people talk in this clip.

    Returns:
        bool: True when the gap should be kept.
    """
    from src.clips.ranking import gap_is_reaction

    # A gap about as loud as the talking is a reaction (laughing, screaming,
    # a crowd) even when the sound model misses it. The TikTok study found
    # the model rarely hears laughter under game sound, and that breakout
    # clips have MORE of these loud wordless beats (TIKTOK_CONTENT_RESEARCH.md 2.2).
    if volume and talk_level is not None and gap_is_reaction(gap_start, gap_end, volume, talk_level, []):
        return True
    for second in range(int(gap_start), int(gap_end) + 1):
        if second < len(sounds):
            chances = sounds[second]
            if chances.get("laughter", 0) >= 0.3 or chances.get("scream", 0) >= 0.35 or chances.get("cheer", 0) >= 0.35:
                return True
        if second < len(motion) and motion[second] >= 0.12:
            return True
    return False


def opening_start(start, end, spoken, lead_seconds):
    """
    Choose where the clip starts: just before the first real line.

    Args:
        start (float): The chosen start.
        end (float): The chosen end.
        spoken (list[dict]): Words inside the moment.
        lead_seconds (float): Sound kept before the first word.

    Returns:
        tuple: (new start, note or "").
    """
    if not spoken:
        return start, ""
    first = 0
    # Skip one lone filler word followed by a pause ("Okay... so the thing is").
    if (len(spoken) > 2 and plain(spoken[0]["word"]) in FILLER_OPENERS
            and spoken[1]["start"] - spoken[0]["end"] >= 0.5):
        first = 1
    new_start = max(start, spoken[first]["start"] - lead_seconds)
    if new_start - start < 0.3:
        return start, ""
    note = f"Opening trimmed {new_start - start:.1f}s to the first line"
    if first == 1:
        note += " (skipped filler '" + spoken[0]["word"] + "')"
    return round(new_start, 2), note


def ends_sentence(spoken, index):
    """
    Check whether a word finishes a sentence.

    Args:
        spoken (list[dict]): Timed words.
        index (int): Which word.

    Returns:
        bool: True when the word ends with . ! ? (or …), or a clear pause follows it.

    Example:
        "bro." → True; "the" followed 0.1 s later by "monitor" → False.
    """
    text = spoken[index]["word"].strip(" \"'-”’)")
    if text.endswith((".", "!", "?", "…")):
        return True
    if index + 1 < len(spoken) and spoken[index + 1]["start"] - spoken[index]["end"] >= SENTENCE_PAUSE_SECONDS:
        return True
    return False


def normal_words(text):
    """
    Split a line into plain lower-case words, for comparing quotes with the transcript.

    Args:
        text (str): Any text, e.g. "Bro, it was my PITS!".

    Returns:
        list[str]: ["bro", "it", "was", "my", "pits"].
    """
    found = []
    for word in text.split():
        cleaned = plain(word).replace("*", "")
        if cleaned:
            found.append(cleaned)
    return found


def punchline_index(spoken, quote):
    """
    Find the word where the editor's quoted punchline ends in the transcript.

    The quote is matched word by word and in order, allowing small transcription
    differences: the best stretch must contain at least 60% of the quote's words.

    Args:
        spoken (list[dict]): Timed words (in time order).
        quote (str): The punchline as the editor model copied it.

    Returns:
        int or None: Index of the last matching word, or None when not found.

    Example:
        quote "it was my pits" in "... smelled at Chipotle, it was my fucking pits, bro" → index of "pits,".
    """
    wanted = normal_words(quote or "")
    if len(wanted) < 2:
        return None
    heard = []
    for word in spoken:
        heard.append(plain(word["word"]).replace("*", ""))
    best_index = None
    best_hits = 0
    # Slide a window a little longer than the quote over the transcript.
    width = len(wanted) + 2
    for first in range(len(heard)):
        window = heard[first:first + width]
        hits = 0
        last_hit = None
        # Match the quote's words IN ORDER (a word may be missing or misheard),
        # so a repeated word just after the line ("... lawyer. I") is not counted.
        next_wanted = 0
        for position, word in enumerate(window):
            if word in wanted[next_wanted:]:
                next_wanted = wanted.index(word, next_wanted) + 1
                hits += 1
                last_hit = first + position
        if last_hit is not None and hits > best_hits:
            best_hits = hits
            best_index = last_hit
    if best_hits < 0.6 * len(wanted):
        return None
    return best_index


def has_end_mark(word):
    """
    Check whether a word ends with a full stop, ! , ? or ….

    Args:
        word (dict): A timed word.

    Returns:
        bool: True for "bro." or "what?", False for "the" or "okay,".
    """
    return word["word"].strip(" \"'-”’)").endswith((".", "!", "?", "…"))


def sentence_end_index(spoken, index):
    """
    Find the word that finishes the sentence containing spoken[index].

    A full stop, ! or ? within SENTENCE_SEARCH_SECONDS is trusted first; a
    pause after a word is only used when there is none (people also pause
    in the middle of a sentence: "I... I got a lawyer").

    Args:
        spoken (list[dict]): Timed words.
        index (int): A word inside the sentence.

    Returns:
        int: Index of the sentence's last word (the last word when none finishes it).
    """
    for position in range(index, len(spoken)):
        if spoken[position]["end"] - spoken[index]["end"] > SENTENCE_SEARCH_SECONDS:
            break
        if has_end_mark(spoken[position]):
            return position
    for position in range(index, len(spoken)):
        if ends_sentence(spoken, position):
            return position
    return len(spoken) - 1


def with_quick_reply(spoken, index):
    """
    Include a short answer that comes right after the punchline ("bro what", "LMAO").

    Args:
        spoken (list[dict]): Timed words.
        index (int): The punchline sentence's last word.

    Returns:
        int: The last word to keep (the reply's last word, or index when there is none).
    """
    if index + 1 >= len(spoken):
        return index
    if spoken[index + 1]["start"] - spoken[index]["end"] > REPLY_GAP_SECONDS:
        return index
    reply_end = sentence_end_index(spoken, index + 1)
    if reply_end - index > REPLY_MAX_WORDS:
        return index
    return reply_end


def finished_sentence_end(spoken, protect_until=None):
    """
    Where the talking inside a moment last finished a sentence.

    Args:
        spoken (list[dict]): Words inside the moment.
        protect_until (float or None): Never end before this time (the punchline).

    Returns:
        float: The end time of the last finished sentence, or of the last word when
               the last word finishes one or moving back would lose too much (more than
               MAX_SENTENCE_BACKTRACK_SECONDS, or below MIN_KEPT_SPEECH_SHARE of the talking).
    """
    last = len(spoken) - 1
    if has_end_mark(spoken[last]):
        return spoken[last]["end"]
    talking = spoken[last]["end"] - spoken[0]["start"]
    for index in range(last - 1, -1, -1):
        if spoken[last]["end"] - spoken[index]["end"] > MAX_SENTENCE_BACKTRACK_SECONDS:
            break
        if spoken[index]["end"] - spoken[0]["start"] < MIN_KEPT_SPEECH_SHARE * talking:
            break
        if protect_until is not None and spoken[index]["end"] < protect_until:
            break
        if ends_sentence(spoken, index):
            return spoken[index]["end"]
    return spoken[last]["end"]


def punchline_end(spoken, after_end, end, quote):
    """
    The time the punchline's sentence (plus a quick reply) ends, or None.

    Args:
        spoken (list[dict]): Words inside the moment.
        after_end (list[dict]): The words right after the moment (to finish a sentence).
        end (float): The moment's chosen end.
        quote (str or None): The editor's quoted punchline.

    Returns:
        float or None: Seconds in source time; None when there is no quote or it was not found.
    """
    if not quote:
        return None
    words = list(spoken) + list(after_end)
    index = punchline_index(words, quote)
    if index is None:
        return None
    last = with_quick_reply(words, sentence_end_index(words, index))
    return min(words[last]["end"], end + MAX_PUNCHLINE_EXTENSION_SECONDS)


def ending_end(start, end, spoken, sounds, payoff_time, tail_seconds, max_tail_seconds, punchline_time=None,
               all_words=None):
    """
    Choose where the clip ends: shortly after the payoff/last line, keeping a laugh.

    Args:
        start (float): The (new) start.
        end (float): The chosen end.
        spoken (list[dict]): Words inside the moment.
        sounds (list[dict]): Per-second sound chances.
        payoff_time (float or None): When the payoff happens, if known.
        tail_seconds (float): Normal reaction time kept after the last line.
        max_tail_seconds (float): Longest tail when laughter continues.
        punchline_time (float or None): When the editor's quoted punchline sentence
            (and a quick reply to it) ends, from punchline_end(). It may lie a little
            after `end` (the sentence is finished then).
        all_words (list[dict] or None): Every timed word; the tail after the last
            line then stops just before the next word starts, so a clip never ends
            on the first word of a new sentence ("... is his. I").

    Returns:
        tuple: (new end, note or "").
    """
    if not spoken:
        return end, ""
    limit = end
    if punchline_time is not None and punchline_time > start:
        # End on the punchline, not wherever the moment's window ran out.
        last_line_end = punchline_time
        limit = max(end, punchline_time + tail_seconds)
        reason = "after the punchline"
    else:
        last_line_end = finished_sentence_end(spoken, payoff_time)
        reason = "after the payoff"
        if last_line_end < spoken[-1]["end"]:
            reason = "after the last finished sentence"
    if punchline_time is None and payoff_time is not None and payoff_time > last_line_end:
        last_line_end = min(end, payoff_time)
    new_end = min(limit, last_line_end + tail_seconds)
    # Keep laughing that continues after the last line.
    second = int(new_end)
    while second < len(sounds) and second < last_line_end + max_tail_seconds and second < limit:
        if sounds[second].get("laughter", 0) >= 0.3:
            new_end = min(limit, second + 1.0)
        second += 1
    for word in all_words or []:
        if last_line_end + 0.05 < word["start"] < new_end:
            new_end = max(last_line_end + 0.3, word["start"] - 0.05)
            break
    if new_end > end:
        return round(new_end, 2), f"Ending moved {new_end - end:.1f}s later to finish the punchline"
    if end - new_end < 0.4:
        return end, ""
    return round(new_end, 2), f"Ending trimmed {end - new_end:.1f}s {reason}"


def is_finished(words, index):
    """
    Check whether words[index] ends a sentence.

    Unlike ends_sentence(), the transcript running out does not count as a
    pause: "push it to the" at the very end of the footage is unfinished.

    Args:
        words (list[dict]): Timed words, in order.
        index (int): Which word.

    Returns:
        bool: True after . ! ? (or …), or when a real pause follows before the next word.
    """
    if has_end_mark(words[index]):
        return True
    following = index + 1
    if following >= len(words):
        return False
    return words[following]["start"] - words[index]["end"] >= SENTENCE_PAUSE_SECONDS


def end_after_word(words, index, tail_seconds):
    """
    Return an end time a moment after words[index], stopping before the next word starts.

    Args:
        words (list[dict]): Timed words, in order.
        index (int): The last word to keep.
        tail_seconds (float): Reaction time to keep after it.

    Returns:
        float: Seconds in source time.
    """
    end = words[index]["end"] + tail_seconds
    following = index + 1
    if following < len(words):
        # Stop just before the next word. Whisper often gives back-to-back
        # words (no gap): then end exactly on the last kept word.
        end = min(end, words[following]["start"] - 0.05)
        end = max(end, words[index]["end"])
    return round(end, 2)


def finish_on_sentence(start, end, words, tail_seconds, earliest_end, latest_end, allow_shorten=True):
    """
    Move a clip's end so it never stops in the middle of a sentence (owner, 2026-12-20).

    The last word that starts before the end must finish a sentence and must
    not be cut off. When it doesn't, the clip first runs on to finish that
    sentence, up to MAX_FINISH_SENTENCE_SECONDS later; when the sentence goes
    on longer than that, it ends after the last finished sentence instead
    (at most MAX_SENTENCE_BACKTRACK_SECONDS earlier; else the end stays).

    Args:
        start (float): The clip's start in source seconds.
        end (float): The planned end.
        words (list[dict]): Every timed word (source time).
        tail_seconds (float): Reaction time kept after the last word.
        earliest_end (float): Never end before this (shortest length, punchline).
        latest_end (float): Never end after this (longest length).
        allow_shorten (bool): False for an end the owner set: it may only move later.

    Returns:
        tuple: (new end, note or "" when nothing changed).
    """
    words = sorted(words, key=lambda word: word["start"])
    last = None
    for index, word in enumerate(words):
        if start <= word["start"] < end - 0.05:
            last = index
    if last is None:
        return end, ""
    cut_off = words[last]["end"] > end + 0.05
    if not cut_off and is_finished(words, last):
        return end, ""

    # Run on to finish the sentence, when that is close.
    for index in range(last, len(words)):
        if words[index]["end"] - end > MAX_FINISH_SENTENCE_SECONDS:
            break
        if is_finished(words, index):
            new_end = min(end_after_word(words, index, tail_seconds), latest_end)
            if new_end >= words[index]["end"]:
                return new_end, f"Ending moved {new_end - end:.1f}s later to finish the sentence"
            break
    if not allow_shorten:
        return end, ""

    # Otherwise end after the last sentence that was finished, unless that
    # would throw away more than MAX_SENTENCE_BACKTRACK_SECONDS of the clip.
    for index in range(last - 1, -1, -1):
        if words[index]["end"] < earliest_end or words[index]["start"] < start:
            break
        if end - words[index]["end"] > MAX_SENTENCE_BACKTRACK_SECONDS:
            break
        if is_finished(words, index):
            new_end = end_after_word(words, index, tail_seconds)
            return new_end, f"Ending moved {end - new_end:.1f}s earlier to the last finished sentence"
    return end, ""


def song_end_time(spoken, start):
    """
    Find the end of a song that plays right at the start of a clip.

    Speech-to-text writes sung lyrics between "♪" marks ("pieces?♪ This kid
    that come outside♪♪ ... reverses♪"). Each mark opens or closes a song.

    Args:
        spoken (list[dict]): Words inside the moment.
        start (float): The clip's start (source seconds).

    Returns:
        float or None: When the first word after the song starts, or None when
        no song of at least MIN_OPENING_SONG_SECONDS begins within
        OPENING_SONG_WITHIN_SECONDS of the start.
    """
    inside = False
    song_start = None
    for index, word in enumerate(spoken):
        was_inside = inside
        # An odd number of marks opens or closes a song ("outside♪♪" closes one line and opens the next).
        if word["word"].count(MUSIC_MARK) % 2 == 1:
            inside = not inside
        if not was_inside and inside and song_start is None:
            # The song begins with this word (its mark is at the end of it). Its start
            # is used: speech-to-text stretches the word over the music (2.1-11.0 s in 171).
            song_start = word["start"]
        if was_inside and not inside and song_start is not None:
            # This word closes the song: the talking starts with the next word.
            if index + 1 >= len(spoken):
                return None
            next_start = spoken[index + 1]["start"]
            if song_start - start <= OPENING_SONG_WITHIN_SECONDS and next_start - song_start >= MIN_OPENING_SONG_SECONDS:
                return next_start
            return None
    return None


def after_opening_song(start, end, spoken, punchline_time, lead_seconds, minimum_length):
    """
    Move the start past a song that plays before anyone talks.

    The start only moves later, never past the punchline, and the clip keeps
    its shortest allowed length.

    Args:
        start (float): The start after opening_start().
        end (float): The chosen end.
        spoken (list[dict]): Words inside the moment.
        punchline_time (float or None): When the punchline's sentence ends.
        lead_seconds (float): Sound kept before the first word.
        minimum_length (float): The shortest allowed clip.

    Returns:
        tuple: (new start, note or "").

    Example:
        A 24 s song, then "This right here smells like dog food" at 26 s: the clip starts at 25.8 s.
    """
    song_end = song_end_time(spoken, start)
    if song_end is None:
        return start, ""
    new_start = round(max(start, song_end - lead_seconds), 2)
    if new_start - start < 0.3:
        return start, ""
    if punchline_time is not None and new_start >= punchline_time:
        return start, ""
    if max(end, punchline_time or end) - new_start < minimum_length:
        return start, ""
    return new_start, f"Opening moved {new_start - start:.1f}s later (cut a song before the talking)"


def plan_trim(start, end, words, sounds, motion, payoff_time, trim_settings, minimum_length, volume=None,
              punchline=None, maximum_length=None):
    """
    Work out the tightened clip: new start/end and which parts to keep.

    Args:
        start (float): Chosen start in the source, seconds.
        end (float): Chosen end.
        words (list[dict]): Timed words (source time).
        sounds (list[dict]): Per-second sound chances (may be empty).
        motion (list[float]): Per-second picture change (may be empty).
        payoff_time (float or None): When the payoff happens (from laughter or the editor).
        trim_settings (TrimSettings): Limits from the channel YAML.
        minimum_length (float): Never make the clip shorter than this.
        volume (list[float]): Per-second loudness in dB (optional); loud gaps are kept.
        punchline (str or None): The editor model's word-for-word quote of the
            punchline; the clip then ends just after it (see punchline_end()).
        maximum_length (float or None): Never make the clip longer than this.

    Returns:
        dict: {"start", "end", "ranges" (kept parts from the new start; one part
               means no jump cuts), "removed_seconds", "cuts", "notes"}.

    Example:
        Words at 10–12 s and 16–18 s with nothing between: the 4 s gap becomes 0.5 s.
    """
    notes = []
    spoken = words_inside(words, start, end)
    new_start, note = opening_start(start, end, spoken, trim_settings.lead_seconds)
    if note:
        notes.append(note)
    # The words just after the moment, to finish the punchline's sentence.
    after_end = []
    for word in words:
        if end <= word["start"] < end + MAX_PUNCHLINE_EXTENSION_SECONDS:
            after_end.append(word)
    punchline_time = punchline_end(spoken, after_end, end, punchline)
    new_start, note = after_opening_song(new_start, end, spoken, punchline_time, trim_settings.lead_seconds,
                                         minimum_length)
    if note:
        notes.append(note)
    new_end, note = ending_end(new_start, end, spoken, sounds, payoff_time,
                               trim_settings.reaction_tail_seconds, trim_settings.max_tail_seconds,
                               punchline_time, words)
    if note:
        notes.append(note)
    if new_end - new_start < minimum_length and punchline_time is not None and new_end <= end:
        # A punchline early in the moment: keep the clip at the shortest allowed
        # length after its start, instead of throwing the ending away (draft 148
        # ran 26 s past its punchline because trimming fell back to the whole window).
        shortest = new_start + minimum_length
        new_end = end
        for index, word in enumerate(spoken):
            # The first finished sentence at or after the shortest length (never mid-sentence).
            if word["end"] >= shortest and has_end_mark(word):
                new_end = min(end, word["end"] + trim_settings.reaction_tail_seconds)
                break
        notes = [f"Ending trimmed {end - new_end:.1f}s (kept the shortest allowed length after the punchline)"]
    if new_end - new_start < minimum_length:
        new_start, new_end = start, max(end, start + minimum_length)
        notes = ["Kept as chosen (trimming would make it too short)"]
    # Last: never stop in the middle of a sentence, and never cut the punchline.
    earliest_end = new_start + minimum_length
    if punchline_time is not None:
        earliest_end = max(earliest_end, punchline_time)
    elif payoff_time is not None and payoff_time < new_end:
        earliest_end = max(earliest_end, payoff_time)
    latest_end = new_end + MAX_FINISH_SENTENCE_SECONDS + trim_settings.reaction_tail_seconds
    if maximum_length is not None:
        latest_end = min(latest_end, new_start + maximum_length)
    finished_end, note = finish_on_sentence(new_start, new_end, words, trim_settings.reaction_tail_seconds,
                                            earliest_end, latest_end)
    if note:
        new_end = finished_end
        notes.append(note)
    spoken = words_inside(words, new_start, new_end)

    # The typical loudness while people talk, to recognise loud reaction gaps.
    talk_level = None
    if volume and spoken:
        talk_levels = []
        for word in spoken:
            second = int(word["start"])
            if second < len(volume):
                talk_levels.append(volume[second])
        if talk_levels:
            talk_levels.sort()
            talk_level = talk_levels[len(talk_levels) // 2]

    # Find gaps between lines that are only dead air.
    gaps = []
    for index in range(len(spoken) - 1):
        gap_start = spoken[index]["end"]
        gap_end = spoken[index + 1]["start"]
        length = gap_end - gap_start
        if length <= trim_settings.max_dead_air_seconds:
            continue
        if something_happens(sounds, motion, gap_start, gap_end, volume, talk_level):
            continue
        keep = trim_settings.keep_gap_seconds
        # The pause just before the payoff is part of the joke.
        if payoff_time is not None and 0 <= payoff_time - gap_end <= 4.0:
            if length <= trim_settings.comedic_pause_seconds:
                continue
            keep = trim_settings.comedic_pause_seconds
        gaps.append({"start": gap_start, "end": gap_end, "remove": length - keep, "keep": keep})
    # Only the longest few gaps are cut, so the clip is not over-edited.
    gaps.sort(key=removable_seconds, reverse=True)
    gaps = gaps[:trim_settings.max_cuts]
    gaps.sort(key=gap_start_of)

    ranges = []
    cursor = 0.0
    removed = 0.0
    for gap in gaps:
        cut_from = gap["start"] - new_start + gap["keep"] / 2
        cut_to = gap["end"] - new_start - gap["keep"] / 2
        if cut_to - cut_from < 0.3:
            continue
        ranges.append((round(cursor, 3), round(cut_from, 3)))
        cursor = cut_to
        removed += cut_to - cut_from
    ranges.append((round(cursor, 3), round(new_end - new_start, 3)))
    if removed and new_end - new_start - removed < minimum_length:
        ranges = [(0.0, round(new_end - new_start, 3))]
        removed = 0.0
    if removed:
        notes.append(f"Removed {removed:.1f}s of dead air in {len(ranges) - 1} cut(s); comedic pauses kept")
    return {"start": new_start, "end": new_end, "ranges": ranges, "removed_seconds": round(removed, 2),
            "cuts": len(ranges) - 1, "notes": notes}


def removable_seconds(gap):
    """
    Sorting key: how much a gap would shrink.

    Args:
        gap (dict): A gap.

    Returns:
        float: Seconds removable.
    """
    return gap["remove"]


def gap_start_of(gap):
    """
    Sorting key: when a gap starts.

    Args:
        gap (dict): A gap.

    Returns:
        float: Its start.
    """
    return gap["start"]
