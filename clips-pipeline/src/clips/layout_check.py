# =============================================================
# src/clips/layout_check.py — check every finished clip's layout
#                             and save a contact sheet to look at
#
# Runs after EVERY render (src/clips/production.py and maker.py). It
# looks at the finished video at its start, middle and end and compares
# each frame with the matching frame of the source:
#
#   1. whole_picture — the stream picture on screen is the COMPLETE
#      source frame: the panel's numbers use the whole frame, and the
#      pixels really match the whole source frame better than a slightly
#      zoomed-in (cropped) copy of it. Nothing may be cut off.
#   2. shape_kept    — the gameplay/picture keeps the source's aspect
#      ratio (16:9 stays 16:9: no stretching or squashing).
#   3. face_visible  — in split parts, when the source's webcam shows a
#      face, a face is found in the facecam panel and it is not touching
#      the panel's edges (not cut off).
#   4. text_clear    — the hook and captions do not cover the facecam
#      or the stream picture.
#   5. text_in_safe_zone — the hook and captions stay inside the platform
#      safe zone (away from TikTok/Reels/Shorts buttons and captions).
#   6. face_timeline — about 4 times a second across the WHOLE clip: wherever
#      the source shows the streamer's face, the finished video shows it
#      whole (not touching a panel edge, 4% away from the screen edges in
#      the facecam panel) and not covered by text.
#
# If any check fails the clip is marked "needs review" with the reason
# (it is never silently passed). A contact sheet — source frame next to
# output frame at 6 moments (start, 20%, 40%, 60%, 80%, end), with the safe
# zone (yellow), text bands (blue), faces (green) and webcam box (red)
# outlined and the results written on it — is saved next to the video as
# <video>.layout.png.
# =============================================================

import subprocess

import numpy as np

from src.clips import framing
from src.video.clip_layout import (
    CAPTION_BLOCK_HEIGHT,
    FACE_CROP,
    FIT,
    HOOK_BLOCK_HEIGHT,
    OUTPUT_HEIGHT,
    OUTPUT_WIDTH,
    SPLIT,
    aspect_error,
    distinct_plans,
    facecam_panel,
    main_picture,
    plan_at,
    shows_whole_frame,
    text_blocks,
    text_covering_pictures,
)

# The gameplay may differ from the source's shape by at most 1%.
MAX_ASPECT_ERROR = 0.01
# Pixel comparison size (small: fast, and ignores sharpening/compression noise).
COMPARE_WIDTH = 128
COMPARE_HEIGHT = 72
# How alike the shown picture and the whole source frame must be (correlation, -1 to 1).
MIN_PICTURE_MATCH = 0.8
# A "zoomed" copy of the source with this share of each edge removed: a
# picture that matches it better than the whole frame has been cropped.
ZOOM_TEST_EDGE = 0.05
# A face box closer than this many pixels to its panel's edge counts as cut off.
EDGE_MARGIN = 2
# Contact sheet sizes.
SHEET_SOURCE_WIDTH = 768
SHEET_SOURCE_HEIGHT = 432
SHEET_OUTPUT_WIDTH = 432
SHEET_OUTPUT_HEIGHT = 768
SHEET_GAP = 24
SHEET_TEXT_HEIGHT = 120
# The moments shown on the contact sheet (shares of the clip's length).
CHECK_POINTS = (("start", 0.0), ("20%", 0.2), ("40%", 0.4), ("60%", 0.6), ("80%", 0.8), ("end", 1.0))
# Faces are checked this many times per second across the whole clip.
FACE_CHECK_FPS = 4
# In the facecam panel, a face must stay this share of the screen size away
# from every screen edge (4% = 43 pixels sideways, 77 pixels up/down); the
# stack layout plans with the same number (clip_layout.FACE_SCREEN_MARGIN; kept
# as its own number here so a long-running job with an older clip_layout loaded
# can still import this file).
SCREEN_MARGIN = 0.04
# The face detector can miss a face that is really there (motion blur, a hand
# over it). A face counts as missing for the clip only when it is missed in
# more than this share of the frames where the source shows it. A face that
# is FOUND but cut off always fails, even in a single frame.
MAX_MISSED_FACE_SHARE = 0.1
# Source faces smaller than this many screen pixels (after the panel's
# resize) are too small to find reliably in the output, so they are skipped.
MIN_CHECKED_FACE_PIXELS = 28
# A face at least this tall (share of the source picture's height) means the
# stream shows the camera full screen (the same value as the channel setting
# framing.full_camera_face_height). If the webcam panel is empty at such a
# moment, the clip shows an empty chair while the streamer is on camera
# (drafts 173 and 174 ended on the couch): that fails the check.
CAMERA_SHOT_FACE_SHARE = 0.2
# The webcam panel may be empty during a camera shot in at most this many of the
# checked frames (one frame can be the very moment the stream switches scenes).
MAX_EMPTY_WEBCAM_FRAMES = 1
# Check frames are taken at least this many seconds away from a layout switch.
SWITCH_MARGIN = 0.15
# The platform safe zone when the caller gives none (pixels from each edge).
DEFAULT_SAFE_ZONE = {"top": 120, "bottom": 420, "left": 40, "right": 140}
# The caption and hook text are drawn between these x positions
# (src/video/animation/drawing.py SAFE_LEFT / SAFE_RIGHT).
TEXT_LEFT = 90
TEXT_RIGHT = 930


# ---------------------------------------------------------------------------
# Reading frames
# ---------------------------------------------------------------------------

