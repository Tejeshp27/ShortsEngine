# =============================================================
# src/clips/titles.py — choose natural titles, captions and hashtags
#
# The editor model (editor.py) writes several title ideas from what
# actually happened. This file picks the best one with plain, testable
# rules, so titles stay specific and human instead of AI clickbait:
#
#   + specific: uses words that were really said / names who is in it
#   + short and readable; natural casing
#   - generic hype ("you won't believe", "insane", "goes crazy"...)
#   - more than one ALL-CAPS word or more than one emoji
#   - names or numbers that never appear in the clip (possible invention)
#   - nearly the same as a recent title (repeated formula)
#
# Four separate outputs, as the brief asks: on-screen hook text, YouTube
# Shorts title, TikTok description, and a few relevant hashtags.
# Research behind the rules: research/VIRAL_CONTENT_RESEARCH.md section 2.
# =============================================================

import re

# Phrases that make a title sound like generic AI clickbait (lower case).
BANNED_PHRASES = [
    "you won't believe", "you wont believe", "won't believe", "what happens next", "wait for it",
    "must watch", "goes crazy", "went crazy", "is insane", "was insane", "this was insane", "insane",
    "epic", "most epic", "not ready", "was not ready", "wasn't ready", "shocking", "will shock you",
    "mind blowing", "mind-blowing", "unbelievable", "gone wrong", "you need to see", "jaw-dropping",
    "lost his mind", "loses it", "loses his mind", "crazy moment", "craziest", "ultimate", "legendary moment",
]

# Phrases that were far more common in flop titles than hit titles in the
# within-channel YouTube study (VIRAL_CONTENT_RESEARCH.md section 9: "in GTA"
# 2.6x more common among flops). A small penalty, not a ban.
FLOP_PHRASES = ["in gta"]

# Bonus when a title names another person in the clip (not the streamer):
# TikTok breakouts were tied to people and stories viewers follow, and their
# posts named more of the other people (TIKTOK_CONTENT_RESEARCH.md 2.4d-e).
OTHER_PERSON_BONUS = 8

# Points lost by a title with a he/she-style word the clip never says. It used
# to be 15, which a specific title could out-score ("lacy hurts herself" was
# posted as a draft title for a streamer who is not a woman, draft 151).
GUESSED_PRONOUN_PENALTY = 25

# The words each pronoun setting allows (ApprovedStreamer.pronouns, set by the owner).
# "they" adds nothing: they/them/their are never treated as a guess.
PRONOUN_FORMS = {
    "he": ("he", "him", "his", "himself", "he's", "he'd", "he'll"),
    "she": ("she", "her", "hers", "herself", "she's", "she'd", "she'll"),
    "they": (),
}

# Labels a title may only give someone when the clip itself says so. Draft 164
# called the streamer's friends in voice chat a "GTA 6 NPC": the editor guessed
# that an unnamed voice was a game character.
GUESSED_LABELS = ["npc", "npcs", "bot", "bots"]

# Filler words that carry no information when checking specificity.
COMMON_WORDS = {
    "the", "a", "an", "and", "or", "but", "to", "of", "in", "on", "at", "for", "with", "his", "her", "their",
    "he", "she", "they", "it", "this", "that", "was", "is", "are", "be", "so", "too", "way", "after", "before",
    "about", "just", "really", "actually", "got", "get", "gets", "made", "make", "when", "what", "why", "how",
    "out", "up", "down", "bro", "him", "them", "had", "has", "have", "did", "does", "do", "not", "no", "all",
    "much", "more", "very", "than", "then", "from", "into", "over", "said", "says", "tried", "tries",
}


def count_emoji(text):
    """
    Count emoji characters in a text.

    Args:
        text (str): Any text.

    Returns:
        int: How many characters are emoji (or similar pictographs).
    """
    count = 0
    for character in text:
        code = ord(character)
        if code >= 0x1F300 or 0x2600 <= code <= 0x27BF:
            count += 1
    return count


