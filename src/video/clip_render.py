# =============================================================
# src/video/clip_render.py — turn a stream clip into a vertical
#                            1080x1920 MP4 (step L.5)
#
# The video is ONLY the real clip: no animations, no stock footage,
# no channel logo. On top of it we draw three things:
#   1. the hook title, during the first few seconds
#   2. word-by-word captions from the Whisper transcript
#      (the word being spoken is highlighted)
#   3. a small streamer credit tag in the top-left corner for the
#      first few seconds (post captions always credit the streamer too)
#
# How it works (two FFmpeg programs with Python in the middle):
#   FFmpeg #1 ("decoder") cuts the chosen moment and does ALL picture
#     work in one filter graph: layout, lanczos resizing, sharpening
#     of enlarged panels (see clip_layout.py). It sends plain,
#     uncompressed RGB pictures to Python through a pipe.
#   Python draws the text on each picture with Pillow.
#   FFmpeg #2 ("encoder") receives the pictures, adds the cleaned and
#     bleeped sound (clip_audio.py), applies the final loudness pass
#     and compresses everything ONCE into the MP4 (H.264 + AAC).
#   Nothing is compressed twice: the pipe and the WAV files in between
#   are uncompressed, so no quality is lost before the final encode.
#
# Why draw text in Python instead of FFmpeg's subtitle/text filters:
# the FFmpeg installed on this Mac was built without them, and the
# animated news videos already draw their text with Pillow, so both
# video types share one text style and one set of fonts.
# =============================================================

import json
import logging
import os
import subprocess

from PIL import Image, ImageDraw, ImageFont

from src.video.animation.drawing import (
    SAFE_LEFT,
    SAFE_RIGHT,
    draw_text,
    get_font,
    hex_to_rgb,
    text_width,
    wrap_text,
)
from src.video.clip_layout import (
    FACE_CROP,
    FACE_PADDING,
    OUTPUT_HEIGHT,
    OUTPUT_WIDTH,
    SPLIT,
    build_video_filter,
    distinct_plans,
    facecam_panel,
    plan_at,
    plan_for_mode,
    single_layout,
    text_band_needed,
    text_positions,
)

logger = logging.getLogger(__name__)

# Used when FFprobe cannot tell a video's frame rate.
DEFAULT_FRAMES_PER_SECOND = 30

# A caption group ends at a pause longer than this (seconds), so a
# new sentence after a pause starts on a fresh caption.
CAPTION_PAUSE_SECONDS = 0.7
# Keep a finished caption on screen this much longer, so short words
# don't flash by.
CAPTION_LINGER_SECONDS = 0.4
# The payoff push-in grows to its full size over this many seconds, then holds.
PUNCH_SECONDS = 0.3

# How long each FFmpeg child may take to stop after the last frame was handed over.
# The decoder only has to notice that nobody reads it any more, so it gets a short wait.
# The encoder still has real work left: it holds back its newest frames (to compare them
# with each other) and then moves the file's index to the front ("faststart"). Jobs run at
# background priority, so on a busy Mac that took longer than the old 20 seconds, and a
# finished render was thrown away one second of video before the end (draft 169, 2026-11-28).
DECODER_STOP_SECONDS = 20
ENCODER_FINISH_SECONDS = 900

# Where the credit tag sits: the top-left corner, below the apps' top
# tabs ("Following | For You") and inside the side margin.
CREDIT_LEFT = SAFE_LEFT
CREDIT_CENTER_Y = 250

# Hook title box colours: black text on a white box reads on any video.
HOOK_BOX_COLOR = (255, 255, 255, 240)
HOOK_TEXT_COLOR = (15, 15, 15)
# The credit sits on a see-through dark pill.
CREDIT_BOX_COLOR = (0, 0, 0, 150)
_caption_fonts = {}


# ---------------------------------------------------------------------------
# Reading the clip
# ---------------------------------------------------------------------------

def probe_video(path):
    """
    Ask FFprobe for a video's size, frame rate, length and whether it has sound.

    Args:
        path (str): The video file.

    Returns:
        dict: {"width": 1920, "height": 1080, "fps": 60.0, "duration": 31.5, "has_audio": True}

    Raises:
        ValueError: If the file has no video picture.
    """
    result = subprocess.run([
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,width,height,r_frame_rate,avg_frame_rate:format=duration",
        "-of", "json", path,
    ], capture_output=True, text=True, check=True)
    data = json.loads(result.stdout)

    width = 0
    height = 0
    fps = 0.0
    has_audio = False
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video" and not width:
            width = int(stream.get("width", 0))
            height = int(stream.get("height", 0))
            fps = frame_rate_value(stream.get("r_frame_rate")) or frame_rate_value(stream.get("avg_frame_rate"))
        if stream.get("codec_type") == "audio":
            has_audio = True
    if not width or not height:
        raise ValueError(f"{path} has no video picture.")

    duration = float(data.get("format", {}).get("duration", 0) or 0)
    return {"width": width, "height": height, "fps": fps, "duration": duration, "has_audio": has_audio}


def frame_rate_value(text):
    """
    Turn FFprobe's frame-rate text into a number.

    Args:
        text (str or None): For example "60/1" or "30000/1001".

    Returns:
        float: For example 60.0 or 29.97; 0.0 when unknown.
    """
    if not text or "/" not in text:
        return 0.0
    top, bottom = text.split("/", 1)
    try:
        if float(bottom) == 0:
            return 0.0
        return float(top) / float(bottom)
    except ValueError:
        return 0.0