def read_rgb_frame(path, seconds, width, height):
    """
    Read one frame of a video as red/green/blue pixels at a given size.

    Args:
        path (str): The video file.
        seconds (float): When in the video.
        width (int): Width to read it at.
        height (int): Height to read it at.

    Returns:
        numpy array (height, width, 3) or None when it could not be read.
    """
    command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, seconds):.3f}", "-i", str(path),
               "-frames:v", "1", "-vf", f"scale={width}:{height}:flags=area", "-f", "rawvideo",
               "-pix_fmt", "rgb24", "-"]
    result = subprocess.run(command, capture_output=True)
    expected = width * height * 3
    if result.returncode != 0 or len(result.stdout) < expected:
        return None
    return np.frombuffer(result.stdout[:expected], dtype=np.uint8).reshape(height, width, 3)


def away_from_switches(layout, seconds, duration):
    """
    Move a check time off a layout switch, so the checked frame clearly belongs to one layout.

    A frame read at a switch can come from either side of it (the video's
    frames do not fall exactly on the switch time), and the check would then
    compare the picture with the wrong layout. Edge switches (facecam.
    keep_edge_switches) often sit about 1 second before the end, exactly where
    the "end" frame is checked.

    Args:
        layout (dict): {"segments": [...]}.
        seconds (float): The planned check time.
        duration (float): Clip length.

    Returns:
        float: The same time, or one SWITCH_MARGIN seconds into the nearest segment.

    Example:
        segments 0-18.98 and 18.98-19.98, check at 18.98 → 19.13.
    """
    for segment in layout["segments"][1:]:
        switch = segment["start"]
        if abs(seconds - switch) < SWITCH_MARGIN:
            if switch + SWITCH_MARGIN < duration:
                return round(switch + SWITCH_MARGIN, 2)
            return round(max(0.0, switch - SWITCH_MARGIN), 2)
    return seconds


def check_times(duration):
    """
    Pick the moments to show and check: start, 20%, 40%, 60%, 80% and end.

    Args:
        duration (float): The finished clip's length in seconds.

    Returns:
        list[tuple]: [("start", seconds), ("20%", seconds), ..., ("end", seconds)].

    Example:
        check_times(30) → [("start", 1.0), ("20%", 6.0), ("40%", 12.0), ("60%", 18.0),
                           ("80%", 24.0), ("end", 29.0)]
    """
    early = min(1.0, duration * 0.1)
    late = max(early, duration - 1.0)
    times = []
    for name, share in CHECK_POINTS:
        seconds = duration * share
        if name == "start":
            seconds = early
        elif name == "end":
            seconds = late
        times.append((name, round(seconds, 2)))
    return times


# ---------------------------------------------------------------------------
# Comparing pictures
# ---------------------------------------------------------------------------

def small_gray(rgb):
    """
    Shrink a picture to the small grayscale comparison size.

    Args:
        rgb (numpy array): A picture (rows, columns, 3).

    Returns:
        numpy array: COMPARE_HEIGHT x COMPARE_WIDTH floats.
    """
    import cv2

    gray = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, (COMPARE_WIDTH, COMPARE_HEIGHT), interpolation=cv2.INTER_AREA)
    return small.astype(float)


def correlation(first, second, keep=None):
    """
    Measure how alike two same-sized pictures are (Pearson correlation).

    Args:
        first (numpy array): A picture.
        second (numpy array): Another picture of the same size.
        keep (numpy array or None): True where pixels are compared (None = all).

    Returns:
        float: 1.0 = the same pattern; near 0 = unrelated. Two flat
               (single-colour) pictures count as alike when their brightness matches.
    """
    if keep is not None:
        first = first[keep]
        second = second[keep]
    first = first - first.mean()
    second = second - second.mean()
    spread = float(np.sqrt((first * first).sum() * (second * second).sum()))
    if spread < 1e-6:
        # Flat pictures have no pattern to compare; compare their brightness instead.
        if abs(float(first.mean() - second.mean())) < 12:
            return 1.0
        return 0.0
    return float((first * second).sum() / spread)


def zoomed_copy(rgb, edge):
    """
    Cut a share off every edge of a picture (what a crop/zoom would show).

    Args:
        rgb (numpy array): A picture.
        edge (float): Share removed from each edge, e.g. 0.05.

    Returns:
        numpy array: The smaller middle part.
    """
    rows, columns = rgb.shape[:2]
    top = int(rows * edge)
    left = int(columns * edge)
    return rgb[top:rows - top, left:columns - left]


def patch_mask(plan, panel):
    """
    Mark which comparison pixels are compared (False under the blurred facecam patch).

    Args:
        plan (dict): The layout plan.
        panel (dict): The gameplay panel.

    Returns:
        numpy array or None: COMPARE_HEIGHT x COMPARE_WIDTH booleans, or None when there is no patch.
    """
    patch = plan.get("patch")
    if not patch or panel["role"] != "gameplay":
        return None
    keep = np.ones((COMPARE_HEIGHT, COMPARE_WIDTH), dtype=bool)
    scale_x = COMPARE_WIDTH / panel["width"]
    scale_y = COMPARE_HEIGHT / panel["height"]
    left = int(patch["x"] * scale_x)
    top = int(patch["y"] * scale_y)
    right = int((patch["x"] + patch["width"]) * scale_x) + 1
    bottom = int((patch["y"] + patch["height"]) * scale_y) + 1
    keep[top:bottom, left:right] = False
    return keep


def text_mask(plan, panel, text_boxes):
    """
    Mark the comparison pixels hidden under text drawn ON the stream picture (stack layout).

    Args:
        plan (dict): The layout plan.
        panel (dict): The stream picture's panel.
        text_boxes (list[dict]): Screen rectangles of the hook and captions.

    Returns:
        numpy array or None: COMPARE_HEIGHT x COMPARE_WIDTH booleans (False under text),
                             or None when no text sits on the picture.
    """
    if plan.get("gameplay_mode") != "stack" or not text_boxes:
        return None
    keep = np.ones((COMPARE_HEIGHT, COMPARE_WIDTH), dtype=bool)
    for box in text_boxes:
        top = int((box["top"] - panel["top"]) * COMPARE_HEIGHT / panel["height"])
        bottom = int((box["bottom"] - panel["top"]) * COMPARE_HEIGHT / panel["height"]) + 1
        if bottom > 0 and top < COMPARE_HEIGHT:
            keep[max(0, top):min(COMPARE_HEIGHT, bottom), :] = False
    return keep


