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
#      so the video does not flicker between layouts, and each switch is
#      moved onto a real scene cut nearby when there is one.
#   6. A confidence score (the share of checked frames that agree with the
#      chosen layouts) is worked out; below framing.min_confidence the clip
#      is marked "needs review" instead of being guessed silently.
#
# The facecam crop always holds the streamer's face, plus 15% room around
# it, in every checked frame (and anyone sitting next to them in the same
# webcam), so nobody is ever cut off.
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
import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np
import yaml

from src.clips import framing
from src.video.clip_layout import (FACE_CROP, FIT, FULL, GAMEPLAY_FOCUS, GAMEPLAY_FULL, GAMEPLAY_STACK, SPLIT,
                                   add_follow_track, plan_for_mode)

# Analysis frames fit in 960x540 with the video's shape kept (framing.analysis_size()).
# A webcam face must be seen in at least this share of frames...
MIN_FACE_SHARE = 0.3
# ...or, for an APPROVED box, in at least this many frames when the only steady
# face elsewhere is outside every approved box (see find_streamer_face).
MIN_SAVED_BOX_FRAMES = 4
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
# In a frame where the streamer fills the camera (a camera-sized face is on screen)
# the empty webcam corner can still look about the same as usual (draft 174: the
# couch behind the chair matched 0.52), so there the region must match much better.
CAMERA_SHOT_REFERENCE_MATCH = 0.8
# A different layout in the first or last seconds of a clip is kept (not smoothed
# away) when at least 2 frames FOLLOW_STEP seconds apart confirm it for this long
# (drafts 173 and 174 ended on an empty webcam box after the stream cut to the camera).
MIN_EDGE_SECONDS = 0.75
# Samples of a face counted as "the same face" as the streamer's.
SAME_FACE_DISTANCE = 0.8
# Someone sitting with the streamer in the same webcam: a steady face of a
# similar size within this many face widths (sideways) and face heights (up/down).
COMPANION_REACH_X = 3.0
COMPANION_REACH_Y = 1.0
# How different two frames must be to count as a scene cut (FFmpeg's scene score, 0 to 1).
SCENE_CUT_THRESHOLD = 0.3
# face_crop (IRL): faces are checked this often, and the main face keeps this
# much room (a share of its width) on each side inside the full-screen slice.
FOLLOW_STEP = 0.5
FOLLOW_PADDING = 0.3
# The followed crop may cut to another person at most once per this many seconds.
MIN_CUT_GAP = 2.5
VALID_LAYOUTS = (SPLIT, FIT, FULL, FACE_CROP)
# A webcam overlay sits near an edge of the stream (in the middle it would hide
# the game). A steady face whose centre is inside this middle band on BOTH axes
# is a toy, a poster or a face in a video, never a webcam. Measured 2026-11-28:
# real webcams' centres at x 0.10-0.16 or 0.84-0.95; Lacy's plush toy at x ~0.6, y ~0.55.
MIDDLE_LOW = 0.3
MIDDLE_HIGH = 0.7
# Profile choices (see profile_text()).
FACECAM_TYPES = ("box", "cutout", "none")
HIDE_CHOICES = ("default", "blur", "keep")
GAMEPLAY_MODES = (GAMEPLAY_FULL, GAMEPLAY_FOCUS, GAMEPLAY_STACK)
CAMERA_ONLY_STYLES = ("default", FIT, FACE_CROP)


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


def whole_face_inside(face, box, tolerance=0.01):
    """
    Check whether a whole face (all four edges, not only its centre) lies inside a box.

    Args:
        face (dict): {"x", "y", "w", "h"} fractions.
        box (dict): {"left", "top", "right", "bottom"} fractions.
        tolerance (float): How far an edge may stick out and still count.

    Returns:
        bool: True when no edge of the face is cut off by the box.

    Example:
        A face from y 0.17 to 0.36 in a box that ends at y 0.31 -> False (the chin is cut).
    """
    return (box["left"] - tolerance <= face["x"]
            and face["x"] + face["w"] <= box["right"] + tolerance
            and box["top"] - tolerance <= face["y"]
            and face["y"] + face["h"] <= box["bottom"] + tolerance)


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


def same_size_face(face, reference):
    """
    Check whether a face is about the same size as the streamer's usual face.

    Args:
        face (dict): A detected face.
        reference (dict): The streamer's median face.

    Returns:
        bool: True when its height is 0.6 to 1.6 times the usual height.
    """
    size_ratio = face["h"] / max(reference["h"], 1e-6)
    return 0.6 <= size_ratio <= 1.6


def has_camera_sized_face(faces, full_camera_face_height):
    """
    Check whether a frame shows a face as big as in a camera-only (IRL) shot.

    Args:
        faces (list[dict]): Faces in one frame.
        full_camera_face_height (float or None): Faces at least this tall are
            camera-only shots (None = never).

    Returns:
        bool: True when one of the faces is that tall.
    """
    if full_camera_face_height is None:
        return False
    for face in faces:
        if face["h"] >= full_camera_face_height:
            return True
    return False


def faces_inside_box(samples, box, full_camera_face_height):
    """
    Collect the webcam-sized faces seen inside a box (at most one per frame).

    Frames that also show a camera-sized face are skipped: in IRL footage people
    walk through every part of the picture, including where the webcam box is.

    Args:
        samples (list[dict]): From read_samples().
        box (dict): {"left", "top", "right", "bottom"} fractions.
        full_camera_face_height (float): Faces at least this tall are camera-only shots.

    Returns:
        list[dict]: The faces, in frame order.
    """
    found = []
    for sample in samples:
        if has_camera_sized_face(sample["faces"], full_camera_face_height):
            continue
        for face in sample["faces"]:
            if face["h"] < full_camera_face_height and face_inside(face, box):
                found.append(face)
                break
    return found


def median_face(faces):
    """
    Make one face box from the middle value of each side of several faces.

    Args:
        faces (list[dict]): Faces {"x", "y", "w", "h"} (at least one).

    Returns:
        dict: The median face {"x", "y", "w", "h", "score"}.
    """
    median = {}
    for key in ("x", "y", "w", "h"):
        values = []
        for face in faces:
            values.append(face[key])
        median[key] = float(np.median(values))
    scores = []
    for face in faces:
        scores.append(face.get("score", 0.0))
    median["score"] = float(np.median(scores))
    return median


