# =============================================================
# src/clips/facecam.py — find the streamer's webcam and decide the
#                        layout for every part of a clip
#
# How it fits in: production.py calls plan_clip_layout() before rendering;
# the renderer (src/video/clip_render.py) draws the layout it returns, and
# src/clips/layout_check.py checks the finished video afterwards.
#
# Steps for each clip (all free and local):
#   1. Look at one frame about every 2 seconds and find faces with the
#      YuNet face detector (src/clips/framing.py).
#   2. The streamer's webcam face is the small face that stays in the same
#      place in many frames. Game characters move around and are ignored.
#   3. The webcam box around that face is its rectangular border when one
#      can be seen, otherwise the head and shoulders across all frames
#      (a "stable box"), plus padding so the head is never cut off.
#   4. Each sampled frame is labelled:
#        split — the webcam is on screen (gameplay + facecam),
#        fit   — a camera-only shot (a big face: IRL / Just Chatting),
#        full  — gameplay with no webcam.
#   5. Labels are smoothed (no layout shorter than min_segment_seconds),
#      so the video does not flicker between layouts.
#
# Per-streamer layout profiles (streamers/<username>.yaml) remember the
# webcam box. A saved box is reused for later clips and only detected
# again when it stops matching (the steady webcam face is outside it).
# A new or re-detected box is saved with approved: false; until the owner
# checks it (python -m src.clips --channel twitch_clips layout-preview
# <name>, then layout-approve <name>), every clip using it is marked
# "needs review".
# =============================================================

import datetime
import subprocess
from pathlib import Path

import numpy as np
import yaml

from src.clips import framing
from src.video.clip_layout import FACE_CROP, FIT, FULL, SPLIT, plan_for_mode

# Analysis frames are 960x540 (see framing.SAMPLE_WIDTH/SAMPLE_HEIGHT).
# A webcam face must be seen in at least this share of frames...
MIN_FACE_SHARE = 0.3
# ...and may not wander more than this many face widths.
MAX_FACE_SPREAD = 0.6
# How far the head-and-shoulders box reaches around the face box
# (shares of the face's own width/height). Used when the webcam has no border.
SHOULDERS_SIDES = 0.9
SHOULDERS_ABOVE = 0.6
SHOULDERS_BELOW = 0.8
# The webcam region is compared with its usual look at this small size.
REFERENCE_SIZE = 32
# Correlation (-1 to 1) above which the region still looks like the webcam
# even when no face was detected (the streamer looked away).
REFERENCE_MATCH = 0.5
# Samples of a face counted as "the same face" as the streamer's.
SAME_FACE_DISTANCE = 0.8
VALID_LAYOUTS = (SPLIT, FIT, FULL, FACE_CROP)


# ---------------------------------------------------------------------------
# Small box helpers (boxes are {"left", "top", "right", "bottom"} fractions)
# ---------------------------------------------------------------------------

def shoulders_box(face):
    """
    Grow a face box to the head and shoulders, for a webcam with no visible border.

    Args:
        face (dict): {"x", "y", "w", "h"} as fractions of the frame.

    Returns:
        dict: {"left", "top", "right", "bottom"} as fractions (may go past 0..1).
    """
    return {"left": face["x"] - SHOULDERS_SIDES * face["w"],
            "top": face["y"] - SHOULDERS_ABOVE * face["h"],
            "right": face["x"] + face["w"] * (1 + SHOULDERS_SIDES),
            "bottom": face["y"] + face["h"] * (1 + SHOULDERS_BELOW)}


def union_box(boxes):
    """
    Find the smallest box that contains every box in a list.

    Args:
        boxes (list[dict]): Boxes with "left", "top", "right", "bottom".

    Returns:
        dict or None: The combined box, or None for an empty list.
    """
    if not boxes:
        return None
    combined = dict(boxes[0])
    for box in boxes[1:]:
        combined["left"] = min(combined["left"], box["left"])
        combined["top"] = min(combined["top"], box["top"])
        combined["right"] = max(combined["right"], box["right"])
        combined["bottom"] = max(combined["bottom"], box["bottom"])
    return combined


def steady_envelope(boxes):
    """
    Find a box that holds the head in (almost) every frame, ignoring rare detection mistakes.

    With 10 or more frames, each edge uses where the head was in 97.5% of
    them (one odd detection cannot stretch the box); the padding added
    afterwards covers the rest. With fewer frames every box is included.

    Args:
        boxes (list[dict]): Head-and-shoulders boxes, one per frame.

    Returns:
        dict or None: {"left", "top", "right", "bottom"}, or None for an empty list.
    """
    if len(boxes) < 10:
        return union_box(boxes)
    lefts = []
    tops = []
    rights = []
    bottoms = []
    for box in boxes:
        lefts.append(box["left"])
        tops.append(box["top"])
        rights.append(box["right"])
        bottoms.append(box["bottom"])
    return {"left": float(np.percentile(lefts, 2.5)), "top": float(np.percentile(tops, 2.5)),
            "right": float(np.percentile(rights, 97.5)), "bottom": float(np.percentile(bottoms, 97.5))}