def output_frame_rate(source_fps, encoding):
    """
    Choose the finished video's frame rate.

    Args:
        source_fps (float): The source's frame rate (0 when unknown).
        encoding (ClipEncodingSettings): frame_rate ("source" or a number)
                                         and max_frame_rate.

    Returns:
        int: For example 60 for a 60 fps stream with frame_rate "source".
    """
    if encoding.frame_rate != "source":
        return encoding.frame_rate
    if source_fps <= 0:
        return DEFAULT_FRAMES_PER_SECOND
    # 59.94 becomes 60 and 29.97 becomes 30; never above the maximum.
    return max(24, min(round(source_fps), encoding.max_frame_rate))


def words_in_moment(words, start, end):
    """
    Keep the words spoken inside the moment and make their times start at 0.

    Args:
        words (list[dict]): The whole clip's timed words.
        start (float): The moment's start in the clip, in seconds.
        end (float): The moment's end.

    Returns:
        list[dict]: The moment's words, with times counted from its start.

    Example:
        words_in_moment([{"word": "hi", "start": 10.0, "end": 10.4}], 9.0, 20.0)
        # → [{"word": "hi", "start": 1.0, "end": 1.4}]
    """
    kept = []
    for word in words:
        if word["end"] <= start or word["start"] >= end:
            continue
        # Copy the word (including any bleep flags), then move its times.
        moved = dict(word)
        moved["start"] = round(max(word["start"], start) - start, 3)
        moved["end"] = round(min(word["end"], end) - start, 3)
        kept.append(moved)
    return kept


# ---------------------------------------------------------------------------
# Captions
# ---------------------------------------------------------------------------

def ends_sentence(word):
    """
    Check whether a word ends a sentence (so the caption should break after it).

    Args:
        word (str): One word, maybe with punctuation.

    Returns:
        bool: True for words ending in . ! or ?
    """
    return word.endswith(".") or word.endswith("!") or word.endswith("?")


# A caption should not end on one of these small words ("going to the" /
# "store"): the break moves one word later so each caption reads as a phrase.
WEAK_ENDINGS = {"the", "a", "an", "to", "of", "and", "or", "but", "my", "your", "his", "her", "their",
                "in", "on", "at", "for", "with", "is", "was", "i", "we", "you", "they", "he", "she", "it's"}
# A pause this long between words also starts a new caption (a natural phrase break).
PHRASE_PAUSE_SECONDS = 0.35


def group_caption_words(words, words_per_caption):
    """
    Split timed words into short caption groups that read as natural phrases.

    A group ends after `words_per_caption` words, at the end of a
    sentence or clause (. ! ? , ;), or at a pause in speech. A group
    never ends on a small word like "the" or "to" when one more word fits.

    Args:
        words (list[dict]): Timed words, times counted from the moment's start.
        words_per_caption (int): The most words on screen at once.

    Returns:
        list[dict]: [{"words": [...timed words...], "start": s, "end": s}, ...]
    """
    groups = []
    current = []
    for index, word in enumerate(words):
        current.append(word)
        is_last = index == len(words) - 1
        gap = 0.0 if is_last else words[index + 1]["start"] - word["end"]
        clause_end = ends_sentence(word["word"]) or word["word"].endswith((",", ";", ":"))
        full = len(current) >= words_per_caption
        weak = word["word"].strip(".,!?").lower() in WEAK_ENDINGS
        # Allow one extra word rather than ending a phrase on "the"/"to".
        if full and weak and not is_last and len(current) <= words_per_caption and gap < PHRASE_PAUSE_SECONDS:
            full = False
        too_long = len(current) > words_per_caption
        if is_last or full or too_long or clause_end or gap > PHRASE_PAUSE_SECONDS:
            groups.append({"words": current, "start": current[0]["start"], "end": current[-1]["end"]})
            current = []
    return groups


def caption_at(groups, now):
    """
    Find which caption group is on screen at a moment, and its spoken word.

    Args:
        groups (list[dict]): From group_caption_words().
        now (float): Seconds since the start of the video.

    Returns:
        tuple: (group number, word number) or (None, None) when no
               caption should show (before the first word, or in a pause).
    """
    for group_number, group in enumerate(groups):
        # Groups are in time order, so if this one hasn't started yet,
        # no later one has either.
        if now < group["start"]:
            return None, None
        # A group stays up a little after its last word, but never
        # past the moment the next group starts.
        hide_at = group["end"] + CAPTION_LINGER_SECONDS
        if group_number + 1 < len(groups):
            hide_at = min(hide_at, groups[group_number + 1]["start"])
        if now < hide_at:
            return group_number, spoken_word_number(group, now)
    return None, None


def spoken_word_number(group, now):
    """
    Find which word of a caption group is being spoken.

    Args:
        group (dict): One caption group.
        now (float): Seconds since the start of the video.

    Returns:
        int: The number (0, 1, 2...) of the latest word that has started.
    """
    current = 0
    for word_number, word in enumerate(group["words"]):
        if word["start"] <= now:
            current = word_number
    return current


def key_word_number(group):
    """
    Pick the one word in a caption worth highlighting (the longest meaningful word).

    Research: good clips highlight sparingly (one coloured key word), not every word.

    Args:
        group (dict): One caption group.

    Returns:
        int or None: The word's number, or None for a group of only small words.
    """
    best = None
    best_length = 3
    for number, word in enumerate(group["words"]):
        text = word["word"].strip(".,!?\"'")
        if text.lower() in WEAK_ENDINGS or "*" in text:
            continue
        if len(text) > best_length:
            best = number
            best_length = len(text)
    return best


def caption_style_text(text, style):
    """
    Change a caption word's look for a style (only "bold" uses capitals).

    Args:
        text (str): The word as spoken.
        style (str): The caption style name.

    Returns:
        str: The word to draw.
    """
    if style == "punch":
        # Top clippers show no full stops or commas in big word captions.
        return text.upper().rstrip(".,;:")
    if style == "bold":
        return text.upper()
    return text


