# =============================================================
# src/video/captions.py — group word timings into caption lines
#
# Takes the list of word-level timestamps from tts.py and groups
# them into short caption lines (a few words each). The news
# renderer (frames.py, render.py) draws each group on the video
# frames with Pillow while its words are being spoken.
# =============================================================

# How many words to show on screen at once. 3 is the standard for
# fast-paced short-form content — it matches how the words are spoken.
WORDS_PER_CAPTION = 3


def _group_words(word_timings, words_per_caption):
    """
    Split a flat list of word timings into short caption groups.

    Each group covers WORDS_PER_CAPTION consecutive words and spans
    from the start of its first word to the end of its last.

    Args:
        word_timings (list[dict]): [{"word": str, "start": float, "end": float}, ...]
        words_per_caption (int): How many words per caption line.

    Returns:
        list[dict]: [{"text": str, "start": float, "end": float}, ...]

    Example:
        words = [
            {"word": "Big",   "start": 0.0, "end": 0.3},
            {"word": "news",  "start": 0.3, "end": 0.6},
            {"word": "today", "start": 0.6, "end": 0.9},
        ]
        _group_words(words, 2)
        # → [{"text": "Big news", "start": 0.0, "end": 0.6},
        #    {"text": "today",    "start": 0.6, "end": 0.9}]
    """
    groups = []
    index = 0

    while index < len(word_timings):
        chunk = word_timings[index : index + words_per_caption]
        text = " ".join(item["word"] for item in chunk)
        start = chunk[0]["start"]
        end = chunk[-1]["end"]
        groups.append({"text": text, "start": start, "end": end})
        index += words_per_caption

    return groups