def pad_box(box, padding):
    """
    Add room on every side of a box and keep it inside the picture.

    Args:
        box (dict): {"left", "top", "right", "bottom"} fractions.
        padding (float): Extra room per side, as a share of the box's size (0.06 = 6%).

    Returns:
        dict: The bigger box, limited to 0..1.

    Example:
        pad_box({"left": 0.5, "top": 0.5, "right": 0.7, "bottom": 0.7}, 0.1)
        → {"left": 0.48, "top": 0.48, "right": 0.72, "bottom": 0.72}
    """
    width = box["right"] - box["left"]
    height = box["bottom"] - box["top"]
    return {"left": max(0.0, box["left"] - width * padding),
            "top": max(0.0, box["top"] - height * padding),
            "right": min(1.0, box["right"] + width * padding),
            "bottom": min(1.0, box["bottom"] + height * padding)}


def box_to_pixels(box, source_width, source_height):
    """
    Turn a fractional box into a pixel box for the layout maths.

    Args:
        box (dict): {"left", "top", "right", "bottom"} fractions.
        source_width (int): Picture width.
        source_height (int): Picture height.

    Returns:
        dict: {"x", "y", "width", "height"} in pixels.
    """
    return {"x": box["left"] * source_width, "y": box["top"] * source_height,
            "width": (box["right"] - box["left"]) * source_width,
            "height": (box["bottom"] - box["top"]) * source_height}


def face_inside(face, box, tolerance=0.01):
    """
    Check whether a face's centre lies inside a box.

    Args:
        face (dict): {"x", "y", "w", "h"} fractions.
        box (dict): {"left", "top", "right", "bottom"} fractions.
        tolerance (float): How far outside still counts.

    Returns:
        bool: True when the face's centre is in the box.
    """
    center_x, center_y = framing.face_center(face)
    return (box["left"] - tolerance <= center_x <= box["right"] + tolerance
            and box["top"] - tolerance <= center_y <= box["bottom"] + tolerance)


def similar_face(face, reference):
    """
    Check whether a face is the same size and place as the streamer's usual face.

    Args:
        face (dict): A detected face.
        reference (dict): The streamer's median face.

    Returns:
        bool: True when it is close by (within 0.8 face widths) and of similar size.
    """
    face_x, face_y = framing.face_center(face)
    ref_x, ref_y = framing.face_center(reference)
    distance = ((face_x - ref_x) ** 2 + (face_y - ref_y) ** 2) ** 0.5
    size_ratio = face["h"] / max(reference["h"], 1e-6)
    return distance <= SAME_FACE_DISTANCE * reference["w"] and 0.6 <= size_ratio <= 1.6


# ---------------------------------------------------------------------------
# Reading the clip
# ---------------------------------------------------------------------------

def sample_times_every(start, end, step):
    """
    List the times to look at: one about every `step` seconds across a moment.

    Args:
        start (float): Moment start, in seconds.
        end (float): Moment end, in seconds.
        step (float): Seconds between samples (e.g. 2.0).

    Returns:
        list[float]: Times in the source, at least 3 of them.

    Example:
        sample_times_every(10, 20, 2) → [11.0, 13.0, 15.0, 17.0, 19.0]
    """
    count = max(3, int(round((end - start) / step)))
    return framing.sample_times(start, end, count)


def read_samples(source, start, end, step):
    """
    Read frames across a moment and find the faces in each.

    Args:
        source (str): The video file.
        start (float): Moment start, in seconds.
        end (float): Moment end, in seconds.
        step (float): Seconds between samples.

    Returns:
        list[dict]: One per readable frame: {"time": seconds since the moment
                    started, "faces": [...], "gray": small grayscale picture}.
                    Empty when the face detector is unavailable.
    """
    detector = framing.face_detector()
    if detector is None:
        return []
    import cv2

    samples = []
    for time_seconds in sample_times_every(start, end, step):
        frame = framing.read_frame(source, time_seconds)
        if frame is None:
            continue
        samples.append({"time": round(time_seconds - start, 3),
                        "faces": framing.faces_in_frame(detector, frame),
                        "gray": cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)})
    return samples


# ---------------------------------------------------------------------------
# Finding the webcam
# ---------------------------------------------------------------------------