def draw_caption(layer, group, active_word, settings, center_y):
    """
    Draw one caption line, with the spoken word in the highlight colour.

    The line stays between SAFE_LEFT and SAFE_RIGHT, so it never reaches
    the like/comment/share buttons on the right edge of the apps.

    Args:
        layer (PIL.Image): A transparent picture to draw on.
        group (dict): The caption group.
        active_word (int): Which word to highlight.
        settings (CaptionSettings): Size and colours.
        center_y (int): The height of the line's middle (from clip_layout.text_positions).
    """
    style = getattr(settings, "style", "bold")
    texts = []
    for word in group["words"]:
        texts.append(caption_style_text(word["word"], style))
    line = " ".join(texts)
    size = settings.font_size
    if style == "clean":
        size = int(settings.font_size * 0.86)   # sentence case reads fine a little smaller
    if style == "punch":
        size = int(settings.font_size * 1.15)   # one or two big words at a time
    highlighted = active_word
    if style in ("clean", "boxed"):
        # One static key word, not a colour that jumps word by word.
        highlighted = key_word_number(group) if style == "clean" else None
    font = caption_font(settings.font_path, size)
    max_width = SAFE_RIGHT - SAFE_LEFT - settings.outline_width * 2
    while font.getlength(line) > max_width and size > 24:
        size -= 4
        font = caption_font(settings.font_path, size)
    if font.getlength(line) > max_width:
        raise ValueError("A caption is too wide for the safe area. Use fewer words per caption or shorten the transcript word.")

    # Draw the words one by one from left to right, so each word can
    # have its own colour. The line as a whole is centred.
    space = font.getlength(" ")
    x = (SAFE_LEFT + SAFE_RIGHT - font.getlength(line)) / 2
    draw = ImageDraw.Draw(layer)
    if style == "boxed":
        # Dark see-through box behind the line: readable on any gameplay.
        padding = int(size * 0.35)
        draw.rounded_rectangle([x - padding, center_y - size * 0.75, x + font.getlength(line) + padding,
                                center_y + size * 0.75], radius=int(size * 0.3), fill=(0, 0, 0, 170))
    for word_number, text in enumerate(texts):
        color = hex_to_rgb(settings.text_color)
        if group["words"][word_number].get("speaker") == "other":
            # Another person's words get their own colour, so viewers know who talks.
            color = hex_to_rgb(getattr(settings, "other_speaker_color", settings.text_color))
        if word_number == highlighted:
            color = hex_to_rgb(settings.highlight_color)
        outline = 0 if style == "boxed" else settings.outline_width
        draw.text((x, center_y), text, font=font, fill=color, anchor="lm",
                  stroke_width=outline, stroke_fill=hex_to_rgb(settings.outline_color))
        x += font.getlength(text) + space


def caption_font(path, size):
    """
    Load a configured local TTF/OTF font path at a size; return a cached font or the bundled Montserrat default.

    Args:
        path: The local file path to read or create.
        size: A font size in pixels, or a video size in bytes in transfer tests.

    Returns:
        A reusable Pillow font at the requested size.
    """
    if not path:
        return get_font(size)
    key = (path, size)
    if key not in _caption_fonts:
        try:
            _caption_fonts[key] = ImageFont.truetype(path, size)
        except OSError as error:
            raise ValueError("Caption font could not be loaded. Check captions.font_path in the channel YAML.") from error
    return _caption_fonts[key]


# ---------------------------------------------------------------------------
# Hook title and credit
# ---------------------------------------------------------------------------

def draw_hook_title(layer, title, center_y, settings):
    """
    Draw the hook title: dark words on a white rounded box.

    Args:
        layer (PIL.Image): A transparent picture to draw on.
        title (str): The hook title (at most a few words).
        center_y (int): Where the middle of the box goes.
        settings (HookTitleSettings): The font size.
    """
    if getattr(settings, "style", "box") == "outline":
        draw_context_line(layer, title, center_y, settings)
        return
    max_width = SAFE_RIGHT - SAFE_LEFT - 60
    size, lines = fit_lines(title, settings.font_size, max_width, 44)

    line_height = int(size * 1.15)
    widest = 0
    for line in lines:
        widest = max(widest, text_width(line, size))
    box_width = widest + 70
    box_height = line_height * len(lines) + 50
    left = OUTPUT_WIDTH / 2 - box_width / 2
    top = center_y - box_height / 2

    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle([left, top, left + box_width, top + box_height],
                           radius=28, fill=HOOK_BOX_COLOR)
    y = top + 25 + line_height / 2
    for line in lines:
        draw_text(layer, line, OUTPUT_WIDTH / 2, y, size, HOOK_TEXT_COLOR, outline=False)
        y += line_height


def widest_line(lines, size):
    """
    Measure the widest of several lines of text.

    Args:
        lines (list[str]): The lines.
        size (int): Font size.

    Returns:
        float: Width in pixels of the widest line.
    """
    widest = 0.0
    for line in lines:
        widest = max(widest, text_width(line, size))
    return widest


def fit_lines(title, size, max_width, min_size):
    """
    Wrap a title into at most two lines that each fit max_width, shrinking the text if needed.

    Regression (golden test): one long word ("kai_left_border_with_chat") cannot
    be wrapped, so before this it ran past the safe area into the apps'
    side buttons. Now the text shrinks until every line fits.

    Args:
        title (str): The text.
        size (int): The wanted font size.
        max_width (float): The widest a line may be.
        min_size (int): Never smaller than this.

    Returns:
        tuple: (font size, list of lines).
    """
    lines = wrap_text(title, size, max_width)
    while (len(lines) > 2 or widest_line(lines, size) > max_width) and size > min_size:
        size -= 2
        lines = wrap_text(title, size, max_width)
    return size, lines