def face_box(face):
    """
    Turn a detected face {"x", "y", "w", "h"} into a {"left", "top", "right", "bottom"} box.

    Args:
        face (dict): A face as fractions of the frame.

    Returns:
        dict: The same area as left/top/right/bottom fractions.
    """
    return {"left": face["x"], "top": face["y"], "right": face["x"] + face["w"], "bottom": face["y"] + face["h"]}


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

    source_width, source_height = framing.video_size(source)
    width, height = framing.analysis_size(source_width, source_height)
    samples = []
    for time_seconds in sample_times_every(start, end, step):
        frame = framing.read_frame(source, time_seconds, width, height)
        if frame is None:
            continue
        samples.append({"time": round(time_seconds - start, 3),
                        "faces": framing.faces_in_frame(detector, frame),
                        "gray": cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)})
    return samples


# ---------------------------------------------------------------------------
# Finding the webcam
# ---------------------------------------------------------------------------

def steady_webcam_faces(samples, full_camera_face_height):
    """
    List every small face that stays in the same place in many frames (webcam candidates).

    Args:
        samples (list[dict]): From read_samples().
        full_camera_face_height (float): Faces at least this tall are camera-only
                                         shots, not a webcam overlay.

    Returns:
        list[dict]: Median face boxes, most present (then largest) first.
    """
    faces_per_frame = []
    for sample in samples:
        faces_per_frame.append(sample["faces"])
    groups = framing.group_steady_faces(faces_per_frame)
    steady = framing.pick_streamer_faces(groups, MIN_FACE_SHARE, MAX_FACE_SPREAD)
    faces = []
    for group in steady:
        if group["face"]["h"] < full_camera_face_height:
            faces.append(group["face"])
    return faces


def find_streamer_face(samples, full_camera_face_height, saved_box=None):
    """
    Find the streamer's webcam face: small, steady and present in many frames.

    Args:
        samples (list[dict]): From read_samples().
        full_camera_face_height (float): Faces at least this tall are camera-only
                                         shots, not a webcam overlay.
        saved_box (dict or None): The streamer's saved webcam box. When given, a
            steady face inside it wins over steadier faces elsewhere — e.g. a
            face in another stream the streamer is watching (regression: Jason
            watching Kai Cenat's stream re-detected his webcam on Kai's face).
            A streamer who moves too much to hold one steady place still counts
            when a webcam-sized face is inside the box in enough frames.
            Without one, a face in the middle of the picture is never chosen.

    Returns:
        dict or None: The median face box, or None when there is no webcam face.
    """
    faces = steady_webcam_faces(samples, full_camera_face_height)
    saved_boxes = saved_box if isinstance(saved_box, list) else [saved_box]
    saved_boxes = [box for box in saved_boxes if box is not None]
    if len(saved_boxes) > 1:
        # Several approved boxes (one per stream layout): take the one with the best
        # evidence instead of the first one that has any face in it.
        best = best_face_in_saved_boxes(samples, faces, saved_boxes, full_camera_face_height)
        if best is not None:
            return best
    for box in saved_boxes:
        for face in faces:
            if face_inside(face, box):
                return face
    for box in saved_boxes:
        # A streamer who moves a lot (leaning, standing up) has no single steady
        # place, but a webcam-sized face keeps showing up inside the saved box.
        # (Regression, draft 156: Jason's face was in his approved box in 16 of 17
        # frames, yet the tiny steady webcams of other people on his screen won.)
        seen = faces_inside_box(samples, box, full_camera_face_height)
        if samples and len(seen) >= MIN_FACE_SHARE * len(samples):
            return median_face(seen)
    # The webcam can be on screen for only part of a clip (the stream shows the
    # camera full screen the rest of the time), so it misses the 30% share. A
    # face seen a few times inside a box the owner approved is still better
    # evidence than a steady face outside every approved box, which is usually
    # another streamer's small picture on screen. (Regression, draft 173: a
    # tiny face in another stream at the bottom left, in all 31 frames, beat
    # Jason's webcam, seen in 6 frames of his approved box; the whole clip was
    # then shown without his webcam and a wrong box was proposed.)
    most_seen = []
    for box in saved_boxes:
        seen = faces_inside_box(samples, box, full_camera_face_height)
        if len(seen) >= MIN_SAVED_BOX_FRAMES and len(seen) > len(most_seen):
            most_seen = seen
    if most_seen:
        return median_face(most_seen)
    for face in faces:
        # A steady face in the middle of the picture is a toy, a poster or a face in
        # a video, never a webcam overlay (regression: Lacy's box was saved on a plush
        # toy behind him in IRL footage). An earlier rule ("a big camera face in half
        # the frames") also refused real webcams in clips that switch from gameplay to
        # IRL and in GTA's character creator (huge game faces): golden set 2026-11-28.
        if not in_middle_of_picture(face):
            return face
    return None


def best_face_in_saved_boxes(samples, steady_faces, saved_boxes, full_camera_face_height):
    """
    Choose the streamer's face when the profile has several approved webcam boxes.

    Each approved box belongs to one of the streamer's stream layouts, but only
    one of them holds the webcam in THIS clip. The others can still contain a
    face: a drawn character on a game card, a friend's small webcam. The
    streamer's own webcam face is the one that is biggest and seen in the most
    frames, so each box's candidate is scored by (frames seen) x (face area).

    Regression (draft 166, 2026-11-28): Jason's first approved box (his GTA
    layout) covered a Valorant character card. A tiny drawn face there, seen in
    12 of 31 frames, won because that box was checked first, and the card art
    was shown as his webcam, while his real webcam sat in another approved box.

    Args:
        samples (list[dict]): From read_samples().
        steady_faces (list[dict]): From steady_webcam_faces().
        saved_boxes (list[dict]): The approved boxes (two or more).
        full_camera_face_height (float): Faces at least this tall are camera-only shots.

    Returns:
        dict or None: The best candidate's face, or None when no approved box
        holds a webcam face (the caller then carries on as before).
    """
    best_face = None
    best_score = 0.0
    for box in saved_boxes:
        candidates = []
        for face in steady_faces:
            if face_inside(face, box):
                candidates.append((face, len(matching_faces(samples, face))))
        # A streamer who moves too much to be "steady" still shows up in the box in many frames.
        seen = faces_inside_box(samples, box, full_camera_face_height)
        if samples and len(seen) >= MIN_FACE_SHARE * len(samples):
            candidates.append((median_face(seen), len(seen)))
        for face, frames in candidates:
            score = frames * face["w"] * face["h"]
            # ">" (not ">="): on a tie the earlier box wins, as before.
            if score > best_score:
                best_score = score
                best_face = face
    return best_face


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