def find_streamer_face(samples, full_camera_face_height):
    """
    Find the streamer's webcam face: small, steady and present in many frames.

    Args:
        samples (list[dict]): From read_samples().
        full_camera_face_height (float): Faces at least this tall are camera-only
                                         shots, not a webcam overlay.

    Returns:
        dict or None: The median face box, or None when there is no webcam face.
    """
    faces_per_frame = []
    for sample in samples:
        faces_per_frame.append(sample["faces"])
    groups = framing.group_steady_faces(faces_per_frame)
    steady = framing.pick_streamer_faces(groups, MIN_FACE_SHARE, MAX_FACE_SPREAD)
    for group in steady:
        if group["face"]["h"] < full_camera_face_height:
            return group["face"]
    return None


def matching_faces(samples, reference):
    """
    Collect every detection of the streamer's face across the samples.

    Args:
        samples (list[dict]): From read_samples().
        reference (dict): The streamer's median face.

    Returns:
        list[dict]: The matching faces (at most one per sample).
    """
    found = []
    for sample in samples:
        for face in sample["faces"]:
            if similar_face(face, reference):
                found.append(face)
                break
    return found


def median_gray(samples):
    """
    Make one still picture from the middle value of every pixel across the samples.

    Moving gameplay fades out; still overlay borders stay sharp.

    Args:
        samples (list[dict]): From read_samples().

    Returns:
        numpy array or None: The still grayscale picture.
    """
    if not samples:
        return None
    pictures = []
    for sample in samples:
        pictures.append(sample["gray"])
    return np.median(np.stack(pictures), axis=0).astype(np.uint8)


def detect_facecam_box(samples, full_camera_face_height, padding):
    """
    Find the webcam box in a clip (padding included).

    The border of the webcam overlay is used when one is found around the
    face. Otherwise (a cut-out webcam with no frame) the box is the head
    and shoulders over every frame the face was seen in, so a streamer who
    moves around stays inside it.

    Args:
        samples (list[dict]): From read_samples().
        full_camera_face_height (float): See find_streamer_face().
        padding (float): Extra room per side, as a share of the box size.

    Returns:
        dict or None: {"box": fractions, "face": median face, "found_by": "border"
                      or "head"}; None when there is no webcam face.
    """
    face = find_streamer_face(samples, full_camera_face_height)
    if face is None:
        return None
    still = median_gray(samples)
    border = None
    if still is not None:
        border = framing.find_camera_border(still, framing.head_box(face))
    if border is not None:
        return {"box": pad_box(border, padding), "face": face, "found_by": "border"}
    boxes = []
    for seen in matching_faces(samples, face):
        boxes.append(shoulders_box(seen))
    box = steady_envelope(boxes) or shoulders_box(face)
    return {"box": pad_box(box, padding), "face": face, "found_by": "head"}


# ---------------------------------------------------------------------------
# Labelling each part of the clip
# ---------------------------------------------------------------------------

def region_picture(gray, box):
    """
    Cut the webcam region out of a frame and shrink it to a small square.

    Args:
        gray (numpy array): A grayscale frame.
        box (dict): Fractions box.

    Returns:
        numpy array: REFERENCE_SIZE x REFERENCE_SIZE floats, or None if the box is empty.
    """
    import cv2

    rows, columns = gray.shape
    left = int(box["left"] * columns)
    right = int(box["right"] * columns)
    top = int(box["top"] * rows)
    bottom = int(box["bottom"] * rows)
    if right - left < 4 or bottom - top < 4:
        return None
    piece = gray[top:bottom, left:right]
    return cv2.resize(piece, (REFERENCE_SIZE, REFERENCE_SIZE), interpolation=cv2.INTER_AREA).astype(float)


def correlation(first, second):
    """
    Measure how alike two small pictures are (Pearson correlation).

    Args:
        first (numpy array): A picture.
        second (numpy array): Another picture of the same size.

    Returns:
        float: 1.0 = identical pattern, 0 = unrelated (0 when either is flat).
    """
    first = first - first.mean()
    second = second - second.mean()
    spread = float(np.sqrt((first * first).sum() * (second * second).sum()))
    if spread < 1e-6:
        return 0.0
    return float((first * second).sum() / spread)


def webcam_reference(samples, box, face):
    """
    Make the webcam region's usual look from the frames where the face was seen.

    Args:
        samples (list[dict]): From read_samples().
        box (dict): The webcam box (fractions).
        face (dict or None): The streamer's median face.

    Returns:
        numpy array or None: The average small picture of the region.
    """
    pictures = []
    for sample in samples:
        if face is not None and not any_similar_face(sample["faces"], face, box):
            continue
        picture = region_picture(sample["gray"], box)
        if picture is not None:
            pictures.append(picture)
    if not pictures:
        return None
    return np.mean(np.stack(pictures), axis=0)