def draw_context_line(layer, title, center_y, settings):
    """
    Draw the context line top clippers keep on screen: white bold text with a black outline.

    Args:
        layer (PIL.Image): A transparent picture to draw on.
        title (str): The context line, e.g. "Chat told CaseOh to spam the kitty".
        center_y (int): Where the middle of the text goes.
        settings (HookTitleSettings): The font size.
    """
    # 60 px less than the safe width leaves room for the black outline around the letters.
    max_width = SAFE_RIGHT - SAFE_LEFT - 60
    size, lines = fit_lines(title, int(settings.font_size * 0.72), max_width, 24)
    line_height = int(size * 1.2)
    y = center_y - line_height * (len(lines) - 1) / 2
    for line in lines:
        draw_text(layer, line, OUTPUT_WIDTH / 2, y, size, (255, 255, 255), outline=True)
        y += line_height


def draw_sound_label(layer, text, center_y, settings):
    """
    Draw a sound label such as *LAUGHING* where the captions go.

    Args:
        layer (PIL.Image): A transparent picture to draw on.
        text (str): The label, e.g. "*LAUGHING*".
        center_y (int): Caption height.
        settings (CaptionSettings): Font and outline settings.
    """
    font = caption_font(settings.font_path, int(settings.font_size * 0.9))
    draw = ImageDraw.Draw(layer)
    draw.text((OUTPUT_WIDTH / 2, center_y), text, font=font, fill=(255, 80, 80), anchor="mm",
              stroke_width=settings.outline_width, stroke_fill=hex_to_rgb(settings.outline_color))


def punch_in(frame, punch, now, plan):
    """
    Push in on the reaction after the payoff (and optionally go black-and-white).

    The zoom grows over PUNCH_SECONDS to its full size, then holds, so it
    reads as one deliberate push-in, not a shaky effect. Where it happens:
      - split: ONLY the facecam panel is zoomed (centred on the face, which
        always stays whole); the gameplay is never zoomed, so the whole
        stream stays on screen;
      - face_crop (opt-in): the whole picture is zoomed;
      - fit / full: no zoom (it would cut off the stream's edges).
    Black-and-white works in every layout.

    Args:
        frame (PIL.Image): The video frame (changed in place).
        punch (dict or None): {"start": seconds, "zoom": 1.12 (face_crop),
                               "facecam_zoom": 1.12 (split), "top": px, "bottom": px,
                               "black_white": bool}.
        now (float): Seconds since the clip started.
        plan (dict): The layout plan in use at this moment.
    """
    if not punch or now < punch["start"]:
        return
    progress = min(1.0, (now - punch["start"]) / PUNCH_SECONDS)
    mode = plan["mode"]
    if mode == SPLIT and punch.get("facecam_zoom", 1.0) > 1.0:
        zoom = 1.0 + (punch["facecam_zoom"] - 1.0) * progress
        zoom_facecam_panel(frame, facecam_panel(plan), zoom, plan.get("face_on_screen"))
    top = punch["top"]
    bottom = punch["bottom"]
    if mode == FACE_CROP and punch.get("zoom", 1.0) > 1.0:
        zoom = 1.0 + (punch["zoom"] - 1.0) * progress
        region = frame.crop((0, top, OUTPUT_WIDTH, bottom))
        width = OUTPUT_WIDTH / zoom
        height = (bottom - top) / zoom
        left = (OUTPUT_WIDTH - width) / 2
        upper = ((bottom - top) - height) * 0.4   # keep a little more of the top (the head)
        region = region.crop((int(left), int(upper), int(left + width), int(upper + height)))
        frame.paste(region.resize((OUTPUT_WIDTH, bottom - top), Image.BILINEAR), (0, top))
    if punch.get("black_white"):
        region = frame.crop((0, top, OUTPUT_WIDTH, bottom))
        frame.paste(region.convert("L").convert("RGB"), (0, top))


def zoom_view(panel_width, panel_height, zoom, face=None):
    """
    Work out which part of the facecam panel stays visible when zooming in.

    The view is centred on the face (when known) and always holds the whole
    face plus FACE_PADDING; if the face is too big for the full zoom, the
    zoom is made smaller instead of cutting the face.

    Args:
        panel_width (int): The panel's width on screen.
        panel_height (int): The panel's height on screen.
        zoom (float): The wanted zoom (1.12 = 12% closer).
        face (dict or None): {"left", "top", "right", "bottom"} of the face
                             inside the panel (panel pixels).

    Returns:
        tuple: (left, top, width, height) of the visible part, in panel pixels.

    Example:
        zoom_view(500, 500, 1.25) → (50.0, 45.0, 400.0, 400.0)
    """
    center_x = panel_width / 2
    center_y = panel_height * 0.45
    if face is not None:
        face_width = (face["right"] - face["left"]) * (1 + 2 * FACE_PADDING)
        face_height = (face["bottom"] - face["top"]) * (1 + 2 * FACE_PADDING)
        # Less zoom when the padded face would not fit in the view.
        zoom = min(zoom, panel_width / max(1.0, face_width), panel_height / max(1.0, face_height))
        center_x = (face["left"] + face["right"]) / 2
        center_y = (face["top"] + face["bottom"]) / 2
    zoom = max(1.0, zoom)
    width = panel_width / zoom
    height = panel_height / zoom
    left = min(max(0.0, center_x - width / 2), panel_width - width)
    top = min(max(0.0, center_y - height / 2), panel_height - height)
    return left, top, width, height