def in_middle_of_picture(face):
    """
    Check whether a face sits in the middle of the picture (where no webcam overlay goes).

    Args:
        face (dict): A face box as fractions of the picture ("x", "y", "w", "h").

    Returns:
        bool: True when the face's centre is inside the middle band on both axes.

    Example:
        in_middle_of_picture({"x": 0.58, "y": 0.5, "w": 0.04, "h": 0.08}) -> True (Lacy's toy)
        in_middle_of_picture({"x": 0.92, "y": 0.5, "w": 0.04, "h": 0.08}) -> False (a webcam at the edge)
    """
    centre_x = face["x"] + face["w"] / 2
    centre_y = face["y"] + face["h"] / 2
    inside_x = MIDDLE_LOW < centre_x < MIDDLE_HIGH
    inside_y = MIDDLE_LOW < centre_y < MIDDLE_HIGH
    return inside_x and inside_y


def companion_faces(samples, face, full_camera_face_height):
    """
    Find steady faces of people sitting next to the streamer in the same webcam.

    Args:
        samples (list[dict]): From read_samples().
        face (dict): The streamer's median face.
        full_camera_face_height (float): Faces this tall are camera-only shots (ignored here).

    Returns:
        list[dict]: Median face boxes of the companions (empty for a solo streamer).

    Example:
        Two friends side by side in one webcam → the friend's face is returned,
        so the webcam crop is made wide enough for both.
    """
    faces_per_frame = []
    for sample in samples:
        faces_per_frame.append(sample["faces"])
    groups = framing.group_steady_faces(faces_per_frame)
    steady = framing.pick_streamer_faces(groups, MIN_FACE_SHARE, MAX_FACE_SPREAD)
    center_x, center_y = framing.face_center(face)
    companions = []
    for group in steady:
        other = group["face"]
        if similar_face(other, face) or other["h"] >= full_camera_face_height:
            continue
        other_x, other_y = framing.face_center(other)
        size_ratio = other["h"] / max(face["h"], 1e-6)
        close_sideways = abs(other_x - center_x) <= COMPANION_REACH_X * face["w"]
        close_up_down = abs(other_y - center_y) <= COMPANION_REACH_Y * face["h"]
        if close_sideways and close_up_down and 0.6 <= size_ratio <= 1.6:
            companions.append(other)
    return companions


def face_area(samples, faces, webcam_box=None, full_camera_face_height=None):
    """
    Find the area the given people's faces cover across the clip (where the head moves).

    Args:
        samples (list[dict]): From read_samples().
        faces (list[dict]): Median faces to follow (the streamer, and any companions).
        webcam_box (dict or None): The clip's webcam box ({"left", "top", "right", "bottom"}
            fractions). When given, every webcam-sized face inside it counts too.
        full_camera_face_height (float or None): Faces at least this tall are
            camera-only shots and never count as a webcam face.

    Returns:
        dict or None: {"left", "top", "right", "bottom"} fractions, or None
                      when no face was seen.
    """
    boxes = []
    for reference in faces:
        for seen in matching_faces(samples, reference):
            boxes.append(face_box(seen))
    if webcam_box is not None and full_camera_face_height is not None:
        # Inside the webcam, a webcam-sized face is the streamer (or a friend next
        # to them), even far from the usual place. Regression (draft 144): when
        # StableRonaldo leaned towards his screen his face dropped ~80 px; those
        # sightings were dropped as "not his usual face", the panel was planned
        # without them and his chin was cut off.
        for sample in samples:
            for seen in sample["faces"]:
                if seen["h"] < full_camera_face_height and face_inside(seen, webcam_box, tolerance=0.0):
                    boxes.append(face_box(seen))
    if not boxes:
        boxes = []
        for reference in faces:
            boxes.append(face_box(reference))
    # Every position the face was seen in (matching_faces() already ignores
    # faces far from the usual one), so layouts plan for the whole movement.
    return union_box(boxes)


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
    companions = companion_faces(samples, face, full_camera_face_height)
    still = median_gray(samples)
    border = None
    if still is not None:
        border = framing.find_camera_border(still, framing.head_box(face))
    if border is not None:
        return {"box": pad_box(border, padding), "face": face, "found_by": "border", "companions": companions}
    boxes = []
    for person in [face] + companions:
        for seen in matching_faces(samples, person):
            boxes.append(shoulders_box(seen))
    box = steady_envelope(boxes) or shoulders_box(face)
    for person in companions:
        # A friend in the same webcam is kept in the crop too.
        box = union_box([box, shoulders_box(person)])
    return {"box": pad_box(box, padding), "face": face, "found_by": "head", "companions": companions}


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


def webcam_reference(samples, box, face, full_camera_face_height=None):
    """
    Make the webcam region's usual look from the frames where the face was seen.

    Args:
        samples (list[dict]): From read_samples().
        box (dict): The webcam box (fractions).
        face (dict or None): The streamer's median face.
        full_camera_face_height (float or None): See any_similar_face().

    Returns:
        numpy array or None: The average small picture of the region.
    """
    pictures = []
    for sample in samples:
        if face is not None and not any_similar_face(sample["faces"], face, box, full_camera_face_height):
            continue
        picture = region_picture(sample["gray"], box)
        if picture is not None:
            pictures.append(picture)
    if not pictures:
        return None
    return np.mean(np.stack(pictures), axis=0)


