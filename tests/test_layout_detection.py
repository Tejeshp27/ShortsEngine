# =============================================================
# Phase 2-3 of docs/CLIP_MASTER_PLAN.md: detection, smoothing and
# streamer profiles (src/clips/facecam.py, src/clips/framing.py).
#
# Covers the fixes found on real footage (2026-11-27 golden scan):
#   - a webcam border must be near the head (Kai Cenat's chat panel
#     was mistaken for the bottom of his webcam),
#   - a saved webcam box wins over a steadier face elsewhere (Jason
#     watching another stream re-detected his webcam on that face),
# plus scene-cut snapping, the confidence score, people sitting next
# to the streamer, and the new profile fields.
# =============================================================

import numpy as np
import pytest
from unittest.mock import Mock

from src.clips import facecam, framing
from src.clips.demo import demo_config
from src.clips.settings import load_clip_settings


def webcam_face(x=0.88, y=0.45, w=0.05, h=0.09):
    """A small webcam-sized face box (fractions of the frame)."""
    return {"x": x, "y": y, "w": w, "h": h, "score": 0.9}


def sample(time_seconds, faces):
    """One analysis sample as facecam.read_samples() makes it."""
    return {"time": time_seconds, "faces": faces, "gray": np.full((540, 960), 40, dtype=np.uint8)}


def layout_settings(tmp_path, **framing_values):
    """Channel settings with automatic layouts and profiles saved in a temporary folder."""
    config = demo_config()
    config["layout"] = {"mode": "auto"}
    config["framing"] = dict({"enabled": True, "profiles_directory": str(tmp_path / "streamers")}, **framing_values)
    return load_clip_settings(config)


# ---------------------------------------------------------------------------
# Webcam border
# ---------------------------------------------------------------------------