def picture_match(output_frame, plan, source_frame, text_boxes=None):
    """
    Compare the stream picture on screen with the whole source frame.

    Args:
        output_frame (numpy array): The finished frame (1920, 1080, 3).
        plan (dict): The layout plan in use at that moment.
        source_frame (numpy array): The matching source frame.

    Returns:
        dict: {"match": alike-ness with the whole frame, "zoomed": alike-ness with a
               slightly cropped frame, "passed": bool}.
    """
    panel = main_picture(plan)
    shown = output_frame[panel["top"]:panel["top"] + panel["height"], panel["left"]:panel["left"] + panel["width"]]
    keep = patch_mask(plan, panel)
    under_text = text_mask(plan, panel, text_boxes)
    if under_text is not None:
        keep = under_text if keep is None else keep & under_text
    shown_small = small_gray(shown)
    # The part of the source the panel should show: the whole frame (or the
    # opted-in focus slice). Its pixels must match better than a zoomed copy.
    crop = panel["crop"]
    expected = source_frame[crop["y"]:crop["y"] + crop["height"], crop["x"]:crop["x"] + crop["width"]]
    whole = correlation(shown_small, small_gray(expected), keep)
    zoomed = correlation(shown_small, small_gray(zoomed_copy(expected, ZOOM_TEST_EDGE)), keep)
    passed = whole >= MIN_PICTURE_MATCH and whole >= zoomed
    return {"match": round(whole, 3), "zoomed": round(zoomed, 3), "passed": passed}


# ---------------------------------------------------------------------------
# Faces
# ---------------------------------------------------------------------------

def faces_in_picture(detector, rgb):
    """
    Find faces in any picture (any size), as pixel boxes.

    Args:
        detector: From framing.face_detector().
        rgb (numpy array): The picture.

    Returns:
        list[dict]: {"x", "y", "w", "h"} in the picture's own pixels.
    """
    import cv2

    rows, columns = rgb.shape[:2]
    if rows < 16 or columns < 16:
        return []
    bgr = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2BGR)
    faces = []
    for face in framing.faces_in_frame(detector, bgr):
        faces.append({"x": face["x"] * columns, "y": face["y"] * rows,
                      "w": face["w"] * columns, "h": face["h"] * rows})
    return faces


def streamer_on_camera(detector, source_frame):
    """
    Check whether the source frame shows someone full screen on camera.

    Args:
        detector: The face detector.
        source_frame (numpy array): The whole source frame.

    Returns:
        bool: True when a face at least CAMERA_SHOT_FACE_SHARE of the picture's
              height is found anywhere in the frame.
    """
    rows = source_frame.shape[0]
    for face in faces_in_picture(detector, source_frame):
        if face["h"] >= CAMERA_SHOT_FACE_SHARE * rows:
            return True
    return False


def face_check(output_frame, plan, source_frame, detector):
    """
    Check that the streamer's face is fully visible in the facecam panel.

    Args:
        output_frame (numpy array): The finished frame.
        plan (dict): A split plan.
        source_frame (numpy array): The matching source frame (full size).
        detector: The face detector.

    Returns:
        dict: {"checked": bool (False when the source webcam shows no face),
               "passed": bool, "detail": plain text}.
    """
    panel = facecam_panel(plan)
    crop = panel["crop"]
    source_part = source_frame[crop["y"]:crop["y"] + crop["height"], crop["x"]:crop["x"] + crop["width"]]
    if not faces_in_picture(detector, source_part):
        if streamer_on_camera(detector, source_frame):
            return {"checked": True, "passed": False,
                    "detail": "the webcam panel is empty while the stream shows the streamer full screen"}
        return {"checked": False, "passed": True, "detail": "no face in the source webcam at this moment"}
    shown = output_frame[panel["top"]:panel["top"] + panel["height"], panel["left"]:panel["left"] + panel["width"]]
    faces = faces_in_picture(detector, shown)
    if not faces:
        return {"checked": True, "passed": False, "detail": "no face found in the facecam panel"}
    sides = source_edge_sides(panel, source_frame.shape[1], source_frame.shape[0])
    for face in faces:
        on_screen = {"left": panel["left"] + face["x"], "top": panel["top"] + face["y"],
                     "right": panel["left"] + face["x"] + face["w"], "bottom": panel["top"] + face["y"] + face["h"]}
        if face_is_whole(on_screen, panel, SPLIT, sides):
            return {"checked": True, "passed": True, "detail": "face fully inside the facecam panel"}
    return {"checked": True, "passed": False, "detail": "the face touches the edge of the facecam panel (cut off)"}


# ---------------------------------------------------------------------------
# Faces across the whole clip (about 4 frames a second)
# ---------------------------------------------------------------------------

def start_frame_reader(path, start, duration, fps, width, height):
    """
    Start FFmpeg reading a stretch of video as raw pictures, a few per second.

    Args:
        path (str): The video file.
        start (float): Where to start, in seconds.
        duration (float): How many seconds to read.
        fps (float): Pictures per second.
        width (int): Picture width to read at.
        height (int): Picture height to read at.

    Returns:
        subprocess.Popen: The running FFmpeg; read pictures with next_frame().
    """
    command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{duration:.3f}",
               "-i", str(path), "-an", "-vf", f"fps={fps},scale={width}:{height}:flags=area",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def next_frame(reader, width, height):
    """
    Read the next picture from a frame reader.

    Args:
        reader (subprocess.Popen): From start_frame_reader().
        width (int): Picture width.
        height (int): Picture height.

    Returns:
        numpy array (height, width, 3) or None at the end.
    """
    size = width * height * 3
    data = reader.stdout.read(size)
    if len(data) < size:
        return None
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)