def any_similar_face(faces, reference, box):
    """
    Check whether any face in a frame is the streamer's webcam face.

    Args:
        faces (list[dict]): Faces in one frame.
        reference (dict or None): The streamer's median face (None = any face in the box).
        box (dict): The webcam box.

    Returns:
        bool: True when one of the faces is the streamer inside the box.
    """
    for face in faces:
        if not face_inside(face, box):
            continue
        if reference is None or similar_face(face, reference):
            return True
    return False


def label_sample(sample, box, face, reference, full_camera_face_height):
    """
    Decide what one sampled frame shows.

    Args:
        sample (dict): From read_samples().
        box (dict or None): The webcam box (None = this streamer has no webcam here).
        face (dict or None): The streamer's median webcam face.
        reference (numpy array or None): The webcam region's usual look.
        full_camera_face_height (float): Faces this tall mean a camera-only shot.

    Returns:
        str: "split" (webcam on screen), "fit" (camera-only shot) or "full" (no webcam).
    """
    if box is not None:
        if any_similar_face(sample["faces"], face, box):
            return SPLIT
        if reference is not None:
            picture = region_picture(sample["gray"], box)
            # No face found (looking away?), but the region still looks like the webcam.
            if picture is not None and correlation(picture, reference) >= REFERENCE_MATCH:
                return SPLIT
    for seen in sample["faces"]:
        if seen["h"] >= full_camera_face_height:
            return FIT
    return FULL


def kind_of(label):
    """
    Group labels by how they are drawn: split, or the whole picture.

    Args:
        label (str): "split", "fit" or "full".

    Returns:
        str: "split" or "whole".
    """
    if label == SPLIT:
        return SPLIT
    return "whole"


def majority_filter(labels):
    """
    Replace each label by the most common one among itself and its two neighbours.

    This removes single-frame mistakes (a missed face for one sample).

    Args:
        labels (list[str]): One label per sample.

    Returns:
        list[str]: Smoothed labels, same length.

    Example:
        majority_filter(["split", "full", "split"]) → ["split", "split", "split"]
    """
    smoothed = []
    for number in range(len(labels)):
        window = labels[max(0, number - 1):number + 2]
        best = labels[number]
        best_count = 0
        for label in window:
            count = window.count(label)
            if count > best_count:
                best = label
                best_count = count
        if window.count(labels[number]) == best_count:
            best = labels[number]   # a tie keeps the sample's own label
        smoothed.append(best)
    return smoothed


def runs_of(times, labels, duration):
    """
    Turn per-sample labels into time ranges ("runs") of the same label.

    Each run reaches halfway to the neighbouring samples; the first starts
    at 0 and the last ends at the clip's end.

    Args:
        times (list[float]): Sample times (seconds since the clip started).
        labels (list[str]): One label per sample.
        duration (float): Clip length.

    Returns:
        list[dict]: [{"start", "end", "label"}, ...] in time order.
    """
    runs = []
    for number, label in enumerate(labels):
        if number == 0:
            start = 0.0
        else:
            start = (times[number - 1] + times[number]) / 2
        if number == len(labels) - 1:
            end = duration
        else:
            end = (times[number] + times[number + 1]) / 2
        if runs and runs[-1]["label"] == label:
            runs[-1]["end"] = end
        else:
            runs.append({"start": start, "end": end, "label": label})
    return runs


def merge_short_runs(runs, min_seconds):
    """
    Join runs shorter than min_seconds onto a neighbour, so the layout never flickers.

    The shortest run is merged first, into its longer neighbour, until every
    run is long enough (or only one is left).

    Args:
        runs (list[dict]): From runs_of().
        min_seconds (float): Shortest allowed run.

    Returns:
        list[dict]: Runs with neighbours of the same label joined.
    """
    copied = []
    for run in runs:
        copied.append(dict(run))
    runs = copied
    while len(runs) > 1:
        shortest = None
        for number, run in enumerate(runs):
            length = run["end"] - run["start"]
            if length < min_seconds and (shortest is None or length < runs[shortest]["end"] - runs[shortest]["start"]):
                shortest = number
        if shortest is None:
            break
        neighbour = shortest - 1
        if shortest == 0:
            neighbour = 1
        elif shortest < len(runs) - 1:
            before = runs[shortest - 1]["end"] - runs[shortest - 1]["start"]
            after = runs[shortest + 1]["end"] - runs[shortest + 1]["start"]
            if after > before:
                neighbour = shortest + 1
        runs[shortest]["label"] = runs[neighbour]["label"]
        runs = join_same_labels(runs)
    return runs


def join_same_labels(runs):
    """
    Join neighbouring runs that have the same label.

    Args:
        runs (list[dict]): Runs in time order.

    Returns:
        list[dict]: Fewer runs, none next to one with the same label.
    """
    joined = []
    for run in runs:
        if joined and joined[-1]["label"] == run["label"]:
            joined[-1]["end"] = run["end"]
        else:
            joined.append(dict(run))
    return joined