def zoom_facecam_panel(frame, panel, zoom, face_on_screen=None):
    """
    Zoom into the facecam panel only (the rest of the frame is untouched).

    Args:
        frame (PIL.Image): The video frame (changed in place).
        panel (dict or None): The facecam panel from the plan.
        zoom (float): How much closer (1.0 = no zoom).
        face_on_screen (dict or None): The face area in screen pixels (from the plan).
    """
    if panel is None or zoom <= 1.001:
        return
    left = panel["left"]
    top = panel["top"]
    face = None
    if face_on_screen is not None:
        face = {"left": face_on_screen["left"] - left, "top": face_on_screen["top"] - top,
                "right": face_on_screen["right"] - left, "bottom": face_on_screen["bottom"] - top}
    view_left, view_top, view_width, view_height = zoom_view(panel["width"], panel["height"], zoom, face)
    region = frame.crop((left, top, left + panel["width"], top + panel["height"]))
    region = region.crop((int(view_left), int(view_top), int(view_left + view_width), int(view_top + view_height)))
    frame.paste(region.resize((panel["width"], panel["height"]), Image.BILINEAR), (left, top))


def credit_icon(size):
    """
    Get the camera icon shown before the credit (🎥), if available.

    Args:
        size (int): Icon size in pixels.

    Returns:
        PIL.Image or None: The icon, or None when it can't be loaded
                           (the credit then shows text only).
    """
    from src.video.animation.icons import get_icon
    try:
        return get_icon("🎥", size)
    except OSError:
        return None


def draw_credit(layer, credit_text, settings):
    """
    Draw the small streamer credit tag in the top-left corner, e.g. "🎥 twitch.tv/streamer".

    Args:
        layer (PIL.Image): A transparent picture to draw on.
        credit_text (str): For example "twitch.tv/streamer".
        settings (CreditSettings): Whether the overlay is enabled and its font size.
    """
    if not settings.enabled:
        return
    size = settings.font_size
    icon = credit_icon(int(size * 1.1))
    icon_space = 0
    if icon is not None:
        icon_space = icon.width + 14

    content_width = icon_space + text_width(credit_text, size, "bold")
    pill_width = content_width + 48
    pill_height = size + 34
    left = CREDIT_LEFT
    top = CREDIT_CENTER_Y - pill_height / 2

    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle([left, top, left + pill_width, top + pill_height],
                           radius=pill_height / 2, fill=CREDIT_BOX_COLOR)
    x = left + 24
    if icon is not None:
        layer.alpha_composite(icon, (int(x), int(CREDIT_CENTER_Y - icon.height / 2)))
        x += icon_space
    draw_text(layer, credit_text, x, CREDIT_CENTER_Y, size, (255, 255, 255),
              weight="bold", outline=False, anchor="lm")


def cut_to_content(layer):
    """
    Trim a transparent layer to the part that has something drawn on it.

    Pasting a small piece is much faster than pasting a whole
    1080x1920 picture onto every frame.

    Args:
        layer (PIL.Image): A transparent picture.

    Returns:
        tuple or None: (piece, (left, top)), or None if nothing was drawn.
    """
    box = layer.getbbox()
    if box is None:
        return None
    return layer.crop(box), (box[0], box[1])


def make_layer(draw_function, *arguments):
    """
    Draw something on a new transparent layer and trim it.

    Args:
        draw_function: One of the draw_... functions above.
        *arguments: The values to pass to it after the layer.
                    ("*arguments" collects any number of values.)

    Returns:
        tuple or None: From cut_to_content().
    """
    layer = Image.new("RGBA", (OUTPUT_WIDTH, OUTPUT_HEIGHT), (0, 0, 0, 0))
    draw_function(layer, *arguments)
    return cut_to_content(layer)


def paste_layer(frame, piece):
    """
    Put a trimmed layer on top of a video frame.

    Args:
        frame (PIL.Image): The video frame (RGB).
        piece (tuple or None): From make_layer(); None draws nothing.
    """
    if piece is None:
        return
    image, position = piece
    # The layer's own see-through-ness (alpha) is used as the mask.
    frame.paste(image, position, image)


# ---------------------------------------------------------------------------
# FFmpeg commands
# ---------------------------------------------------------------------------

def decoder_command(clip_path, start, duration, video_filter):
    """
    Build the FFmpeg command that cuts the moment and sends raw frames to Python.

    Args:
        clip_path (str): The clip's video file.
        start (float): Where the moment starts in the clip, in seconds.
        duration (float): How long the moment is.
        video_filter (str): From clip_layout.build_video_filter().

    Returns:
        list[str]: The command.
    """
    return [
        "ffmpeg", "-nostdin", "-v", "error",
        "-ss", f"{start:.3f}",          # jump to the moment's start (before -i = fast seek)
        "-t", f"{duration:.3f}",        # read only the moment's length
        "-i", clip_path,
        "-filter_complex", video_filter,
        "-map", "[out]",                # take the stacked 1080x1920 picture
        "-f", "rawvideo",               # send plain, uncompressed pictures...
        "-pix_fmt", "rgb24",            # ...as 3 bytes (red, green, blue) per pixel...
        "-",                            # ...to the pipe, where Python reads them
    ]


