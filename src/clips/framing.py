# =============================================================
# src/clips/framing.py — find faces and webcam borders in stream frames
#
# The shared face tools used by the layout system (src/clips/facecam.py),
# the face-reaction reader (src/clips/expressions.py) and the checks
# after rendering (src/clips/layout_check.py):
#
#   - the YuNet face detector (OpenCV, MIT-licensed model, 230 KB, runs on
#     the CPU for free; downloaded once and checked against its hash),
#   - reading single frames from a video,
#   - grouping faces from many frames into "the same face in the same
#     place" (a webcam face stays still; game characters move around),
#   - growing a face box to the whole head,
#   - finding a webcam's rectangular border around a head.
#
# Choosing the layout itself lives in src/clips/facecam.py and the
# layout maths in src/video/clip_layout.py. (Before 2026-11-27 this file
# also chose crops around the face; those crops could cut off the face or
# the gameplay, so they were removed: the whole picture is now always shown.)
#
# Pure maths functions (no video needed) are separate from the ones that
# read frames, so they are easy to test.
# =============================================================

import hashlib
import os
import subprocess
from pathlib import Path

import numpy as np


MODEL_PATH = Path("models") / "face" / "face_detection_yunet_2023mar.onnx"
MODEL_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
             "face_detection_yunet/face_detection_yunet_2023mar.onnx")
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"

# Frames are analysed at this size (big enough for a small webcam face).
SAMPLE_WIDTH = 960
SAMPLE_HEIGHT = 540

# How far the whole head reaches beyond the detected face box, as shares of
# the face's own size. The detector's box covers roughly brows to chin, so
# hair/forehead needs much more room above than the chin needs below.
# A webcam's top and bottom border lie within this many head heights of the
# head (measured on Adin Ross, Lacy and Kai Cenat webcams: 0.2-0.6). A line
# found further away is usually another panel's edge (e.g. the chat box under
# Kai Cenat's webcam, 1.8 head heights away); then the search looks nearer
# with RELAXED_COVERAGE, and gives up on a border if nothing is found.
NEAR_SIDE_REACH = 1.2
RELAXED_COVERAGE = 0.45
HEAD_ABOVE = 0.6
HEAD_BELOW = 0.3
HEAD_SIDES = 0.35

_detector = None


# ---------------------------------------------------------------------------
# Loading the face detector
# ---------------------------------------------------------------------------

def download_model():
    """
    Download the face detector model once and check it is the expected file.

    Returns:
        bool: True when the model is ready.
    """
    import httpx

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    partial = MODEL_PATH.with_suffix(".part")
    try:
        response = httpx.get(MODEL_URL, follow_redirects=True, timeout=60)
        response.raise_for_status()
        partial.write_bytes(response.content)
    except httpx.HTTPError:
        partial.unlink(missing_ok=True)
        return False
    if hashlib.sha256(partial.read_bytes()).hexdigest() != MODEL_SHA256:
        partial.unlink(missing_ok=True)
        return False
    os.replace(partial, MODEL_PATH)
    return True


def face_detector():
    """
    Load the YuNet face detector (once per process).

    Returns:
        cv2.FaceDetectorYN or None: The detector, or None when OpenCV or the
        model is unavailable (the caller then keeps the whole picture).
    """
    global _detector
    if _detector is not None:
        return _detector
    try:
        import cv2
    except ImportError:
        return None
    if not MODEL_PATH.is_file() and not download_model():
        return None
    # 0.6 = minimum confidence, 0.3 = overlap threshold, 50 = most faces per frame.
    _detector = cv2.FaceDetectorYN.create(str(MODEL_PATH), "", (SAMPLE_WIDTH, SAMPLE_HEIGHT), 0.6, 0.3, 50)
    return _detector


# ---------------------------------------------------------------------------
# Reading frames and finding faces
# ---------------------------------------------------------------------------

def sample_times(start, end, count):
    """
    Spread `count` sample times evenly over a moment (avoiding the very edges).

    Args:
        start (float): Moment start, in seconds.
        end (float): Moment end, in seconds.
        count (int): How many samples.

    Returns:
        list[float]: The times.

    Example:
        sample_times(0, 10, 4) → [1.25, 3.75, 6.25, 8.75]
    """
    times = []
    step = (end - start) / count
    for number in range(count):
        times.append(round(start + step * (number + 0.5), 3))
    return times