def stop_reader(reader):
    """
    Stop a frame reader and wait for FFmpeg to exit.

    Args:
        reader (subprocess.Popen): From start_frame_reader().
    """
    reader.stdout.close()
    if reader.poll() is None:
        reader.terminate()
    try:
        reader.wait(timeout=10)
    except subprocess.TimeoutExpired:
        reader.kill()
        reader.wait()


def checked_panel(plan):
    """
    Pick the panel whose faces are checked at a moment.

    Args:
        plan (dict): The layout plan in use.

    Returns:
        dict or None: The facecam panel (split), the picture panel (fit, face_crop),
                      or None (full: gameplay with no webcam; nothing to check).
    """
    if plan["mode"] == SPLIT:
        return facecam_panel(plan)
    if plan["mode"] in (FIT, FACE_CROP):
        return main_picture(plan)
    return None


def faces_on_screen(detector, output_frame, panel):
    """
    Find the faces inside one panel of a finished frame, in screen pixels.

    Args:
        detector: The face detector.
        output_frame (numpy array): The finished 1080x1920 frame.
        panel (dict): The panel to look in.

    Returns:
        list[dict]: {"left", "top", "right", "bottom"} screen boxes.
    """
    shown = output_frame[panel["top"]:panel["top"] + panel["height"], panel["left"]:panel["left"] + panel["width"]]
    boxes = []
    for face in faces_in_picture(detector, shown):
        boxes.append({"left": panel["left"] + face["x"], "top": panel["top"] + face["y"],
                      "right": panel["left"] + face["x"] + face["w"], "bottom": panel["top"] + face["y"] + face["h"]})
    return boxes


def largest(boxes):
    """
    Pick the biggest box (the main face).

    Args:
        boxes (list[dict]): {"left", "top", "right", "bottom"} boxes (not empty).

    Returns:
        dict: The box with the largest area.
    """
    best = boxes[0]
    for box in boxes[1:]:
        if area(box) > area(best):
            best = box
    return best


def area(box):
    """
    Measure a screen box's area in square pixels.

    Args:
        box (dict): {"left", "top", "right", "bottom"}.

    Returns:
        float: width x height.
    """
    return (box["right"] - box["left"]) * (box["bottom"] - box["top"])


def source_edge_sides(panel, source_width, source_height):
    """
    Find which sides of a panel are the stream picture's own edges.

    A face touching such a side is cut by the camera itself (the streamer
    leaned out of shot), not by our layout. A side that is NOT a source
    edge is a crop we made, and a face touching it is cut by us.

    Args:
        panel (dict): The panel (its "crop" is in source pixels).
        source_width (int): Source width.
        source_height (int): Source height.

    Returns:
        dict: {"left", "top", "right", "bottom"} → True when that side is the source's edge.

    Example:
        A fit picture (the whole frame) → all four True; Jason's facecam crop
        at the right edge of the stream → only "right" True.
    """
    crop = panel["crop"]
    return {"left": crop["x"] <= 1, "top": crop["y"] <= 1,
            "right": crop["x"] + crop["width"] >= source_width - 2,
            "bottom": crop["y"] + crop["height"] >= source_height - 2}


def face_is_whole(face, panel, mode, source_sides=None):
    """
    Check that a face on screen is not cut off by OUR layout.

    Args:
        face (dict): Screen box of the face.
        panel (dict): The panel it is in.
        mode (str): The layout; in split the face must also keep SCREEN_MARGIN
                    from the screen edges (the facecam panel is ours to place).
        source_sides (dict or None): From source_edge_sides(); a face touching a
            side that is the stream's own edge is not counted as cut (None = no such sides).

    Returns:
        bool: True when the face touches no panel side that we cropped (and keeps the margin).
    """
    source_sides = source_sides or {}
    touching = {"left": face["left"] < panel["left"] + EDGE_MARGIN,
                "top": face["top"] < panel["top"] + EDGE_MARGIN,
                "right": face["right"] > panel["left"] + panel["width"] - EDGE_MARGIN,
                "bottom": face["bottom"] > panel["top"] + panel["height"] - EDGE_MARGIN}
    for side, touches in touching.items():
        if touches and not source_sides.get(side, False):
            return False
    if mode != SPLIT:
        return True
    side_margin = OUTPUT_WIDTH * SCREEN_MARGIN
    end_margin = OUTPUT_HEIGHT * SCREEN_MARGIN
    clipped = clip_to_panel(face, panel)
    return (clipped["left"] >= side_margin and clipped["right"] <= OUTPUT_WIDTH - side_margin
            and clipped["top"] >= end_margin and clipped["bottom"] <= OUTPUT_HEIGHT - end_margin)


def clip_to_panel(face, panel):
    """
    Trim a face box to the panel (the detector may guess past the picture's edge).

    Args:
        face (dict): Screen box.
        panel (dict): The panel.

    Returns:
        dict: The part of the box inside the panel.
    """
    return {"left": max(face["left"], panel["left"]), "top": max(face["top"], panel["top"]),
            "right": min(face["right"], panel["left"] + panel["width"]),
            "bottom": min(face["bottom"], panel["top"] + panel["height"])}