def encoder_command(audio_path, duration, output_path, frame_rate, encoding, audio_filter=None):
    """
    Build the FFmpeg command that turns Python's frames + the sound into an MP4.

    This is the ONE place the video and sound are compressed.

    Args:
        audio_path (str or None): The cleaned sound (WAV), or None for silence.
        duration (float): The video's length in seconds.
        output_path (str): Where to write the MP4.
        frame_rate (int): Frames per second (the same as the decoder's).
        encoding (ClipEncodingSettings): crf, preset and profile.
        audio_filter (str or None): The final loudness pass (loudnorm pass 2).

    Returns:
        list[str]: The command.
    """
    command = [
        "ffmpeg", "-nostdin", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24",       # frames arrive as raw RGB...
        "-s", f"{OUTPUT_WIDTH}x{OUTPUT_HEIGHT}",     # ...1080x1920 each...
        "-framerate", str(frame_rate),               # ...at the decoder's frame rate...
        "-i", "-",                                   # ...through the pipe
    ]
    if audio_path:
        command += ["-i", audio_path]
    else:
        # A clip without sound gets silence, because TikTok expects an audio track.
        command += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    command += [
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264",              # H.264: the video format every phone and app plays
        "-preset", encoding.preset,     # slower = smaller file at the same quality
        "-crf", str(encoding.crf),      # quality: lower = more detail and a bigger file (18 is near-transparent)
        "-profile:v", encoding.profile,  # "high": the H.264 feature level platforms expect
        "-pix_fmt", "yuv420p",          # the colour format phones expect
    ]
    if audio_filter:
        command += ["-af", audio_filter]
    command += [
        "-c:a", "aac",                  # AAC: the standard sound format inside MP4 files
        "-b:a", "192k",                 # sound quality (192 kilobits per second)
        "-ar", "48000",                 # 48 kHz, the standard for video
        "-t", f"{duration:.3f}",        # stop exactly at the moment's length
        "-movflags", "+faststart",      # put the index at the front so it plays while loading
        output_path,
    ]
    return command


def wait_or_stop(process, seconds):
    """
    Wait for a helper program to finish, and stop it by force if it takes too long.

    Args:
        process (subprocess.Popen): The running program (an FFmpeg decoder or encoder).
        seconds (float): How long to wait before giving up on it.

    Returns:
        bool: True when it finished by itself, False when it had to be stopped.
    """
    try:
        process.wait(timeout=seconds)
        return True
    except subprocess.TimeoutExpired:
        # A stuck program must never keep a render job alive for ever.
        process.kill()
        process.wait()
        return False


def remove_files(paths):
    """
    Delete temporary files that exist (and ignore ones that don't).

    Args:
        paths (list[str]): File paths.
    """
    for path in paths:
        if path and os.path.exists(path):
            os.remove(path)


def prepare_audio(clip_path, start, duration, work_base, audio_settings, bleep_settings=None, spans=None):
    """
    Cut, clean, bleep and measure the moment's sound (see clip_audio.py).

    Args:
        clip_path (str): The source video.
        start (float): The moment's start, in seconds.
        duration (float): The moment's length.
        work_base (str): Path prefix for temporary files.
        audio_settings (ClipAudioSettings): Cleaning and loudness settings.
        bleep_settings (BleepSettings or None): Tone and volume for bleeps.
        spans (list[dict] or None): Time ranges to bleep (from profanity.bleep_spans).

    Returns:
        dict: {"path": the WAV for the encoder,
               "filter": the final loudness filter, or None for silent sound,
               "loudness": pass-1 measurements or None,
               "beep_levels_db": the level of each beep,
               "temporary": files to delete after the encode,
               "warnings": problems that were worked around}.
    """
    from src.video import clip_audio

    clean_path = work_base + "_audio_clean.wav"
    bleeped_path = work_base + "_audio_bleeped.wav"
    limited_path = work_base + "_audio_limited.wav"
    temporary = [clean_path, bleeped_path] + clip_audio.limited_file_names(limited_path)
    result = {"filter": None, "loudness": None, "beep_levels_db": [], "warnings": [],
              "temporary": temporary}

    try:
        clip_audio.extract_clean_audio(clip_path, start, duration, clean_path, audio_settings)
    except subprocess.CalledProcessError:
        # A build of FFmpeg without one of the cleaning filters still
        # makes a playable draft, with a clear warning in the report.
        message = "Audio cleanup failed with this FFmpeg; used the original sound (still bleeped and levelled)."
        logger.warning(message)
        result["warnings"].append(message)
        clip_audio.extract_clean_audio(clip_path, start, duration, clean_path, audio_settings, clean=False)
    current = clean_path

    if spans:
        result["beep_levels_db"] = clip_audio.bleep_audio_file(current, bleeped_path, spans, bleep_settings)
        current = bleeped_path

    try:
        current, result["filter"], result["loudness"] = clip_audio.prepare_loudness(
            current, limited_path, audio_settings)
    except (subprocess.CalledProcessError, ValueError, KeyError):
        # Silent or very short sound has no loudness to measure; use it as it is.
        result["warnings"].append("Sound could not be measured (silent?); loudness was not adjusted.")
    result["path"] = current
    return result


# ---------------------------------------------------------------------------
# The whole render
# ---------------------------------------------------------------------------

def check_source_resolution(source, quality_settings):
    """
    Flag (or refuse) a source that is too low-resolution for a sharp Short.

    Args:
        source (dict): From probe_video().
        quality_settings (SourceQualitySettings): min_height and reject_below_min.

    Returns:
        str or None: A warning for the quality report, or None when the source is fine.

    Raises:
        ValueError: When the source is too small and the channel refuses those.
    """
    if source["height"] >= quality_settings.min_height:
        return None
    message = (f"Source is only {source['width']}x{source['height']} (below {quality_settings.min_height}p); "
               "the video will look soft. Find a higher-resolution copy if one exists.")
    if quality_settings.reject_below_min:
        raise ValueError(message)
    return message


def layout_for_source(source, settings, layout=None):
    """
    Get the picture layout for one source and build its FFmpeg filter.

    Args:
        source (dict): From probe_video() (width, height, fps).
        settings (ClipChannelSettings): Layout and encoding settings.
        layout (dict or None): The per-part layout from src/clips/facecam.py
                               ({"segments": [...]}). None = one layout for the
                               whole clip from layout.mode ("auto" and "split"
                               without a webcam box become "fit").

    Returns:
        tuple: (layout, video filter text, output frame rate).
    """
    frame_rate = output_frame_rate(source.get("fps", 0), settings.encoding)
    if layout is None:
        mode = settings.layout.mode
        if mode == "auto":
            mode = "fit"
        plan = plan_for_mode(mode, source["width"], source["height"], settings.layout,
                             text_band=text_band_for(settings))
        layout = single_layout(plan, 0)
        if plan.get("note"):
            layout["notes"] = [plan["note"]]
    video_filter = build_video_filter(layout, frame_rate, settings.layout.background_blur,
                                      settings.layout.background_darken)
    return layout, video_filter, frame_rate