def smooth_segments(times, labels, duration, min_seconds):
    """
    Turn noisy per-sample labels into a few steady time ranges.

    "fit" and "full" look the same on screen, so they are grouped first;
    each resulting range is then named by its most common label.

    Args:
        times (list[float]): Sample times (seconds since the clip started).
        labels (list[str]): "split" / "fit" / "full", one per sample.
        duration (float): Clip length.
        min_seconds (float): Shortest allowed range.

    Returns:
        list[dict]: [{"start", "end", "label"}, ...] covering 0..duration.
    """
    if not labels:
        return [{"start": 0.0, "end": round(duration, 3), "label": FULL}]
    kinds = []
    for label in labels:
        kinds.append(kind_of(label))
    kinds = majority_filter(kinds)
    runs = merge_short_runs(runs_of(times, kinds, duration), min_seconds)
    segments = []
    for run in runs:
        label = SPLIT
        if run["label"] != SPLIT:
            label = most_common_whole_label(times, labels, run)
        segments.append({"start": round(run["start"], 3), "end": round(run["end"], 3), "label": label})
    return segments


def most_common_whole_label(times, labels, run):
    """
    Name a whole-picture range "fit" (camera-only) or "full" (gameplay, no webcam).

    Args:
        times (list[float]): Sample times.
        labels (list[str]): Labels per sample.
        run (dict): The range.

    Returns:
        str: "fit" when most of its samples were camera-only shots, else "full".
    """
    fit_count = 0
    full_count = 0
    for time_seconds, label in zip(times, labels):
        if run["start"] <= time_seconds <= run["end"]:
            if label == FIT:
                fit_count += 1
            elif label == FULL:
                full_count += 1
    if fit_count > full_count:
        return FIT
    return FULL


# ---------------------------------------------------------------------------
# Per-streamer layout profiles (streamers/<username>.yaml)
# ---------------------------------------------------------------------------

def profile_path(directory, username):
    """
    Where a streamer's layout profile is saved.

    Args:
        directory (str): The profiles folder (framing.profiles_directory).
        username (str): The streamer's login.

    Returns:
        Path: e.g. streamers/jasontheween.yaml.
    """
    return Path(directory) / f"{username.lower()}.yaml"


def load_profile(directory, username):
    """
    Read a streamer's layout profile, if there is one.

    Args:
        directory (str): The profiles folder.
        username (str): The streamer's login.

    Returns:
        dict or None: {"username", "default_layout", "facecam" (fractions box or None),
                       "approved", "found_by", ...}; None when no file exists.

    Raises:
        ValueError: When the file has impossible values (the message says which).
    """
    path = profile_path(directory, username)
    if not path.is_file():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    layout = data.get("default_layout", SPLIT)
    if layout not in VALID_LAYOUTS:
        raise ValueError(f"{path}: default_layout must be one of {', '.join(VALID_LAYOUTS)}.")
    facecam = None
    if data.get("facecam"):
        facecam = box_from_yaml(data["facecam"], path)
    previous = None
    if data.get("previous_facecam"):
        previous = data["previous_facecam"]
    return {"username": data.get("username", username), "default_layout": layout, "facecam": facecam,
            "approved": bool(data.get("approved", False)), "found_by": data.get("found_by", ""),
            "detected_from": data.get("detected_from", ""), "detected_at": str(data.get("detected_at", "")),
            "source_size": str(data.get("source_size", "")), "previous_facecam": previous,
            "path": str(path)}