def caps_words(text):
    """
    Count fully capitalised words of 3+ letters ("INSANE"), ignoring short ones like "GTA".

    Args:
        text (str): A title.

    Returns:
        int: How many shouted words.
    """
    count = 0
    for word in re.findall(r"[A-Za-z']+", text):
        if len(word) >= 4 and word.isupper():
            count += 1
    return count


def content_words(text):
    """
    The meaningful words of a text (lower case, no filler words).

    Args:
        text (str): Any text.

    Returns:
        set[str]: Words of 3+ letters that are not common filler.
    """
    words = set()
    for word in re.findall(r"[a-z0-9']+", text.lower()):
        word = word.strip("'")
        if len(word) >= 3 and word not in COMMON_WORDS:
            words.add(word)
    return words


def unsupported_names(title, transcript, known_names):
    """
    Find capitalised names or numbers in a title that the clip never mentions.

    Args:
        title (str): A title.
        transcript (str): What was said in the clip.
        known_names (list[str]): Names that are always fine (the streamer...).

    Returns:
        list[str]: Suspicious words (possible inventions).
    """
    said = transcript.lower()
    allowed = set()
    for name in known_names:
        for part in name.lower().split():
            allowed.add(part)
    suspicious = []
    words = re.findall(r"[A-Za-z0-9$']+", title)
    capitalised = 0
    for word in words:
        if word[:1].isupper():
            capitalised += 1
    # In "Title Case" every word is capitalised, so capitals do not mark
    # names there; then only numbers are checked.
    title_case = capitalised > 0.6 * max(1, len(words))
    for position, word in enumerate(words):
        plain = word.strip("'").lower()
        is_number = any(character.isdigit() for character in word)
        is_name = (not title_case and word[:1].isupper() and not word.isupper() and position > 0)
        if plain in GUESSED_LABELS and not re.search(r"(?<![a-z])" + plain + r"(?![a-z])", said):
            suspicious.append(word)
            continue
        if not (is_number or is_name):
            continue
        if plain in allowed or plain.rstrip("'s") in allowed or plain in said:
            continue
        suspicious.append(word)
    return suspicious


def allowed_pronouns(pronouns):
    """
    List the pronoun words a streamer's pronoun setting allows in titles and captions.

    Args:
        pronouns (str): "he", "she", "they" or "" (unknown).

    Returns:
        tuple[str, ...]: For example ("he", "him", "his", ...) for "he"; empty when unknown.
    """
    return PRONOUN_FORMS.get(pronouns, ())


def guessed_pronouns(title, transcript, allowed=()):
    """
    Find he/she/his/her-style words in a title that the clip itself never says.

    Args:
        title (str): A title idea.
        transcript (str): What was said.
        allowed (tuple[str, ...]): Pronoun words the owner confirmed for the streamer
            (allowed_pronouns()); these are never a guess.

    Returns:
        list[str]: The guessed pronouns (empty when every one appears in the clip).
    """
    # Reflexive forms count too: "lacy hurts herself" passed the old check
    # because only he/she/his/her were listed (draft 151).
    pronouns = {"he", "him", "his", "himself", "she", "her", "hers", "herself",
                "he's", "she's", "he'd", "she'd", "he'll", "she'll"}
    said = set(re.findall(r"[a-z']+", transcript.lower()))
    guessed = []
    for word in re.findall(r"[a-z']+", title.lower()):
        if word in pronouns and word not in said and word not in allowed and word not in guessed:
            guessed.append(word)
    return guessed