def is_upscaled(layout):
    """
    Check whether any part of the picture is enlarged beyond its real size.

    Args:
        layout (dict): {"segments": [...]}.

    Returns:
        bool: True when at least one panel is enlarged (and so sharpened).
    """
    for plan in distinct_plans(layout):
        for panel in plan["panels"]:
            if panel["enlarged"]:
                return True
    return False


def text_heights(settings):
    """
    Estimate how tall the caption line and the hook block are drawn.

    Args:
        settings (ClipChannelSettings): Caption and hook settings.

    Returns:
        tuple: (caption height, hook height) in pixels.
    """
    caption_size = settings.captions.font_size
    if getattr(settings.captions, "style", "") == "punch":
        caption_size = caption_size * 1.15
    caption_height = caption_size * 1.25 + settings.captions.outline_width * 2
    if getattr(settings.hook_title, "style", "box") == "outline":
        # Two lines of the context line (72% size, 1.2 line spacing).
        hook_height = settings.hook_title.font_size * 0.72 * 1.2 * 2 + 12
    else:
        hook_height = settings.hook_title.font_size * 1.15 * 2 + 50
    return caption_height, hook_height


def text_band_for(settings):
    """
    Give the split band height this channel's hook and captions need.

    Args:
        settings (ClipChannelSettings): Caption and hook settings.

    Returns:
        int: Pixels (see clip_layout.text_band_needed()).
    """
    caption_height, hook_height = text_heights(settings)
    return text_band_needed(caption_height, hook_height)


def positions_for(plan, settings, caption_height, hook_height):
    """
    Get the text positions for one plan, with the owner's fixed caption height if set.

    Args:
        plan (dict): A layout plan.
        settings (ClipChannelSettings): Caption settings.
        caption_height (float): From text_heights().
        hook_height (float): From text_heights().

    Returns:
        dict: {"hook_y", "caption_y"}.
    """
    positions = text_positions(plan, caption_height, hook_height)
    if settings.captions.center_y is not None:
        positions["caption_y"] = settings.captions.center_y
    return positions


def layout_summary(layout):
    """
    Describe a layout's time ranges for the quality report.

    Args:
        layout (dict): {"segments": [...]}.

    Returns:
        list[dict]: [{"start", "end", "mode"}, ...].
    """
    summary = []
    for segment in layout["segments"]:
        summary.append({"start": segment["start"], "end": segment["end"], "mode": segment["plan"]["mode"]})
    return summary