def text_rectangles(positions, caption_height, hook_height):
    """
    Describe where the hook and captions are drawn, as screen rectangles.

    Args:
        positions (dict): {"hook_y", "caption_y"}.
        caption_height (float): Caption line height.
        hook_height (float): Hook block height.

    Returns:
        list[dict]: {"name", "left", "top", "right", "bottom"}.
    """
    rectangles = []
    for block in text_blocks(positions, caption_height, hook_height):
        rectangles.append({"name": block["name"], "left": TEXT_LEFT, "top": block["top"],
                           "right": TEXT_RIGHT, "bottom": block["bottom"]})
    return rectangles


def overlaps(first, second):
    """
    Check whether two screen boxes overlap.

    Args:
        first (dict): {"left", "top", "right", "bottom"}.
        second (dict): The same.

    Returns:
        bool: True when they share any area.
    """
    return (first["left"] < second["right"] and second["left"] < first["right"]
            and first["top"] < second["bottom"] and second["top"] < first["bottom"])


def judge_followed_face(source_faces, panel, seconds, text_boxes):
    """
    Judge a moving face_crop moment by geometry: is the followed (biggest) face inside the crop then?

    In a crowd the biggest face ON SCREEN may be a bystander at the edge
    (allowed to be cut in this opt-in layout), so the followed person is
    checked from the source frame and the crop's position at that moment.

    Args:
        source_faces (list[dict]): Faces in the whole source frame (pixels: x, y, w, h).
        panel (dict): The face_crop panel (with "track").
        seconds (float): The moment, in clip seconds.
        text_boxes (list[dict]): Screen rectangles of the text.

    Returns:
        dict: {"status": "whole" | "cut" | "covered", "faces": [the followed face on screen]}.
    """
    from src.video.clip_layout import track_x_at

    main = source_faces[0]
    for face in source_faces:
        if face["w"] * face["h"] > main["w"] * main["h"]:
            main = face
    left = track_x_at(panel["track"], seconds)
    width = panel["crop"]["width"]
    scale = panel["width"] / width
    shown = {"left": (main["x"] - left) * scale, "top": main["y"] * scale,
             "right": (main["x"] + main["w"] - left) * scale, "bottom": (main["y"] + main["h"]) * scale}
    # 8 source pixels of slack: the crop's position is rounded and the detector's box wobbles.
    if main["x"] < left - 8 or main["x"] + main["w"] > left + width + 8:
        return {"status": "cut", "faces": [shown]}
    for box in text_boxes:
        if overlaps(shown, box):
            return {"status": "covered", "faces": [shown]}
    return {"status": "whole", "faces": [shown]}


def judge_face_frame(output_frame, source_frame, plan, detector, text_boxes, seconds=None):
    """
    Judge one moment: if the source shows a face, is it whole and uncovered on screen?

    Args:
        output_frame (numpy array): The finished frame.
        source_frame (numpy array): The matching source frame (full size).
        plan (dict): The layout plan in use.
        detector: The face detector.
        text_boxes (list[dict]): From text_rectangles() for this plan.

    Returns:
        dict: {"status": "skipped" | "no_face" | "empty_webcam" | "whole" | "cut" | "missed"
               | "covered", "faces": screen boxes found}. "cut" means the face touches a panel
               side WE cropped; a face cut by the camera's own edge is not ours.
               "empty_webcam": the webcam panel shows no face while the stream
               shows the streamer full screen.
    """
    panel = checked_panel(plan)
    if panel is None:
        return {"status": "skipped", "faces": []}
    crop = panel["crop"]
    if panel.get("track"):
        # A moving crop: look for the source's faces in the whole frame.
        crop = {"x": 0, "y": crop["y"], "width": source_frame.shape[1], "height": crop["height"]}
    source_part = source_frame[crop["y"]:crop["y"] + crop["height"], crop["x"]:crop["x"] + crop["width"]]
    scale = panel["width"] / max(1, crop["width"])
    source_faces = []
    for face in faces_in_picture(detector, source_part):
        if face["h"] * scale >= MIN_CHECKED_FACE_PIXELS:
            source_faces.append(face)
    if not source_faces:
        if plan["mode"] == SPLIT and streamer_on_camera(detector, source_frame):
            return {"status": "empty_webcam", "faces": []}
        return {"status": "no_face", "faces": []}
    if panel.get("track") and seconds is not None:
        return judge_followed_face(source_faces, panel, seconds, text_boxes)
    faces = faces_on_screen(detector, output_frame, panel)
    if not faces:
        return {"status": "missed", "faces": []}
    main = largest(faces)
    sides = source_edge_sides(panel, source_frame.shape[1], source_frame.shape[0])
    if panel.get("track"):
        sides["left"] = False    # the moving crop's sides are ours
        sides["right"] = False
    if not face_is_whole(main, panel, plan["mode"], sides):
        return {"status": "cut", "faces": faces}
    main = clip_to_panel(main, panel)
    for box in text_boxes:
        if overlaps(main, box):
            return {"status": "covered", "faces": faces}
    return {"status": "whole", "faces": faces}


