# =============================================================
# src/clips/names.py — the right names for the people in a clip
#
# Speech recognition mishears names ("Lacey" for Lacy, "Agers" for
# Ajerss), and the editor model copied those spellings into titles,
# captions and the words on screen. The channel YAML lists the people
# who often appear, with their correct spelling and the ways they are
# misheard (`people:`). This file:
#
#   1. fixes misheard names in timed words (captions, the editor's
#      transcript) and in plain text (titles, captions),
#   2. finds which other approved streamers are named in a recording
#      (a group stream: their voices are on the streamer's microphone),
#   3. writes the short "who is who" note the editor model reads.
# =============================================================

import re

# Characters that are part of a word; anything else around a word is punctuation.
WORD_CHARACTER = r"[A-Za-z0-9]"


def people_list(settings):
    """
    List everyone with a known spelling: the channel's people plus every approved streamer.

    Args:
        settings (ClipChannelSettings): The channel settings (people and streamers).

    Returns:
        list[dict]: {"name", "heard_as", "heard_as_capitalized", "who", "confirmed",
                     "streamer" (True for an approved streamer)}.
    """
    people = []
    names = set()
    streamer_names = set()
    for streamer in settings.streamers:
        streamer_names.add((streamer.display_name or streamer.username).lower())
    for person in settings.people:
        people.append({"name": person.name, "heard_as": list(person.heard_as),
                       "heard_as_capitalized": list(person.heard_as_capitalized), "who": person.who,
                       "confirmed": person.confirmed, "streamer": person.name.lower() in streamer_names})
        names.add(person.name.lower())
    for streamer in settings.streamers:
        name = streamer.display_name or streamer.username
        if name.lower() in names:
            continue
        people.append({"name": name, "heard_as": [], "heard_as_capitalized": [], "who": "streamer (approved)",
                       "confirmed": True, "streamer": True})
        names.add(name.lower())
    return people


def spellings(people):
    """
    List every misheard spelling with its correct name, longest first.

    Longest first, so "Stable Ronald" is fixed before a shorter spelling could match part of it.

    Args:
        people (list[dict]): From people_list().

    Returns:
        list[tuple]: (misheard spelling, correct name, True when only a capitalised word matches).
    """
    pairs = []
    for person in people:
        for heard in person["heard_as"]:
            pairs.append((heard, person["name"], False))
        for heard in person["heard_as_capitalized"]:
            pairs.append((heard, person["name"], True))
    pairs.sort(key=lambda pair: len(pair[0]), reverse=True)
    return pairs


def spelling_pattern(heard, capitalized):
    """
    Build the regular expression that finds one misheard spelling as whole words.

    Args:
        heard (str): For example "Stable Ronald".
        capitalized (bool): True = the first letter must be a capital; the rest may be any case.

    Returns:
        re.Pattern: Matches the spelling, with any spaces between its words.
    """
    words = []
    for word in heard.split():
        words.append(re.escape(word))
    body = r"\s+".join(words)
    if capitalized:
        # "(?i:...)" ignores case for the rest only: "Clicks" and "CLICKS" match, "clicks" does not.
        body = re.escape(heard[0]) + "(?i:" + body[len(re.escape(heard[0])):] + ")"
        flags = 0
    else:
        flags = re.IGNORECASE
    return re.compile(r"(?<!" + WORD_CHARACTER + r")" + body + r"(?!" + WORD_CHARACTER + r")", flags)


def fix_names(text, people):
    """
    Replace misheard names in a piece of text with the right spelling.

    Args:
        text (str): A title, caption or transcript line.
        people (list[dict]): From people_list().

    Returns:
        str: The text with every misheard spelling replaced ("Lacey's" becomes "Lacy's").
    """
    if not text:
        return text
    for heard, name, capitalized in spellings(people):
        text = spelling_pattern(heard, capitalized).sub(name, text)
    return text


def split_word(text):
    """
    Split a transcript word into its punctuation and its letters.

    Args:
        text (str): For example '"Lacey\'s,'.

    Returns:
        tuple[str, str, str]: (leading punctuation, the word, "'s" and trailing punctuation),
        for example ('"', "Lacey", "'s,").
    """
    match = re.match(r"^([^A-Za-z0-9]*)(.*?)((?:'s)?[^A-Za-z0-9]*)$", text, re.DOTALL)
    return match.group(1), match.group(2), match.group(3)


def matches_at(words, position, heard, capitalized):
    """
    Check whether a misheard spelling starts at this position in a list of timed words.

    Args:
        words (list[dict]): Timed words ({"word", "start", "end", ...}).
        position (int): Where to look.
        heard (str): The misheard spelling (one or more words).
        capitalized (bool): True = the first word must start with a capital.

    Returns:
        int: How many words the spelling covers, or 0 when it does not match here.
    """
    parts = heard.split()
    if position + len(parts) > len(words):
        return 0
    for offset, part in enumerate(parts):
        lead, core, trail = split_word(words[position + offset]["word"])
        if core.lower() != part.lower():
            return 0
        # Inside a name of several words there is no punctuation ("Stable, Ronald" is two things).
        if offset < len(parts) - 1 and trail:
            return 0
        if offset > 0 and lead:
            return 0
        if offset == 0 and capitalized and not core[:1].isupper():
            return 0
    return len(parts)


