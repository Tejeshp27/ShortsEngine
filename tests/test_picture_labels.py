# =============================================================
# tests/test_picture_labels.py — the editor model is told when no game is on screen
#
# The editor reads only the words. For DUB's IRL walk to a Target store
# (draft 183) it wrote "During a chaotic GTA mission" and rejected other
# parts of the recording as "routine GTA NPC dialogue". Now each moment can
# carry a "Picture:" line measured from the video (recordings.picture_labels):
# IRL streamers (profile: no webcam, default_layout fit) and moments where a
# camera-sized face fills most readings. Nothing is said otherwise.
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