def face_timeline_check(output_path, source_path, source_start, layout, source_width, source_height,
                        duration, text_for_plan, detector, fps=FACE_CHECK_FPS):
    """
    Check the face in the finished video about `fps` times a second, across the whole clip.

    Args:
        output_path (str): The finished MP4.
        source_path (str): The video it was made from.
        source_start (float): Where the clip starts in the source.
        layout (dict): {"segments": [...]}.
        source_width (int): Source width.
        source_height (int): Source height.
        duration (float): Clip length.
        text_for_plan (function): Gives the text rectangles for a plan.
        detector: The face detector.
        fps (float): Checks per second.

    Returns:
        dict: {"checked": frames where the source showed a face, "whole", "cut",
               "missed", "covered", "empty_webcam", "problem_times": {status: [seconds...]},
               "passed": bool, "detail": plain text}.
    """
    counts = {"whole": 0, "cut": 0, "missed": 0, "covered": 0, "empty_webcam": 0}
    problem_times = {"cut": [], "missed": [], "covered": [], "empty_webcam": []}
    output_reader = start_frame_reader(output_path, 0.0, duration, fps, OUTPUT_WIDTH, OUTPUT_HEIGHT)
    source_reader = start_frame_reader(source_path, source_start, duration, fps, source_width, source_height)
    frame_number = 0
    try:
        while True:
            output_frame = next_frame(output_reader, OUTPUT_WIDTH, OUTPUT_HEIGHT)
            source_frame = next_frame(source_reader, source_width, source_height)
            if output_frame is None or source_frame is None:
                break
            seconds = round(frame_number / fps, 2)
            frame_number += 1
            plan = plan_at(layout, seconds)
            result = judge_face_frame(output_frame, source_frame, plan, detector, text_for_plan(plan), seconds)
            status = result["status"]
            if status in counts:
                counts[status] += 1
            if status in problem_times:
                problem_times[status].append(seconds)
    finally:
        stop_reader(output_reader)
        stop_reader(source_reader)
    checked = counts["whole"] + counts["cut"] + counts["missed"] + counts["covered"] + counts["empty_webcam"]
    missed_share = counts["missed"] / checked if checked else 0.0
    passed = (counts["cut"] == 0 and counts["covered"] == 0 and missed_share <= MAX_MISSED_FACE_SHARE
              and counts["empty_webcam"] <= MAX_EMPTY_WEBCAM_FRAMES)
    detail = (f"{checked} frames with a face checked ({fps}/s): {counts['whole']} whole, {counts['cut']} cut off, "
              f"{counts['missed']} not found, {counts['covered']} covered by text")
    if counts["empty_webcam"]:
        detail += f", {counts['empty_webcam']} with an empty webcam panel while the streamer is on camera"
    for status in ("cut", "covered", "missed", "empty_webcam"):
        if problem_times[status]:
            shown = []
            for value in problem_times[status][:6]:
                shown.append(f"{value:.1f}")
            detail += f"; {status} at {', '.join(shown)} s"
    result = {"checked": checked, "problem_times": problem_times, "passed": passed, "detail": detail,
              "frames": frame_number}
    result.update(counts)
    return result


# ---------------------------------------------------------------------------
# Checks on the plan itself (no video needed)
# ---------------------------------------------------------------------------

def text_in_safe_zone(positions, caption_height, hook_height, safe_zone):
    """
    List text blocks that reach into the platform's button/caption areas.

    Args:
        positions (dict): {"hook_y", "caption_y"}.
        caption_height (float): Caption line height.
        hook_height (float): Hook block height.
        safe_zone (dict): {"top", "bottom", "left", "right"} pixels covered by the apps.

    Returns:
        list[str]: Plain-English problems (empty when all text is safe).
    """
    problems = []
    lowest_allowed = OUTPUT_HEIGHT - safe_zone["bottom"]
    for block in text_blocks(positions, caption_height, hook_height):
        if block["top"] < safe_zone["top"] or block["bottom"] > lowest_allowed:
            problems.append(f"the {block['name']} (rows {block['top']:.0f}-{block['bottom']:.0f}) leave the safe "
                            f"zone (rows {safe_zone['top']}-{lowest_allowed})")
    if TEXT_LEFT < safe_zone["left"] or TEXT_RIGHT > OUTPUT_WIDTH - safe_zone["right"]:
        problems.append("the text runs under the side buttons")
    return problems


def plan_problems(layout, source_width, source_height, positions_for_plan, safe_zone=None, text_heights=None):
    """
    Check every plan a clip uses: whole frame shown, shape kept, text off the pictures and inside the safe zone.

    Args:
        layout (dict): {"segments": [...]}.
        source_width (int): Source picture width.
        source_height (int): Source picture height.
        positions_for_plan (function): Gives {"hook_y", "caption_y"} for a plan
                                       (the renderer's own text positions).
        safe_zone (dict or None): {"top", "bottom", "left", "right"} (None = DEFAULT_SAFE_ZONE).
        text_heights (tuple or None): (caption height, hook height) as drawn (None = typical sizes).

    Returns:
        list[dict]: {"name", "passed", "detail"} for each check.
    """
    safe_zone = safe_zone or DEFAULT_SAFE_ZONE
    caption_height, hook_height = text_heights or (CAPTION_BLOCK_HEIGHT, HOOK_BLOCK_HEIGHT)
    checks = []
    for plan in distinct_plans(layout):
        mode = plan["mode"]
        focus = plan.get("gameplay_mode") in ("focus", "stack")
        if focus:
            checks.append({"name": "whole_picture", "passed": True,
                           "detail": f"{mode}: {plan['gameplay_mode']} mode (opted in for this streamer) "
                                     "cuts the gameplay sides"})
        elif mode != FACE_CROP:
            whole = shows_whole_frame(plan, source_width, source_height)
            detail = f"{mode}: the complete {source_width}x{source_height} frame is on screen"
            if not whole:
                detail = f"{mode}: part of the source frame is not on screen"
            checks.append({"name": "whole_picture", "passed": whole, "detail": detail})
            error = aspect_error(main_picture(plan))
            checks.append({"name": "shape_kept", "passed": error <= MAX_ASPECT_ERROR,
                           "detail": f"{mode}: picture shape differs from the source by {error * 100:.2f}%"})
        camera = facecam_panel(plan)
        if camera is not None:
            error = aspect_error(camera)
            checks.append({"name": "shape_kept", "passed": error <= MAX_ASPECT_ERROR,
                           "detail": f"{mode}: facecam shape differs from the webcam box by {error * 100:.2f}%"})
        positions = positions_for_plan(plan)
        covering = text_covering_pictures(plan, positions, caption_height, hook_height)
        detail = f"{mode}: text stays off the pictures"
        if covering:
            detail = f"{mode}: " + "; ".join(covering)
        checks.append({"name": "text_clear", "passed": not covering, "detail": detail})
        outside = text_in_safe_zone(positions, caption_height, hook_height, safe_zone)
        detail = f"{mode}: hook and captions inside the safe zone"
        if outside:
            detail = f"{mode}: " + "; ".join(outside)
        checks.append({"name": "text_in_safe_zone", "passed": not outside, "detail": detail})
    return checks