def analysis_size(source_width, source_height):
    """
    Work out the analysis picture size: as big as fits in 960x540, shape kept.

    Keeping the shape matters: a phone-shaped (vertical) stream squashed into
    960x540 has stretched faces the detector cannot find (regression found
    by the golden test "lacy_vertical").

    Args:
        source_width (int): The video's width.
        source_height (int): The video's height.

    Returns:
        tuple: (width, height), both even.

    Example:
        analysis_size(1920, 1080) → (960, 540); analysis_size(1080, 1920) → (304, 540)
    """
    scale = min(SAMPLE_WIDTH / source_width, SAMPLE_HEIGHT / source_height)
    width = max(2, int(round(source_width * scale / 2.0)) * 2)
    height = max(2, int(round(source_height * scale / 2.0)) * 2)
    return min(width, SAMPLE_WIDTH), min(height, SAMPLE_HEIGHT)


def video_size(source):
    """
    Read a video's picture size with FFprobe.

    Args:
        source (str): The video file.

    Returns:
        tuple: (width, height), or (SAMPLE_WIDTH, SAMPLE_HEIGHT) when unknown.
    """
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                             "stream=width,height", "-of", "csv=p=0", str(source)], capture_output=True, text=True)
    try:
        width, height = result.stdout.strip().splitlines()[0].split(",")[:2]
        return int(width), int(height)
    except (ValueError, IndexError):
        return SAMPLE_WIDTH, SAMPLE_HEIGHT


def read_frame(source, time_seconds, width=SAMPLE_WIDTH, height=SAMPLE_HEIGHT):
    """
    Read one picture from a video, shrunk to the analysis size.

    Args:
        source (str): The video file.
        time_seconds (float): When in the video.
        width (int): Picture width to read at (see analysis_size()).
        height (int): Picture height to read at.

    Returns:
        numpy array (height, width, 3) in BGR colour order, or None if unreadable.
    """
    command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{time_seconds:.3f}", "-i", str(source),
               "-frames:v", "1", "-vf", f"scale={width}:{height}",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    result = subprocess.run(command, capture_output=True)
    expected = width * height * 3
    if result.returncode != 0 or len(result.stdout) < expected:
        return None
    return np.frombuffer(result.stdout[:expected], dtype=np.uint8).reshape(height, width, 3)


def faces_in_frame(detector, frame):
    """
    Find faces in one analysis frame.

    Args:
        detector: From face_detector().
        frame: A BGR picture from read_frame().

    Returns:
        list[dict]: {"x", "y", "w", "h", "score"} with positions and sizes as
                    fractions of the frame (0 to 1), so they fit any resolution.
    """
    detector.setInputSize((frame.shape[1], frame.shape[0]))
    _, found = detector.detect(frame)
    faces = []
    if found is None:
        return faces
    for row in found:
        faces.append({"x": float(row[0]) / frame.shape[1], "y": float(row[1]) / frame.shape[0],
                      "w": float(row[2]) / frame.shape[1], "h": float(row[3]) / frame.shape[0],
                      "score": round(float(row[14]), 3)})
    return faces


# ---------------------------------------------------------------------------
# Pure maths: which face is the streamer, where is the head
# ---------------------------------------------------------------------------

def face_center(face):
    """
    Return the middle point of a face box.

    Args:
        face (dict): {"x", "y", "w", "h"} as fractions.

    Returns:
        tuple: (x, y) of the centre.
    """
    return face["x"] + face["w"] / 2, face["y"] + face["h"] / 2


def group_steady_faces(faces_per_frame):
    """
    Group face detections from many frames into "the same face in the same place".

    A face joins a group when its centre is within 60% of the group's face
    width and its size is similar. A webcam face lands in one group that is
    present in most frames; moving game characters spread over many groups.

    Args:
        faces_per_frame (list[list[dict]]): The faces found in each frame.

    Returns:
        list[dict]: One entry per group: {"face": median box, "frames": how many
                    frames it was in, "share": frames / all frames, "spread": how
                    much its centre wandered (in face widths)}.
    """
    groups = []
    for frame_number, faces in enumerate(faces_per_frame):
        for face in faces:
            center_x, center_y = face_center(face)
            placed = False
            for group in groups:
                last = group["members"][-1]
                last_x, last_y = face_center(last)
                distance = ((center_x - last_x) ** 2 + (center_y - last_y) ** 2) ** 0.5
                size_ratio = face["h"] / max(last["h"], 1e-6)
                if distance <= 0.6 * last["w"] and 0.6 <= size_ratio <= 1.6:
                    group["members"].append(face)
                    group["frame_numbers"].add(frame_number)
                    placed = True
                    break
            if not placed:
                groups.append({"members": [face], "frame_numbers": {frame_number}})
    total_frames = max(1, len(faces_per_frame))
    result = []
    for group in groups:
        members = group["members"]
        median = {}
        for key in ("x", "y", "w", "h", "score"):
            values = []
            for member in members:
                values.append(member[key])
            median[key] = float(np.median(values))
        centers_x = []
        centers_y = []
        for member in members:
            center_x, center_y = face_center(member)
            centers_x.append(center_x)
            centers_y.append(center_y)
        spread = float(np.hypot(np.std(centers_x), np.std(centers_y))) / max(median["w"], 1e-6)
        result.append({"face": median, "frames": len(group["frame_numbers"]),
                       "share": round(len(group["frame_numbers"]) / total_frames, 3),
                       "spread": round(spread, 3)})
    return result