def any_similar_face(faces, reference, box, full_camera_face_height=None):
    """
    Check whether any face in a frame is the streamer's webcam face.

    Args:
        faces (list[dict]): Faces in one frame.
        reference (dict or None): The streamer's median face (None = any face in the box).
        box (dict): The webcam box.
        full_camera_face_height (float or None): Faces this tall mean a camera-only
            (IRL) shot; then only a face at the streamer's usual place counts.

    Returns:
        bool: True when one of the faces is inside the box and about the size of
              the streamer's usual face (anywhere in the box, or at the usual
              place when a camera-sized face is on screen).
    """
    camera_shot = has_camera_sized_face(faces, full_camera_face_height)
    for face in faces:
        if not face_inside(face, box):
            continue
        if reference is None or similar_face(face, reference):
            return True
        # Inside the webcam box the place does not matter (the streamer leans and
        # moves around: draft 156); the size does. In an IRL shot people walk
        # through the box too, so there only the usual place counts (golden set
        # 2026-11-28: crowd faces in Jason's GTA box turned an IRL part into split).
        if not camera_shot and same_size_face(face, reference):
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
        if any_similar_face(sample["faces"], face, box, full_camera_face_height):
            return SPLIT
        if reference is not None:
            picture = region_picture(sample["gray"], box)
            needed = REFERENCE_MATCH
            if has_camera_sized_face(sample["faces"], full_camera_face_height):
                needed = CAMERA_SHOT_REFERENCE_MATCH
            # No face found (looking away?), but the region still looks like the webcam.
            if picture is not None and correlation(picture, reference) >= needed:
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


def layout_confidence(times, labels, segments):
    """
    Measure how sure the layout detection is: the share of checked frames that agree.

    A frame agrees when its own label is drawn the same way (split vs. whole
    picture) as the layout chosen for that moment.

    Args:
        times (list[float]): Sample times.
        labels (list[str]): The label each sample got on its own.
        segments (list[dict]): The final {"start", "end", "label"} ranges.

    Returns:
        float: 0 to 1 (1.0 = every frame agrees). 0.0 when no frame was checked.

    Example:
        10 frames, 9 of them "split", all drawn as split → 0.9.
    """
    if not labels:
        return 0.0
    agree = 0
    for time_seconds, label in zip(times, labels):
        chosen = segments[-1]["label"]
        for segment in segments:
            if segment["start"] <= time_seconds < segment["end"]:
                chosen = segment["label"]
                break
        if kind_of(label) == kind_of(chosen):
            agree += 1
    return round(agree / len(labels), 3)


def snap_to_cuts(segments, cuts, window, min_seconds):
    """
    Move each layout switch onto a real scene cut nearby, so the switch looks deliberate.

    A switch moves to the closest cut within `window` seconds, but only if
    both layouts next to it still last at least min_seconds afterwards.

    Args:
        segments (list[dict]): {"start", "end", "label"} ranges in time order.
        cuts (list[float]): Scene-cut times (seconds since the clip started).
        window (float): How far a switch may move.
        min_seconds (float): Shortest allowed layout range.

    Returns:
        list[dict]: New ranges (the input is not changed).

    Example:
        ranges split 0-11, full 11-30 and a cut at 12.2 (window 2) → split 0-12.2, full 12.2-30.
    """
    snapped = []
    for segment in segments:
        snapped.append(dict(segment))
    for number in range(1, len(snapped)):
        switch = snapped[number]["start"]
        best = None
        for cut in cuts:
            if abs(cut - switch) > window:
                continue
            if best is None or abs(cut - switch) < abs(best - switch):
                best = cut
        if best is None:
            continue
        before_long_enough = best - snapped[number - 1]["start"] >= min_seconds
        after_long_enough = snapped[number]["end"] - best >= min_seconds
        if before_long_enough and after_long_enough:
            snapped[number - 1]["end"] = round(best, 3)
            snapped[number]["start"] = round(best, 3)
    return snapped