def render_clip_video(clip_path, start, end, words, hook_title, credit_text,
                      settings, output_path, layout=None, bleep_spans=None,
                      sound_labels=None, punch=None):
    """
    Make the finished vertical video for one clip.

    Args:
        clip_path (str): The source video.
        start (float): The chosen moment's start in the clip, in seconds.
        end (float): The chosen moment's end.
        words (list[dict]): The WHOLE clip's timed words (from Whisper),
                            already masked where profanity is bleeped.
        hook_title (str): Shown during the first seconds.
        credit_text (str): For example "twitch.tv/streamer".
        settings (ClipChannelSettings): Layout, caption, title, credit, audio settings.
        output_path (str): Where to save the MP4.
        layout (dict or None): Which layout each part of the clip uses, from
                               src/clips/facecam.plan_clip_layout(); None uses
                               one layout from layout.mode for the whole clip.
        bleep_spans (list[dict] or None): Time ranges (from the moment's start) to bleep.
        sound_labels (list[dict] or None): {"start", "end", "text"} shown where captions go
                                           while nobody is speaking.
        punch (dict or None): Payoff zoom settings for punch_in().

    Returns:
        dict: What was done, for the quality report: {"path", "frame_rate",
              "layout", "segments", "positions", "source", "upscaled", "loudness",
              "beep_levels_db", "warnings"}.

    Raises:
        RuntimeError: If FFmpeg fails (the reason is in <output>_ffmpeg.log).
        ValueError: If the source is below the channel's minimum resolution
                    and the channel refuses such sources.
    """
    source = probe_video(clip_path)
    warnings = []
    resolution_warning = check_source_resolution(source, settings.source)
    if resolution_warning:
        warnings.append(resolution_warning)
    duration = round(end - start, 3)
    layout, video_filter, frame_rate = layout_for_source(source, settings, layout)
    if len(layout["segments"]) == 1 and layout["segments"][0]["end"] <= 0:
        layout["segments"][0]["end"] = duration
    for note in layout.get("notes", []):
        if "whole picture" in note:
            warnings.append(note)

    folder = os.path.dirname(output_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    work_base = os.path.splitext(output_path)[0]
    audio = {"path": None, "filter": None, "loudness": None, "beep_levels_db": [], "warnings": [], "temporary": []}
    if source["has_audio"]:
        audio = prepare_audio(clip_path, start, duration, work_base, settings.audio,
                              settings.bleep, bleep_spans or [])
    warnings += audio["warnings"]

    # Text positions depend on the layout, which may change part-way through.
    caption_height, hook_height = text_heights(settings)
    first_positions = positions_for(layout["segments"][0]["plan"], settings, caption_height, hook_height)
    # Layers that never change are drawn once (one hook layer per hook height used).
    hook_layers = {}
    credit_layer = make_layer(draw_credit, credit_text, settings.credit)
    credit_seconds = settings.credit.seconds
    if credit_seconds <= 0:
        credit_seconds = duration   # 0 means "show it for the whole video"
    groups = group_caption_words(words_in_moment(words, start, end), settings.captions.words_per_caption)
    hook_seconds = settings.hook_title.seconds
    if hook_seconds <= 0:
        hook_seconds = duration   # 0 = keep the context line up the whole clip
    label_layers = {}
    if getattr(settings.captions, "style", "") == "quote":
        # "quote" style: the hook line stays up the whole clip and there are no word captions.
        groups = []
        hook_seconds = duration

    log_path = work_base + "_ffmpeg.log"
    log_file = open(log_path, "w", encoding="utf-8")
    decoder = subprocess.Popen(decoder_command(clip_path, start, duration, video_filter),
                               stdout=subprocess.PIPE, stderr=log_file)
    encoder = subprocess.Popen(encoder_command(audio["path"], duration, output_path, frame_rate,
                                               settings.encoding, audio["filter"]),
                               stdin=subprocess.PIPE, stdout=log_file, stderr=log_file)

    frame_bytes = OUTPUT_WIDTH * OUTPUT_HEIGHT * 3
    frame_number = 0
    # The caption layer only changes when the highlighted word changes,
    # so the last one drawn is kept and reused until then.
    last_caption_key = None
    caption_layer = None
    # True when the encoder stops reading first: it already has every frame
    # it needs for the clip's length (the decoder can produce one or two
    # extra frames when the source's picture starts slightly after its sound).
    encoder_stopped_first = False
    try:
        while True:
            raw = decoder.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            now = frame_number / frame_rate
            frame = Image.frombytes("RGB", (OUTPUT_WIDTH, OUTPUT_HEIGHT), raw)
            plan = plan_at(layout, now)
            positions = positions_for(plan, settings, caption_height, hook_height)
            caption_y = positions["caption_y"]

            group_number, word_number = caption_at(groups, now)
            caption_key = (group_number, word_number, caption_y)
            if caption_key != last_caption_key:
                caption_layer = None
                if group_number is not None:
                    caption_layer = make_layer(draw_caption, groups[group_number], word_number,
                                               settings.captions, caption_y)
                last_caption_key = caption_key

            punch_in(frame, punch, now, plan)
            paste_layer(frame, caption_layer)
            if caption_layer is None:
                for label in sound_labels or []:
                    if label["start"] <= now < label["end"]:
                        key = (label["text"], caption_y)
                        if key not in label_layers:
                            label_layers[key] = make_layer(draw_sound_label, label["text"], caption_y,
                                                           settings.captions)
                        paste_layer(frame, label_layers[key])
                        break
            if now < credit_seconds:
                paste_layer(frame, credit_layer)
            if now < hook_seconds and hook_title:
                hook_y = positions["hook_y"]
                if hook_y not in hook_layers:
                    hook_layers[hook_y] = make_layer(draw_hook_title, hook_title, hook_y, settings.hook_title)
                paste_layer(frame, hook_layers[hook_y])

            encoder.stdin.write(frame.tobytes())
            frame_number += 1
        encoder.stdin.close()
    except BrokenPipeError:
        encoder_stopped_first = True  # its exit code (checked below) says whether that was a failure
    except BaseException:
        # Time limits and Ctrl-C must stop both FFmpeg children too.
        decoder.terminate()
        encoder.terminate()
        raise
    finally:
        if not encoder.stdin.closed:
            try:
                encoder.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        decoder.stdout.close()
        wait_or_stop(decoder, DECODER_STOP_SECONDS)
        wait_or_stop(encoder, ENCODER_FINISH_SECONDS)
        log_file.close()
        remove_files(audio["temporary"])

    # The decoder then fails only because nobody reads its last frames; that is not an error.
    decoder_failed = decoder.returncode != 0 and not encoder_stopped_first
    if frame_number == 0 or encoder.returncode != 0 or decoder_failed:
        raise RuntimeError(f"FFmpeg could not render the clip. See {log_path}")
    os.remove(log_path)
    modes = []
    for plan in distinct_plans(layout):
        modes.append(plan["mode"])
    return {"path": output_path, "frame_rate": frame_rate, "layout": "+".join(modes),
            "segments": layout_summary(layout), "positions": first_positions, "caption_groups": len(groups),
            "source": f"{source['width']}x{source['height']} @ {source['fps']:.2f} fps",
            "source_size": [source["width"], source["height"]],
            "upscaled": is_upscaled(layout), "loudness": audio["loudness"],
            "beep_levels_db": audio["beep_levels_db"], "warnings": warnings}


def render_layout_frame(source_path, seconds, plan, settings):
    """
    Draw ONE output frame of a layout (no text), for previews.

    Args:
        source_path (str): The source video.
        seconds (float): Which moment of the source to draw.
        plan (dict): A layout plan from clip_layout.
        settings (ClipChannelSettings): Background blur/darken settings.

    Returns:
        PIL.Image: The 1080x1920 frame.

    Raises:
        RuntimeError: When FFmpeg cannot draw it.
    """
    video_filter = build_video_filter(plan, DEFAULT_FRAMES_PER_SECOND, settings.layout.background_blur,
                                      settings.layout.background_darken)
    command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, seconds):.3f}", "-i", str(source_path),
               "-filter_complex", video_filter, "-map", "[out]", "-frames:v", "1",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    result = subprocess.run(command, capture_output=True)
    frame_bytes = OUTPUT_WIDTH * OUTPUT_HEIGHT * 3
    if result.returncode != 0 or len(result.stdout) < frame_bytes:
        raise RuntimeError("FFmpeg could not draw the preview frame: " + result.stderr.decode(errors="replace")[-300:])
    return Image.frombytes("RGB", (OUTPUT_WIDTH, OUTPUT_HEIGHT), result.stdout[:frame_bytes])