def pick_streamer_faces(groups, minimum_share=0.4, maximum_spread=0.5):
    """
    Choose which steady faces belong to the streamer (and anyone sitting with them).

    Args:
        groups (list[dict]): From group_steady_faces().
        minimum_share (float): A face must be in at least this share of frames.
        maximum_spread (float): And may not wander more than this many face widths.

    Returns:
        list[dict]: Steady face groups, most present (then largest) first. Empty
                    when nobody stays on screen — then the picture is kept whole.
    """
    steady = []
    for group in groups:
        if group["share"] >= minimum_share and group["spread"] <= maximum_spread:
            steady.append(group)
    steady.sort(key=presence_then_size, reverse=True)
    return steady


def presence_then_size(group):
    """
    Sorting key: how often a face was seen, then how big it is.

    Args:
        group (dict): A face group.

    Returns:
        tuple: (share, face height).
    """
    return group["share"], group["face"]["h"]


def head_box(face):
    """
    Grow a face box to cover the whole head (hair, forehead, chin, ears).

    Args:
        face (dict): {"x", "y", "w", "h"} as fractions of the frame.

    Returns:
        dict: {"left", "top", "right", "bottom"} as fractions (may go past 0..1
              when the head is at the edge of the picture).

    Example:
        head_box({"x": 0.4, "y": 0.4, "w": 0.1, "h": 0.1})
        → {"left": 0.365, "top": 0.34, "right": 0.535, "bottom": 0.53}
    """
    return {"left": face["x"] - HEAD_SIDES * face["w"],
            "top": face["y"] - HEAD_ABOVE * face["h"],
            "right": face["x"] + face["w"] * (1 + HEAD_SIDES),
            "bottom": face["y"] + face["h"] * (1 + HEAD_BELOW)}


def box_contains(outer, inner, tolerance=0.0):
    """
    Check whether one box is completely inside another.

    Args:
        outer (dict): {"left", "top", "right", "bottom"}.
        inner (dict): Same keys.
        tolerance (float): How far the inner box may stick out.

    Returns:
        bool: True when inner fits inside outer.
    """
    return (inner["left"] >= outer["left"] - tolerance and inner["top"] >= outer["top"] - tolerance
            and inner["right"] <= outer["right"] + tolerance and inner["bottom"] <= outer["bottom"] + tolerance)


def crop_to_box(crop, source_width, source_height):
    """
    Turn a pixel crop into a fractional box.

    Args:
        crop (dict): {"x", "y", "width", "height"} in pixels.
        source_width (int): Picture width.
        source_height (int): Picture height.

    Returns:
        dict: {"left", "top", "right", "bottom"} as fractions.
    """
    return {"left": crop["x"] / source_width, "top": crop["y"] / source_height,
            "right": (crop["x"] + crop["width"]) / source_width,
            "bottom": (crop["y"] + crop["height"]) / source_height}


# ---------------------------------------------------------------------------
# Finding the webcam's border
# ---------------------------------------------------------------------------

def edge_strengths(gray):
    """
    Measure how sharp the brightness changes are across and down a picture.

    Args:
        gray (numpy array): A grayscale picture (rows x columns).

    Returns:
        tuple: (vertical_edges, horizontal_edges) — arrays the same size as the
               picture; big numbers mark a left/right edge or a top/bottom edge.
    """
    picture = gray.astype(float)
    vertical = np.zeros_like(picture)
    horizontal = np.zeros_like(picture)
    vertical[:, 1:] = np.abs(picture[:, 1:] - picture[:, :-1])
    horizontal[1:, :] = np.abs(picture[1:, :] - picture[:-1, :])
    return vertical, horizontal


def is_edge_line(values, threshold, coverage):
    """
    Check whether a line of edge strengths is a real straight edge.

    Args:
        values (numpy array): Edge strengths along one row or column piece.
        threshold (float): Strength that counts as an edge.
        coverage (float): Share of the line that must be an edge.

    Returns:
        bool: True when enough of the line is a sharp edge.
    """
    if values.size == 0:
        return False
    return float(np.mean(values > threshold)) >= coverage