def box_from_yaml(values, path):
    """
    Turn a profile's facecam x/y/width/height into a fractions box, checking the numbers.

    Args:
        values (dict): {"x", "y", "width", "height"} shares of the picture.
        path (Path): The file (for error messages).

    Returns:
        dict: {"left", "top", "right", "bottom"}.

    Raises:
        ValueError: When a number is missing or the box leaves the picture.
    """
    try:
        x = float(values["x"])
        y = float(values["y"])
        width = float(values["width"])
        height = float(values["height"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{path}: facecam needs x, y, width and height numbers.") from error
    if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > 1.001 or y + height > 1.001:
        raise ValueError(f"{path}: the facecam box must lie inside the picture (all values 0 to 1).")
    return {"left": x, "top": y, "right": min(1.0, x + width), "bottom": min(1.0, y + height)}


def profile_text(profile):
    """
    Write a profile as YAML text with a comment on every setting.

    Args:
        profile (dict): Profile values (see load_profile()).

    Returns:
        str: The file's text.
    """
    username = profile["username"]
    lines = [
        f"# Layout profile for {username} — made by src/clips/facecam.py, safe to edit by hand.",
        f"# Check the box: python -m src.clips --channel twitch_clips layout-preview {username}",
        f"# Approve it:    python -m src.clips --channel twitch_clips layout-approve {username}",
        f"username: {username}                     # the streamer's login (as in channels/*.yaml)",
        f"default_layout: {profile.get('default_layout', SPLIT)}"
        "                   # split = detect per clip (facecam on top when visible); fit/full/face_crop = always that layout",
    ]
    box = profile.get("facecam")
    if box is None:
        lines.append("facecam: null                        # no webcam box known yet")
    else:
        lines += [
            "facecam:                             # the webcam box as shares of the stream picture (0 to 1), padding included",
            f"  x: {box['left']:.4f}                         # left edge (0 = left side of the picture)",
            f"  y: {box['top']:.4f}                         # top edge (0 = top of the picture)",
            f"  width: {box['right'] - box['left']:.4f}                     # box width (1 = the whole picture width)",
            f"  height: {box['bottom'] - box['top']:.4f}                    # box height (1 = the whole picture height)",
        ]
    lines += [
        f"found_by: {profile.get('found_by') or 'hand'}"
        "                       # border = the webcam's frame was found; head = head and shoulders (no frame); hand = typed in",
        f"approved: {yaml_bool(profile.get('approved'))}"
        "                      # true once you checked the preview; until then every clip using it is marked needs review",
        f"detected_from: \"{profile.get('detected_from', '')}\"   # the video the box was measured on",
        f"detected_at: \"{profile.get('detected_at', '')}\"      # the day it was measured",
        f"source_size: \"{profile.get('source_size', '')}\"      # the picture size it was measured on",
    ]
    previous = profile.get("previous_facecam")
    if previous:
        lines.append("previous_facecam:                    # the box used before the last automatic re-detection")
        for key in ("x", "y", "width", "height"):
            lines.append(f"  {key}: {float(previous[key]):.4f}")
    return "\n".join(lines) + "\n"


def yaml_bool(value):
    """
    Write True/False the way YAML spells it.

    Args:
        value: Anything; it is read as true or false.

    Returns:
        str: "true" or "false".
    """
    if value:
        return "true"
    return "false"


def box_as_yaml_values(box):
    """
    Turn a fractions box into the x/y/width/height numbers a profile stores.

    Args:
        box (dict): {"left", "top", "right", "bottom"}.

    Returns:
        dict: {"x", "y", "width", "height"} rounded to 4 decimals.
    """
    return {"x": round(box["left"], 4), "y": round(box["top"], 4),
            "width": round(box["right"] - box["left"], 4), "height": round(box["bottom"] - box["top"], 4)}


def save_profile(directory, profile):
    """
    Write a streamer's layout profile (creating the folder if needed).

    Args:
        directory (str): The profiles folder.
        profile (dict): Profile values; needs at least "username".

    Returns:
        Path: The written file.
    """
    path = profile_path(directory, profile["username"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(profile_text(profile), encoding="utf-8")
    return path


def approve_profile(directory, username):
    """
    Mark a streamer's profile as checked by the owner.

    Args:
        directory (str): The profiles folder.
        username (str): The streamer's login.

    Returns:
        Path: The updated file.

    Raises:
        ValueError: When there is no profile, or it has no facecam box and uses split.
    """
    profile = load_profile(directory, username)
    if profile is None:
        raise ValueError(f"No layout profile for {username}. Run layout-preview first.")
    if profile["facecam"] is None and profile["default_layout"] == SPLIT:
        raise ValueError(f"{profile['path']} has no facecam box. Run layout-preview, or set default_layout: fit.")
    profile["approved"] = True
    return save_profile(directory, profile)


def new_profile(username, detection, source, source_width, source_height, old_profile=None):
    """
    Build a profile from a fresh detection (not approved yet).

    Args:
        username (str): The streamer's login.
        detection (dict): From detect_facecam_box().
        source (str): The video it was measured on.
        source_width (int): Picture width.
        source_height (int): Picture height.
        old_profile (dict or None): The profile it replaces (its box is kept as previous_facecam).

    Returns:
        dict: Profile values for save_profile().
    """
    previous = None
    default_layout = SPLIT
    if old_profile is not None:
        default_layout = old_profile["default_layout"]
        if old_profile["facecam"] is not None:
            previous = box_as_yaml_values(old_profile["facecam"])
    return {"username": username, "default_layout": default_layout, "facecam": detection["box"],
            "found_by": detection["found_by"], "approved": False, "detected_from": str(source),
            "detected_at": datetime.date.today().isoformat(),
            "source_size": f"{source_width}x{source_height}", "previous_facecam": previous}


# ---------------------------------------------------------------------------
# The whole step for one clip
# ---------------------------------------------------------------------------

def choose_box(samples, profile, settings, source, source_width, source_height, username):
    """
    Decide which webcam box this clip uses, updating the streamer's profile if needed.

    Args:
        samples (list[dict]): From read_samples() (may be empty).
        profile (dict or None): The saved profile.
        settings (ClipChannelSettings): framing settings.
        source (str): The video (recorded in a new profile).
        source_width (int): Picture width.
        source_height (int): Picture height.
        username (str): The streamer's login.

    Returns:
        dict: {"box": fractions or None, "face": median face or None,
               "found_by": str, "notes": [...], "needs_review": [...]}.
    """
    framing_settings = settings.framing
    directory = framing_settings.profiles_directory
    threshold = framing_settings.full_camera_face_height
    notes = []
    needs_review = []
    saved = None
    if profile is not None:
        saved = profile["facecam"]
    # The streamer's steady webcam face in THIS clip (None for IRL / camera-hidden clips).
    face = None
    if samples:
        face = find_streamer_face(samples, threshold)
    if saved is not None and (not samples or (face is not None and face_inside(face, saved))):
        notes.append(f"Used the saved facecam box ({profile['path']}).")
        if not profile["approved"]:
            needs_review.append(f"The facecam box for {username} is not approved yet: check it with "
                                f"`layout-preview {username}` and `layout-approve {username}`.")
        return {"box": saved, "face": face, "found_by": profile["found_by"] or "profile",
                "notes": notes, "needs_review": needs_review}
    if face is None:
        # No steady webcam face (camera-only shot, or the webcam is hidden): no box for this clip.
        if saved is not None:
            notes.append("No webcam face in this clip; the saved box was kept for later clips.")
        return {"box": None, "face": None, "found_by": "", "notes": notes, "needs_review": needs_review}
    detection = detect_facecam_box(samples, threshold, framing_settings.facecam_padding)
    save_profile(directory, new_profile(username, detection, source, source_width, source_height, profile))
    if saved is not None:
        notes.append("The saved facecam box no longer matched (the face is elsewhere); a new box was detected.")
        needs_review.append(f"The facecam box for {username} was detected again (the old one stopped matching): "
                            f"check `layout-preview {username}`.")
    else:
        notes.append(f"Facecam box detected ({detection['found_by']}) and saved as a new profile.")
        needs_review.append(f"New facecam box for {username} (not approved yet): check `layout-preview {username}`.")
    return {"box": detection["box"], "face": detection["face"], "found_by": detection["found_by"],
            "notes": notes, "needs_review": needs_review}


def face_focus_x(samples, run, full_camera_face_height):
    """
    Find where the big face(s) are, left to right, during a range (for face_crop).

    Args:
        samples (list[dict]): From read_samples().
        run (dict): {"start", "end"} in clip time.
        full_camera_face_height (float): Only faces this tall count.

    Returns:
        float: 0 (left) to 1 (right); 0.5 when no big face was seen.
    """
    centers = []
    for sample in samples:
        if not run["start"] <= sample["time"] <= run["end"]:
            continue
        for face in sample["faces"]:
            if face["h"] >= full_camera_face_height * 0.5:
                centers.append(framing.face_center(face)[0])
    if not centers:
        return 0.5
    return float(np.median(centers))


def plan_for_label(label, box_pixels, settings, source_width, source_height, focus_x):
    """
    Build the drawing plan for one labelled range.

    Args:
        label (str): "split", "fit" or "full".
        box_pixels (dict or None): Webcam box in pixels.
        settings (ClipChannelSettings): layout settings.
        source_width (int): Picture width.
        source_height (int): Picture height.
        focus_x (float): Face position (used only by face_crop).

    Returns:
        dict: A plan from clip_layout.plan_for_mode().
    """
    layout = settings.layout
    mode = label
    if label == FIT and layout.camera_only_style == FACE_CROP:
        mode = FACE_CROP
    return plan_for_mode(mode, source_width, source_height, layout, box_pixels, focus_x)


def fixed_mode(settings, profile):
    """
    Decide whether this clip uses one fixed layout instead of per-part detection.

    The channel's layout.mode wins when it is not "auto"; then a streamer's
    profile default_layout when it is not "split" (e.g. an IRL streamer = fit).

    Args:
        settings (ClipChannelSettings): Channel settings.
        profile (dict or None): The streamer's profile.

    Returns:
        str or None: The fixed layout name, or None for automatic detection.
    """
    if settings.layout.mode != "auto":
        return settings.layout.mode
    if profile is not None and profile["default_layout"] != SPLIT:
        return profile["default_layout"]
    return None


def plan_clip_layout(source, start, end, source_width, source_height, username, settings):
    """
    Decide the layout of every part of one clip.

    Args:
        source (str): The video file.
        start (float): Moment start, in seconds.
        end (float): Moment end, in seconds.
        source_width (int): Picture width.
        source_height (int): Picture height.
        username (str): The streamer's login (for the profile).
        settings (ClipChannelSettings): layout + framing settings.

    Returns:
        dict: {"segments": [{"start", "end", "plan", "label"}...] in clip time,
               "facecam": pixel box or None, "facecam_box": fractions or None,
               "samples": [{"time", "label", "faces"}...], "mode": summary text,
               "reason", "notes", "needs_review"}.
    """
    duration = round(end - start, 3)
    directory = settings.framing.profiles_directory
    profile = load_profile(directory, username)
    samples = []
    if settings.framing.enabled:
        samples = read_samples(source, start, end, settings.framing.sample_every_seconds)
    choice = choose_box(samples, profile, settings, source, source_width, source_height, username)
    box = choice["box"]
    box_pixels = None
    if box is not None:
        box_pixels = box_to_pixels(box, source_width, source_height)
    fixed = fixed_mode(settings, profile)
    threshold = settings.framing.full_camera_face_height
    labels = []
    times = []
    for sample in samples:
        times.append(sample["time"])
    if box is not None:
        reference = webcam_reference(samples, box, choice["face"])
    else:
        reference = None
    for sample in samples:
        labels.append(label_sample(sample, box, choice["face"], reference, threshold))

    if fixed is not None:
        ranges = [{"start": 0.0, "end": duration, "label": fixed}]
        reason = f"Fixed layout: {fixed}."
    elif samples:
        ranges = smooth_segments(times, labels, duration, settings.framing.min_segment_seconds)
        reason = describe_ranges(ranges)
    elif box is not None:
        ranges = [{"start": 0.0, "end": duration, "label": SPLIT}]
        reason = "No frames checked; the saved facecam box was used for the whole clip."
    else:
        ranges = [{"start": 0.0, "end": duration, "label": FULL}]
        reason = "No frames checked and no facecam box; the whole picture is shown."

    segments = []
    notes = list(choice["notes"])
    for run in ranges:
        focus = face_focus_x(samples, run, threshold)
        plan = plan_for_label(run["label"], box_pixels, settings, source_width, source_height, focus)
        if plan.get("note") and plan["note"] not in notes:
            notes.append(plan["note"])
        segments.append({"start": run["start"], "end": run["end"], "label": run["label"], "plan": plan})
    sample_report = []
    for time_seconds, label, sample in zip(times, labels, samples):
        sample_report.append({"time": time_seconds, "label": label, "faces": len(sample["faces"])})
    modes = []
    for segment in segments:
        if segment["plan"]["mode"] not in modes:
            modes.append(segment["plan"]["mode"])
    return {"segments": segments, "facecam": box_pixels, "facecam_box": box,
            "found_by": choice["found_by"], "samples": sample_report, "mode": "+".join(modes),
            "reason": reason, "notes": notes, "needs_review": choice["needs_review"]}


def describe_ranges(ranges):
    """
    Explain the chosen layouts in one plain sentence.

    Args:
        ranges (list[dict]): {"start", "end", "label"}.

    Returns:
        str: e.g. "split 0.0-21.0 s, full 21.0-30.5 s."
    """
    parts = []
    for run in ranges:
        parts.append(f"{run['label']} {run['start']:.1f}-{run['end']:.1f} s")
    return ", ".join(parts) + "."


def latest_source_for(username):
    """
    Find the most recent saved video of a streamer (for the layout preview).

    Args:
        username (str): The streamer's login.

    Returns:
        str or None: A video path that exists on disk.
    """
    from src.storage.database import get_connection

    connection = get_connection()
    try:
        rows = connection.execute(
            "SELECT file_path FROM clips WHERE streamer = ? AND file_path IS NOT NULL AND file_path != '' "
            "ORDER BY id DESC LIMIT 50", (username.lower(),)).fetchall()
        recordings = connection.execute(
            "SELECT file_path FROM recordings WHERE streamer = ? ORDER BY id DESC LIMIT 20",
            (username.lower(),)).fetchall()
    finally:
        connection.close()
    for row in list(rows) + list(recordings):
        path = row[0]
        if path and Path(path).is_file():
            return path
    return None


def video_length(source):
    """
    Measure how long a video's PICTURE lasts with FFprobe (its sound may run longer).

    Args:
        source (str): The video file.

    Returns:
        float: Seconds (0 when unknown).
    """
    for entries in (["-select_streams", "v:0", "-show_entries", "stream=duration"],
                    ["-show_entries", "format=duration"]):
        result = subprocess.run(["ffprobe", "-v", "error"] + entries + ["-of", "default=noprint_wrappers=1:nokey=1",
                                                                       str(source)], capture_output=True, text=True)
        try:
            return float(result.stdout.strip().splitlines()[0])
        except (ValueError, IndexError):
            continue
    return 0.0
