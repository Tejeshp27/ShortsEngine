# =============================================================
# src/video/clip_layout.py — how a wide stream picture is placed
#                            on a tall 1080x1920 phone screen
#
# THE RULE: nothing from the original stream is ever cut off. The whole
# stream picture is always on screen, shrunk to the phone's width with its
# shape (aspect ratio) kept. Empty space is filled with a blurred, darkened
# copy of the stream. (The one exception is "face_crop", an opt-in style
# the owner must choose in the channel YAML.)
#
# Layouts (src/clips/facecam.py decides which one each part of a clip uses):
#
#   split (gameplay + facecam)        fit / full (camera only, or no facecam)
#   ┌──────────────────┐              ┌──────────────────┐
#   │ blurred copy     │              │ blurred copy     │
#   │  ┌────────────┐  │              │   (hook title)   │
#   │  │ the facecam│  │              │┌────────────────┐│
#   │  │ enlarged,  │  │              ││ the WHOLE      ││
#   │  │ uncropped  │  │              ││ picture,       ││
#   │  └────────────┘  │              ││ 1080 wide      ││
#   │  hook title      │ ← text band  │└────────────────┘│
#   │  CAPTIONS        │              │   CAPTIONS       │
#   │┌────────────────┐│              │ blurred copy     │
#   ││ the WHOLE      ││              └──────────────────┘
#   ││ stream, 1080x608│
#   │└────────────────┘│
#   │ blurred copy     │  ← the apps' buttons cover this part
#   └──────────────────┘
#
# A clip can switch layout part-way through (e.g. the streamer hides
# their camera): build_video_filter() renders each layout and shows the
# right one for each time range.
#
# Quality rules:
#   - Every resize uses "lanczos" (the sharpest standard method), with
#     exact rounding and full-resolution colour (SCALE_FLAGS).
#   - A light sharpen is added ONLY to a picture that is being enlarged;
#     a heavily enlarged webcam (2x or more) first gets a light clean-up
#     of compression noise, so the enlargement does not magnify it.
#
# This file only does maths and builds FFmpeg filter text (plain values
# in, values out), so it is easy to test. clip_render.py runs it.
# =============================================================

OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920

# Sharpen settings: 5x5 pixel area, strength 0.6 (light).
SHARPEN_FILTER = "unsharp=5:5:0.6"

# Resize method: lanczos, with exact rounding (accurate_rnd) and colour
# scaled at full resolution (full_chroma_int) for cleaner colour edges.
SCALE_FLAGS = "lanczos+accurate_rnd+full_chroma_int"

# Pictures enlarged at least this much (e.g. a small webcam shown 2.5x)
# get the clean-up and the stronger sharpen.
HEAVY_ENLARGE = 2.0
CLEANUP_FILTER = "hqdn3d=1.5:1.5:3:3"
STRONG_SHARPEN_FILTER = "unsharp=5:5:0.9"

# The background is blurred at a quarter of the size and then enlarged.
# Blurring a small picture is about 16x less work than blurring the full
# 1080x1920 one, and a blurred picture loses nothing when enlarged.
BLUR_WIDTH = 270
BLUR_HEIGHT = 480

# How strongly the facecam patch inside the gameplay is blurred when
# layout.hide_facecam_in_gameplay is on (gblur's "sigma").
PATCH_BLUR_SIGMA = 25

