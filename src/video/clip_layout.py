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

# The layout names the rest of the project uses.
SPLIT = "split"
FIT = "fit"
FULL = "full"
FACE_CROP = "face_crop"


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
    """
    width, height = fit_inside(source_width, source_height, OUTPUT_WIDTH, OUTPUT_HEIGHT)
    top = round_to_even(OUTPUT_HEIGHT * foreground_center - height / 2)
    top = int(keep_between(top, 0, OUTPUT_HEIGHT - height))
    left = (OUTPUT_WIDTH - width) // 2
    picture = make_panel("picture", full_frame(source_width, source_height), left, top, width, height)
    return {"mode": mode, "panels": [picture], "background": True}


def plan_split(source_width, source_height, facecam, layout_settings):
    """
    Plan the split layout: the facecam enlarged on top, the whole stream below.

    Top to bottom: a margin (under the apps' tabs), the facecam box shown as
    big as fits and NOT cropped, a band for the hook and captions, then the
    complete stream picture 1080 wide (16:9 → 1080x608). The group is centred
    in the space above the apps' buttons; the rest is a blurred copy.

    Args:
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        facecam (dict): The webcam box in stream pixels {"x", "y", "width", "height"}
                        (padding already added by src/clips/facecam.py).
        layout_settings (LayoutSettings): split_top_margin, split_text_band,
            split_bottom_limit, max_facecam_zoom, hide_facecam_in_gameplay.

    Returns:
        dict: {"mode": "split", "panels": [facecam panel, gameplay panel],
               "hide_facecam": bool, "patch": screen rectangle to blur or None}.
    """
    box = clamp_box(facecam, source_width, source_height)
    game_width, game_height = fit_inside(source_width, source_height, OUTPUT_WIDTH, OUTPUT_HEIGHT)
    top_limit = layout_settings.split_top_margin
    bottom_limit = layout_settings.split_bottom_limit
    band = layout_settings.split_text_band
    # The facecam gets whatever height is left after the gameplay and the text band.
    facecam_space = max(100, bottom_limit - top_limit - game_height - band)
    cam_width, cam_height = fit_inside(box["width"], box["height"], OUTPUT_WIDTH, facecam_space,
                                       layout_settings.max_facecam_zoom)
    # Centre the whole group (facecam + band + gameplay) between the limits.
    group_height = cam_height + band + game_height
    group_top = round_to_even(top_limit + (bottom_limit - top_limit - group_height) / 2)
    group_top = max(0, group_top)
    cam_top = group_top
    game_top = cam_top + cam_height + band
    if game_top + game_height > OUTPUT_HEIGHT:
        game_top = OUTPUT_HEIGHT - game_height
    camera = make_panel("facecam", box, (OUTPUT_WIDTH - cam_width) // 2, cam_top, cam_width, cam_height)
    gameplay = make_panel("gameplay", full_frame(source_width, source_height),
                          (OUTPUT_WIDTH - game_width) // 2, game_top, game_width, game_height)
    patch = None
    if layout_settings.hide_facecam_in_gameplay:
        patch = facecam_patch(box, gameplay, source_width)
    return {"mode": SPLIT, "panels": [camera, gameplay], "background": True,
            "hide_facecam": patch is not None, "patch": patch}


def facecam_patch(box, gameplay, source_width):
    """
    Work out where the small facecam sits inside the shrunk gameplay picture.

    Used when the owner chooses to cover that small copy with a blurred patch
    (the big copy is already shown on top).

    Args:
        box (dict): The webcam box in stream pixels.
        gameplay (dict): The gameplay panel from make_panel().
        source_width (int): Stream picture width.

    Returns:
        dict: {"x", "y", "width", "height"} inside the gameplay panel's own
              pixels (0,0 = its top-left corner), all even numbers.
    """
    scale = gameplay["width"] / source_width
    x = round_to_even(box["x"] * scale)
    y = round_to_even(box["y"] * scale)
    width = round_to_even(min(box["width"] * scale, gameplay["width"] - x))
    height = round_to_even(min(box["height"] * scale, gameplay["height"] - y))
    return {"x": x, "y": y, "width": max(2, width), "height": max(2, height)}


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


def plan_for_mode(mode, source_width, source_height, layout_settings, facecam=None, focus_x=0.5):
    """
    Build the plan for one layout name.

    Args:
        mode (str): "split", "fit", "full" or "face_crop".
        source_width (int): Stream picture width.
        source_height (int): Stream picture height.
        layout_settings (LayoutSettings): Geometry settings from the channel YAML.
        facecam (dict or None): Webcam box in stream pixels; "split" needs one.
        focus_x (float): Face position for "face_crop".

    Returns:
        dict: A plan. "split" without a facecam becomes "fit" with a "note".
    """
    if mode == SPLIT and facecam is not None:
        return plan_split(source_width, source_height, facecam, layout_settings)
    if mode == FACE_CROP:
        return plan_face_crop(source_width, source_height, focus_x)
    if mode == FULL:
        return plan_fit(source_width, source_height, layout_settings.foreground_center, FULL)
    plan = plan_fit(source_width, source_height, layout_settings.foreground_center, FIT)
    if mode == SPLIT:
        plan["note"] = "Split layout needs a facecam box; the whole picture was used instead."
    return plan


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


def panel_box(panel):
    """
    Give a panel's screen rectangle as left/top/right/bottom.

    Args:
        panel (dict): From make_panel().

    Returns:
        dict: {"left", "top", "right", "bottom"} in screen pixels.
    """
    return {"left": panel["left"], "top": panel["top"],
            "right": panel["left"] + panel["width"], "bottom": panel["top"] + panel["height"]}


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
        str: "split", "fit" (also for "full") or "face_crop".
    """
    if plan["mode"] == FULL:
        return FIT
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
    steps = f"crop={crop['width']}:{crop['height']}:{crop['x']}:{crop['y']},"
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