def fix_word_names(words, people):
    """
    Replace misheard names in timed words, keeping the timing.

    A name heard as two words ("Stable Ronald") becomes one word that lasts from the
    first word's start to the last word's end.

    Args:
        words (list[dict]): Timed words ({"word", "start", "end", ...}).
        people (list[dict]): From people_list().

    Returns:
        list[dict]: New word dicts (the input list is not changed).
    """
    pairs = spellings(people)
    if not pairs:
        return list(words)
    fixed = []
    position = 0
    while position < len(words):
        covered = 0
        name = ""
        for heard, correct, capitalized in pairs:
            covered = matches_at(words, position, heard, capitalized)
            if covered:
                name = correct
                break
        if not covered:
            fixed.append(dict(words[position]))
            position += 1
            continue
        lead = split_word(words[position]["word"])[0]
        trail = split_word(words[position + covered - 1]["word"])[2]
        word = dict(words[position])
        word["word"] = lead + name + trail
        word["end"] = words[position + covered - 1]["end"]
        fixed.append(word)
        position += covered
    return fixed


def named_in(text, name):
    """
    Say whether a name appears in a text as whole words (any letter case).

    Args:
        text (str): For example a transcript.
        name (str): For example "Lacy".

    Returns:
        bool: True when the name is there.
    """
    return spelling_pattern(name, False).search(text) is not None


def streamers_named(text, people, owner_name):
    """
    Find the other approved streamers whose names are said in a recording.

    When they are named, they are usually in the same room or call (a group stream),
    so their lines are on the owner's microphone too.

    Args:
        text (str): The recording's transcript, names already fixed.
        people (list[dict]): From people_list().
        owner_name (str): The streamer whose stream it is (left out).

    Returns:
        list[str]: Names in the order of the people list, for example ["Lacy", "Marlon"].
    """
    found = []
    for person in people:
        if not person["streamer"] or person["name"].lower() == owner_name.lower():
            continue
        if named_in(text, person["name"]):
            found.append(person["name"])
    return found


def people_note(people, owner_name, named_streamers):
    """
    Write the short note on who is who that the editor model reads before the transcripts.

    Args:
        people (list[dict]): From people_list().
        owner_name (str): The streamer whose stream it is.
        named_streamers (list[str]): From streamers_named().

    Returns:
        str: The note ("" when nobody is known), ending with a blank line.
    """
    if not people:
        return ""
    lines = ["Names (use these spellings; names in the transcript were already corrected):"]
    for person in people:
        line = f"- {person['name']}"
        if person["who"]:
            line += f": {person['who']}"
        lines.append(line)
    if named_streamers:
        lines.append(f"Other streamers named in this recording of {owner_name}'s stream: "
                     f"{', '.join(named_streamers)}. This is probably a group stream: their voices are on "
                     f"{owner_name}'s microphone too, so a line or event is not {owner_name}'s unless the lines show it.")
    return "\n".join(lines) + "\n\n"


def fix_review_names(review, people):
    """
    Fix misheard names in the editor model's review (who, summary, title ideas, question).

    Args:
        review (dict or None): One review from editor.review_candidates().
        people (list[dict]): From people_list().

    Returns:
        dict or None: A corrected copy (None stays None).
    """
    if not review:
        return review
    fixed = dict(review)
    for key in ("who", "what_happened", "event", "punchline", "why_funny"):
        if isinstance(fixed.get(key), str):
            fixed[key] = fix_names(fixed[key], people)
    titles = dict(fixed.get("titles") or {})
    for key, value in titles.items():
        if isinstance(value, str):
            titles[key] = fix_names(value, people)
        elif isinstance(value, list):
            titles[key] = [fix_names(str(item), people) for item in value]
    fixed["titles"] = titles
    return fixed


def spoken_part_of_notes(notes):
    """
    Cut the "What is said in this moment" section out of a clip's notes file.

    Args:
        notes (str): The whole notes file (maker.write_notes()).

    Returns:
        str: Only what was said ("" when the section is missing), so the title or the
        credit line in the notes never counts as someone being named.
    """
    marker = "## What is said in this moment"
    if marker not in notes:
        return ""
    return notes.split(marker, 1)[1].split("\n## ", 1)[0]


def group_stream_names(notes, settings, owner_name):
    """
    List the other approved streamers named in what is said in a clip (a group stream).

    Args:
        notes (str): The clip's notes file.
        settings (ClipChannelSettings): The channel settings (people and streamers).
        owner_name (str): The streamer whose stream it is.

    Returns:
        list[str]: For example ["Lacy", "Marlon"]; empty for a solo stream.
    """
    people = people_list(settings)
    return streamers_named(fix_names(spoken_part_of_notes(notes), people), people, owner_name)