# Text positions on the 1920-pixel-tall screen. The bottom ~20% (below
# about y=1536) is covered by TikTok/YouTube's caption and buttons, and
# the top ~11% by their tabs, so text stays between these lines.
TEXT_TOP_LIMIT = 300
TEXT_BOTTOM_LIMIT = 1440
# Space kept between a text block and the picture next to it.
TEXT_GAP = 18
# Typical heights of the two text blocks (used when the caller does not
# measure them): the 2-line context line and a line of big captions.
HOOK_BLOCK_HEIGHT = 150
CAPTION_BLOCK_HEIGHT = 120
# face_crop (opt-in, IRL / full camera): the head is in the upper half, text goes low.
FACE_CROP_HOOK_Y = 1250
FACE_CROP_CAPTION_Y = 1420
# fit / full: the picture must leave room for the hook above it and the
# captions below it, inside the text limits. Only sources taller than
# about 1:1 (phone streams, vertical videos) are made smaller by this.
# The bottom limit leaves room for a caption line up to ~140 px tall
# (the "punch" style is 133) to end above row 1500, where TikTok's own
# caption starts (regression found by the golden test "lacy_vertical").
# (Both are kept even: FFmpeg places pictures at even pixel positions.)
FIT_TOP_LIMIT = (TEXT_TOP_LIMIT + HOOK_BLOCK_HEIGHT // 2 + TEXT_GAP + 1) // 2 * 2   # 394
FIT_BOTTOM_LIMIT = 1340
# split: when less than this height is left for the facecam (a very tall
# source), the split layout is not used and the whole picture is shown (fit).
MIN_FACECAM_SPACE = 240
# split is only worth it when the facecam panel shows the webcam at least this
# many times bigger than the gameplay picture shows it; otherwise (e.g. a 4:3
# source, where the gameplay is 1080x810) the whole picture shows the face just
# as big and the facecam panel would only repeat it.
MIN_SPLIT_GAIN = 1.5
# The facecam crop always holds the streamer's face plus this much room on
# every side (a share of the face's own size), so the head is never cut off.
FACE_PADDING = 0.15
# A face on screen stays this share of the screen size away from the screen's
# edges (4% = 77 pixels from the top); the layout check uses the same number.
FACE_SCREEN_MARGIN = 0.04
# verify_plan() refuses a panel whose shape differs from its source part by
# more than this (2%; rounding to even pixel sizes causes well under 1%).
MAX_SHAPE_ERROR = 0.02
# Stack layout: when the facecam crop reaches past the webcam's left or right
# side by at least this share of the crop's width, that strip (other parts of
# the stream, e.g. the game beside the webcam: draft 150) is cut off the panel
# and the panel is drawn narrower over the blurred stream instead.
SIDE_SPILL_SHARE = 0.03
# ...but only when the narrower panel still fills at least this share of the
# screen width. A small webcam needs a much wider view (the face must stay clear
# of the text) and would end up a narrow picture between wide blurred bars; there
# the researched full-width stack look (research/LAYOUT_RESEARCH.md) is kept.
MIN_TRIMMED_PANEL_SHARE = 0.8

# The layout names the rest of the project uses.
SPLIT = "split"
FIT = "fit"
FULL = "full"
FACE_CROP = "face_crop"

# How the gameplay panel of a split layout is drawn. "full" (the default)
# shows the whole stream; "focus" is an OPT-IN per-streamer choice that
# cuts the sides off the gameplay to make it bigger (the face is never cut).
GAMEPLAY_FULL = "full"
GAMEPLAY_FOCUS = "focus"
# "stack" (OPT-IN per streamer): the layout the most-viewed gameplay clips use
# (research/LAYOUT_RESEARCH.md): the facecam cut around the face and filling the
# top ~45% of the screen, the gameplay cut to fill the rest (its sides are
# cut off), the caption on the seam. No blurred fill. The face is never cut.
GAMEPLAY_STACK = "stack"


class LayoutError(ValueError):
    """
    Raised when a layout plan would break a layout rule (for example, part of
    the stream picture would be cut off). This means a bug, so the clip
    fails loudly instead of being drawn wrong.
    """


# ---------------------------------------------------------------------------
# Small number helpers
# ---------------------------------------------------------------------------

def round_to_even(number):
    """
    Round a size or position DOWN to an even whole number.

    The H.264 video format stores colour for 2x2 blocks of pixels,
    so FFmpeg needs crop sizes and positions that are even numbers.

    Args:
        number (float): Any number of pixels.

    Returns:
        int: The even number at or below it, e.g. 607.4 → 606.
    """
    return int(number) // 2 * 2


def nearest_even(number):
    """
    Round a size to the NEAREST even whole number.

    Used for picture sizes, so a 16:9 stream shrunk to 1080 wide becomes
    1080x608 (607.5 rounds to 608) and keeps its shape as closely as possible.

    Args:
        number (float): Any number of pixels.

    Returns:
        int: The closest even number, e.g. 607.5 → 608, 606.9 → 606.
    """
    return int(round(number / 2.0)) * 2


def keep_between(value, lowest, highest):
    """
    Limit a number to a range.

    Args:
        value (float): The number.
        lowest (float): The smallest allowed value.
        highest (float): The largest allowed value.

    Returns:
        float: value, moved inside [lowest, highest] if needed.
    """
    return max(lowest, min(value, highest))


def fit_inside(width, height, max_width, max_height, max_zoom=None):
    """
    Find the biggest size a picture can be shown at inside a space, keeping its shape.

    Nothing is cut off: the picture is made as large as possible while
    fitting completely inside the space (and never enlarged more than max_zoom).

    Args:
        width (float): The picture's real width in pixels.
        height (float): The picture's real height in pixels.
        max_width (float): The space's width.
        max_height (float): The space's height.
        max_zoom (float or None): The most it may be enlarged (None = no limit).

    Returns:
        tuple: (shown width, shown height), both even numbers.

    Example:
        fit_inside(1920, 1080, 1080, 1920) → (1080, 608)
        fit_inside(300, 250, 1080, 500, max_zoom=4) → (600, 500)
    """
    scale = min(max_width / width, max_height / height)
    if max_zoom is not None:
        scale = min(scale, max_zoom)
    shown_width = min(nearest_even(width * scale), round_to_even(max_width))
    shown_height = min(nearest_even(height * scale), round_to_even(max_height))
    return max(2, shown_width), max(2, shown_height)


def full_frame(source_width, source_height):
    """
    Describe the whole stream picture as a "crop" (a crop that removes nothing).

    Args:
        source_width (int): Stream picture width, e.g. 1920.
        source_height (int): Stream picture height, e.g. 1080.

    Returns:
        dict: {"x": 0, "y": 0, "width": source_width, "height": source_height}.
    """
    return {"x": 0, "y": 0, "width": source_width, "height": source_height}


def make_panel(role, crop, left, top, width, height):
    """
    Describe one picture placed on the phone screen.

    Args:
        role (str): What it shows: "gameplay", "facecam" or "picture".
        crop (dict): The part of the stream used, {"x", "y", "width", "height"}
                     in stream pixels (the whole frame for gameplay/picture).
        left (int): Where its left edge goes on the 1080-wide screen.
        top (int): Where its top edge goes on the 1920-tall screen.
        width (int): Its width on screen.
        height (int): Its height on screen.

    Returns:
        dict: The panel, plus "zoom" (how many times bigger it is shown)
              and "enlarged" (True when shown bigger than it really is).
    """
    zoom = width / max(1, crop["width"])
    return {"role": role, "crop": dict(crop), "left": int(left), "top": int(top),
            "width": int(width), "height": int(height),
            "zoom": round(zoom, 3), "enlarged": zoom > 1.0}


# ---------------------------------------------------------------------------
# The layouts
# ---------------------------------------------------------------------------

def plan_fit(source_width, source_height, foreground_center=0.45, mode=FIT):
    """
    Plan the fit layout: the whole picture, 1080 wide, on a blurred copy.

    Used for camera-only parts (Just Chatting, IRL) and for gameplay with no
    facecam ("full" is the same picture, only the reason differs).

    Args:
        source_width (int): Stream picture width, e.g. 1920.
        source_height (int): Stream picture height, e.g. 1080.
        foreground_center (float): Where the picture's middle sits, as a share
                                   of the screen height (0.5 = exact middle).
        mode (str): "fit" or "full" (recorded in the plan; drawn the same).

    Returns:
        dict: {"mode", "panels": [one "picture" panel]}.

    Example:
        plan_fit(1920, 1080)["panels"][0] → 1080x608 at top=560
        plan_fit(1080, 1920)["panels"][0] → 532x946 (a phone stream: smaller, so the
                                             hook and captions fit above and below it)
    """
    # The picture may be at most as tall as the space between the text limits.
    width, height = fit_inside(source_width, source_height, OUTPUT_WIDTH, FIT_BOTTOM_LIMIT - FIT_TOP_LIMIT)
    top = round_to_even(OUTPUT_HEIGHT * foreground_center - height / 2)
    top = int(keep_between(top, FIT_TOP_LIMIT, FIT_BOTTOM_LIMIT - height))
    left = (OUTPUT_WIDTH - width) // 2
    picture = make_panel("picture", full_frame(source_width, source_height), left, top, width, height)
    return {"mode": mode, "panels": [picture], "background": True}


def padded_face(face, source_width, source_height, padding=FACE_PADDING):
    """
    Grow a face box by `padding` of its size on every side, staying inside the picture.

    Args:
        face (dict): The face in stream pixels {"x", "y", "width", "height"}.
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        padding (float): Extra room per side, as a share of the face's size.

    Returns:
        dict: {"x", "y", "width", "height"} in stream pixels (not rounded).

    Example:
        padded_face({"x": 100, "y": 100, "width": 100, "height": 100}, 1920, 1080)
        → {"x": 85, "y": 85, "width": 130, "height": 130}
    """
    left = max(0.0, face["x"] - padding * face["width"])
    top = max(0.0, face["y"] - padding * face["height"])
    right = min(float(source_width), face["x"] + face["width"] * (1 + padding))
    bottom = min(float(source_height), face["y"] + face["height"] * (1 + padding))
    return {"x": left, "y": top, "width": right - left, "height": bottom - top}


def union_of(first, second):
    """
    Find the smallest box holding two boxes (both {"x", "y", "width", "height"}).

    Args:
        first (dict): A box.
        second (dict): Another box.

    Returns:
        dict: The box around both.
    """
    left = min(first["x"], second["x"])
    top = min(first["y"], second["y"])
    right = max(first["x"] + first["width"], second["x"] + second["width"])
    bottom = max(first["y"] + first["height"], second["y"] + second["height"])
    return {"x": left, "y": top, "width": right - left, "height": bottom - top}


def gameplay_crop(source_width, source_height, gameplay_mode, focus_width):
    """
    Decide which part of the stream the gameplay panel shows.

    Args:
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        gameplay_mode (str): "full" (the whole frame, the default) or "focus"
                             (OPT-IN: a centred slice, the sides are cut off).
        focus_width (float): In "focus", the share of the width kept (e.g. 0.75).

    Returns:
        dict: {"x", "y", "width", "height"} in stream pixels.

    Example:
        gameplay_crop(1920, 1080, "focus", 0.75) → {"x": 240, "y": 0, "width": 1440, "height": 1080}
    """
    if gameplay_mode != GAMEPLAY_FOCUS:
        return full_frame(source_width, source_height)
    width = round_to_even(source_width * focus_width)
    left = round_to_even((source_width - width) / 2)
    return {"x": left, "y": 0, "width": width, "height": round_to_even(source_height)}


def text_band_needed(caption_height, hook_height):
    """
    Work out how tall the split layout's middle band must be for the text drawn in it.

    The band holds the hook under the facecam and the captions above the
    gameplay, with TEXT_GAP around each, so neither ever has to move into
    the apps' button area.

    Args:
        caption_height (float): Height of a caption line.
        hook_height (float): Height of the hook block.

    Returns:
        int: Pixels (even).

    Example:
        text_band_needed(133, 150) → 338
    """
    return round_to_even(caption_height + hook_height + 3 * TEXT_GAP + 1)


def split_facecam_space(game_height, layout_settings, band=None):
    """
    Work out how much height is left for the facecam in the split layout.

    Args:
        game_height (int): Height of the gameplay panel on screen.
        layout_settings (LayoutSettings): split_top_margin, split_text_band, split_bottom_limit.
        band (int or None): The text band's height (None = split_text_band).

    Returns:
        int: Pixels left above the text band (can be small or negative for a tall source).

    Example:
        A 1080x608 gameplay with the default settings → 1500 - 120 - 608 - 330 = 442.
    """
    if band is None:
        band = layout_settings.split_text_band
    return layout_settings.split_bottom_limit - layout_settings.split_top_margin - game_height - band


def plan_split(source_width, source_height, facecam, layout_settings, face=None,
               gameplay_mode=GAMEPLAY_FULL, hide_facecam=None, text_band=None):
    """
    Plan the split layout: the facecam enlarged on top, the whole stream below.

    Top to bottom: a margin (under the apps' tabs), the facecam box shown as
    big as fits and NOT cropped, a band for the hook and captions, then the
    complete stream picture 1080 wide (16:9 → 1080x608). The group is centred
    in the space above the apps' buttons; the rest is a blurred copy.

    Worked example (1920x1080 stream, webcam box 280x260 in the corner, the
    default settings): the gameplay becomes 1080x608 (1920 x 0.5625). The
    space left for the facecam is 1500 - 120 - 608 - 330 = 442 pixels, so
    the webcam is enlarged 442/260 = 1.7x to 476x442. The group (442 + 330
    + 608 = 1380 tall) is centred between 120 and 1500, so the facecam
    starts at y=120 and the gameplay at y=120+442+330=892 (ending at 1500,
    just above where TikTok/Reels draw their own caption).

    Args:
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        facecam (dict): The webcam box in stream pixels {"x", "y", "width", "height"}
                        (padding already added by src/clips/facecam.py).
        layout_settings (LayoutSettings): split_top_margin, split_text_band,
            split_bottom_limit, max_facecam_zoom, hide_facecam_in_gameplay, focus_width.
        face (dict or None): The streamer's face in stream pixels; when given,
                             the facecam crop is grown to hold it plus FACE_PADDING.
        gameplay_mode (str): "full" (whole stream) or the opt-in "focus".
        hide_facecam (bool or None): Blur the small webcam inside the gameplay
                                     (None = the channel's hide_facecam_in_gameplay).
        text_band (int or None): The band the text actually needs (text_band_needed());
                                 the band is never smaller than split_text_band.

    Returns:
        dict or None: {"mode": "split", "panels": [facecam panel, gameplay panel],
               "hide_facecam": bool, "patch": rectangle to blur or None,
               "gameplay_mode": str, "face_on_screen": box or None}.
               None when the source is too tall to leave room for the facecam, or
               the facecam would not be shown MIN_SPLIT_GAIN times bigger than in
               the gameplay picture (then the whole picture is used: fit).
    """
    box = facecam
    if face is not None:
        # Never cut the face: the crop must hold the face plus room around it.
        box = union_of(box, padded_face(face, source_width, source_height))
    box = clamp_box(box, source_width, source_height)
    crop = gameplay_crop(source_width, source_height, gameplay_mode, layout_settings.focus_width)
    game_width, game_height = fit_inside(crop["width"], crop["height"], OUTPUT_WIDTH, OUTPUT_HEIGHT)
    top_limit = layout_settings.split_top_margin
    bottom_limit = layout_settings.split_bottom_limit
    band = max(layout_settings.split_text_band, text_band or 0)
    # The facecam gets whatever height is left after the gameplay and the text band.
    facecam_space = split_facecam_space(game_height, layout_settings, band)
    if facecam_space < MIN_FACECAM_SPACE:
        return None
    cam_width, cam_height = fit_inside(box["width"], box["height"], OUTPUT_WIDTH, facecam_space,
                                       layout_settings.max_facecam_zoom)
    webcam_in_gameplay = overlap_share(box, crop) >= 0.5
    if webcam_in_gameplay and cam_width / box["width"] < MIN_SPLIT_GAIN * game_width / crop["width"]:
        return None
    # Centre the whole group (facecam + band + gameplay) between the limits.
    group_height = cam_height + band + game_height
    group_top = round_to_even(top_limit + (bottom_limit - top_limit - group_height) / 2)
    group_top = max(0, group_top)
    cam_top = group_top
    game_top = cam_top + cam_height + band
    if game_top + game_height > OUTPUT_HEIGHT:
        game_top = OUTPUT_HEIGHT - game_height
    camera = make_panel("facecam", box, (OUTPUT_WIDTH - cam_width) // 2, cam_top, cam_width, cam_height)
    gameplay = make_panel("gameplay", crop, (OUTPUT_WIDTH - game_width) // 2, game_top, game_width, game_height)
    if hide_facecam is None:
        hide_facecam = layout_settings.hide_facecam_in_gameplay
    patch = None
    if hide_facecam:
        patch = facecam_patch(box, gameplay)
    face_on_screen = None
    if face is not None:
        face_on_screen = box_on_screen(face, camera)
    return {"mode": SPLIT, "panels": [camera, gameplay], "background": True,
            "hide_facecam": patch is not None, "patch": patch, "gameplay_mode": gameplay_mode,
            "face_on_screen": face_on_screen}


def overlap_share(box, area):
    """
    Measure how much of a box lies inside an area (both {"x", "y", "width", "height"}).

    Args:
        box (dict): The box (e.g. the webcam).
        area (dict): The area (e.g. the part of the stream the gameplay panel shows).

    Returns:
        float: 0 (outside) to 1 (completely inside).

    Example:
        overlap_share({"x": 0, "y": 0, "width": 10, "height": 10},
                      {"x": 5, "y": 0, "width": 100, "height": 100}) → 0.5
    """
    width = min(box["x"] + box["width"], area["x"] + area["width"]) - max(box["x"], area["x"])
    height = min(box["y"] + box["height"], area["y"] + area["height"]) - max(box["y"], area["y"])
    if width <= 0 or height <= 0:
        return 0.0
    return width * height / max(1.0, box["width"] * box["height"])


def box_on_screen(box, panel):
    """
    Find where a box from the stream picture appears on the phone screen.

    Args:
        box (dict): {"x", "y", "width", "height"} in stream pixels.
        panel (dict): The panel that shows that part of the stream.

    Returns:
        dict: {"left", "top", "right", "bottom"} in screen pixels.
    """
    crop = panel["crop"]
    scale_x = panel["width"] / crop["width"]
    scale_y = panel["height"] / crop["height"]
    return {"left": round(panel["left"] + (box["x"] - crop["x"]) * scale_x),
            "top": round(panel["top"] + (box["y"] - crop["y"]) * scale_y),
            "right": round(panel["left"] + (box["x"] + box["width"] - crop["x"]) * scale_x),
            "bottom": round(panel["top"] + (box["y"] + box["height"] - crop["y"]) * scale_y)}


def facecam_patch(box, gameplay):
    """
    Work out where the small facecam sits inside the shrunk gameplay picture.

    Used to cover that small copy with a blurred patch (the big copy is
    already shown on top, so the face does not appear twice).

    Args:
        box (dict): The webcam box in stream pixels.
        gameplay (dict): The gameplay panel from make_panel().

    Returns:
        dict or None: {"x", "y", "width", "height"} inside the gameplay panel's
              own pixels (0,0 = its top-left corner), all even numbers; None
              when the webcam is not inside the gameplay part shown ("focus").
    """
    crop = gameplay["crop"]
    scale = gameplay["width"] / crop["width"]
    left = max(0.0, (box["x"] - crop["x"]) * scale)
    top = max(0.0, (box["y"] - crop["y"]) * scale)
    right = min(float(gameplay["width"]), (box["x"] + box["width"] - crop["x"]) * scale)
    bottom = min(float(gameplay["height"]), (box["y"] + box["height"] - crop["y"]) * scale)
    if right - left < 4 or bottom - top < 4:
        return None
    x = round_to_even(left)
    y = round_to_even(top)
    width = round_to_even(min(right - x, gameplay["width"] - x))
    height = round_to_even(min(bottom - y, gameplay["height"] - y))
    return {"x": x, "y": y, "width": max(2, width), "height": max(2, height)}


# stack: the hook sits at the very top of the safe zone, so the face has the
# most room between it and the captions on the seam.
STACK_HOOK_Y = 200


def stack_text_rows(face_height, caption_height=CAPTION_BLOCK_HEIGHT, hook_height=HOOK_BLOCK_HEIGHT,
                    hook_below=False, captions_below=False):
    """
    Where the hook and captions go in the stack layout, and the rows left for the face.

    The captions sit on the seam between the facecam and the gameplay. The
    hook sits at the top (just under the apps' tabs) — or, when the face is
    too close to the top of the webcam for that, just under the captions,
    over the gameplay. The face must fit in the rows between the text.

    Args:
        face_height (int): Height of the facecam panel (the seam's height).
        caption_height (float): Caption line height.
        hook_height (float): Hook block height.
        hook_below (bool): Put the hook under the captions instead of at the top.
        captions_below (bool): Put the captions just under the seam (over the game)
                               instead of on it, when the face reaches the seam.

    Returns:
        dict: {"hook_y", "caption_y", "window_top", "window_bottom", "hook_below",
               "captions_below"} in screen pixels.

    Example:
        stack_text_rows(864) → hook at 200, captions at 864, the face between rows 293 and 780.
    """
    caption_y = face_height
    window_bottom = int(caption_y - caption_height / 2 - TEXT_GAP)
    if captions_below:
        caption_y = int(face_height + TEXT_GAP + caption_height / 2)
        window_bottom = face_height - 2
    if hook_below:
        hook_y = int(caption_y + caption_height / 2 + TEXT_GAP + hook_height / 2)
        window_top = int(TEXT_TOP_LIMIT - hook_height / 2)
    else:
        hook_y = STACK_HOOK_Y
        window_top = int(hook_y + hook_height / 2 + TEXT_GAP)
    return {"hook_y": hook_y, "caption_y": caption_y, "window_top": window_top,
            "window_bottom": window_bottom, "hook_below": hook_below, "captions_below": captions_below}


def stack_face_crop(box, face, source_width, source_height, panel_width, panel_height, window, max_zoom):
    """
    Choose the part of the stream shown in the stack layout's facecam panel.

    The crop has the panel's shape, so the webcam fills the panel (no blur):
      1. it is the widest piece of the webcam box with that shape (only the
         webcam is shown, enlarged as top clips do);
      2. it is made bigger (less zoom) when the face would not fit between
         the hook and the captions, or the zoom would pass max_zoom — then it
         reaches a little into the stream around the webcam;
      3. it is placed so the face sits between the hook and the captions,
         and it always holds the face plus FACE_PADDING.

    Args:
        box (dict): Webcam box in stream pixels {"x", "y", "width", "height"}.
        face (dict or None): The face area in stream pixels (None = upper middle of the box).
        source_width (int): Stream width.
        source_height (int): Stream height.
        panel_width (int): Facecam panel width (1080).
        panel_height (int): Facecam panel height.
        window (tuple): (top, bottom) panel rows the face must stay between.
        max_zoom (float): Never enlarge more than this.

    Returns:
        dict: The crop {"x", "y", "width", "height"} in stream pixels (even numbers).

    Example:
        Jason's 245x313 webcam, 1080x864 panel → a 245x196 crop of the webcam, enlarged 4.4x.
    """
    shape = panel_width / panel_height
    if face is None:
        face = {"x": box["x"] + box["width"] * 0.3, "y": box["y"] + box["height"] * 0.2,
                "width": box["width"] * 0.4, "height": box["height"] * 0.5}
    padded = padded_face(face, source_width, source_height)
    # The padded face fills 90% of the space between the texts: the slack keeps
    # small movements and rounding from touching the text.
    window_height = max(40, (window[1] - window[0]) * 0.9)
    # 1. The widest piece of the webcam with the panel's shape.
    crop_width = min(box["width"], box["height"] * shape)
    # 2. Less zoom when the face would not fit the window, or the zoom is too strong.
    # (The padded face is fitted, so normal head movement stays clear of the text.)
    crop_width = max(crop_width, padded["height"] * panel_height / window_height * shape,
                     panel_width / max_zoom, padded["width"] * 1.05)
    crop_width = min(crop_width, source_width, source_height * shape)
    crop_height = crop_width / shape
    # 3. Place the crop: centred on the face, but moved to stay inside the webcam
    #    box when the face still sits between the text there (regression: Jason's
    #    face sits low in his Valorant webcam and centring it pulled the chat panel
    #    under the webcam into the picture).
    zoom = panel_height / crop_height
    window_center = (window[0] + window[1]) / 2 / panel_height
    left = padded["x"] + padded["width"] / 2 - crop_width / 2
    top = padded["y"] + padded["height"] / 2 - crop_height * window_center
    # Tops (and lefts) that keep the padded face between the text rows (and inside the crop).
    face_top_limit = padded["y"] - window[0] / zoom
    face_bottom_limit = padded["y"] + padded["height"] - window[1] / zoom
    if crop_width <= box["width"] and crop_height <= box["height"]:
        inside_top = (max(box["y"], face_bottom_limit), min(box["y"] + box["height"] - crop_height, face_top_limit))
        inside_left = (max(box["x"], padded["x"] + padded["width"] - crop_width),
                       min(box["x"] + box["width"] - crop_width, padded["x"]))
        if inside_top[0] <= inside_top[1] and inside_left[0] <= inside_left[1]:
            top = keep_between(top, inside_top[0], inside_top[1])
            left = keep_between(left, inside_left[0], inside_left[1])
    # Moving the crop inside the box/picture must not push the face out of it.
    left = keep_between(left, padded["x"] + padded["width"] - crop_width, padded["x"])
    top = keep_between(top, padded["y"] + padded["height"] - crop_height, padded["y"])
    left = keep_between(left, 0, source_width - crop_width)
    top = keep_between(top, 0, source_height - crop_height)
    return clamp_box({"x": left, "y": top, "width": crop_width, "height": crop_height},
                     source_width, source_height)


def lowered_stack_panel(box, face, crop, source_width, source_height, face_height, window, max_zoom):
    """
    Move the stack layout's facecam panel down when the face reaches the top of the stream.

    When the streamer sits up out of the top of a webcam that is at the very
    top of the stream, the crop cannot go any higher, so the face would touch
    the top of the phone screen (under the app's tabs). The panel is then moved
    down by FACE_SCREEN_MARGIN (its bottom stays on the seam with the captions)
    and the strip above it stays black. The camera still cuts the head where it
    really does; we only keep that edge away from the top of the screen.

    Args:
        box (dict): Webcam box in stream pixels.
        face (dict): The face area in stream pixels.
        crop (dict): The crop chosen for a panel at the top of the screen.
        source_width (int): Stream width.
        source_height (int): Stream height.
        face_height (int): The seam's height (the panel's bottom on screen).
        window (tuple): (top, bottom) screen rows the face should stay between.
        max_zoom (float): See stack_face_crop().

    Returns:
        dict or None: The lowered facecam panel, or None when the face already
              keeps the margin or the crop could still move up.

    Example:
        Jason's webcam at the top-left of the stream, his head reaching the
        stream's top edge → the panel starts at row 78 instead of 0 (786 rows tall).
    """
    top_limit = OUTPUT_HEIGHT * FACE_SCREEN_MARGIN
    padded = padded_face(face, source_width, source_height)
    camera = make_panel("facecam", crop, 0, 0, OUTPUT_WIDTH, face_height)
    shown = box_on_screen(padded, camera)
    # Only when the crop already starts at the stream's top edge (it cannot move up).
    if crop["y"] > 1 or shown["top"] >= top_limit:
        return None
    # The even number just above the margin (76.8 → 78): panel sizes are even.
    band = round_to_even(top_limit) + 2
    height = face_height - band
    # The rows the face should stay between, counted from the lowered panel's own top.
    lowered_window = (max(0, window[0] - band), window[1] - band)
    lowered_crop = stack_face_crop(box, face, source_width, source_height, OUTPUT_WIDTH, height,
                                   lowered_window, max_zoom)
    return make_panel("facecam", lowered_crop, 0, band, OUTPUT_WIDTH, height)


def trim_side_spill(camera, box, face, source_width, source_height):
    """
    Cut the parts of the stack facecam panel that show the stream beside the webcam.

    The stack crop has the panel's shape. When the webcam is too narrow for
    that shape (or the face needs a wider view to stay clear of the text), the
    crop used to reach sideways past the webcam, and a strip of the game showed
    beside the streamer (draft 150). Here the crop is cut back to the webcam's
    sides and the panel is made narrower by the same share, centred, so the
    picture keeps its shape; the blurred stream fills the sides.

    Args:
        camera (dict): The facecam panel from make_panel().
        box (dict): The webcam box in stream pixels {"x", "y", "width", "height"}.
        face (dict or None): The face area in stream pixels (None = no trim).
        source_width (int): Stream width.
        source_height (int): Stream height.

    Returns:
        dict or None: The narrower panel, or None when nothing spills, the
              trimmed crop would not hold the face with its padding, or the panel
              would be narrower than MIN_TRIMMED_PANEL_SHARE of the screen.

    Example:
        Jason's 532-wide webcam at the stream's left edge, crop 628 wide →
        crop 532 wide, panel 914 wide starting at column 82.
    """
    if face is None:
        return None
    crop = camera["crop"]
    left = max(crop["x"], box["x"])
    right = min(crop["x"] + crop["width"], box["x"] + box["width"])
    spill = crop["width"] - (right - left)
    if spill < SIDE_SPILL_SHARE * crop["width"]:
        return None
    # The face (with its padding) must still be inside the narrower crop.
    padded = padded_face(face, source_width, source_height)
    if padded["x"] < left - 2 or padded["x"] + padded["width"] > right + 2:
        return None
    left = round_to_even(left)
    width = round_to_even(right - left)
    panel_width = round_to_even(camera["width"] * width / crop["width"])
    if panel_width < MIN_TRIMMED_PANEL_SHARE * OUTPUT_WIDTH:
        return None
    panel_left = round_to_even((OUTPUT_WIDTH - panel_width) / 2)
    trimmed = {"x": left, "y": crop["y"], "width": width, "height": crop["height"]}
    return make_panel("facecam", trimmed, panel_left, camera["top"], panel_width, camera["height"])


def plan_stack(source_width, source_height, facecam, layout_settings, face=None, hide_facecam=None,
               text_heights=None):
    """
    Plan the OPT-IN stack layout: facecam filling the top, gameplay filling the bottom.

    What the most-viewed gameplay clips look like (research/LAYOUT_RESEARCH.md):
    no blurred fill; the face big on top; the game below with its sides cut
    off; one or two caption words on the seam. Worked example (1920x1080
    stream, stack_face_share 0.45): facecam panel 1080x864, gameplay panel
    1080x1056 cut from the middle 1104x1080 of the stream (57% of its width).

    Args:
        source_width (int): Stream width.
        source_height (int): Stream height.
        facecam (dict): Webcam box in stream pixels.
        layout_settings (LayoutSettings): stack_face_share, stack_max_zoom, hide_facecam_in_gameplay.
        face (dict or None): The face area in stream pixels.
        hide_facecam (bool or None): Blur the webcam if it is inside the gameplay part shown.
        text_heights (tuple or None): (caption height, hook height) as drawn.

    Returns:
        dict: {"mode": "split", "gameplay_mode": "stack", "panels": [facecam, gameplay],
               "face_on_screen", "patch", "hide_facecam", "background"}. "background" is
               True only when the facecam panel was narrowed (trim_side_spill).
    """
    caption_height, hook_height = text_heights or (CAPTION_BLOCK_HEIGHT, HOOK_BLOCK_HEIGHT)
    face_height = round_to_even(OUTPUT_HEIGHT * layout_settings.stack_face_share)
    game_height = OUTPUT_HEIGHT - face_height
    box = clamp_box(facecam, source_width, source_height)
    # Try the text arrangements in order: the hook under the captions first (it
    # gives the face the whole top of the screen, so a streamer sitting up never
    # runs into the hook — golden case "jason_watching_a_stream"), then the hook
    # on top, then the captions below the seam too.
    # Best: the face stays clear of all text AND the crop shows only the webcam;
    # next best: the face stays clear of the text; otherwise the last one.
    chosen = None
    clear = None
    for hook_below, captions_below in ((True, False), (False, False), (True, True)):
        rows = stack_text_rows(face_height, caption_height, hook_height, hook_below, captions_below)
        crop = stack_face_crop(box, face, source_width, source_height, OUTPUT_WIDTH, face_height,
                               (rows["window_top"], rows["window_bottom"]), layout_settings.stack_max_zoom)
        option = (rows, crop)
        if face is None:
            chosen = option
            break
        camera = make_panel("facecam", crop, 0, 0, OUTPUT_WIDTH, face_height)
        shown = box_on_screen(padded_face(face, source_width, source_height), camera)
        fits = shown["top"] >= rows["window_top"] - 2 and shown["bottom"] <= rows["window_bottom"] + 2
        if fits and clear is None:
            clear = option
        if fits and overlap_share(crop, box) >= 0.97:
            chosen = option
            break
    if chosen is None:
        chosen = clear or option
    rows, crop = chosen
    camera = make_panel("facecam", crop, 0, 0, OUTPUT_WIDTH, face_height)
    if face is not None:
        # The head reaching the top of a webcam at the top of the stream (draft 156).
        lowered = lowered_stack_panel(box, face, crop, source_width, source_height, face_height,
                                      (rows["window_top"], rows["window_bottom"]), layout_settings.stack_max_zoom)
        if lowered is not None:
            camera = lowered
    trimmed = trim_side_spill(camera, box, face, source_width, source_height)
    if trimmed is not None:
        camera = trimmed
    game_width = round_to_even(min(source_width, source_height * OUTPUT_WIDTH / game_height))
    game_crop_height = round_to_even(min(source_height, game_width * game_height / OUTPUT_WIDTH))
    game_crop = {"x": round_to_even((source_width - game_width) / 2),
                 "y": round_to_even((source_height - game_crop_height) / 2),
                 "width": game_width, "height": game_crop_height}
    gameplay = make_panel("gameplay", game_crop, 0, face_height, OUTPUT_WIDTH, game_height)
    if hide_facecam is None:
        hide_facecam = layout_settings.hide_facecam_in_gameplay
    patch = None
    if hide_facecam:
        patch = facecam_patch(box, gameplay)
    face_on_screen = None
    if face is not None:
        face_on_screen = box_on_screen(face, camera)
    # A narrower facecam panel (trimmed above) sits on the blurred stream, as the fit layout does.
    return {"mode": SPLIT, "gameplay_mode": GAMEPLAY_STACK, "panels": [camera, gameplay],
            "background": trimmed is not None,
            "hide_facecam": patch is not None, "patch": patch, "face_on_screen": face_on_screen,
            "text_rows": rows}


def plan_face_crop(source_width, source_height, focus_x):
    """
    Plan the OPT-IN face_crop layout: a full-height tall slice around the person.

    This is the only layout that cuts off the sides of the picture, so it is
    used only when the owner sets layout.camera_only_style: face_crop.

    Args:
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        focus_x (float): Horizontal centre of the face(s), 0 (left) to 1 (right).

    Returns:
        dict: {"mode": "face_crop", "panels": [one full-screen "picture" panel]}.
    """
    shape = OUTPUT_WIDTH / OUTPUT_HEIGHT
    width = round_to_even(min(source_width, source_height * shape))
    left = round_to_even(keep_between(source_width * focus_x - width / 2, 0, source_width - width))
    crop = {"x": left, "y": 0, "width": width, "height": round_to_even(source_height)}
    picture = make_panel("picture", crop, 0, 0, OUTPUT_WIDTH, OUTPUT_HEIGHT)
    return {"mode": FACE_CROP, "panels": [picture], "background": False}


def track_x_at(points, seconds):
    """
    Find a moving crop's left edge at a moment (the same straight-line rule as track_expression()).

    Args:
        points (list[tuple]): (seconds, x pixels) in time order.
        seconds (float): The moment.

    Returns:
        float: The left edge in stream pixels.
    """
    if seconds <= points[0][0]:
        return points[0][1]
    for number in range(1, len(points)):
        start_time, start_x = points[number - 1]
        end_time, end_x = points[number]
        if seconds < end_time:
            span = max(0.01, end_time - start_time)
            return start_x + (end_x - start_x) * (seconds - start_time) / span
    return points[-1][1]


# face_crop text rows: low (the usual spot, under the face) or high (when the face sits low).
FACE_CROP_HIGH_HOOK_Y = 200
FACE_CROP_HIGH_CAPTION_Y = 380


def add_follow_track(plan, track, source_width, face_rows=None):
    """
    Make a face_crop plan's slice move with the main person (a smooth pan).

    Args:
        plan (dict): A face_crop plan.
        track (list[tuple]): (clip seconds, centre as a share of the frame width),
                             in time order; a jump between two close times is a cut.
        source_width (int): Stream width.
        face_rows (tuple or None): (top, bottom) of the main face across the range, as
            shares of the frame height. When the face reaches the lower text rows,
            the hook and captions go to the top of the screen instead.

    Returns:
        dict: The plan with panel["track"] = [(seconds, crop x in pixels), ...].
    """
    panel = plan["panels"][0]
    width = panel["crop"]["width"]
    points = []
    for seconds, center in track:
        left = keep_between(source_width * center - width / 2, 0, source_width - width)
        points.append((round(seconds, 2), int(left)))
    if points:
        panel["crop"]["x"] = round_to_even(points[0][1])
        panel["track"] = points
    if face_rows is not None:
        face_top = face_rows[0] * OUTPUT_HEIGHT
        face_bottom = face_rows[1] * OUTPUT_HEIGHT
        low_text_top = FACE_CROP_HOOK_Y - HOOK_BLOCK_HEIGHT / 2
        high_text_bottom = FACE_CROP_HIGH_CAPTION_Y + CAPTION_BLOCK_HEIGHT / 2 + TEXT_GAP
        if face_bottom > low_text_top and face_top > high_text_bottom:
            plan["text_rows"] = {"hook_y": FACE_CROP_HIGH_HOOK_Y, "caption_y": FACE_CROP_HIGH_CAPTION_Y}
    return plan


def track_expression(points):
    """
    Write a moving crop's left edge as an FFmpeg formula of the time t.

    Between two points the edge moves in a straight line (a smooth pan);
    before the first and after the last it stays still.

    Args:
        points (list[tuple]): (seconds, x pixels) in time order.

    Returns:
        str: An FFmpeg formula built from if(lt(t,...),...) steps.

    Example:
        track_expression([(0, 100), (2, 300)]) → "if(lt(t,0.00),100,if(lt(t,2.00),100+(300-100)*(t-0.00)/2.00,300))"
    """
    if len(points) == 1:
        return str(points[0][1])
    first_time, first_x = points[0]
    last_time, last_x = points[-1]
    moving = segments_expression(points, 0, len(points) - 1)
    return f"if(lt(t,{first_time:.2f}),{first_x},if(lt(t,{last_time:.2f}),{moving},{last_x}))"


def segments_expression(points, first, last):
    """
    Write the straight-line moves between points[first] and points[last] as a formula.

    Args:
        points (list[tuple]): (seconds, x pixels) in time order.
        first (int): Index of the first point.
        last (int): Index of the last point (after first).

    Returns:
        str: The formula for times between those two points.
    """
    if last - first == 1:
        start_time, start_x = points[first]
        end_time, end_x = points[last]
        span = max(0.01, end_time - start_time)
        return f"{start_x}+({end_x}-{start_x})*(t-{start_time:.2f})/{span:.2f}"
    # Split the time range in half and choose a half with one if(): FFmpeg's formula
    # reader refuses deeply nested formulas (regression: a 62-second follow crop had
    # ~120 nested steps and failed to render), and halving keeps 120 steps 7 deep.
    middle = (first + last) // 2
    split_time = points[middle][0]
    earlier = segments_expression(points, first, middle)
    later = segments_expression(points, middle, last)
    return f"if(lt(t,{split_time:.2f}),{earlier},{later})"


def clamp_box(box, source_width, source_height):
    """
    Move a box inside the picture and make its numbers even (FFmpeg needs that).

    Args:
        box (dict): {"x", "y", "width", "height"} in pixels (may stick out).
        source_width (int): Picture width.
        source_height (int): Picture height.

    Returns:
        dict: The same box, trimmed to the picture, all even, at least 2x2.
    """
    left = keep_between(box["x"], 0, source_width - 2)
    top = keep_between(box["y"], 0, source_height - 2)
    right = keep_between(box["x"] + box["width"], left + 2, source_width)
    bottom = keep_between(box["y"] + box["height"], top + 2, source_height)
    x = round_to_even(left)
    y = round_to_even(top)
    return {"x": x, "y": y, "width": max(2, round_to_even(right - x)), "height": max(2, round_to_even(bottom - y))}


def plan_for_mode(mode, source_width, source_height, layout_settings, facecam=None, focus_x=0.5,
                  face=None, gameplay_mode=GAMEPLAY_FULL, hide_facecam=None, text_band=None, text_heights=None):
    """
    Build the plan for one layout name, and check it keeps every layout rule.

    Args:
        mode (str): "split", "fit", "full" or "face_crop".
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        layout_settings (LayoutSettings): Geometry settings from the channel YAML.
        facecam (dict or None): Webcam box in stream pixels; "split" needs one.
        focus_x (float): Face position for "face_crop".
        face (dict or None): The streamer's face in stream pixels (split only).
        gameplay_mode (str): "full" or the opt-in "focus" (split only).
        hide_facecam (bool or None): Blur the small webcam in the gameplay (None = channel setting).
        text_band (int or None): Height the split band needs for the text drawn (split only).
        text_heights (tuple or None): (caption height, hook height) as drawn (stack only).

    Returns:
        dict: A plan. "split" without a facecam, or with a source too tall
              for it, becomes "fit" with a "note".

    Raises:
        LayoutError: When the plan would break a rule (see verify_plan()).
    """
    plan = None
    note = ""
    if mode == SPLIT and facecam is not None and gameplay_mode == GAMEPLAY_STACK:
        plan = plan_stack(source_width, source_height, facecam, layout_settings, face, hide_facecam, text_heights)
    elif mode == SPLIT and facecam is not None:
        plan = plan_split(source_width, source_height, facecam, layout_settings, face, gameplay_mode, hide_facecam,
                          text_band)
        if plan is None:
            note = ("The stream picture is too tall for the facecam layout to show the webcam bigger; "
                    "the whole picture was used instead.")
    elif mode == SPLIT:
        note = "Split layout needs a facecam box; the whole picture was used instead."
    elif mode == FACE_CROP:
        plan = plan_face_crop(source_width, source_height, focus_x)
    elif mode == FULL:
        plan = plan_fit(source_width, source_height, layout_settings.foreground_center, FULL)
    if plan is None:
        plan = plan_fit(source_width, source_height, layout_settings.foreground_center, FIT)
        if note:
            plan["note"] = note
    verify_plan(plan, source_width, source_height, face)
    return plan


def verify_plan(plan, source_width, source_height, face=None):
    """
    Check that a plan keeps the layout rules; refuse it loudly if not.

    The rules: every panel lies on the 1080x1920 screen and uses a part of
    the stream that exists; no panel is stretched or squashed; the stream
    picture is the COMPLETE frame (except in the opt-in face_crop / focus
    styles); and in split, the facecam crop holds the face plus FACE_PADDING.

    Args:
        plan (dict): A layout plan.
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        face (dict or None): The streamer's face in stream pixels (split only).

    Raises:
        LayoutError: Listing every broken rule, e.g. "the stream picture is cropped".
    """
    problems = []
    for panel in plan["panels"]:
        on_screen = (panel["left"] >= 0 and panel["top"] >= 0 and panel["left"] + panel["width"] <= OUTPUT_WIDTH
                     and panel["top"] + panel["height"] <= OUTPUT_HEIGHT)
        if not on_screen:
            problems.append(f"the {panel['role']} panel goes past the {OUTPUT_WIDTH}x{OUTPUT_HEIGHT} screen")
        crop = panel["crop"]
        inside = (crop["x"] >= 0 and crop["y"] >= 0 and crop["x"] + crop["width"] <= source_width
                  and crop["y"] + crop["height"] <= source_height)
        if not inside:
            problems.append(f"the {panel['role']} panel uses pixels outside the stream picture")
        if aspect_error(panel) > MAX_SHAPE_ERROR:
            problems.append(f"the {panel['role']} panel is stretched or squashed")
    cropping_allowed = plan["mode"] == FACE_CROP or plan.get("gameplay_mode") in (GAMEPLAY_FOCUS, GAMEPLAY_STACK)
    if not cropping_allowed and not shows_whole_frame(plan, source_width, source_height):
        problems.append("the stream picture is cropped (part of the frame is not on screen)")
    camera = facecam_panel(plan)
    if face is not None and camera is not None:
        needed = padded_face(face, source_width, source_height)
        crop = camera["crop"]
        # 2 pixels of slack: crop edges are rounded to even numbers for FFmpeg.
        holds_face = (crop["x"] <= needed["x"] + 2 and crop["y"] <= needed["y"] + 2
                      and crop["x"] + crop["width"] >= needed["x"] + needed["width"] - 2
                      and crop["y"] + crop["height"] >= needed["y"] + needed["height"] - 2)
        if not holds_face:
            problems.append("the facecam crop does not hold the whole face with padding")
    if problems:
        raise LayoutError("Layout rule broken: " + "; ".join(problems) + ".")


# ---------------------------------------------------------------------------
# Facts about a plan (used by the checks in src/clips/layout_check.py)
# ---------------------------------------------------------------------------

def main_picture(plan):
    """
    Find the panel that shows the whole stream (gameplay or picture).

    Args:
        plan (dict): A layout plan.

    Returns:
        dict: That panel.
    """
    for panel in plan["panels"]:
        if panel["role"] in ("gameplay", "picture"):
            return panel
    return plan["panels"][0]


def facecam_panel(plan):
    """
    Find the facecam panel of a split plan.

    Args:
        plan (dict): A layout plan.

    Returns:
        dict or None: The facecam panel, or None when the plan has none.
    """
    for panel in plan["panels"]:
        if panel["role"] == "facecam":
            return panel
    return None


def aspect_error(panel):
    """
    Measure how much a panel stretches or squashes its picture.

    Args:
        panel (dict): From make_panel().

    Returns:
        float: The relative difference between the shape on screen and the
               shape of the stream pixels it uses; 0.0 means shape kept exactly.

    Example:
        A 1920x1080 picture shown at 1080x608 → about 0.0008 (0.08%).
    """
    crop = panel["crop"]
    source_shape = crop["width"] / crop["height"]
    screen_shape = panel["width"] / panel["height"]
    return abs(screen_shape - source_shape) / source_shape


def shows_whole_frame(plan, source_width, source_height):
    """
    Check that the plan shows every pixel of the stream somewhere on screen.

    Args:
        plan (dict): A layout plan.
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.

    Returns:
        bool: True when the main picture uses the complete frame and lies fully
              on the 1080x1920 screen.
    """
    panel = main_picture(plan)
    crop = panel["crop"]
    whole = crop["x"] == 0 and crop["y"] == 0 and crop["width"] >= source_width - 1 and crop["height"] >= source_height - 1
    on_screen = (panel["left"] >= 0 and panel["top"] >= 0 and panel["left"] + panel["width"] <= OUTPUT_WIDTH
                 and panel["top"] + panel["height"] <= OUTPUT_HEIGHT)
    return whole and on_screen


def text_blocks(positions, caption_height=CAPTION_BLOCK_HEIGHT, hook_height=HOOK_BLOCK_HEIGHT):
    """
    Describe the screen rows the hook and the captions will cover.

    Args:
        positions (dict): {"hook_y", "caption_y"} from text_positions().
        caption_height (float): Height of a caption line.
        hook_height (float): Height of the hook block.

    Returns:
        list[dict]: [{"name", "top", "bottom"}, ...] for the hook and the captions.
    """
    return [{"name": "hook", "top": positions["hook_y"] - hook_height / 2,
             "bottom": positions["hook_y"] + hook_height / 2},
            {"name": "captions", "top": positions["caption_y"] - caption_height / 2,
             "bottom": positions["caption_y"] + caption_height / 2}]


def text_covering_pictures(plan, positions, caption_height=CAPTION_BLOCK_HEIGHT, hook_height=HOOK_BLOCK_HEIGHT):
    """
    List the text blocks that would be drawn over the facecam or the stream picture.

    Text runs across the whole safe width, so only the rows matter. A small
    overlap (under 10% of the text block) is ignored.

    Args:
        plan (dict): A split/fit/full plan (face_crop always has text on the picture).
        positions (dict): {"hook_y", "caption_y"}.
        caption_height (float): Height of a caption line.
        hook_height (float): Height of the hook block.

    Returns:
        list[str]: Plain-English problems, e.g. "captions cover the gameplay".
    """
    problems = []
    if plan["mode"] == FACE_CROP:
        return problems
    if plan.get("gameplay_mode") == GAMEPLAY_STACK:
        # In the stack layout text sits on the pictures by design (as in the
        # most-viewed clips); it must only stay off the streamer's face.
        face = plan.get("face_on_screen")
        if face is None:
            return problems
        for block in text_blocks(positions, caption_height, hook_height):
            if min(block["bottom"], face["bottom"]) - max(block["top"], face["top"]) > 0:
                problems.append(f"{block['name']} cover the face")
        return problems
    for block in text_blocks(positions, caption_height, hook_height):
        for panel in plan["panels"]:
            overlap = min(block["bottom"], panel["top"] + panel["height"]) - max(block["top"], panel["top"])
            if overlap > 0.1 * (block["bottom"] - block["top"]):
                problems.append(f"{block['name']} cover the {panel['role']}")
    return problems


# ---------------------------------------------------------------------------
# Text positions
# ---------------------------------------------------------------------------

def text_positions(plan, caption_height=CAPTION_BLOCK_HEIGHT, hook_height=HOOK_BLOCK_HEIGHT):
    """
    Decide where the hook title and captions go, so they never cover the pictures.

    split: the hook sits just under the facecam and the captions just above
    the gameplay, both inside the text band between them.
    fit / full: the hook sits above the picture and the captions below it,
    on the blurred background.
    face_crop: text sits low, above the app's buttons.

    Args:
        plan (dict): A layout plan.
        caption_height (float): Height of a caption line.
        hook_height (float): Height of the hook block.

    Returns:
        dict: {"hook_y": pixels, "caption_y": pixels} (centre heights).
    """
    if plan.get("gameplay_mode") == GAMEPLAY_STACK:
        chosen = plan.get("text_rows", {})
        # The seam is the facecam panel's bottom (the panel may start lower: lowered_stack_panel()).
        camera = facecam_panel(plan)
        rows = stack_text_rows(camera["top"] + camera["height"], caption_height, hook_height,
                               chosen.get("hook_below", False), chosen.get("captions_below", False))
        return {"hook_y": rows["hook_y"], "caption_y": rows["caption_y"]}
    if plan["mode"] == SPLIT:
        camera = facecam_panel(plan)
        gameplay = main_picture(plan)
        hook_y = camera["top"] + camera["height"] + TEXT_GAP + hook_height / 2
        caption_y = gameplay["top"] - TEXT_GAP - caption_height / 2
        if caption_y - caption_height / 2 < hook_y + hook_height / 2:
            # The band is too small for both: the captions win the band and
            # the hook moves under the gameplay.
            hook_y = gameplay["top"] + gameplay["height"] + TEXT_GAP + hook_height / 2
        return {"hook_y": int(hook_y), "caption_y": int(caption_y)}
    if plan["mode"] == FACE_CROP:
        if plan.get("text_rows"):
            return dict(plan["text_rows"])
        return {"hook_y": FACE_CROP_HOOK_Y, "caption_y": FACE_CROP_CAPTION_Y}
    picture = main_picture(plan)
    hook_y = picture["top"] - TEXT_GAP - hook_height / 2
    caption_y = picture["top"] + picture["height"] + TEXT_GAP + caption_height / 2
    return {"hook_y": int(keep_between(hook_y, TEXT_TOP_LIMIT, TEXT_BOTTOM_LIMIT)),
            "caption_y": int(keep_between(caption_y, TEXT_TOP_LIMIT, TEXT_BOTTOM_LIMIT))}


# ---------------------------------------------------------------------------
# Clips that change layout part-way through
# ---------------------------------------------------------------------------

def single_layout(plan, duration):
    """
    Wrap one plan as a layout that covers the whole clip.

    Args:
        plan (dict): A layout plan.
        duration (float): Clip length in seconds.

    Returns:
        dict: {"segments": [{"start": 0, "end": duration, "plan": plan}]}.
    """
    return {"segments": [{"start": 0.0, "end": round(duration, 3), "plan": plan}]}


def plan_key(plan):
    """
    Name a plan by how it looks: "fit" and "full" draw the same picture.

    Args:
        plan (dict): A layout plan.

    Returns:
        str: "split", "fit" (also for "full"), or "face_crop@<x>" — face_crop
             pieces aimed at different places are different pictures.
    """
    if plan["mode"] == FULL:
        return FIT
    if plan["mode"] == FACE_CROP:
        return f"{FACE_CROP}@{plan['panels'][0]['crop']['x']}"
    return plan["mode"]


def distinct_plans(layout):
    """
    List the different-looking plans a layout uses (a clip may switch between them).

    Args:
        layout (dict): {"segments": [{"start", "end", "plan"}, ...]}.

    Returns:
        list[dict]: Each different plan once, in order of first use.
    """
    plans = []
    keys = []
    for segment in layout["segments"]:
        key = plan_key(segment["plan"])
        if key not in keys:
            keys.append(key)
            plans.append(segment["plan"])
    return plans


def plan_at(layout, seconds):
    """
    Find the plan in use at a moment of the clip.

    Args:
        layout (dict): {"segments": [...]}.
        seconds (float): Time since the clip started.

    Returns:
        dict: The plan of the segment containing that time (the last one after the end).
    """
    for segment in layout["segments"]:
        if segment["start"] <= seconds < segment["end"]:
            return segment["plan"]
    return layout["segments"][-1]["plan"]


# ---------------------------------------------------------------------------
# FFmpeg filter text
# ---------------------------------------------------------------------------

def background_steps(blur, darken):
    """
    FFmpeg steps that turn the stream into the blurred, darkened background.

    Args:
        blur (int): Blur strength (boxblur radius on the small picture).
        darken (float): How much darker (0 to 0.5).

    Returns:
        str: Filter steps: fill a small 9:16 picture, blur, darken, enlarge to 1080x1920.
    """
    return (f"scale={BLUR_WIDTH}:{BLUR_HEIGHT}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={BLUR_WIDTH}:{BLUR_HEIGHT},boxblur={blur}:2,eq=brightness=-{darken:g},"
            f"scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:flags=lanczos,setsar=1")


def panel_steps(panel):
    """
    FFmpeg steps for one panel: cut out its part (if any), resize, sharpen if enlarged.

    Args:
        panel (dict): From make_panel().

    Returns:
        str: For example "crop=280:260:1640:440,hqdn3d=...,scale=540:500:flags=...,unsharp=5:5:0.9,setsar=1".
             crop=W:H:X:Y cuts out a W-by-H rectangle whose top-left corner is X,Y.
             scale=W:H resizes it to the panel's size on screen.
             setsar=1 marks the pixels as square so players don't stretch it.
    """
    crop = panel["crop"]
    # For the whole-frame panels this "crop" keeps every pixel (it changes nothing).
    left = crop["x"]
    if panel.get("track"):
        # A moving crop (face_crop following the main person): the left edge is a
        # formula of the time t, in quotes so its commas stay inside it.
        left = "'" + track_expression(panel["track"]) + "'"
    steps = f"crop={crop['width']}:{crop['height']}:{left}:{crop['y']},"
    heavy = panel["zoom"] >= HEAVY_ENLARGE
    if heavy:
        steps += CLEANUP_FILTER + ","
    steps += f"scale={panel['width']}:{panel['height']}:flags={SCALE_FLAGS}"
    if heavy:
        steps += "," + STRONG_SHARPEN_FILTER
    elif panel["enlarged"]:
        steps += "," + SHARPEN_FILTER
    return steps + ",setsar=1"


def plan_chain(plan, input_label, prefix, blur, darken):
    """
    Build the FFmpeg steps that draw one plan from one copy of the video.

    Args:
        plan (dict): A layout plan.
        input_label (str): The name of the video copy to read, e.g. "in0".
        prefix (str): A short unique name start for this plan's steps, e.g. "a".
        blur (int): Background blur strength.
        darken (float): Background darkening.

    Returns:
        tuple: (filter text, name of its finished picture).

    Example (split):
        [in0]split=3[abg][a0][a1];[abg]<background>[aback];
        [a0]<facecam steps>[ap0];[aback][ap0]overlay=270:186[al0];
        [a1]<gameplay steps>[ap1];[al0][ap1]overlay=0:1034[al1];
    """
    panels = plan["panels"]
    copies = len(panels)
    if plan.get("background", True):
        copies += 1
    names = []
    for number in range(len(panels)):
        names.append(f"{prefix}{number}")
    # split=N makes N copies of the video: one for the background and one per panel.
    if copies == 1:
        text = f"[{input_label}]null[{names[0]}];"
    else:
        outputs = ""
        if plan.get("background", True):
            outputs += f"[{prefix}bg]"
        for name in names:
            outputs += f"[{name}]"
        text = f"[{input_label}]split={copies}{outputs};"
    current = None
    if plan.get("background", True):
        text += f"[{prefix}bg]{background_steps(blur, darken)}[{prefix}back];"
        current = f"{prefix}back"
    for number, panel in enumerate(panels):
        picture = f"{prefix}p{number}"
        text += f"[{names[number]}]{panel_steps(panel)}[{picture}];"
        if panel["role"] == "gameplay" and plan.get("patch"):
            text += patch_steps(picture, plan["patch"], prefix)
            picture = f"{prefix}patched"
        if current is None:
            current = picture
            covers_screen = (panel["left"] == 0 and panel["top"] == 0 and panel["width"] == OUTPUT_WIDTH
                             and panel["height"] == OUTPUT_HEIGHT)
            if not covers_screen:
                # No blurred background (stack): place the first panel on a full-size
                # black canvas, or the frame would be only that panel's size.
                # pad=W:H:X:Y grows the picture to W x H with it at X,Y.
                canvas = f"{prefix}canvas"
                text += (f"[{picture}]pad={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:{panel['left']}:{panel['top']}:black"
                         f"[{canvas}];")
                current = canvas
            continue
        layer = f"{prefix}l{number}"
        # overlay=X:Y puts the panel on top of what is there, its corner at X,Y.
        text += f"[{current}][{picture}]overlay={panel['left']}:{panel['top']}[{layer}];"
        current = layer
    return text, current


def patch_steps(picture, patch, prefix):
    """
    FFmpeg steps that blur the small facecam inside the gameplay picture.

    Args:
        picture (str): The gameplay panel's name.
        patch (dict): {"x", "y", "width", "height"} inside the gameplay panel.
        prefix (str): The plan's unique name start.

    Returns:
        str: Steps whose result is called "<prefix>patched".
    """
    return (f"[{picture}]split=2[{prefix}ga][{prefix}gb];"
            f"[{prefix}gb]crop={patch['width']}:{patch['height']}:{patch['x']}:{patch['y']},"
            f"gblur=sigma={PATCH_BLUR_SIGMA}[{prefix}blurred];"
            f"[{prefix}ga][{prefix}blurred]overlay={patch['x']}:{patch['y']}[{prefix}patched];")


def show_during(segments, key):
    """
    Write FFmpeg's "only at these times" rule for one layout.

    Args:
        segments (list[dict]): The layout's segments.
        key (str): The plan_key() of the layout whose times are wanted.

    Returns:
        str: For example "between(t,0.000,12.500)+between(t,30.000,41.000)"
             (true inside any of the ranges; t is the time in the clip).
    """
    parts = []
    for segment in segments:
        if plan_key(segment["plan"]) == key:
            parts.append(f"between(t,{segment['start']:.3f},{segment['end']:.3f})")
    return "+".join(parts)


def build_video_filter(layout, fps, blur=20, darken=0.12):
    """
    Turn a layout into an FFmpeg "filter graph" (a recipe of video steps).

    All picture work happens in this one FFmpeg run; the result goes to
    Python as uncompressed frames and is compressed only once, at the end.
    When a clip switches layout, every layout it uses is drawn and each one
    after the first is laid on top only during its own time ranges.

    Args:
        layout (dict): {"segments": [...]} or one plan (treated as the whole clip).
        fps (int): Frames per second of the output.
        blur (int): Background blur strength.
        darken (float): Background darkening.

    Returns:
        str: The filter text for FFmpeg's -filter_complex option. Its result
             is called [out]: raw RGB frames, 1080x1920.
    """
    if "segments" not in layout:
        layout = single_layout(layout, 0)
    plans = distinct_plans(layout)
    # fps=N first, so no work is spent on frames that would be dropped.
    # format=rgb24 gives Python plain red/green/blue pixels to draw on.
    if len(plans) == 1:
        text, finished = plan_chain(plans[0], "in0", "a", blur, darken)
        return f"[0:v]fps={fps}[in0];" + text + f"[{finished}]format=rgb24[out]"
    copies = ""
    for number in range(len(plans)):
        copies += f"[in{number}]"
    text = f"[0:v]fps={fps},split={len(plans)}{copies};"
    finished_names = []
    for number, plan in enumerate(plans):
        prefix = "abcdefgh"[number]
        chain, finished = plan_chain(plan, f"in{number}", prefix, blur, darken)
        text += chain
        finished_names.append(finished)
    current = finished_names[0]
    for number in range(1, len(plans)):
        rule = show_during(layout["segments"], plan_key(plans[number]))
        mixed = f"mix{number}"
        # enable='...' makes the overlay happen only while the rule is true.
        text += f"[{current}][{finished_names[number]}]overlay=0:0:enable='{rule}'[{mixed}];"
        current = mixed
    return text + f"[{current}]format=rgb24[out]"
