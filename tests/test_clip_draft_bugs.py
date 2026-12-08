# =============================================================
# Regression tests for three layout bugs the owner found in real drafts
# (docs/OVERNIGHT_REPORT.md "still on the list", fixed 2026-12-07):
#
#   - drafts 173 and 174: the stream cut to the camera in the last
#     2 seconds, but the clip kept the webcam panel, which then showed an
#     empty chair and the couch (src/clips/facecam.py label_sample and
#     keep_edge_switches; src/clips/layout_check.py now fails such a clip)
#   - draft 150: the stack layout's facecam panel reached sideways past
#     Jason's webcam and showed a strip of the game beside him
#     (src/video/clip_layout.py trim_side_spill)
#
# The numbers come from the real drafts; no real footage is needed.
# =============================================================

from unittest.mock import Mock

import numpy as np

from src.clips import facecam, layout_check
from src.clips.settings import LayoutSettings
from src.video import clip_layout
from src.video.clip_layout import make_panel, plan_split, plan_stack, verify_plan


# ---------------------------------------------------------------------------
# Drafts 173 / 174: the camera shot at the end of the clip
# ---------------------------------------------------------------------------

def jason_sample(faces):
    """A sampled frame (as facecam.read_samples() makes it) with the given faces."""
    return {"time": 19.46, "faces": faces, "gray": np.zeros((54, 96), dtype=np.uint8)}


def test_an_empty_webcam_corner_in_a_camera_shot_is_not_the_webcam(monkeypatch):
    """Draft 174 at 19.5 s: Jason fills the camera, the corner (couch) matched his webcam 0.52."""
    box = {"left": 0.8726, "top": 0.3903, "right": 1.0, "bottom": 0.6804}
    face = {"x": 0.85, "y": 0.607, "w": 0.025, "h": 0.053}
    monkeypatch.setattr(facecam, "correlation", Mock(return_value=0.52))
    camera_shot = jason_sample([{"x": 0.43, "y": 0.39, "w": 0.12, "h": 0.21}])
    label = facecam.label_sample(camera_shot, box, face, np.zeros((32, 32)), 0.2)
    assert label == facecam.FIT
    # Without a camera-sized face the old rule still holds: he looked away, the
    # corner still looks like his webcam, so it is still the webcam layout.
    looked_away = jason_sample([])
    assert facecam.label_sample(looked_away, box, face, np.zeros((32, 32)), 0.2) == facecam.SPLIT


def test_edge_switch_time_finds_the_cut_to_the_camera():
    """The real frames of draft 174 every 0.5 s: the camera shot starts between 18.73 and 19.23 s."""
    times = [17.23, 17.73, 18.23, 18.73, 19.23, 19.73]
    labels = ["split", "split", "split", "split", "fit", "fit"]
    assert facecam.edge_switch_time(times, labels, "end", 19.98) == (18.98, "fit")


def test_one_odd_frame_at_the_edge_is_not_a_switch():
    """A single disagreeing frame is not enough (it could be a missed face)."""
    times = [17.23, 17.73, 18.23, 18.73, 19.23, 19.73]
    labels = ["split", "split", "split", "split", "split", "fit"]
    assert facecam.edge_switch_time(times, labels, "end", 19.98) == (None, None)


def test_a_camera_shot_at_the_end_gets_its_own_layout():
    """Draft 174: smoothing had joined the last 2 s onto the webcam layout; now they are kept."""
    ranges = [{"start": 0.0, "end": 19.98, "label": "split"}]
    sample_times = [1.0, 3.0, 5.0, 7.0, 9.0, 11.0, 13.0, 15.0, 17.0, 18.98]
    labels = ["split"] * 9 + ["fit"]

    def read_dense_labels(from_seconds, to_seconds):
        """The closely spaced frames of draft 174's last seconds."""
        return [17.23, 17.73, 18.23, 18.73, 19.23, 19.73], ["split"] * 4 + ["fit"] * 2

    result = facecam.keep_edge_switches(ranges, sample_times, labels, 19.98, 4.0, read_dense_labels)
    assert result == [{"start": 0.0, "end": 18.98, "label": "split"},
                      {"start": 18.98, "end": 19.98, "label": "fit"}]