def title_score(title, transcript, known_names, recent_titles, max_words, max_emoji=1, other_names=None,
                pronouns=()):
    """
    Score one title idea from 0 to 100 and list its problems.

    Args:
        title (str): The idea.
        transcript (str): What was said in the clip (for grounding).
        known_names (list[str]): Streamer and other known names.
        recent_titles (list[str]): Titles used recently (to avoid repeating a formula).
        max_words (int): Longest allowed title, in words.
        max_emoji (int): Most emoji allowed.
        other_names (list[str] or None): People in the clip other than the
            streamer; naming one of them earns a small bonus.
        pronouns (tuple[str, ...]): The streamer's confirmed pronoun words (allowed_pronouns()).

    Returns:
        tuple: (score, list of plain-English problems).

    Example:
        title_score("Jason Was NOT Ready For This!", ...) → low score, ["generic phrase: not ready"]
    """
    problems = []
    score = 70.0
    lower = title.lower()
    for phrase in BANNED_PHRASES:
        if re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", lower):
            problems.append("generic phrase: " + phrase)
            score -= 35
            break
    for phrase in FLOP_PHRASES:
        if re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", lower):
            problems.append("flop phrase: " + phrase)
            score -= 10
    for other in other_names or []:
        if len(other) >= 3 and re.search(r"(?<![a-z])" + re.escape(other.lower()) + r"(?![a-z])", lower):
            score += OTHER_PERSON_BONUS
            break
    words = title.split()
    if len(words) > max_words:
        problems.append(f"too long ({len(words)} words)")
        score -= 5 * (len(words) - max_words)
    if len(words) < 3:
        problems.append("too short to explain anything")
        score -= 15
    if caps_words(title) > 1:
        problems.append("more than one ALL-CAPS word")
        score -= 12 * (caps_words(title) - 1)
    if count_emoji(title) > max_emoji:
        problems.append("too many emoji")
        score -= 15
    if "#" in title:
        problems.append("hashtag in title")
        score -= 15
    if title.count("!") > 1 or "?!" in title:
        problems.append("fake urgency punctuation")
        score -= 10
    guessed = guessed_pronouns(title, transcript, pronouns)
    if guessed:
        # "Marlon tells his wife" when Marlon said "their wife": a pronoun the clip
        # never uses is a guess (wrong facts or someone's gender).
        problems.append("pronoun not in the clip: " + ", ".join(guessed))
        score -= GUESSED_PRONOUN_PENALTY
    invented = unsupported_names(title, transcript, known_names)
    if invented:
        problems.append("not in the clip: " + ", ".join(invented[:3]))
        score -= 20
    # Specific: shares meaningful words with what was said (but is not a copy).
    shared = content_words(title) & content_words(transcript)
    score += min(20, 7 * len(shared))
    if not shared:
        problems.append("nothing specific from the clip")
    for recent in recent_titles:
        first = content_words(title)
        second = content_words(recent)
        if first and second and len(first & second) / len(first | second) >= 0.6:
            problems.append("almost the same as a recent title")
            score -= 25
            break
    return max(0.0, min(100.0, round(score, 1))), problems


def pick_best(options, transcript, known_names, recent_titles, max_words, max_emoji=1, other_names=None,
              pronouns=()):
    """
    Score every idea and return the best one with all the scores.

    Args:
        options (list[str]): Title ideas.
        transcript (str): What was said.
        known_names (list[str]): Known names.
        recent_titles (list[str]): Recent titles.
        max_words (int): Word limit.
        max_emoji (int): Emoji limit.
        other_names (list[str] or None): People in the clip other than the streamer.
        pronouns (tuple[str, ...]): The streamer's confirmed pronoun words (allowed_pronouns()).

    Returns:
        tuple: (best title or "", list of {"text", "score", "problems"} for every idea).
    """
    scored = []
    for option in options:
        text = " ".join(option.replace('"', "").split())
        if not text:
            continue
        score, problems = title_score(text, transcript, known_names, recent_titles, max_words, max_emoji,
                                      other_names, pronouns)
        # The quote marks are removed from the text above, so a quote is checked
        # on the idea as the model wrote it.
        wrong_quotes = misquotes(option, transcript)
        if wrong_quotes:
            problems.append("misquote (never said): " + "; ".join(wrong_quotes))
            score = max(0.0, score - 20)
        scored.append({"text": text, "score": score, "problems": problems})
    if not scored:
        return "", []
    # An idea that states something the clip does not support (a guessed
    # pronoun, a name or number never said, words in quote marks nobody said)
    # may only win when no clean idea exists: a wrong fact in public is worse
    # than a plainer title.
    clean = []
    for item in scored:
        if not has_fact_problem(item):
            clean.append(item)
    pool = clean if clean else scored
    best = pool[0]
    for item in pool:
        if item["score"] > best["score"]:
            best = item
    return best["text"], scored