def scene_cuts(source, start, end):
    """
    Find the scene cuts (sudden changes of the whole picture) in part of a video.

    Uses FFmpeg's scene score on a small copy of the picture (free and local).

    Args:
        source (str): The video file.
        start (float): Where to start looking, in seconds.
        end (float): Where to stop.

    Returns:
        list[float]: Cut times in seconds since `start` (empty when none or on error).
    """
    import re

    command = ["ffmpeg", "-nostdin", "-v", "info", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
               "-i", str(source), "-an", "-vf",
               f"scale=320:-2,select='gt(scene,{SCENE_CUT_THRESHOLD})',showinfo", "-f", "null", "-"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return []
    cuts = []
    for value in re.findall(r"pts_time:([\d.]+)", result.stderr):
        cuts.append(round(float(value), 3))
    return cuts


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
    found_by = data.get("found_by", "")
    facecam_type = str(data.get("facecam_type") or type_from_found_by(found_by, facecam))
    hide = str(data.get("hide_facecam_in_gameplay") or "default")
    gameplay_mode = str(data.get("gameplay_mode") or GAMEPLAY_FULL)
    camera_only_style = str(data.get("camera_only_style") or "default")
    for value, allowed, name in ((facecam_type, FACECAM_TYPES, "facecam_type"),
                                 (hide, HIDE_CHOICES, "hide_facecam_in_gameplay"),
                                 (gameplay_mode, GAMEPLAY_MODES, "gameplay_mode"),
                                 (camera_only_style, CAMERA_ONLY_STYLES, "camera_only_style")):
        if value not in allowed:
            raise ValueError(f"{path}: {name} must be one of {', '.join(allowed)}.")
    proposed = data.get("proposed_facecam") or None
    others = []
    for values in data.get("other_facecams") or []:
        others.append(box_from_yaml(values, path))
    return {"username": data.get("username", username), "default_layout": layout, "facecam": facecam,
            "other_facecams": others,
            "proposed_facecam": proposed, "proposed_from": str(data.get("proposed_from") or ""),
            "facecam_type": facecam_type, "hide_facecam_in_gameplay": hide, "gameplay_mode": gameplay_mode,
            "camera_only_style": camera_only_style, "layout_reason": str(data.get("layout_reason") or ""),
            "approved": bool(data.get("approved", False)), "approved_at": str(data.get("approved_at") or ""),
            "found_by": found_by,
            "detected_from": data.get("detected_from", ""), "detected_at": str(data.get("detected_at", "")),
            "source_size": str(data.get("source_size", "")), "previous_facecam": previous,
            "path": str(path)}


def type_from_found_by(found_by, facecam):
    """
    Name the kind of webcam from how its box was found.

    Args:
        found_by (str): "border", "head", "hand" or "".
        facecam (dict or None): The saved box.

    Returns:
        str: "box" (a webcam with a frame), "cutout" (a person with no frame,
             e.g. a green screen; the box is a padded crop around them) or
             "none" (no webcam known).
    """
    if facecam is None:
        return "none"
    if found_by == "head":
        return "cutout"
    return "box"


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
    facecam_type = profile.get("facecam_type") or type_from_found_by(profile.get("found_by", ""), box)
    lines += [
        f"found_by: {profile.get('found_by') or 'hand'}"
        "                       # border = the webcam's frame was found; head = head and shoulders (no frame); hand = typed in",
        f"facecam_type: {facecam_type}"
        "                   # box = webcam with a frame; cutout = person with no frame (green screen), cropped with padding; none",
        f"hide_facecam_in_gameplay: {profile.get('hide_facecam_in_gameplay') or 'default'}"
        "   # blur = cover the small webcam in the gameplay (face not shown twice); keep = leave it; default = channel setting",
        f"gameplay_mode: {profile.get('gameplay_mode') or GAMEPLAY_FULL}"
        "                    # full = the WHOLE stream (default); focus / stack = OPT-IN crops (stack: face fills the top, game fills the bottom; face never cut)",
        f"camera_only_style: {profile.get('camera_only_style') or 'default'}"
        "                # IRL / camera-only parts: fit = whole picture; face_crop = OPT-IN full-screen crop around the people; default = channel setting",
        f"layout_reason: \"{profile.get('layout_reason', '')}\"   # why this layout was chosen (docs/LAYOUT_RESEARCH.md)",
        f"approved: {yaml_bool(profile.get('approved'))}"
        "                      # true once you checked the preview; until then every clip using it is marked needs review",
        f"approved_at: \"{profile.get('approved_at', '')}\"      # the day the owner approved this layout",
        f"detected_from: \"{profile.get('detected_from', '')}\"   # the video the box was measured on",
        f"detected_at: \"{profile.get('detected_at', '')}\"      # the day it was measured",
        f"source_size: \"{profile.get('source_size', '')}\"      # the picture size it was measured on",
    ]
    others = profile.get("other_facecams") or []
    if others:
        lines.append("other_facecams:                      # more approved webcam boxes (the streamer uses several stream layouts)")
        for other in others:
            values = box_as_yaml_values(other)
            lines.append(f"  - {{x: {values['x']:.4f}, y: {values['y']:.4f}, width: {values['width']:.4f}, "
                         f"height: {values['height']:.4f}}}")
    proposed = profile.get("proposed_facecam")
    if proposed:
        lines.append("proposed_facecam:                    # a NEW box seen in a later clip (not used); check with layout-preview --redetect")
        for key in ("x", "y", "width", "height"):
            lines.append(f"  {key}: {float(proposed[key]):.4f}")
        lines.append(f"proposed_from: \"{profile.get('proposed_from', '')}\"   # the clip it was seen in")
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


def proposal_code(profile):
    """Return a short identifier for the exact saved webcam proposal and its source."""
    box = profile.get("proposed_facecam")
    if not box:
        raise ValueError("No proposed webcam box. Run layout-preview --redetect first.")
    values = [profile["username"], profile["proposed_from"]]
    for key in ("x", "y", "width", "height"):
        values.append(f"{float(box[key]):.4f}")
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()[:12]


def approve_profile(directory, username, proposed=None):
    """
    Approve the current profile, or promote the proposal matching the optional code.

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
    if proposed is not None:
        if proposal_code(profile) != proposed:
            raise ValueError("The proposal changed. Check a new layout-preview before approving.")
        box = box_from_yaml(profile["proposed_facecam"], profile["path"])
        if profile["approved"] and profile["facecam"] and box != profile["facecam"]:
            profile["other_facecams"].append(profile["facecam"])
        profile.update(facecam=box, default_layout=SPLIT, found_by="hand", facecam_type="box",
                       detected_from=profile["proposed_from"], proposed_facecam=None, proposed_from="")
    if profile["facecam"] is None and profile["default_layout"] == SPLIT:
        raise ValueError(f"{profile['path']} has no facecam box. Run layout-preview, or set default_layout: fit.")
    profile["approved"] = True
    profile["approved_at"] = datetime.date.today().isoformat()
    return save_profile(directory, profile)


def add_approved_box(directory, username, box):
    """
    Add another approved webcam box to a streamer's profile (a second stream layout).

    Args:
        directory (str): The profiles folder.
        username (str): The streamer's login.
        box (dict): {"left", "top", "right", "bottom"} fractions.

    Returns:
        Path: The updated profile file.

    Raises:
        ValueError: When the streamer has no approved profile yet.
    """
    profile = load_profile(directory, username)
    if profile is None or not profile["approved"] or profile["facecam"] is None:
        raise ValueError(f"Approve {username}'s main webcam box first (layout-preview, layout-approve).")
    profile["other_facecams"] = list(profile.get("other_facecams") or []) + [box]
    profile["proposed_facecam"] = None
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
    hide = "default"
    gameplay_mode = GAMEPLAY_FULL
    camera_only_style = "default"
    layout_reason = ""
    if old_profile is not None:
        # The owner's own choices survive a re-detection; only the box changes.
        default_layout = old_profile["default_layout"]
        hide = old_profile.get("hide_facecam_in_gameplay", "default")
        gameplay_mode = old_profile.get("gameplay_mode", GAMEPLAY_FULL)
        camera_only_style = old_profile.get("camera_only_style", "default")
        layout_reason = old_profile.get("layout_reason", "")
        if old_profile["facecam"] is not None:
            previous = box_as_yaml_values(old_profile["facecam"])
    return {"username": username, "default_layout": default_layout, "facecam": detection["box"],
            "facecam_type": type_from_found_by(detection["found_by"], detection["box"]),
            "hide_facecam_in_gameplay": hide, "gameplay_mode": gameplay_mode, "approved_at": "",
            "camera_only_style": camera_only_style, "layout_reason": layout_reason,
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
    saved_boxes = []
    if saved is not None:
        saved_boxes = [saved] + list(profile.get("other_facecams") or [])
    if samples:
        face = find_streamer_face(samples, threshold, saved_boxes)
    # A streamer can use several stream layouts: use the saved box the face is in.
    # The WHOLE face must fit: these boxes can overlap, and Jason's webcam sits lower in
    # one layout, where a box approved for another layout would cut off his chin.
    for box in saved_boxes[1:]:
        if face is not None and whole_face_inside(face, box):
            saved = box
            break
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
    if profile is not None and profile.get("default_layout", SPLIT) != SPLIT:
        # The owner set one fixed layout without a webcam panel (e.g. DUB, who streams
        # IRL), so a guess must not be saved. Regression: a person standing still at the
        # side of an IRL room was saved as DUB's webcam after every clip.
        notes.append(f"A webcam-like face was seen, but {username}'s profile always uses "
                     f"{profile['default_layout']}, so no webcam box was looked for.")
        return {"box": None, "face": None, "found_by": "", "notes": notes, "needs_review": needs_review}
    detection = detect_facecam_box(samples, threshold, framing_settings.facecam_padding)
    if profile is not None and profile["approved"] and saved is not None:
        # An APPROVED box is never replaced automatically (regression: a face in a
        # video on screen and a toy replaced Jason's and Lacy's approved boxes). The
        # new guess is kept as a proposal for the owner; this clip shows the whole picture.
        profile["proposed_facecam"] = box_as_yaml_values(detection["box"])
        profile["proposed_from"] = str(source)
        save_profile(directory, profile)
        notes.append("The webcam was not found in the approved box; a proposed new box was saved for the owner.")
        needs_review.append(f"The webcam in this clip is not inside {username}'s approved box, so the whole "
                            f"picture is shown. If the webcam really moved, check `layout-preview {username} "
                            f"--redetect` and approve it.")
        return {"box": None, "face": None, "found_by": "", "notes": notes, "needs_review": needs_review}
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


def face_focus_x(samples, run, full_camera_face_height, slice_width=None):
    """
    Find where the big face(s) are, left to right, during a range (for face_crop).

    Args:
        samples (list[dict]): From read_samples().
        run (dict): {"start", "end"} in clip time.
        full_camera_face_height (float): Only faces this tall count.
        slice_width (float or None): The face_crop slice's width as a share of the
            frame. When given, the main person's left-to-right movement (with
            padding) must fit in it; if it does not, None is returned, so the
            part is shown whole (fit) instead of cutting that person off.

    Returns:
        float or None: 0 (left) to 1 (right) — the middle of the faces' spread
                       (0.5 when no big face was seen); None = do not crop.
    """
    lefts = []
    rights = []
    for sample in samples:
        if not run["start"] <= sample["time"] <= run["end"]:
            continue
        # The main person = the biggest face in each frame (as top clips crop to
        # the person in focus; people at the sides may be cut off).
        main = None
        for face in sample["faces"]:
            if face["h"] >= full_camera_face_height * 0.5 and (main is None or face["h"] > main["h"]):
                main = face
        if main is not None:
            lefts.append(main["x"] - 0.15 * main["w"])
            rights.append(main["x"] + main["w"] * 1.15)
    if not lefts:
        return 0.5
    # The spread most of the time (ignoring one odd detection at each side).
    left = float(np.percentile(lefts, 5))
    right = float(np.percentile(rights, 95))
    if slice_width is not None and right - left > slice_width:
        return None
    return (left + right) / 2


def track_main_person(samples, run, full_camera_face_height, frame_width_share, max_speed=0.6, cut_jump=0.15):
    """
    Follow the main person (the biggest face) through a camera-only range, for a moving crop.

    The crop's centre follows the face smoothly, at most max_speed of the
    frame width per second; a jump bigger than cut_jump (the focus moved to
    someone else) becomes an instant cut, as editors do.

    Args:
        samples (list[dict]): Dense samples inside the range (times in clip seconds).
        run (dict): {"start", "end"}.
        full_camera_face_height (float): Only faces at least half this tall count.
        frame_width_share (float): The slice's width as a share of the frame.
        max_speed (float): Most the centre moves per second (share of the frame width).
        cut_jump (float): A bigger change is a cut, not a pan.

    Returns:
        list[tuple] or None: (seconds, centre share) points; None when the main
                             person is missing too often or too big for the slice.
    """
    points = []
    cut_times = []
    seen = 0
    inside = 0
    for sample in samples:
        if not run["start"] <= sample["time"] <= run["end"]:
            continue
        inside += 1
        main = None
        for face in sample["faces"]:
            if face["h"] >= full_camera_face_height * 0.5 and (main is None or face["h"] > main["h"]):
                main = face
        if main is None:
            continue
        if main["w"] * (1 + 2 * FOLLOW_PADDING) > frame_width_share:
            return None   # the face is too wide for a full-screen slice
        seen += 1
        center = main["x"] + main["w"] / 2
        if points:
            last_time, last_center = points[-1]
            step = sample["time"] - last_time
            change = center - last_center
            if abs(change) > cut_jump:
                # Someone else is in focus: cut (two points 0.05 s apart). Cuts
                # closer together than MIN_CUT_GAP mean there is no single main
                # person (a crowd of similar faces): show the whole picture instead.
                if cut_times and sample["time"] - cut_times[-1] < MIN_CUT_GAP:
                    return None
                if not cut_times and sample["time"] - run["start"] < MIN_CUT_GAP and len(points) > 1:
                    return None
                cut_times.append(sample["time"])
                points.append((round(sample["time"] - 0.05, 3), last_center))
            else:
                limit = max_speed * step
                center = last_center + max(-limit, min(limit, change))
        points.append((round(sample["time"], 3), center))
    if inside == 0 or seen < 0.6 * inside or not points:
        return None
    return points


def main_face_rows(samples, run, full_camera_face_height):
    """
    Find how high and low the main person's face goes during a range (shares of the frame height).

    Args:
        samples (list[dict]): Samples (times in clip seconds).
        run (dict): {"start", "end"}.
        full_camera_face_height (float): Only faces at least half this tall count.

    Returns:
        tuple or None: (top, bottom) — the 5th/95th percentile of the face's edges.
    """
    tops = []
    bottoms = []
    for sample in samples:
        if not run["start"] <= sample["time"] <= run["end"]:
            continue
        main = None
        for face in sample["faces"]:
            if face["h"] >= full_camera_face_height * 0.5 and (main is None or face["h"] > main["h"]):
                main = face
        if main is not None:
            tops.append(main["y"])
            bottoms.append(main["y"] + main["h"])
    if not tops:
        return None
    return float(np.percentile(tops, 5)), float(np.percentile(bottoms, 95))


def profile_layout_choices(profile):
    """
    Read the owner's per-streamer layout choices from a profile.

    Args:
        profile (dict or None): The streamer's profile.

    Returns:
        tuple: (gameplay_mode "full"/"focus", hide_facecam True/False/None);
               None means "use the channel's setting".
    """
    if profile is None:
        return GAMEPLAY_FULL, None
    hide = None
    if profile.get("hide_facecam_in_gameplay") == "blur":
        hide = True
    elif profile.get("hide_facecam_in_gameplay") == "keep":
        hide = False
    return profile.get("gameplay_mode") or GAMEPLAY_FULL, hide


def plan_for_label(label, box_pixels, settings, source_width, source_height, focus_x, face_pixels=None,
                   profile=None):
    """
    Build the drawing plan for one labelled range.

    Args:
        label (str): "split", "fit" or "full".
        box_pixels (dict or None): Webcam box in pixels.
        settings (ClipChannelSettings): layout settings.
        source_width (int): Picture width.
        source_height (int): Picture height.
        focus_x (float): Face position (used only by face_crop).
        face_pixels (dict or None): Where the streamer's face moves in this clip, in
                                    pixels; the facecam crop is made to hold it with padding.
        profile (dict or None): The streamer's profile (gameplay_mode, hide_facecam_in_gameplay).

    Returns:
        dict: A plan from clip_layout.plan_for_mode().
    """
    from src.video.clip_render import text_band_for, text_heights

    layout = settings.layout
    mode = label
    if label == FIT and camera_style_for(settings, profile) == FACE_CROP and focus_x is not None:
        mode = FACE_CROP
    if focus_x is None:
        focus_x = 0.5
    gameplay_mode, hide = profile_layout_choices(profile)
    return plan_for_mode(mode, source_width, source_height, layout, box_pixels, focus_x,
                         face_pixels, gameplay_mode, hide, text_band_for(settings), text_heights(settings))


def camera_style_for(settings, profile):
    """
    Decide how camera-only (IRL) parts are shown for this streamer.

    Args:
        settings (ClipChannelSettings): The channel's layout.camera_only_style.
        profile (dict or None): The streamer's profile (camera_only_style may override).

    Returns:
        str: "fit" (whole picture) or "face_crop" (opt-in full-screen crop).
    """
    if profile is not None and profile.get("camera_only_style") in (FIT, FACE_CROP):
        return profile["camera_only_style"]
    return settings.layout.camera_only_style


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


def plan_clip_layout(source, start, end, source_width, source_height, username, settings, forced_mode=None):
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
        forced_mode (str or None): A layout the owner chose for this clip on the
            review page ("split", "fit", "full", "face_crop"); None = detect.

    Returns:
        dict: {"segments": [{"start", "end", "plan", "label"}...] in clip time,
               "facecam": pixel box or None, "facecam_box": fractions or None,
               "samples": [{"time", "label", "faces"}...], "mode": summary text,
               "reason", "notes", "needs_review", "confidence" (0-1),
               "facecam_type", "gameplay_mode", "scene_cuts"}.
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
        reference = webcam_reference(samples, box, choice["face"], threshold)
    else:
        reference = None
    for sample in samples:
        labels.append(label_sample(sample, box, choice["face"], reference, threshold))

    # Where the streamer's face (and anyone next to them) moves during the clip.
    face_pixels = None
    companions = []
    if choice["face"] is not None and samples:
        companions = companion_faces(samples, choice["face"], threshold)
        area = face_area(samples, [choice["face"]] + companions, choice["box"], threshold)
        if area is not None:
            face_pixels = box_to_pixels(area, source_width, source_height)

    cuts = []
    if forced_mode in VALID_LAYOUTS:
        fixed = forced_mode
        ranges = [{"start": 0.0, "end": duration, "label": fixed}]
        reason = f"Chosen by hand on the review page: {fixed}."
    elif fixed is not None:
        ranges = [{"start": 0.0, "end": duration, "label": fixed}]
        reason = f"Fixed layout: {fixed}."
    elif samples:
        min_seconds = settings.framing.min_segment_seconds
        ranges = smooth_segments(times, labels, duration, min_seconds)
        if len(ranges) > 1:
            # Put each switch on a real scene cut when one is close (looks deliberate).
            cuts = scene_cuts(source, start, end)
            ranges = snap_to_cuts(ranges, cuts, settings.framing.sample_every_seconds, min_seconds)

        def read_dense_labels(from_seconds, to_seconds):
            """Label frames every FOLLOW_STEP seconds in one part of the clip (for the edges)."""
            dense = read_samples(source, start + from_seconds, start + to_seconds, FOLLOW_STEP)
            dense_times = []
            dense_labels = []
            for sample in dense:
                dense_times.append(round(sample["time"] + from_seconds, 3))
                dense_labels.append(label_sample(sample, box, choice["face"], reference, threshold))
            return dense_times, dense_labels

        ranges = keep_edge_switches(ranges, times, labels, duration, min_seconds, read_dense_labels)
        reason = describe_ranges(ranges)
    elif box is not None:
        ranges = [{"start": 0.0, "end": duration, "label": SPLIT}]
        reason = "No frames checked; the saved facecam box was used for the whole clip."
    else:
        ranges = [{"start": 0.0, "end": duration, "label": FULL}]
        reason = "No frames checked and no facecam box; the whole picture is shown."

    segments = []
    notes = list(choice["notes"])
    needs_review = list(choice["needs_review"])
    if companions:
        notes.append(f"{len(companions)} more person(s) next to the streamer in the webcam; the crop holds everyone.")
    # face_crop shows a 9:16 slice of the frame; the people must fit in it.
    slice_width = min(1.0, source_height * 1080 / 1920 / source_width)
    for run in ranges:
        pieces = [{"start": run["start"], "end": run["end"], "focus": face_focus_x(samples, run, threshold)}]
        if run["label"] == FIT and camera_style_for(settings, profile) == FACE_CROP and samples:
            # Full-screen crop that cuts to the main person (opt-in). People move
            # fast in IRL footage, so faces are checked every FOLLOW_STEP seconds here.
            dense = read_samples(source, start + run["start"], start + run["end"], FOLLOW_STEP)
            for sample in dense:
                sample["time"] = round(sample["time"] + run["start"], 3)
            track = track_main_person(dense or samples, run, threshold, slice_width)
            if track is None:
                pieces = [{"start": run["start"], "end": run["end"], "focus": None}]
                notes.append(f"{run['start']:.1f}-{run['end']:.1f} s shown whole: no single main person to follow.")
            else:
                pieces = [{"start": run["start"], "end": run["end"], "focus": track[0][1], "track": track,
                           "face_rows": main_face_rows(dense or samples, run, threshold)}]
        for piece in pieces:
            plan = plan_for_label(run["label"], box_pixels, settings, source_width, source_height, piece["focus"],
                                  face_pixels, profile)
            if piece.get("track") and plan["mode"] == FACE_CROP:
                add_follow_track(plan, piece["track"], source_width, piece.get("face_rows"))
            if plan.get("note") and plan["note"] not in notes:
                notes.append(plan["note"])
            segments.append({"start": piece["start"], "end": piece["end"], "label": run["label"], "plan": plan})

    # How sure the detection is. A clip it is unsure about goes to the owner.
    confidence = 1.0
    if fixed is None and settings.framing.enabled:
        confidence = layout_confidence(times, labels, ranges)
        if not samples:
            needs_review.append("No frames could be checked, so the layout could not be confirmed.")
        elif confidence < settings.framing.min_confidence:
            needs_review.append(f"The layout detection is unsure: only {confidence * 100:.0f}% of the checked "
                                f"frames agree with the chosen layout (needs {settings.framing.min_confidence * 100:.0f}%).")
    gameplay_mode, _ = profile_layout_choices(profile)
    for segment in segments:
        if segment["plan"].get("gameplay_mode") == GAMEPLAY_FOCUS:
            notes.append("Focus mode (opted in for this streamer): the sides of the gameplay are cut off.")
            break
    sample_report = []
    for time_seconds, label, sample in zip(times, labels, samples):
        sample_report.append({"time": time_seconds, "label": label, "faces": len(sample["faces"])})
    modes = []
    for segment in segments:
        if segment["plan"]["mode"] not in modes:
            modes.append(segment["plan"]["mode"])
    return {"segments": segments, "facecam": box_pixels, "facecam_box": box,
            "found_by": choice["found_by"], "samples": sample_report, "mode": "+".join(modes),
            "reason": reason, "notes": notes, "needs_review": needs_review, "confidence": confidence,
            "facecam_type": type_from_found_by(choice["found_by"], box), "gameplay_mode": gameplay_mode,
            "face_area": face_pixels, "scene_cuts": cuts}


def edge_switch_time(times, labels, side, duration):
    """
    Find where a confirmed layout change at the start or end of a clip happens.

    Args:
        times (list[float]): Times of closely spaced frames (seconds since the clip started).
        labels (list[str]): "split" / "fit" / "full", one per frame.
        side (str): "end" = the change runs to the clip's end; "start" = from its start.
        duration (float): Clip length.

    Returns:
        tuple: (switch time in seconds or None, the frames' most common label).
               None when fewer than 2 frames agree or the change lasts under
               MIN_EDGE_SECONDS.

    Example:
        times [18, 18.5, 19, 19.5, 20], labels split, split, fit, fit, fit,
        side "end", duration 20.5 → (18.75, "fit")
    """
    order = list(range(len(labels)))
    if side == "start":
        order.reverse()
    # Walk back from the clip's edge while the frames show the edge's kind.
    edge_kind = kind_of(labels[order[-1]])
    agreeing = []
    for number in reversed(order):
        if kind_of(labels[number]) != edge_kind:
            break
        agreeing.append(number)
    if len(agreeing) < 2 or len(agreeing) == len(labels):
        return None, None
    inner = agreeing[-1]              # the agreeing frame farthest from the edge
    outer_neighbour = inner - 1 if side == "end" else inner + 1
    switch = (times[inner] + times[outer_neighbour]) / 2
    length = round(duration - switch if side == "end" else switch, 3)
    if length < MIN_EDGE_SECONDS:
        return None, None
    counts = {}
    for number in agreeing:
        counts[labels[number]] = counts.get(labels[number], 0) + 1
    best = labels[agreeing[0]]
    for label, count in counts.items():
        if count > counts[best]:
            best = label
    return round(switch, 3), best


def keep_edge_switches(ranges, sample_times, labels, duration, min_seconds, read_dense_labels):
    """
    Keep a short layout change at the very start or end of a clip instead of smoothing it away.

    Smoothing joins ranges shorter than min_seconds onto a neighbour so the
    layout never flickers. At the clip's edges that is wrong: a stream that cuts
    to the camera in the last 2 seconds then kept the webcam panel, which showed
    an empty chair and the couch (drafts 173, 174). One switch at an edge is not
    a flicker, so when the first or last sample disagrees with its range, frames
    every FOLLOW_STEP seconds are read there; if they confirm the change for at
    least MIN_EDGE_SECONDS, the edge gets its own range.

    Args:
        ranges (list[dict]): From smooth_segments() (and snap_to_cuts()).
        sample_times (list[float]): The sparse sample times.
        labels (list[str]): The sparse samples' labels.
        duration (float): Clip length.
        min_seconds (float): The range before the edge must still last this long.
        read_dense_labels (function): Given (from_seconds, to_seconds), returns
            (times, labels) of closely spaced frames in that part of the clip.

    Returns:
        list[dict]: The ranges, with an extra range at an edge when confirmed.
    """
    result = []
    for run in ranges:
        result.append(dict(run))
    if len(labels) < 2:
        return result
    # The end of the clip.
    last = result[-1]
    if kind_of(labels[-1]) != kind_of(last["label"]):
        times, dense = read_dense_labels(sample_times[-2], duration)
        switch, label = edge_switch_time(times, dense, "end", duration)
        if switch is not None and switch - last["start"] >= min_seconds:
            last["end"] = switch
            result.append({"start": switch, "end": round(duration, 3), "label": label})
    # The start of the clip.
    first = result[0]
    if kind_of(labels[0]) != kind_of(first["label"]):
        times, dense = read_dense_labels(0.0, sample_times[1])
        switch, label = edge_switch_time(times, dense, "start", duration)
        if switch is not None and first["end"] - switch >= min_seconds:
            first["start"] = switch
            result.insert(0, {"start": 0.0, "end": switch, "label": label})
    return result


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


def recent_sources_for(username, limit=8):
    """
    List a streamer's saved videos, newest first (for the layout preview).

    Args:
        username (str): The streamer's login.
        limit (int): At most this many paths.

    Returns:
        list[str]: Video paths that exist on disk.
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
    found = []
    for row in list(rows) + list(recordings):
        path = row[0]
        if path and Path(path).is_file() and path not in found:
            found.append(path)
        if len(found) >= limit:
            break
    return found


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