def test_a_camera_shot_at_the_start_gets_its_own_layout():
    """The same at the start of a clip (the stream cuts from the camera to the game)."""
    ranges = [{"start": 0.0, "end": 20.0, "label": "split"}]
    labels = ["fit"] + ["split"] * 9

    def read_dense_labels(from_seconds, to_seconds):
        """Frames every 0.5 s in the first 3 seconds."""
        return [0.25, 0.75, 1.25, 1.75, 2.25, 2.75], ["fit", "fit", "fit", "split", "split", "split"]

    result = facecam.keep_edge_switches(ranges, [1.0, 3.0] + [5.0] * 8, labels, 20.0, 4.0, read_dense_labels)
    assert result[0] == {"start": 0.0, "end": 1.5, "label": "fit"}
    assert result[1]["start"] == 1.5 and result[1]["label"] == "split"


def test_ranges_that_already_agree_are_not_reread():
    """No extra frames are read when the first and last samples agree with their ranges."""
    reader = Mock()
    ranges = [{"start": 0.0, "end": 20.0, "label": "split"}]
    assert facecam.keep_edge_switches(ranges, [1.0, 3.0, 5.0], ["split"] * 3, 20.0, 4.0, reader) == ranges
    reader.assert_not_called()


def test_empty_webcam_panel_while_the_streamer_is_on_camera_fails(monkeypatch):
    """The layout check now catches the couch: the webcam is empty but the streamer fills the camera."""
    plan = plan_split(1920, 1080, {"x": 1600, "y": 400, "width": 320, "height": 300}, LayoutSettings())
    # First call: the webcam part of the source (empty). Second: the whole source frame.
    found = [[], [{"x": 800, "y": 400, "w": 230, "h": 260}]]
    monkeypatch.setattr(layout_check, "faces_in_picture", Mock(side_effect=found))
    source = np.zeros((1080, 1920, 3), np.uint8)
    result = layout_check.face_check(np.zeros((1920, 1080, 3), np.uint8), plan, source, object())
    assert result["checked"] and not result["passed"] and "empty" in result["detail"]


def test_empty_webcam_with_nobody_on_camera_still_passes(monkeypatch):
    """The streamer stepped away (no big face anywhere): an empty chair is the real picture."""
    plan = plan_split(1920, 1080, {"x": 1600, "y": 400, "width": 320, "height": 300}, LayoutSettings())
    monkeypatch.setattr(layout_check, "faces_in_picture", Mock(return_value=[]))
    source = np.zeros((1080, 1920, 3), np.uint8)
    result = layout_check.face_check(np.zeros((1920, 1080, 3), np.uint8), plan, source, object())
    assert not result["checked"] and result["passed"]


def test_timeline_marks_an_empty_webcam_during_a_camera_shot(monkeypatch):
    """Each frame of the whole-clip check reports the same problem."""
    plan = plan_split(1920, 1080, {"x": 1600, "y": 400, "width": 320, "height": 300}, LayoutSettings())
    found = [[], [{"x": 800, "y": 400, "w": 230, "h": 260}]]
    monkeypatch.setattr(layout_check, "faces_in_picture", Mock(side_effect=found))
    source = np.zeros((1080, 1920, 3), np.uint8)
    result = layout_check.judge_face_frame(np.zeros((1920, 1080, 3), np.uint8), source, plan, object(), [])
    assert result["status"] == "empty_webcam"


def test_check_frames_stay_off_a_layout_switch():
    """The 'end' frame of draft 174 fell 1 ms before the switch and was judged with the wrong layout."""
    layout = {"segments": [{"start": 0.0, "end": 18.98}, {"start": 18.98, "end": 19.98}]}
    assert layout_check.away_from_switches(layout, 18.98, 19.98) == 19.13
    assert layout_check.away_from_switches(layout, 10.0, 19.98) == 10.0


# ---------------------------------------------------------------------------
# Draft 150: the strip of game beside the webcam
# ---------------------------------------------------------------------------