def webcam_picture(bottom_gap_share):
    """
    Draw a still frame: a webcam box (rows 200-330, columns 0-200) above a
    chat panel whose bottom edge is at row 440. The webcam's bottom line has
    a dark gap in the middle (a dark shirt), `bottom_gap_share` of its width.
    """
    gray = np.full((540, 960), 30, dtype=np.uint8)
    gray[200, 0:200] = 220                     # webcam top
    gray[330, 0:200] = 220                     # webcam bottom...
    gap = int(200 * bottom_gap_share)
    gray[330, 100 - gap // 2:100 + gap // 2] = 30   # ...hidden in the middle
    gray[440, 0:200] = 220                     # chat panel bottom (far below)
    gray[200:441, 200] = 220                   # right side of webcam + chat
    return gray


def test_border_finder_takes_the_webcam_edge_not_a_far_panel():
    """Regression (Kai Cenat): a partly hidden webcam bottom edge beats the chat panel's edge further down."""
    head = {"left": 70 / 960, "top": 230 / 540, "right": 130 / 960, "bottom": 300 / 540}
    border = framing.find_camera_border(webcam_picture(0.4), head)
    assert border is not None
    assert border["bottom"] == pytest.approx(330 / 540, abs=0.004)
    assert border["right"] == pytest.approx(200 / 960, abs=0.004)


def test_border_finder_gives_up_when_only_a_far_line_exists():
    """With no webcam edge near the head, a far panel line is not trusted (head-and-shoulders box instead)."""
    head = {"left": 70 / 960, "top": 230 / 540, "right": 130 / 960, "bottom": 300 / 540}
    assert framing.find_camera_border(webcam_picture(1.0), head) is None


# ---------------------------------------------------------------------------
# Smoothing: scene cuts and confidence
# ---------------------------------------------------------------------------

def test_switches_snap_to_a_nearby_scene_cut():
    """A layout switch moves onto a real cut within the window, if both sides stay long enough."""
    ranges = [{"start": 0.0, "end": 11.0, "label": "split"}, {"start": 11.0, "end": 30.0, "label": "full"}]
    snapped = facecam.snap_to_cuts(ranges, [3.0, 12.2, 29.5], 2.0, 4.0)
    assert snapped[0]["end"] == 12.2 and snapped[1]["start"] == 12.2
    assert ranges[0]["end"] == 11.0                      # the input is not changed
    assert facecam.snap_to_cuts(ranges, [15.0], 2.0, 4.0)[0]["end"] == 11.0   # too far away
    short = [{"start": 0.0, "end": 5.0, "label": "split"}, {"start": 5.0, "end": 30.0, "label": "full"}]
    assert facecam.snap_to_cuts(short, [3.5], 2.0, 4.0)[0]["end"] == 5.0      # would leave split under 4 s


def test_layout_confidence_is_the_share_of_frames_that_agree():
    """fit and full count as the same drawing; split vs whole picture is what matters."""
    times = [1.0, 3.0, 5.0, 7.0, 9.0]
    labels = ["split", "split", "full", "split", "fit"]
    segments = [{"start": 0.0, "end": 8.0, "label": "split"}, {"start": 8.0, "end": 10.0, "label": "full"}]
    assert facecam.layout_confidence(times, labels, segments) == 0.8
    assert facecam.layout_confidence([], [], segments) == 0.0


def test_unsure_detection_marks_the_clip_for_review(tmp_path, monkeypatch):
    """When too few frames agree with the chosen layout, the clip needs review (never guessed silently)."""
    settings = layout_settings(tmp_path, min_confidence=0.95)
    samples = []
    for number in range(10):
        faces = [webcam_face()]
        if number in (3, 6):
            faces = []          # the face is missed twice: smoothing keeps split, but 20% disagree
        samples.append(sample(number * 2.0 + 1.0, faces))
    monkeypatch.setattr(facecam, "read_samples", Mock(return_value=samples))
    result = facecam.plan_clip_layout("clip.mp4", 0.0, 20.0, 1920, 1080, "kai", settings)
    assert result["confidence"] == 0.8
    assert "unsure" in " ".join(result["needs_review"])


# ---------------------------------------------------------------------------
# Which face is the streamer
# ---------------------------------------------------------------------------

def test_saved_box_face_wins_over_a_steadier_face_elsewhere(tmp_path):
    """Regression (Jason watching Kai Cenat's stream): the saved webcam box is kept, not re-detected on Kai."""
    settings = layout_settings(tmp_path)
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    facecam.save_profile(settings.framing.profiles_directory,
                         {"username": "jasontheween", "facecam": box, "approved": True, "found_by": "head"})
    profile = facecam.load_profile(settings.framing.profiles_directory, "jasontheween")
    watched = webcam_face(x=0.45, y=0.3)          # a face in the stream being watched: every frame
    jason = webcam_face(x=0.88, y=0.45)           # Jason in his webcam: most frames
    samples = []
    for number in range(10):
        faces = [watched]
        if number not in (2, 7):
            faces.append(jason)
        samples.append(sample(number * 2.0, faces))
    choice = facecam.choose_box(samples, profile, settings, "clip.mp4", 1920, 1080, "jasontheween")
    assert choice["box"] == pytest.approx(box) and choice["needs_review"] == []
    assert facecam.load_profile(settings.framing.profiles_directory, "jasontheween")["approved"]


def test_a_friend_in_the_same_webcam_is_kept_in_the_crop():
    """Two people side by side in one frameless webcam: the box holds both heads."""
    streamer = webcam_face(x=0.80, y=0.40)
    friend = webcam_face(x=0.88, y=0.41)
    far_game_face = webcam_face(x=0.20, y=0.80)
    samples = []
    for number in range(8):
        samples.append(sample(number * 2.0, [streamer, friend, far_game_face]))
    assert facecam.companion_faces(samples, streamer, 0.2) == [pytest.approx(friend)]
    detection = facecam.detect_facecam_box(samples, 0.2, 0.06)
    assert facecam.face_inside(friend, detection["box"]) and facecam.face_inside(streamer, detection["box"])
    assert not facecam.face_inside(far_game_face, detection["box"])


def test_face_area_covers_where_the_head_moves():
    """The face area is the envelope of the streamer's face across the clip."""
    samples = []
    for number in range(6):
        samples.append(sample(number * 2.0, [webcam_face(x=0.88 + 0.004 * number)]))
    area = facecam.face_area(samples, [webcam_face(x=0.89)])
    assert area["left"] == pytest.approx(0.88, abs=0.001) and area["right"] == pytest.approx(0.95, abs=0.001)


def test_a_moving_streamer_is_found_in_the_approved_box():
    """Regression (draft 156): Jason moved around his webcam so no spot was steady, while the tiny
    webcams of other people on his screen were; his approved box must still be used, and every
    frame with his face anywhere in the box (at his usual size) is labelled split."""
    box = {"left": 0.0, "top": 0.0, "right": 0.277, "bottom": 0.274}
    other_webcam = webcam_face(x=0.068, y=0.556, w=0.017, h=0.037)
    samples = []
    for number in range(10):
        jason = webcam_face(x=0.08 + 0.01 * number, y=0.02 + 0.015 * (number % 4), w=0.06, h=0.09 + 0.005 * (number % 3))
        samples.append(sample(number * 2.0, [jason, other_webcam]))
    face = facecam.find_streamer_face(samples, 0.2, [{"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}, box])
    assert face is not None and facecam.face_inside(face, box)
    far_in_box = webcam_face(x=0.17, y=0.0, w=0.06, h=0.1)
    assert not facecam.similar_face(far_in_box, face)
    assert facecam.label_sample(sample(0.0, [far_in_box]), box, face, None, 0.2) == "split"
    big_irl_face = {"x": 0.05, "y": 0.0, "w": 0.2, "h": 0.25, "score": 0.9}
    assert facecam.label_sample(sample(0.0, [big_irl_face]), box, face, None, 0.2) != "split"


def test_crowd_faces_in_the_webcam_box_do_not_count_in_an_irl_shot():
    """Regression (golden set, switch_gameplay_to_irl): after the cut to IRL footage, people in a
    crowd walked through Jason's webcam box at his usual face size, 2-3 face widths from his usual
    place. With a camera-sized face on screen only the usual place counts, so the part is fit."""
    box = {"left": 0.881, "top": 0.407, "right": 1.0, "bottom": 0.669}
    jason = webcam_face(x=0.929, y=0.48, w=0.044, h=0.095)
    crowd_face_in_box = webcam_face(x=0.95, y=0.39, w=0.05, h=0.11)
    camera_face = {"x": 0.53, "y": 0.13, "w": 0.12, "h": 0.28, "score": 0.9}
    irl_frame = sample(15.0, [camera_face, crowd_face_in_box])
    assert facecam.label_sample(irl_frame, box, jason, None, 0.2) == "fit"
    # Without the camera-sized face (a webcam frame), a face anywhere in the box still counts.
    assert facecam.label_sample(sample(15.0, [crowd_face_in_box]), box, jason, None, 0.2) == "split"
    # The streamer at his usual place still counts next to a big face (huge game faces, GTA).
    assert facecam.label_sample(sample(15.0, [camera_face, jason]), box, jason, None, 0.2) == "split"
    # IRL frames are not sightings of a streamer who moves inside a saved box either.
    samples = []
    for number in range(10):
        samples.append(sample(number * 2.0, [camera_face, crowd_face_in_box]))
    assert facecam.faces_inside_box(samples, box, 0.2) == []


def test_face_area_keeps_a_lean_inside_the_webcam():
    """Regression (draft 144): StableRonaldo leaned towards his screen and his face dropped far from
    its usual place; inside the webcam box it still counts, so the panel is planned to hold his chin."""
    usual = webcam_face(x=0.10, y=0.53, w=0.05, h=0.11)
    leaning = webcam_face(x=0.11, y=0.60, w=0.055, h=0.125)
    game_face = webcam_face(x=0.6, y=0.7)
    samples = []
    for number in range(6):
        samples.append(sample(number * 2.0, [usual, game_face]))
    samples.append(sample(12.0, [leaning, game_face]))
    box = {"left": 0.02, "top": 0.45, "right": 0.25, "bottom": 0.89}
    assert not facecam.similar_face(leaning, usual)
    without_box = facecam.face_area(samples, [usual])
    area = facecam.face_area(samples, [usual], box, 0.2)
    assert without_box["bottom"] == pytest.approx(0.64, abs=0.001)
    assert area["bottom"] == pytest.approx(0.725, abs=0.001) and area["right"] < 0.25


# ---------------------------------------------------------------------------
# Profiles (Phase 3)
# ---------------------------------------------------------------------------

def test_profile_choices_round_trip_and_approval_date(tmp_path):
    """facecam_type / hide / gameplay_mode are saved and read back; approving records the date."""
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    facecam.save_profile(tmp_path, {"username": "adinross", "facecam": box, "found_by": "border",
                                    "hide_facecam_in_gameplay": "keep", "gameplay_mode": "focus"})
    profile = facecam.load_profile(tmp_path, "adinross")
    assert profile["facecam_type"] == "box"
    assert profile["hide_facecam_in_gameplay"] == "keep" and profile["gameplay_mode"] == "focus"
    assert facecam.profile_layout_choices(profile) == ("focus", False)
    facecam.approve_profile(tmp_path, "adinross")
    approved = facecam.load_profile(tmp_path, "adinross")
    assert approved["approved"] and len(approved["approved_at"]) == 10
    assert approved["gameplay_mode"] == "focus"                    # owner choices survive approval


def test_cutout_type_comes_from_a_head_box_and_bad_choices_are_refused(tmp_path):
    """A box found around the head (no frame) is a 'cutout'; unknown profile values stop with a message."""
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    facecam.save_profile(tmp_path, {"username": "jasontheween", "facecam": box, "found_by": "head"})
    assert facecam.load_profile(tmp_path, "jasontheween")["facecam_type"] == "cutout"
    (tmp_path / "odd.yaml").write_text("username: odd\ngameplay_mode: zoomed\n")
    with pytest.raises(ValueError, match="gameplay_mode"):
        facecam.load_profile(tmp_path, "odd")


def test_redetection_keeps_the_owners_choices(tmp_path):
    """A new box after the webcam moved keeps the owner's hide/focus choices (only the box changes)."""
    old = {"username": "kai", "default_layout": "split", "facecam": {"left": 0.0, "top": 0.4, "right": 0.2, "bottom": 0.6},
           "hide_facecam_in_gameplay": "keep", "gameplay_mode": "focus"}
    detection = {"box": {"left": 0.7, "top": 0.1, "right": 0.9, "bottom": 0.3}, "found_by": "border"}
    profile = facecam.new_profile("kai", detection, "clip.mp4", 1920, 1080, old)
    assert profile["hide_facecam_in_gameplay"] == "keep" and profile["gameplay_mode"] == "focus"
    assert not profile["approved"] and profile["previous_facecam"]["x"] == 0.0


def test_a_layout_chosen_on_the_review_page_wins(tmp_path, monkeypatch):
    """forced_mode (the owner's pick on the review page) replaces detection for the whole clip."""
    settings = layout_settings(tmp_path)
    samples = []
    for number in range(10):
        samples.append(sample(number * 2.0 + 1.0, [webcam_face()]))
    monkeypatch.setattr(facecam, "read_samples", Mock(return_value=samples))
    detected = facecam.plan_clip_layout("clip.mp4", 0.0, 20.0, 1920, 1080, "kai", settings)
    assert detected["mode"] == "split"
    forced = facecam.plan_clip_layout("clip.mp4", 0.0, 20.0, 1920, 1080, "kai", settings, "fit")
    assert forced["mode"] == "fit" and "by hand" in forced["reason"] and forced["confidence"] == 1.0


def test_follow_crop_tracks_one_person_and_refuses_a_crowd():
    """Golden finding (Jason in a crowd): when the biggest face changes every half second there is
    no main person, so the moving crop is refused (whole picture); one steady person is followed."""
    run = {"start": 0.0, "end": 6.0}
    walker = []
    for number in range(12):
        walker.append(sample(number * 0.5, [webcam_face(x=0.30 + 0.01 * number, w=0.08, h=0.3)]))
    track = facecam.track_main_person(walker, run, 0.2, 0.3164)
    assert track is not None and track[0][1] < track[-1][1]          # pans with the person
    crowd = []
    for number in range(12):
        x = 0.1 if number % 2 == 0 else 0.7
        crowd.append(sample(number * 0.5, [webcam_face(x=x, w=0.08, h=0.3), webcam_face(x=0.8 - x, w=0.07, h=0.28)]))
    assert facecam.track_main_person(crowd, run, 0.2, 0.3164) is None


def test_moving_crop_formula_matches_the_python_rule():
    """The FFmpeg time formula and the checker's track_x_at give the same left edge."""
    from src.video.clip_layout import track_expression, track_x_at
    points = [(0.5, 100), (2.5, 300), (2.55, 900)]
    formula = track_expression(points)
    assert formula.startswith("if(lt(t,0.50),100,")
    assert track_x_at(points, 1.5) == 200 and track_x_at(points, 3.0) == 900 and track_x_at(points, 0.0) == 100


def test_no_webcam_box_is_detected_on_a_face_in_the_middle(tmp_path):
    """Regression (Lacy's box saved on a plush toy behind him, x ~0.6 y ~0.55 in IRL footage):
    a steady face in the middle of the picture is not a webcam, so no box is detected or saved."""
    settings = layout_settings(tmp_path)
    toy = webcam_face(x=0.57, y=0.5, w=0.04, h=0.08)
    samples = []
    for number in range(8):
        samples.append(sample(number * 2.0, [toy, {"x": 0.35, "y": 0.3, "w": 0.2, "h": 0.4, "score": 0.9}]))
    choice = facecam.choose_box(samples, None, settings, "irl.mp4", 1920, 1080, "lacy")
    assert choice["box"] is None
    assert facecam.load_profile(settings.framing.profiles_directory, "lacy") is None


def test_a_webcam_at_the_edge_is_found_next_to_big_faces(tmp_path):
    """Golden regressions (2026-11-28): huge game faces in every frame (GTA's character creator) and a
    clip that switches from gameplay to IRL halfway must still find the webcam at the edge."""
    settings = layout_settings(tmp_path)
    webcam = webcam_face(x=0.10, y=0.6, w=0.06, h=0.14)
    game_face = {"x": 0.4, "y": 0.2, "w": 0.2, "h": 0.35, "score": 0.94}
    samples = []
    for number in range(8):
        samples.append(sample(number * 2.0, [webcam, game_face]))
    assert facecam.choose_box(samples, None, settings, "creator.mp4", 1920, 1080, "stableronaldo")["box"]
    switch = []
    for number in range(6):
        switch.append(sample(number * 2.0, [webcam_face()]))
    for number in range(6, 12):
        switch.append(sample(number * 2.0, [{"x": 0.45, "y": 0.25, "w": 0.15, "h": 0.3, "score": 0.93}]))
    assert facecam.choose_box(switch, None, settings, "switch.mp4", 1920, 1080, "jasontheween")["box"]


def test_an_edge_webcam_wins_over_a_steadier_face_in_the_middle():
    """A steady face in the middle (a toy, a face in a video) is skipped for the webcam at the edge."""
    toy = webcam_face(x=0.57, y=0.5, w=0.04, h=0.08)
    webcam = webcam_face(x=0.9, y=0.1)
    samples = []
    for number in range(8):
        faces = [toy]
        if number % 2 == 0:
            faces.append(webcam)
        samples.append(sample(number * 2.0, faces))
    face = facecam.find_streamer_face(samples, 0.2)
    assert face is not None and face["x"] == pytest.approx(0.9)
    assert facecam.in_middle_of_picture(toy) and not facecam.in_middle_of_picture(webcam)


def test_an_approved_box_is_never_replaced_automatically(tmp_path):
    """Regression (Jason's and Lacy's approved boxes were overwritten by a face in a video / a toy):
    the approved box stays; the new guess is only a proposal; the clip shows the whole picture."""
    settings = layout_settings(tmp_path)
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    facecam.save_profile(settings.framing.profiles_directory,
                         {"username": "jasontheween", "facecam": box, "approved": True, "found_by": "head"})
    profile = facecam.load_profile(settings.framing.profiles_directory, "jasontheween")
    elsewhere = steady_samples_at(webcam_face(x=0.05, y=0.5))
    choice = facecam.choose_box(elsewhere, profile, settings, "clip.mp4", 1920, 1080, "jasontheween")
    assert choice["box"] is None and "approved box" in choice["needs_review"][0]
    saved = facecam.load_profile(settings.framing.profiles_directory, "jasontheween")
    assert saved["approved"] and saved["facecam"] == pytest.approx(box)
    assert saved["proposed_facecam"]["x"] < 0.2 and saved["proposed_from"] == "clip.mp4"


def steady_samples_at(face, count=6):
    """Samples 2 s apart that all show the same face."""
    samples = []
    for number in range(count):
        samples.append(sample(number * 2.0, [face]))
    return samples


def test_a_streamer_can_have_several_approved_layouts(tmp_path):
    """Jason streams GTA with his webcam at the right edge and Valorant with it top-left: both approved boxes work."""
    settings = layout_settings(tmp_path)
    directory = settings.framing.profiles_directory
    gta = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    valorant = {"left": 0.0, "top": 0.0, "right": 0.28, "bottom": 0.27}
    facecam.save_profile(directory, {"username": "jasontheween", "facecam": gta, "approved": True,
                                     "found_by": "head", "other_facecams": [valorant]})
    profile = facecam.load_profile(directory, "jasontheween")
    assert profile["other_facecams"] == [pytest.approx(valorant)]
    top_left = steady_samples_at(webcam_face(x=0.10, y=0.08))
    choice = facecam.choose_box(top_left, profile, settings, "valorant.mp4", 1920, 1080, "jasontheween")
    assert choice["box"] == pytest.approx(valorant) and choice["needs_review"] == []
    right_edge = steady_samples_at(webcam_face(x=0.88, y=0.45))
    assert facecam.choose_box(right_edge, profile, settings, "gta.mp4", 1920, 1080, "jasontheween")["box"] == pytest.approx(gta)


def test_a_long_moving_crop_stays_readable_for_ffmpeg():
    """Regression (draft 135 failed to render): a 62 s follow crop made ~120 nested if() steps,
    more than FFmpeg's formula reader accepts. The formula is now split in halves, gives the
    same edge as the Python rule, and FFmpeg accepts it."""
    import re
    import subprocess
    from src.video.clip_layout import track_expression, track_x_at
    points = []
    for number in range(200):
        points.append((round(number * 0.5, 2), 400 + (number * 37) % 120))
    formula = track_expression(points)
    depth = 0
    deepest = 0
    for letter in formula:
        if letter == "(":
            depth += 1
            deepest = max(deepest, depth)
        elif letter == ")":
            depth -= 1
    assert deepest < 30
    # Read the formula with Python to compare it with the checker's rule.
    readable = re.sub(r"\bif\(", "pick(", formula).replace("lt(", "less(")
    for seconds in (0.0, 0.25, 13.3, 50.0, 99.4, 99.5, 120.0):
        value = eval(readable, {"pick": lambda test, yes, no: yes if test else no,
                                "less": lambda a, b: a < b, "t": seconds})
        assert value == pytest.approx(track_x_at(points, seconds), abs=0.01)
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=10:duration=1",
               "-vf", f"crop=w=640:h=720:x='{formula}':y=0", "-f", "null", "-"]
    assert subprocess.run(command, capture_output=True).returncode == 0


def test_fixed_irl_preview_and_proposal_keep_existing_layout(tmp_path, monkeypatch):
    """Preview a passenger without saving it, then verify the owner must name an exact proposal."""
    from pathlib import Path
    from src.clips.layout_preview import detect_for_preview

    settings = layout_settings(tmp_path)
    folder = settings.framing.profiles_directory
    profile = facecam.load_profile(Path(__file__).parents[1] / "streamers", "ishowspeed")
    assert facecam.fixed_mode(settings, profile) == facecam.camera_style_for(settings, profile) == "fit"
    assert profile["facecam"] is None
    monkeypatch.setattr(facecam, "video_length", Mock(return_value=60))
    monkeypatch.setattr(facecam, "read_samples", Mock(return_value=[]))
    box = {"left": 0.1, "top": 0.2, "right": 0.3, "bottom": 0.5}
    detect = Mock(return_value={"box": box, "face": None, "found_by": "head"})
    monkeypatch.setattr(facecam, "detect_facecam_box", detect)
    detect_for_preview("car", {}, settings, "ishowspeed", profile, False)
    detect.assert_not_called()
    old = {"left": 0.6, "top": 0.2, "right": 0.8, "bottom": 0.5}
    profile.update(facecam=old, approved=True, default_layout="split")
    result = detect_for_preview("one", {}, settings, "ishowspeed", profile, True)
    assert facecam.load_profile(folder, "ishowspeed")["facecam"] == pytest.approx(old)
    new = detect_for_preview("two", {}, settings, "ishowspeed", profile, True)
    with pytest.raises(ValueError, match="changed"):
        facecam.approve_profile(folder, "ishowspeed", result["code"])
    facecam.approve_profile(folder, "ishowspeed", new["code"])
    saved = facecam.load_profile(folder, "ishowspeed")
    assert saved["facecam"] == pytest.approx(box)
    assert saved["other_facecams"][0] == pytest.approx(old)
    assert not saved["proposed_facecam"]
