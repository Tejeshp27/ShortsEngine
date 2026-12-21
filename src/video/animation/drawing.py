# Fonts, text placement and colour conversion for vertical clips.

import os

from PIL import ImageDraw, ImageFont


# Video size for 9:16 portrait (TikTok / Instagram Reels).
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920

# The "safe zone": the part of the screen that TikTok, Reels and Shorts
# never cover with their own buttons and text. Captions must stay inside.
#   - top 220 px: the app's top bar (Following / For You, search)
#   - right 150 px: the like / comment / share buttons
#   - bottom 440 px: the username, description and music line
SAFE_LEFT = 90
SAFE_RIGHT = 930
SAFE_TOP = 220
SAFE_BOTTOM = 1480

# The project root folder, worked out from this file's location
# (this file is at <root>/src/video/animation/drawing.py).
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))
)))

# Fonts to try for each weight, best first. Montserrat is bundled in
# assets/fonts (free, SIL Open Font License) so videos look the same on
# every computer. The others are fallbacks that ship with macOS / Linux.
FONT_CANDIDATES = {
    "black": [
        os.path.join(PROJECT_ROOT, "assets", "fonts", "Montserrat-Black.ttf"),
        "/System/Library/Fonts/Supplemental/Arial Black.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
    "bold": [
        os.path.join(PROJECT_ROOT, "assets", "fonts", "Montserrat-Bold.ttf"),
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
}

# Loading a font file is slow, and we need the same fonts thousands of
# times per video, so each (weight, size) pair is loaded once and kept here.
_font_cache = {}


def hex_to_rgb(hex_color):
    """
    Turn a colour written like "#FFD23F" into three numbers.

    Args:
        hex_color (str): A colour such as "#FFD23F" or "FFD23F".

    Returns:
        tuple: (red, green, blue), each from 0 to 255.

    Example:
        hex_to_rgb("#FF0000")   # → (255, 0, 0)
    """
    cleaned = hex_color.replace("#", "")
    red = int(cleaned[0:2], 16)
    green = int(cleaned[2:4], 16)
    blue = int(cleaned[4:6], 16)
    return (red, green, blue)


def get_font(size, weight="black"):
    """
    Load a font at a given size (or reuse it if already loaded).

    Args:
        size (int): The text height in pixels.
        weight (str): "black" (very thick, for headlines and captions)
                      or "bold" (for smaller supporting text).

    Returns:
        PIL.ImageFont: A font object that Pillow can draw with.
    """
    size = max(8, int(size))
    cache_key = (weight, size)
    if cache_key in _font_cache:
        return _font_cache[cache_key]

    font = None
    for path in FONT_CANDIDATES.get(weight, FONT_CANDIDATES["black"]):
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size)
                break
            except OSError:
                continue

    if font is None:
        # Last resort: Pillow's built-in font. Plain, but always available.
        font = ImageFont.load_default(size)

    _font_cache[cache_key] = font
    return font


def text_width(text, size, weight="black"):
    """
    Measure how many pixels wide a piece of text will be.

    Args:
        text (str): The text to measure.
        size (int): The font size in pixels.
        weight (str): "black" or "bold".

    Returns:
        float: The width in pixels.
    """
    return get_font(size, weight).getlength(text)


def wrap_text(text, size, max_width, weight="black"):
    """
    Split text into lines that each fit within max_width.

    Args:
        text (str): The text to wrap.
        size (int): The font size in pixels.
        max_width (int): The widest a line may be, in pixels.
        weight (str): "black" or "bold".

    Returns:
        list[str]: The lines, top to bottom.

    Example:
        wrap_text("HOUSE OF REPRESENTATIVES", 100, 700)
        # → ["HOUSE OF", "REPRESENTATIVES"]
    """
    lines = []
    current_line = ""

    for word in text.split():
        if current_line:
            trial_line = current_line + " " + word
        else:
            trial_line = word

        if text_width(trial_line, size, weight) <= max_width or not current_line:
            current_line = trial_line
        else:
            lines.append(current_line)
            current_line = word

    if current_line:
        lines.append(current_line)
    return lines


def draw_text(frame, text, x, y, size, color, weight="black",
              alpha=1.0, outline=True, anchor="mm"):
    """
    Draw one line of text on the frame.

    Args:
        frame (PIL.Image): The video frame to draw on.
        text (str): The text to draw.
        x (float): Horizontal position in pixels.
        y (float): Vertical position in pixels.
        size (int): Font size in pixels.
        color (tuple): (red, green, blue).
        weight (str): "black" or "bold".
        alpha (float): 0.0 = invisible, 1.0 = solid. Used for fade-ins.
        outline (bool): Draw a dark edge around the letters so they stay
                        readable on top of bright video footage.
        anchor (str): Which point of the text sits at (x, y).
                      "mm" = the middle, "lm" = middle of the left edge,
                      "rm" = middle of the right edge.
    """
    if alpha <= 0.0 or not text:
        return

    # Opening the frame in "RGBA" mode lets us draw see-through colours.
    draw = ImageDraw.Draw(frame, "RGBA")
    font = get_font(size, weight)
    opacity = int(255 * min(alpha, 1.0))

    if outline:
        # The outline grows with the text so big headlines get a thicker edge.
        outline_width = max(3, int(size * 0.07))
        draw.text(
            (x, y), text, font=font, anchor=anchor,
            fill=(color[0], color[1], color[2], opacity),
            stroke_width=outline_width,
            stroke_fill=(0, 0, 0, opacity),
        )
    else:
        draw.text(
            (x, y), text, font=font, anchor=anchor,
            fill=(color[0], color[1], color[2], opacity),
        )