JASON_VALORANT_WEBCAM = {"x": 0, "y": 0, "width": 532, "height": 296}
JASON_VALORANT_FACE = {"x": 80, "y": 110, "width": 226, "height": 257}


def test_the_stack_panel_no_longer_shows_the_game_beside_the_webcam():
    """Draft 150: the crop reached 96 px past the webcam's right side; now it stops at the webcam."""
    plan = plan_stack(1920, 1080, JASON_VALORANT_WEBCAM, LayoutSettings(), face=JASON_VALORANT_FACE)
    camera = plan["panels"][0]
    crop = camera["crop"]
    assert crop["x"] >= 0 and crop["x"] + crop["width"] <= 532 + 2
    # The panel is narrower and centred, and the picture keeps its shape.
    assert camera["width"] < 1080 and camera["left"] > 0
    assert abs(camera["left"] * 2 + camera["width"] - 1080) <= 2
    assert clip_layout.aspect_error(camera) <= clip_layout.MAX_SHAPE_ERROR
    assert plan["background"] is True
    verify_plan(plan, 1920, 1080, JASON_VALORANT_FACE)


def test_a_webcam_that_fills_the_panel_is_not_trimmed():
    """Nothing changes when the crop stays inside the webcam's sides."""
    camera = make_panel("facecam", {"x": 100, "y": 0, "width": 400, "height": 320}, 0, 0, 1080, 864)
    box = {"x": 50, "y": 0, "width": 500, "height": 300}
    face = {"x": 200, "y": 60, "width": 120, "height": 140}
    assert clip_layout.trim_side_spill(camera, box, face, 1920, 1080) is None


def test_no_trim_when_the_face_reaches_past_the_webcam():
    """The face (with its padding) is never cut to remove a strip."""
    camera = make_panel("facecam", {"x": 0, "y": 0, "width": 628, "height": 502}, 0, 0, 1080, 864)
    face = {"x": 420, "y": 110, "width": 150, "height": 200}
    assert clip_layout.trim_side_spill(camera, JASON_VALORANT_WEBCAM, face, 1920, 1080) is None


# ---------------------------------------------------------------------------
# Draft 173: another streamer's tiny picture beat Jason's webcam
# ---------------------------------------------------------------------------

def test_an_approved_box_with_a_few_sightings_beats_a_steady_face_outside_every_box():
    """Draft 173: a tiny face in all 31 frames (bottom left) vs Jason's webcam face in 6 frames of his approved box."""
    boxes = [{"left": 0.8726, "top": 0.3903, "right": 1.0, "bottom": 0.6804},
             {"left": 0.0, "top": 0.0, "right": 0.277, "bottom": 0.274},
             {"left": 0.691, "top": 0.0, "right": 1.0, "bottom": 0.308}]
    other_stream = {"x": 0.05, "y": 0.683, "w": 0.016, "h": 0.034, "score": 0.85}
    jason = {"x": 0.9, "y": 0.5, "w": 0.03, "h": 0.06, "score": 0.9}
    samples = []
    for number in range(31):
        faces = [dict(other_stream)]
        if 16 <= number < 22:
            faces.append(dict(jason))
        samples.append({"time": number * 2.0, "faces": faces, "gray": np.zeros((54, 96), dtype=np.uint8)})
    face = facecam.find_streamer_face(samples, 0.2, boxes)
    assert facecam.face_inside(face, boxes[0])


def test_a_steady_face_outside_the_boxes_still_wins_with_too_few_sightings():
    """Two sightings in an approved box are not enough evidence (could be a passing face)."""
    boxes = [{"left": 0.8726, "top": 0.3903, "right": 1.0, "bottom": 0.6804}]
    other = {"x": 0.05, "y": 0.683, "w": 0.016, "h": 0.034, "score": 0.85}
    samples = []
    for number in range(31):
        faces = [dict(other)]
        if number < 2:
            faces.append({"x": 0.9, "y": 0.5, "w": 0.03, "h": 0.06, "score": 0.9})
        samples.append({"time": number * 2.0, "faces": faces, "gray": np.zeros((54, 96), dtype=np.uint8)})
    face = facecam.find_streamer_face(samples, 0.2, boxes)
    assert not facecam.face_inside(face, boxes[0])
