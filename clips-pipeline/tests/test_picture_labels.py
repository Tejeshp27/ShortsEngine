# =============================================================
# tests/test_picture_labels.py — the editor model is told when no game is on screen
#
# The editor reads only the words. For DUB's IRL walk to a Target store
# (draft 183) it wrote "During a chaotic GTA mission" and rejected other
# parts of the recording as "routine GTA NPC dialogue". Now each moment can
# carry a "Picture:" line measured from the video (recordings.picture_labels):
# IRL streamers (profile: no webcam, default_layout fit) and moments where a
# camera-sized face fills most readings, or (2026-12-08) faces on screen but almost never
# in the streamer's saved webcam box (wide real-life shots, draft 131). Nothing is said otherwise.
# Measured 2026-12-08 on real drafts: 183 and 181 (DUB, IRL) labelled IRL,
# 176 (Lacy) and 136 (Kai) labelled camera, gameplay drafts 150 and 165 not
# labelled; with the label the editor no longer called 183 "GTA 6".
# =============================================================

from src.clips import editor, expressions, recordings


def readings(*sizes):
    """Face readings with the given tallest-face sizes."""
    result = []
    for second, size in enumerate(sizes):
        result.append({"time": float(second), "biggest_face": size})
    return result


def test_an_irl_streamer_is_always_labelled_irl():
    """DUB's profile has no webcam and the fit layout: every moment is camera footage."""
    assert recordings.picture_labels([], 2, "irl", 0.2) == [recordings.IRL_PICTURE, recordings.IRL_PICTURE]


def test_a_camera_sized_face_in_most_readings_is_a_camera_shot():
    """Lacy talking to her camera (median face 0.32 of the picture height)."""
    labels = recordings.picture_labels([readings(0.3, 0.32, 0.35, 0.1)], 1, "split", 0.2)
    assert labels == [recordings.CAMERA_PICTURE]


def test_gameplay_or_a_wide_shot_gets_no_label():
    """Small faces can be a webcam over a game OR a wide IRL shot: nothing is claimed."""
    assert recordings.picture_labels([readings(0.12, 0.14, 0.13)], 1, "split", 0.2) == [None]
    assert recordings.picture_labels([[]], 1, "split", 0.2) == [None]      # faces not read
    assert recordings.picture_labels([], 1, None, 0.2) == [None]           # no profile


def test_readings_record_the_tallest_face():
    """strongest_reaction keeps the tallest face's height for the labels."""
    faces = [{"h": 0.12, "expression": {"happiness": 0.1}}, {"h": 0.31, "expression": {"surprise": 0.2}}]
    assert expressions.strongest_reaction(faces)["biggest_face"] == 0.31
    assert expressions.strongest_reaction([])["biggest_face"] == 0.0


def test_the_editor_message_carries_the_picture_line():
    """The label is printed under the candidate's header; no label, no line."""
    words = [{"word": "hello", "start": 1.0, "end": 1.4}]
    message = editor.build_user_message([{"start": 0.0, "end": 5.0}], words, [], [], 0, 10,
                                        pictures=[recordings.IRL_PICTURE])
    assert "Picture (measured from the video): IRL camera footage" in message
    plain = editor.build_user_message([{"start": 0.0, "end": 5.0}], words, [], [], 0, 10, pictures=[None])
    assert "Picture" not in plain
    assert "no game is on screen" in editor.SYSTEM_PROMPT


# Draft 131: StableRonaldo's real-life prank, filmed wide (faces 0.16 of the picture, too small
# for the camera rule). In gameplay his face sits in his saved webcam box; here it never does.
STABLE_BOX = [{"left": 0.0, "top": 0.0, "right": 0.28, "bottom": 0.27}]


def spots_reading(*spots):
    """One face reading with faces at the given [x, y, w, h] spots."""
    return {"time": 0.0, "biggest_face": max([spot[3] for spot in spots], default=0.0), "face_spots": list(spots)}


def test_faces_outside_the_webcam_box_mean_real_life():
    """Faces on screen in every reading, none in the webcam box: real life, no game."""
    track = [spots_reading([0.4, 0.3, 0.08, 0.16])] * 10
    assert recordings.picture_labels([track], 1, "split", 0.2, STABLE_BOX) == [recordings.WIDE_PICTURE]


def test_a_face_in_the_webcam_box_means_gameplay():
    """Gameplay: the streamer's face is in the box (68-100% of readings on real drafts)."""
    track = [spots_reading([0.1, 0.1, 0.06, 0.12], [0.5, 0.4, 0.05, 0.1])] * 7 + [spots_reading()] * 3
    assert recordings.picture_labels([track], 1, "split", 0.2, STABLE_BOX) == [None]


def test_too_few_faces_or_no_box_says_nothing():
    """Mostly no faces (a game without people) or no saved box: nothing is claimed."""
    sparse = [spots_reading([0.4, 0.3, 0.08, 0.16])] * 3 + [spots_reading()] * 7
    assert recordings.picture_labels([sparse], 1, "split", 0.2, STABLE_BOX) == [None]
    track = [spots_reading([0.4, 0.3, 0.08, 0.16])] * 10
    assert recordings.picture_labels([track], 1, "split", 0.2, []) == [None]


def test_readings_record_where_each_face_is():
    """strongest_reaction keeps every face's spot for the webcam-box check."""
    faces = [{"x": 0.1, "y": 0.2, "w": 0.05, "h": 0.1, "expression": {}}]
    assert expressions.strongest_reaction(faces)["face_spots"] == [[0.1, 0.2, 0.05, 0.1]]