# ---------------------------------------------------------------------------
# The whole check
# ---------------------------------------------------------------------------

def check_layout(output_path, source_path, source_start, layout, source_width, source_height,
                 duration, positions_for_plan, sheet_path=None, safe_zone=None, text_heights=None,
                 face_fps=FACE_CHECK_FPS):
    """
    Check a finished clip's layout and save its contact sheet.

    Args:
        output_path (str): The finished MP4 (1080x1920).
        source_path (str): The video it was made from.
        source_start (float): Where the clip starts in the source, in seconds.
        layout (dict): The layout used ({"segments": [...]}).
        source_width (int): Source picture width.
        source_height (int): Source picture height.
        duration (float): The finished clip's length.
        positions_for_plan (function): Gives the text positions for a plan.
        sheet_path (str or None): Where to save the contact sheet PNG (None = not saved).
        safe_zone (dict or None): {"top", "bottom", "left", "right"} pixels the apps cover.
        text_heights (tuple or None): (caption height, hook height) as drawn.
        face_fps (float): How many times a second faces are checked (0 = only the sheet's 6 moments).

    Returns:
        dict: {"passed": bool, "problems": [plain text], "checks": [...],
               "frames": [...], "face_timeline": {...} or None, "sheet": path or None}.
    """
    safe_zone = safe_zone or DEFAULT_SAFE_ZONE
    caption_height, hook_height = text_heights or (CAPTION_BLOCK_HEIGHT, HOOK_BLOCK_HEIGHT)
    checks = plan_problems(layout, source_width, source_height, positions_for_plan, safe_zone,
                           (caption_height, hook_height))
    detector = framing.face_detector()

    def text_for_plan(plan):
        """Give the screen rectangles of the hook and captions for one plan."""
        return text_rectangles(positions_for_plan(plan), caption_height, hook_height)

    frames = []
    face_frames_checked = 0
    split_frames = 0
    for name, seconds in check_times(duration):
        seconds = away_from_switches(layout, seconds, duration)
        plan = plan_at(layout, seconds)
        output_frame = read_rgb_frame(output_path, seconds, OUTPUT_WIDTH, OUTPUT_HEIGHT)
        source_frame = read_rgb_frame(source_path, source_start + seconds, source_width, source_height)
        row = {"name": name, "seconds": seconds, "mode": plan["mode"], "output": output_frame,
               "source": source_frame, "plan": plan, "results": [], "faces": [],
               "text": text_for_plan(plan)}
        frames.append(row)
        if output_frame is None or source_frame is None:
            checks.append({"name": "frames_read", "passed": False, "detail": f"{name}: could not read the frames"})
            continue
        if plan["mode"] != FACE_CROP:
            match = picture_match(output_frame, plan, source_frame, row["text"])
            row["results"].append(f"picture match {match['match']:.2f} (zoomed {match['zoomed']:.2f})")
            checks.append({"name": "whole_picture", "passed": match["passed"],
                           "detail": f"{name} ({seconds:.1f} s): shown picture vs whole source frame "
                                     f"{match['match']:.2f}, vs a cropped frame {match['zoomed']:.2f}"})
        panel = checked_panel(plan)
        if detector is not None and panel is not None:
            row["faces"] = faces_on_screen(detector, output_frame, panel)
        if plan["mode"] == SPLIT and detector is not None:
            split_frames += 1
            result = face_check(output_frame, plan, source_frame, detector)
            row["results"].append(result["detail"])
            if result["checked"]:
                face_frames_checked += 1
                checks.append({"name": "face_visible", "passed": result["passed"],
                               "detail": f"{name} ({seconds:.1f} s): {result['detail']}"})
    timeline = None
    if detector is not None and face_fps > 0:
        timeline = face_timeline_check(output_path, source_path, source_start, layout, source_width,
                                       source_height, duration, text_for_plan, detector, face_fps)
        if timeline["checked"]:
            checks.append({"name": "face_timeline", "passed": timeline["passed"], "detail": timeline["detail"]})
            face_frames_checked += timeline["checked"]
    if split_frames and not face_frames_checked:
        checks.append({"name": "face_visible", "passed": False,
                       "detail": "The clip uses the facecam layout, but no face could be confirmed in any checked frame."})
    problems = []
    for check in checks:
        if not check["passed"]:
            problems.append(check["detail"])
    report = {"passed": not problems, "problems": problems, "checks": checks, "sheet": None,
              "face_timeline": timeline}
    if sheet_path:
        save_contact_sheet(frames, report, layout, sheet_path, safe_zone)
        report["sheet"] = str(sheet_path)
    report["frames"] = []
    for row in frames:
        report["frames"].append({"name": row["name"], "seconds": row["seconds"], "mode": row["mode"],
                                 "results": row["results"]})
    return report


# ---------------------------------------------------------------------------
# Contact sheet
# ---------------------------------------------------------------------------