def find_row_edge(horizontal, rows_to_check, span_left, span_right, threshold, coverage):
    """
    Find the first row (in the order given) that is a straight left-to-right edge.

    Args:
        horizontal (numpy array): Top/bottom edge strengths from edge_strengths().
        rows_to_check (range): Row numbers, nearest to the head first.
        span_left (int): First column of the line checked.
        span_right (int): Column after the last one checked.
        threshold (float): Strength that counts as an edge.
        coverage (float): Share of the line that must be an edge.

    Returns:
        int or None: The row number, or None when no row qualifies.
    """
    for row in rows_to_check:
        if is_edge_line(horizontal[row, span_left:span_right], threshold, coverage):
            return row
    return None


def find_camera_border(gray, head, max_reach=3.5, threshold=24.0, coverage=0.65):
    """
    Look for the webcam's rectangular border around a head.

    Searches outward from the head on each side for a straight line where the
    brightness changes sharply along most of its length (an overlay border or
    the edge of the camera picture). Uses a still frame made from the middle
    value of many frames, so moving gameplay edges fade out.

    The left and right sides are found first; the top and bottom lines are
    then checked across that whole width, not just the head's. (Regression:
    a dark shirt over a dark chat panel hid Kai Cenat's webcam's bottom edge
    under his head, so the search ran on to the bottom of the chat panel and
    the "webcam" became webcam + chat, showing his face small.)

    Args:
        gray (numpy array): Median grayscale frame (rows x columns).
        head (dict): Head box from head_box(), as fractions.
        max_reach (float): Search at most this many head-widths/heights away.
        threshold (float): Brightness change that counts as an edge (0–255).
        coverage (float): Share of the line that must be an edge.

    Returns:
        dict or None: {"left", "top", "right", "bottom"} as fractions when all four
                      sides were found, else None (a cut-out camera has no border).
    """
    rows, columns = gray.shape
    vertical, horizontal = edge_strengths(gray)
    left = int(max(0, head["left"]) * columns)
    right = int(min(1, head["right"]) * columns)
    top = int(max(0, head["top"]) * rows)
    bottom = int(min(1, head["bottom"]) * rows)
    head_width = max(4, right - left)
    head_height = max(4, bottom - top)

    # Columns are checked only between the head's top and bottom, rows only
    # between its left and right: a camera border runs past the whole head.
    found = {}
    for column in range(left - 1, max(0, int(left - max_reach * head_width)) - 1, -1):
        if is_edge_line(vertical[top:bottom, column], threshold, coverage):
            found["left"] = column / columns
            break
    if "left" not in found and left - max_reach * head_width <= 0:
        found["left"] = 0.0
    for column in range(right + 1, min(columns, int(right + max_reach * head_width))):
        if is_edge_line(vertical[top:bottom, column], threshold, coverage):
            found["right"] = column / columns
            break
    if "right" not in found and right + max_reach * head_width >= columns:
        found["right"] = 1.0
    # Rows are checked across the webcam's full width when both sides are known.
    span_left = left
    span_right = right
    if "left" in found and "right" in found:
        span_left = int(found["left"] * columns) + 2
        span_right = int(found["right"] * columns) - 2
    upward = range(top - 1, max(0, int(top - max_reach * head_height)) - 1, -1)
    downward = range(bottom + 1, min(rows, int(bottom + max_reach * head_height)))
    near_up = range(top - 1, max(0, int(top - NEAR_SIDE_REACH * head_height)) - 1, -1)
    near_down = range(bottom + 1, min(rows, int(bottom + NEAR_SIDE_REACH * head_height)))
    for side, far_rows, near_rows, edge_of_picture in (("top", upward, near_up, 0),
                                                       ("bottom", downward, near_down, rows - 1)):
        row = find_row_edge(horizontal, far_rows, span_left, span_right, threshold, coverage)
        reached_edge = len(far_rows) == 0 or far_rows[-1] == edge_of_picture
        if row is None and reached_edge:
            row = edge_of_picture
        if row is not None and abs(row - (top if side == "top" else bottom)) > NEAR_SIDE_REACH * head_height:
            # A webcam's top/bottom is close to the head; a line this far away is
            # usually another panel (chat, alerts). Look nearer, a little less strictly.
            row = find_row_edge(horizontal, near_rows, span_left, span_right, threshold, RELAXED_COVERAGE)
            if row is None:
                return None
        if row is not None:
            found[side] = row / rows
            if side == "bottom" and row == rows - 1:
                found[side] = 1.0
    if len(found) < 4 or (found["left"], found["top"], found["right"], found["bottom"]) == (0.0, 0.0, 1.0, 1.0):
        return None
    return found