def misquotes(title, transcript):
    """
    Find text in quote marks that was never said in the clip.

    A title may quote the streamer, but then the words must be the real ones
    (draft 161 showed a "quote" on screen that nobody said). Case, punctuation
    and extra spaces are ignored when comparing.

    Args:
        title (str): A title idea, with its quote marks.
        transcript (str): What was said in the clip.

    Returns:
        list[str]: The quoted pieces that do not appear in the transcript.

    Example:
        misquotes('Ron: "I never said that"', "bro I never said that at all") → []
        misquotes('Ron: "I hate this game"', "bro I never said that at all") → ["I hate this game"]
    """
    said = " ".join(re.findall(r"[a-z0-9']+", transcript.lower()))
    wrong = []
    # Straight quotes and the curly ones a model sometimes writes.
    for quoted in re.findall(r'["\u201c]([^"\u201c\u201d]{3,})["\u201d]', title):
        words = " ".join(re.findall(r"[a-z0-9']+", quoted.lower()))
        # A one-word "quote" is usually a nickname or emphasis, not a claim.
        if len(words.split()) >= 2 and words not in said:
            wrong.append(quoted.strip())
    return wrong


FACT_PROBLEMS = ("pronoun not in the clip", "not in the clip:", "misquote")


def has_fact_problem(scored_idea):
    """
    Say whether a scored title idea states something the clip does not support.

    Args:
        scored_idea (dict): One {"text", "score", "problems"} item from pick_best().

    Returns:
        bool: True for a guessed pronoun, a name or number never said, or a misquote.
    """
    for problem in scored_idea["problems"]:
        for start in FACT_PROBLEMS:
            if problem.startswith(start):
                return True
    return False


def quote_title(transcript, max_words):
    """
    Make a title from the clip's own words (used when no model title is usable).

    Research: some top clippers simply show the funniest line in quotes.
    This picks the last complete short sentence (usually the payoff line).

    Args:
        transcript (str): What was said.
        max_words (int): Word limit.

    Returns:
        str: For example '"why would you admit that"', or "".
    """
    cleaned = re.sub(r"(?<=[.!?,])[-–—]+", "", transcript.strip())
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    for sentence in reversed(sentences):
        words = sentence.strip(" .").split()
        if 3 <= len(words) <= max_words:
            return '"' + " ".join(words).rstrip(".,") + '"'
    return ""


def punchline_quote(punchline, transcript, max_words):
    """
    Turn the editor's punchline into a quoted title, when it is short and real.

    The editor copies the clip's payoff line word for word (editor.py). It is
    only used when those words really are in the clip, so a line the model
    changed or made up is never shown as a quote.

    Args:
        punchline (str): The editor's "punchline" field, or "".
        transcript (str): What was said in the clip.
        max_words (int): Word limit.

    Returns:
        str: For example '"we better be impressed now"', or "" when the line is
             missing, too long, too short or not in the clip.
    """
    words = punchline.strip(" .\"").split()
    if not 3 <= len(words) <= max_words:
        return ""
    quoted = '"' + " ".join(words).rstrip(".,") + '"'
    if misquotes(quoted, transcript):
        return ""
    return quoted