def draw_box_on_source(image, plan, scale):
    """
    Outline the webcam box (split) on a source frame, so its position can be checked.

    Args:
        image (PIL.Image): The shrunk source frame (changed in place).
        plan (dict): The plan in use.
        scale (float): Shrink factor from source pixels to the image.
    """
    from PIL import ImageDraw

    camera = facecam_panel(plan)
    if camera is None:
        return
    crop = camera["crop"]
    draw = ImageDraw.Draw(image)
    draw.rectangle([crop["x"] * scale, crop["y"] * scale, (crop["x"] + crop["width"]) * scale - 1,
                    (crop["y"] + crop["height"]) * scale - 1], outline=(255, 60, 60), width=3)


def draw_output_guides(image, row, safe_zone, scale):
    """
    Outline the safe zone (yellow), text bands (blue) and faces found (green) on an output frame.

    Args:
        image (PIL.Image): The shrunk output frame (changed in place).
        row (dict): The sheet row ({"text", "faces"} in screen pixels).
        safe_zone (dict): {"top", "bottom", "left", "right"}.
        scale (float): Shrink factor from screen pixels to the image.
    """
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    left = safe_zone["left"] * scale
    top = safe_zone["top"] * scale
    right = (OUTPUT_WIDTH - safe_zone["right"]) * scale
    bottom = (OUTPUT_HEIGHT - safe_zone["bottom"]) * scale
    draw.rectangle([left, top, right, bottom], outline=(255, 220, 0), width=1)
    for box in row.get("text", []):
        draw.rectangle([box["left"] * scale, box["top"] * scale, box["right"] * scale, box["bottom"] * scale],
                       outline=(80, 160, 255), width=1)
    for face in row.get("faces", []):
        draw.rectangle([face["left"] * scale, face["top"] * scale, face["right"] * scale, face["bottom"] * scale],
                       outline=(60, 230, 90), width=2)


def save_contact_sheet(frames, report, layout, sheet_path, safe_zone=None):
    """
    Save the side-by-side picture: source frame | output frame, for each checked moment.

    On the output frames: the platform safe zone (yellow), the hook/caption
    bands (blue) and the faces found (green). On the source: the webcam box
    used (red).

    Args:
        frames (list[dict]): Rows from check_layout() with the pictures.
        report (dict): The check results (written at the bottom).
        layout (dict): The layout (its time ranges are written at the top).
        sheet_path (str): Where to save the PNG.
        safe_zone (dict or None): {"top", "bottom", "left", "right"} (None = DEFAULT_SAFE_ZONE).
    """
    from PIL import Image, ImageDraw

    from src.video.animation.drawing import get_font

    safe_zone = safe_zone or DEFAULT_SAFE_ZONE
    row_height = SHEET_OUTPUT_HEIGHT + SHEET_GAP
    footer = 60 + 34 * max(1, len(report["problems"]))
    width = SHEET_SOURCE_WIDTH + SHEET_OUTPUT_WIDTH + SHEET_GAP * 3
    height = SHEET_TEXT_HEIGHT + row_height * len(frames) + footer
    sheet = Image.new("RGB", (width, height), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    title_font = get_font(30)
    small_font = get_font(22, "bold")
    status = "PASSED"
    color = (90, 200, 120)
    if not report["passed"]:
        status = "NEEDS REVIEW"
        color = (255, 90, 90)
    draw.text((SHEET_GAP, 20), f"Layout check: {status}", font=title_font, fill=color)
    ranges = []
    for segment in layout["segments"]:
        ranges.append(f"{segment['plan']['mode']} {segment['start']:.1f}-{segment['end']:.1f}s")
    legend = "  ·  yellow = safe zone, blue = text, green = face, red = webcam box"
    draw.text((SHEET_GAP, 66), "Layouts: " + ", ".join(ranges) + legend, font=small_font, fill=(220, 220, 220))
    top = SHEET_TEXT_HEIGHT
    for row in frames:
        source_height = SHEET_SOURCE_HEIGHT
        if row["source"] is not None:
            source_image = Image.fromarray(row["source"])
            # Fit the source inside the 768x432 slot whatever its shape (4:3, vertical...).
            scale = min(SHEET_SOURCE_WIDTH / source_image.width, SHEET_SOURCE_HEIGHT / source_image.height)
            source_height = int(source_image.height * scale)
            source_image = source_image.resize((int(source_image.width * scale), source_height))
            draw_box_on_source(source_image, row["plan"], scale)
            sheet.paste(source_image, (SHEET_GAP, top + 60))
        if row["output"] is not None:
            output_image = Image.fromarray(row["output"]).resize((SHEET_OUTPUT_WIDTH, SHEET_OUTPUT_HEIGHT))
            draw_output_guides(output_image, row, safe_zone, SHEET_OUTPUT_WIDTH / OUTPUT_WIDTH)
            sheet.paste(output_image, (SHEET_SOURCE_WIDTH + SHEET_GAP * 2, top))
        draw.text((SHEET_GAP, top), f"{row['name']} — {row['seconds']:.1f} s — {row['mode']}",
                  font=title_font, fill=(255, 255, 255))
        text_top = top + 60 + source_height + 16
        caption = "source"
        if row["mode"] == SPLIT:
            caption = "source (red box = webcam used)"
        draw.text((SHEET_GAP, text_top), caption, font=small_font, fill=(180, 180, 180))
        for number, line in enumerate(row["results"]):
            draw.text((SHEET_GAP, text_top + 34 * (number + 1)), line, font=small_font, fill=(220, 220, 220))
        top += row_height
    lines = report["problems"]
    if not lines:
        lines = ["All layout checks passed."]
        if report.get("face_timeline"):
            lines = ["All layout checks passed. " + report["face_timeline"]["detail"]]
    for number, problem in enumerate(lines):
        draw.text((SHEET_GAP, top + 10 + 34 * number), problem[:110], font=small_font, fill=color)
    sheet.save(sheet_path)
