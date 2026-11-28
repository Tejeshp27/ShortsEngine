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
#
# If any check fails the clip is marked "needs review" with the reason
# (it is never silently passed). A contact sheet — source frame next to
# output frame for each checked moment, with the results written on it —
# is saved next to the video as <video>.layout.png.
# =============================================================

import subprocess

import numpy as np

from src.clips import framing
from src.video.clip_layout import (
    FACE_CROP,
    OUTPUT_HEIGHT,
    OUTPUT_WIDTH,
    SPLIT,
    aspect_error,
    distinct_plans,
    facecam_panel,
    main_picture,
    plan_at,
    shows_whole_frame,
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


def check_times(duration):
    """
    Pick the moments to check: near the start, the middle and near the end.

    Args:
        duration (float): The finished clip's length in seconds.

    Returns:
        list[tuple]: [("start", seconds), ("middle", seconds), ("end", seconds)].

    Example:
        check_times(30) → [("start", 1.0), ("middle", 15.0), ("end", 29.0)]
    """
    early = min(1.0, duration * 0.1)
    late = max(early, duration - 1.0)
    return [("start", round(early, 2)), ("middle", round(duration / 2, 2)), ("end", round(late, 2))]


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


def picture_match(output_frame, plan, source_frame):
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
    shown_small = small_gray(shown)
    whole = correlation(shown_small, small_gray(source_frame), keep)
    zoomed = correlation(shown_small, small_gray(zoomed_copy(source_frame, ZOOM_TEST_EDGE)), keep)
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
        return {"checked": False, "passed": True, "detail": "no face in the source webcam at this moment"}
    shown = output_frame[panel["top"]:panel["top"] + panel["height"], panel["left"]:panel["left"] + panel["width"]]
    faces = faces_in_picture(detector, shown)
    if not faces:
        return {"checked": True, "passed": False, "detail": "no face found in the facecam panel"}
    for face in faces:
        inside = (face["x"] >= EDGE_MARGIN and face["y"] >= EDGE_MARGIN
                  and face["x"] + face["w"] <= panel["width"] - EDGE_MARGIN
                  and face["y"] + face["h"] <= panel["height"] - EDGE_MARGIN)
        if inside:
            return {"checked": True, "passed": True, "detail": "face fully inside the facecam panel"}
    return {"checked": True, "passed": False, "detail": "the face touches the edge of the facecam panel (cut off)"}


# ---------------------------------------------------------------------------
# Checks on the plan itself (no video needed)
# ---------------------------------------------------------------------------

def plan_problems(layout, source_width, source_height, positions_for_plan):
    """
    Check every plan a clip uses: whole frame shown, shape kept, text off the pictures.

    Args:
        layout (dict): {"segments": [...]}.
        source_width (int): Source picture width.
        source_height (int): Source picture height.
        positions_for_plan (function): Gives {"hook_y", "caption_y"} for a plan
                                       (the renderer's own text positions).

    Returns:
        list[dict]: {"name", "passed", "detail"} for each check.
    """
    checks = []
    for plan in distinct_plans(layout):
        mode = plan["mode"]
        if mode != FACE_CROP:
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
        covering = text_covering_pictures(plan, positions_for_plan(plan))
        detail = f"{mode}: text stays off the pictures"
        if covering:
            detail = f"{mode}: " + "; ".join(covering)
        checks.append({"name": "text_clear", "passed": not covering, "detail": detail})
    return checks


# ---------------------------------------------------------------------------
# The whole check
# ---------------------------------------------------------------------------

def check_layout(output_path, source_path, source_start, layout, source_width, source_height,
                 duration, positions_for_plan, sheet_path=None):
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

    Returns:
        dict: {"passed": bool, "problems": [plain text], "checks": [...],
               "frames": [...], "sheet": path or None}.
    """
    checks = plan_problems(layout, source_width, source_height, positions_for_plan)
    detector = framing.face_detector()
    frames = []
    face_frames_checked = 0
    split_frames = 0
    for name, seconds in check_times(duration):
        plan = plan_at(layout, seconds)
        output_frame = read_rgb_frame(output_path, seconds, OUTPUT_WIDTH, OUTPUT_HEIGHT)
        source_frame = read_rgb_frame(source_path, source_start + seconds, source_width, source_height)
        row = {"name": name, "seconds": seconds, "mode": plan["mode"], "output": output_frame,
               "source": source_frame, "plan": plan, "results": []}
        frames.append(row)
        if output_frame is None or source_frame is None:
            checks.append({"name": "frames_read", "passed": False, "detail": f"{name}: could not read the frames"})
            continue
        if plan["mode"] != FACE_CROP:
            match = picture_match(output_frame, plan, source_frame)
            row["results"].append(f"picture match {match['match']:.2f} (zoomed {match['zoomed']:.2f})")
            checks.append({"name": "whole_picture", "passed": match["passed"],
                           "detail": f"{name} ({seconds:.1f} s): shown picture vs whole source frame "
                                     f"{match['match']:.2f}, vs a cropped frame {match['zoomed']:.2f}"})
        if plan["mode"] == SPLIT and detector is not None:
            split_frames += 1
            result = face_check(output_frame, plan, source_frame, detector)
            row["results"].append(result["detail"])
            if result["checked"]:
                face_frames_checked += 1
                checks.append({"name": "face_visible", "passed": result["passed"],
                               "detail": f"{name} ({seconds:.1f} s): {result['detail']}"})
    if split_frames and not face_frames_checked:
        checks.append({"name": "face_visible", "passed": False,
                       "detail": "The clip uses the facecam layout, but no face could be confirmed in any checked frame."})
    problems = []
    for check in checks:
        if not check["passed"]:
            problems.append(check["detail"])
    report = {"passed": not problems, "problems": problems, "checks": checks, "sheet": None}
    if sheet_path:
        save_contact_sheet(frames, report, layout, sheet_path)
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


def save_contact_sheet(frames, report, layout, sheet_path):
    """
    Save the side-by-side picture: source frame | output frame, for each checked moment.

    Args:
        frames (list[dict]): Rows from check_layout() with the pictures.
        report (dict): The check results (written at the bottom).
        layout (dict): The layout (its time ranges are written at the top).
        sheet_path (str): Where to save the PNG.
    """
    from PIL import Image, ImageDraw

    from src.video.animation.drawing import get_font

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
    draw.text((SHEET_GAP, 66), "Layouts: " + ", ".join(ranges), font=small_font, fill=(220, 220, 220))
    top = SHEET_TEXT_HEIGHT
    for row in frames:
        if row["source"] is not None:
            source_image = Image.fromarray(row["source"])
            scale = SHEET_SOURCE_WIDTH / source_image.width
            source_height = int(source_image.height * scale)
            source_image = source_image.resize((SHEET_SOURCE_WIDTH, source_height))
            draw_box_on_source(source_image, row["plan"], scale)
            sheet.paste(source_image, (SHEET_GAP, top + 60))
        if row["output"] is not None:
            output_image = Image.fromarray(row["output"]).resize((SHEET_OUTPUT_WIDTH, SHEET_OUTPUT_HEIGHT))
            sheet.paste(output_image, (SHEET_SOURCE_WIDTH + SHEET_GAP * 2, top))
        draw.text((SHEET_GAP, top), f"{row['name']} — {row['seconds']:.1f} s — {row['mode']}",
                  font=title_font, fill=(255, 255, 255))
        text_top = top + 60 + SHEET_SOURCE_HEIGHT + 16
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
    for number, problem in enumerate(lines):
        draw.text((SHEET_GAP, top + 10 + 34 * number), problem[:110], font=small_font, fill=color)
    sheet.save(sheet_path)