def build_hashtags(username, platform, game, channel_tags, maximum=4):
    """
    Choose a few relevant hashtags (no stuffing).

    Order: the streamer, the platform, the game (when known), then the
    channel's own tags until the limit.

    Args:
        username (str): The streamer's login, e.g. "jasontheween".
        platform (str): "twitch" or "kick".
        game (str): The game name the editor recognised, or "".
        channel_tags (list[str]): The channel YAML's hashtags.
        maximum (int): Most hashtags.

    Returns:
        list[str]: For example ["#jasontheween", "#twitch", "#gta"].
    """
    tags = []
    candidates = ["#" + username.lower(), "#" + platform.lower()]
    game_tag = re.sub(r"[^a-z0-9]", "", game.lower())
    if 2 <= len(game_tag) <= 20:
        candidates.append("#" + game_tag)
    platform_tags = {"#twitch", "#kick"}
    for tag in channel_tags:
        # Never tag the other streaming site (#kick on a Twitch clip).
        if tag.lower() in platform_tags and tag.lower() != "#" + platform.lower():
            continue
        candidates.append(tag)
    for tag in candidates:
        if tag.lower() not in tags and len(tags) < maximum:
            tags.append(tag.lower())
    return tags


def choose_titles(review, transcript, name, username, platform, other_names, recent_titles,
                  title_settings, channel_tags, topic_names=None, pronouns=""):
    """
    Produce the four separate texts for one clip.

    Args:
        review (dict): The editor model's review (may be empty without the model).
        transcript (str): What was said in the final clip.
        name (str): Streamer display name.
        username (str): Streamer login.
        platform (str): "twitch" or "kick".
        other_names (list[str]): Other names the model said are in the clip.
        recent_titles (list[str]): Recent YouTube titles of this channel.
        title_settings (TitleSettings): Limits from the channel YAML.
        channel_tags (list[str]): The channel YAML's hashtags.
        topic_names (list[str]): Names of the channel's current big stories
            (for example ["GTA 6"]); None means no such list.
        pronouns (str): The streamer's pronouns as the owner confirmed them ("he", "she",
            "they" or "" = unknown); titles and captions may then use them.

    Returns:
        dict: {"hook_text", "youtube_title", "tiktok_description", "hashtags",
               "title_candidates": [...scored ideas...], "title_method"}.
    """
    known = [name, username] + other_names
    # The game on screen and the channel's current stories are facts the clip
    # shows but nobody has to say out loud. Without this, every idea with
    # "GTA 6" in it was thrown out on drafts 156 and 164 because the speech
    # recognition heard "GT" and never wrote the "6".
    game = str((review or {}).get("game", "")).strip()
    if game:
        known.append(game)
    for topic_name in topic_names or []:
        known.append(topic_name)
    titles = review.get("titles", {}) if review else {}
    allowed = allowed_pronouns(pronouns)
    hook, hook_scores = pick_best(titles.get("hook", []), transcript, known, [],
                                  title_settings.hook_max_words, title_settings.max_emoji, other_names, allowed)
    youtube, youtube_scores = pick_best(titles.get("youtube", []), transcript, known, recent_titles,
                                        title_settings.youtube_max_words, title_settings.max_emoji, other_names,
                                        allowed)
    # Prefer an idea that already names the streamer over bolting "Name:" onto another one.
    best_named = None
    for idea in youtube_scores:
        lower = idea["text"].lower()
        if name.lower() in lower or username.lower() in lower:
            if best_named is None or idea["score"] > best_named["score"]:
                best_named = idea
    if (best_named is not None and not best_named["problems"]
            and best_named["score"] >= best_score(youtube_scores) - 10):
        youtube = best_named["text"]
    method = "editor model + rules"
    minimum = title_settings.minimum_score
    if not youtube or not usable(youtube, youtube_scores, minimum):
        # Fallback 1: the editor's context line. It explains the situation
        # without the punchline, so a clean one makes a better title than a quote.
        youtube = ""
        if hook and usable(hook, hook_scores, minimum):
            youtube = hook
            method = "context line used as the title (no title idea passed the checks)"
    if not youtube:
        # Fallback 2: the clip's own words. The punchline the editor copied is
        # the line the clip builds to; the last short sentence was often filler.
        quoted = punchline_quote((review or {}).get("punchline", ""), transcript,
                                 title_settings.youtube_max_words - 2)
        if not quoted:
            quoted = quote_title(transcript, title_settings.youtube_max_words - 2)
        # "On Name's stream" and not "Name: ...": code cannot tell who said the
        # line (a friend, a kid, a video the streamer is watching). Drafts 177,
        # 181 and 182 put someone else's line in the streamer's mouth.
        youtube = f"On {name}'s stream: {quoted}" if quoted else f"{name} on stream"
        method = "quote from the clip (no model title passed the checks)"
    elif name.lower() not in youtube.lower() and username.lower() not in youtube.lower():
        youtube = f"{name}: {youtube}"
    if not hook or not usable(hook, hook_scores, minimum):
        hook = quote_title(transcript, title_settings.hook_max_words) or ""
    description = caption_sentence(review, transcript, known, allowed, title_settings)
    if not description:
        # Last resort only: a caption that repeats the title reads as lazy (owner, 2026-12-20).
        description = youtube
    elif name.lower() not in description.lower() and username.lower() not in description.lower():
        # TikTok search matches the words of the caption, so the sentence must
        # carry the name people type when they look for this streamer's clips.
        description = f"{name}: {description}"
    return {"hook_text": hook, "youtube_title": youtube, "tiktok_description": description,
            "hashtags": build_hashtags(username, platform, (review or {}).get("game", ""),
                                       channel_tags, title_settings.max_hashtags),
            "title_candidates": {"hook": hook_scores, "youtube": youtube_scores}, "title_method": method}


def caption_sentence(review, transcript, known, allowed, title_settings):
    """
    Pick the caption sentence: the editor's caption idea, else its one-line summary of the moment.

    Each gets the same fact checks as a title. Before 2026-12-20 a failed caption idea fell
    straight back to the title, so 8 of 11 drafts had a caption that only repeated the title.

    Args:
        review (dict): The editor model's review.
        transcript (str): What was said in the clip.
        known (list[str]): Names that are always fine.
        allowed (tuple[str, ...]): The streamer's confirmed pronoun words.
        title_settings (TitleSettings): The minimum score and emoji limit.

    Returns:
        str: The sentence, or "" when neither passes the checks.
    """
    ideas = [((review or {}).get("titles") or {}).get("tiktok") or "", (review or {}).get("what_happened") or ""]
    for idea in ideas:
        idea = idea.strip()
        if not idea:
            continue
        _, scored = pick_best([idea], transcript, known, [], 30, title_settings.max_emoji, None, allowed)
        if usable(" ".join(idea.replace('"', "").split()), scored, title_settings.minimum_score):
            return idea
    return ""


def usable(text, scored, minimum):
    """
    Say whether the chosen idea is good enough to post: it reaches the
    minimum score and states nothing the clip does not support.

    Before this check, only the BEST score among all ideas was compared with
    the minimum, so an idea with an invented name could be posted when it was
    the only one left.

    Args:
        text (str): The chosen idea.
        scored (list[dict]): Every scored idea, from pick_best().
        minimum (float): The channel's minimum title score.

    Returns:
        bool: True when the idea may be used; False sends the caller to its fallback.
    """
    for item in scored:
        if item["text"] == text:
            return item["score"] >= minimum and not has_fact_problem(item)
    return False


def best_score(scored):
    """
    The highest score in a list of scored ideas (0 when empty).

    Args:
        scored (list[dict]): From pick_best().

    Returns:
        float: Best score.
    """
    best = 0.0
    for item in scored:
        best = max(best, item["score"])
    return best
