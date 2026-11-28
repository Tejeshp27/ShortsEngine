# =============================================================
# Tests for the layout system that never crops the stream:
#   - src/clips/facecam.py      webcam box, per-part labels, smoothing,
#                               per-streamer profiles
#   - src/clips/layout_check.py after-render checks + contact sheet
# Pure logic tests use made-up face boxes and pictures; the two
# render tests use FFmpeg's built-in test picture (no real footage).
# =============================================================

import shutil
import subprocess
from unittest.mock import Mock

import numpy as np
import pytest

from src.clips import facecam, layout_check
from src.clips.demo import demo_config
from src.clips.settings import LayoutSettings, load_clip_settings
from src.video import clip_render
from src.video.clip_layout import (
    facecam_panel,
    main_picture,
    make_panel,
    plan_fit,
    plan_for_mode,
    plan_split,
    single_layout,
    text_positions,
)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def webcam_face(x=0.88, y=0.45, w=0.05, h=0.09):
    """A small webcam-sized face box (fractions of the frame)."""
    return {"x": x, "y": y, "w": w, "h": h, "score": 0.9}


def sample(time_seconds, faces, gray=None):
    """One analysis sample as facecam.read_samples() makes it."""
    if gray is None:
        gray = np.full((540, 960), 40, dtype=np.uint8)
    return {"time": time_seconds, "faces": faces, "gray": gray}


def steady_samples(face, count=6):
    """Samples 2 s apart that all show the same webcam face."""
    samples = []
    for number in range(count):
        samples.append(sample(number * 2.0, [face]))
    return samples


def layout_settings(tmp_path, **framing):
    """Channel settings with automatic layouts and profiles saved in a temporary folder."""
    config = demo_config()
    config["layout"] = {"mode": "auto"}
    config["framing"] = dict({"enabled": True, "profiles_directory": str(tmp_path / "streamers")}, **framing)
    return load_clip_settings(config)


# ---------------------------------------------------------------------------
# Finding the webcam box
# ---------------------------------------------------------------------------

def test_padding_grows_the_box_and_stays_inside_the_picture():
    """pad_box adds room on every side but never goes past 0..1."""
    padded = facecam.pad_box({"left": 0.5, "top": 0.5, "right": 0.7, "bottom": 0.7}, 0.1)
    assert padded == pytest.approx({"left": 0.48, "top": 0.48, "right": 0.72, "bottom": 0.72})
    edge = facecam.pad_box({"left": 0.9, "top": 0.0, "right": 1.0, "bottom": 0.2}, 0.5)
    assert edge["right"] == 1.0 and edge["top"] == 0.0


def test_borderless_webcam_box_covers_the_head_in_every_frame():
    """Regression (Jason's cut-out cam): the box is the head and shoulders across all frames, so a moving head is never cut."""
    samples = []
    for number in range(10):
        # The streamer leans left and right a little.
        samples.append(sample(number * 2.0, [webcam_face(x=0.87 + 0.004 * (number % 3))]))
    detection = facecam.detect_facecam_box(samples, 0.2, 0.06)
    assert detection["found_by"] == "head"
    box = detection["box"]
    for one in samples:
        head = facecam.framing.head_box(one["faces"][0])
        assert box["left"] <= head["left"] and box["top"] <= head["top"]
        assert box["right"] >= min(1.0, head["right"]) and box["bottom"] >= head["bottom"]


def test_bordered_webcam_uses_its_frame():
    """A webcam drawn as a bright rectangle on a dark game is found by its border."""
    gray = np.full((540, 960), 30, dtype=np.uint8)
    gray[20:200, 20:320] = 160
    face = {"x": 120 / 960, "y": 60 / 540, "w": 60 / 960, "h": 70 / 540, "score": 0.9}
    samples = []
    for number in range(8):
        samples.append(sample(number * 2.0, [face], gray))
    detection = facecam.detect_facecam_box(samples, 0.2, 0.0)
    assert detection["found_by"] == "border"
    assert detection["box"]["left"] == pytest.approx(20 / 960, abs=0.01)
    assert detection["box"]["right"] == pytest.approx(320 / 960, abs=0.01)


def test_big_faces_are_not_a_webcam():
    """A camera-only shot (a face taller than full_camera_face_height) gives no webcam box."""
    samples = []
    for number in range(8):
        samples.append(sample(number * 2.0, [{"x": 0.4, "y": 0.2, "w": 0.15, "h": 0.3, "score": 0.9}]))
    assert facecam.detect_facecam_box(samples, 0.2, 0.06) is None


def test_moving_game_faces_are_not_a_webcam():
    """Faces that appear in different places (game characters) give no webcam box."""
    samples = []
    for number in range(8):
        samples.append(sample(number * 2.0, [webcam_face(x=0.1 * number, y=0.3)]))
    assert facecam.detect_facecam_box(samples, 0.2, 0.06) is None


# ---------------------------------------------------------------------------
# Labelling and smoothing
# ---------------------------------------------------------------------------

def test_each_sample_is_labelled_split_fit_or_full():
    """Face in the box = split; big face = fit (camera only); nothing = full (gameplay only)."""
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    face = webcam_face()
    assert facecam.label_sample(sample(0, [face]), box, face, None, 0.2) == "split"
    big = {"x": 0.3, "y": 0.2, "w": 0.15, "h": 0.3, "score": 0.9}
    assert facecam.label_sample(sample(0, [big]), box, face, None, 0.2) == "fit"
    assert facecam.label_sample(sample(0, []), box, face, None, 0.2) == "full"
    assert facecam.label_sample(sample(0, [face]), None, None, None, 0.2) == "full"


def test_webcam_without_a_detected_face_still_counts_when_it_looks_the_same():
    """The streamer looked away (no face found) but the webcam region looks as usual: still split."""
    rng = np.random.default_rng(3)
    gray = rng.integers(0, 255, (540, 960)).astype(np.uint8)
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    reference = facecam.region_picture(gray, box)
    assert facecam.label_sample(sample(0, [], gray), box, webcam_face(), reference, 0.2) == "split"
    other = rng.integers(0, 255, (540, 960)).astype(np.uint8)
    assert facecam.label_sample(sample(0, [], other), box, webcam_face(), reference, 0.2) == "full"


def test_single_missed_frames_do_not_switch_the_layout():
    """One 'full' sample in a run of 'split' is a detection miss, not a scene change."""
    assert facecam.majority_filter(["split", "full", "split"]) == ["split", "split", "split"]
    times = [1, 3, 5, 7, 9, 11, 13, 15]
    labels = ["split", "split", "full", "split", "split", "split", "split", "split"]
    segments = facecam.smooth_segments(times, labels, 16.0, 4.0)
    assert segments == [{"start": 0.0, "end": 16.0, "label": "split"}]


def test_a_real_scene_change_switches_once():
    """Webcam hidden for the second half: one switch, at the halfway point between samples."""
    times = [1, 3, 5, 7, 9, 11, 13, 15, 17, 19]
    labels = ["split"] * 5 + ["full"] * 5
    segments = facecam.smooth_segments(times, labels, 20.0, 4.0)
    assert [segment["label"] for segment in segments] == ["split", "full"]
    assert segments[0]["end"] == segments[1]["start"] == 10.0
    assert segments[0]["start"] == 0.0 and segments[-1]["end"] == 20.0


def test_short_switches_are_merged_so_the_video_does_not_flicker():
    """A 4-second 'full' moment inside split is shorter than min_segment_seconds (6) and disappears."""
    times = [1, 3, 5, 7, 9, 11, 13, 15, 17]
    labels = ["split"] * 4 + ["full"] * 2 + ["split"] * 3
    segments = facecam.smooth_segments(times, labels, 18.0, 6.0)
    assert segments == [{"start": 0.0, "end": 18.0, "label": "split"}]


def test_fit_and_full_samples_form_one_whole_picture_range():
    """Camera-only and gameplay-only samples look the same on screen; the range takes the common name."""
    segments = facecam.smooth_segments([1, 3, 5, 7], ["fit", "full", "fit", "fit"], 8.0, 4.0)
    assert segments == [{"start": 0.0, "end": 8.0, "label": "fit"}]


# ---------------------------------------------------------------------------
# Per-streamer profiles
# ---------------------------------------------------------------------------

def test_profile_round_trip_keeps_values_and_comments(tmp_path):
    """A saved profile reads back the same and has a comment on every setting."""
    box = {"left": 0.8743, "top": 0.3942, "right": 1.0, "bottom": 0.6873}
    profile = {"username": "jasontheween", "default_layout": "split", "facecam": box, "found_by": "head",
               "approved": False, "detected_from": "clip.mp4", "detected_at": "2026-11-27", "source_size": "1920x1080"}
    path = facecam.save_profile(tmp_path, profile)
    text = path.read_text()
    for line in text.splitlines():
        if line.strip() and not line.startswith("#") and not line.startswith("  "):
            assert "#" in line or line.endswith(":")
    loaded = facecam.load_profile(tmp_path, "JasonTheWeen")
    assert loaded["facecam"] == pytest.approx(box, abs=0.0001)
    assert not loaded["approved"] and loaded["found_by"] == "head"
    facecam.approve_profile(tmp_path, "jasontheween")
    assert facecam.load_profile(tmp_path, "jasontheween")["approved"]


def test_impossible_profile_values_are_refused(tmp_path):
    """A box outside the picture or an unknown layout stops with a clear message."""
    (tmp_path / "bad.yaml").write_text("username: bad\nfacecam: {x: 0.9, y: 0, width: 0.3, height: 0.2}\n")
    with pytest.raises(ValueError, match="inside the picture"):
        facecam.load_profile(tmp_path, "bad")
    (tmp_path / "odd.yaml").write_text("username: odd\ndefault_layout: center-crop\n")
    with pytest.raises(ValueError, match="default_layout"):
        facecam.load_profile(tmp_path, "odd")
    with pytest.raises(ValueError, match="layout-preview"):
        facecam.approve_profile(tmp_path, "missing")


def test_first_detection_saves_an_unapproved_profile_and_asks_for_review(tmp_path):
    """No profile yet: the detected box is used, saved with approved: false, and the clip needs review."""
    settings = layout_settings(tmp_path)
    samples = steady_samples(webcam_face())
    choice = facecam.choose_box(samples, None, settings, "clip.mp4", 1920, 1080, "jasontheween")
    saved = facecam.load_profile(settings.framing.profiles_directory, "jasontheween")
    assert choice["box"] is not None and saved["facecam"] == pytest.approx(choice["box"], abs=0.0001)
    assert not saved["approved"] and "not approved" in choice["needs_review"][0]


def test_approved_matching_profile_is_reused_without_review(tmp_path):
    """An approved box with the face inside it is used as saved, and nothing needs review."""
    settings = layout_settings(tmp_path)
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    facecam.save_profile(settings.framing.profiles_directory,
                         {"username": "kai", "facecam": box, "approved": True, "found_by": "border"})
    profile = facecam.load_profile(settings.framing.profiles_directory, "kai")
    choice = facecam.choose_box(steady_samples(webcam_face()), profile, settings, "clip.mp4", 1920, 1080, "kai")
    assert choice["box"] == pytest.approx(box) and choice["needs_review"] == []


def test_irl_clip_does_not_use_the_saved_webcam_box(tmp_path):
    """An IRL clip (big moving faces, a crowd face passing the box area) gets no facecam panel."""
    settings = layout_settings(tmp_path)
    box = {"left": 0.8, "top": 0.3, "right": 1.0, "bottom": 0.7}
    facecam.save_profile(settings.framing.profiles_directory,
                         {"username": "jasontheween", "facecam": box, "approved": True, "found_by": "head"})
    profile = facecam.load_profile(settings.framing.profiles_directory, "jasontheween")
    samples = []
    for number in range(8):
        faces = [{"x": 0.1 * number, "y": 0.2, "w": 0.12, "h": 0.25, "score": 0.9}]
        if number == 3:
            faces.append(webcam_face())   # a passer-by inside the saved box once
        samples.append(sample(number * 2.0, faces))
    choice = facecam.choose_box(samples, profile, settings, "irl.mp4", 1920, 1080, "jasontheween")
    assert choice["box"] is None and choice["needs_review"] == []
    assert facecam.load_profile(settings.framing.profiles_directory, "jasontheween")["approved"]


def test_moved_webcam_is_detected_again_and_the_old_box_kept(tmp_path):
    """Regression (Jason moved his camera): no face in the saved box → re-detect, keep the old box, ask for review."""
    settings = layout_settings(tmp_path)
    old = {"left": 0.777, "top": 0.56, "right": 1.0, "bottom": 0.825}
    facecam.save_profile(settings.framing.profiles_directory,
                         {"username": "jasontheween", "facecam": old, "approved": True, "found_by": "hand"})
    profile = facecam.load_profile(settings.framing.profiles_directory, "jasontheween")
    moved = webcam_face(x=0.9, y=0.2)
    samples = steady_samples(moved)
    choice = facecam.choose_box(samples, profile, settings, "clip.mp4", 1920, 1080, "jasontheween")
    assert facecam.face_inside(moved, choice["box"])
    saved = facecam.load_profile(settings.framing.profiles_directory, "jasontheween")
    assert not saved["approved"] and saved["previous_facecam"]["x"] == pytest.approx(0.777)
    assert "detected again" in choice["needs_review"][0]


def test_fixed_modes_beat_detection(tmp_path):
    """The channel's fixed mode wins; then a streamer's non-split default (e.g. an IRL streamer = fit)."""
    settings = layout_settings(tmp_path)
    assert facecam.fixed_mode(settings, None) is None
    assert facecam.fixed_mode(settings, {"default_layout": "fit"}) == "fit"
    config = demo_config()
    config["layout"] = {"mode": "full"}
    assert facecam.fixed_mode(load_clip_settings(config), {"default_layout": "split"}) == "full"


def test_plan_clip_layout_switches_when_the_webcam_disappears(tmp_path, monkeypatch):
    """Webcam for 10 s, then gameplay only: split then full, with the facecam box only in the split part."""
    settings = layout_settings(tmp_path)
    samples = []
    for number in range(10):
        faces = []
        if number < 5:
            faces = [webcam_face()]
        samples.append(sample(number * 2.0 + 1.0, faces))
    monkeypatch.setattr(facecam, "read_samples", Mock(return_value=samples))
    result = facecam.plan_clip_layout("clip.mp4", 0.0, 20.0, 1920, 1080, "kai", settings)
    modes = [segment["plan"]["mode"] for segment in result["segments"]]
    assert modes == ["split", "full"]
    assert result["segments"][0]["end"] == 10.0 and result["mode"] == "split+full"
    assert facecam_panel(result["segments"][0]["plan"]) is not None


# ---------------------------------------------------------------------------
# After-render checks (pure logic)
# ---------------------------------------------------------------------------

def textured_frame(width=1920, height=1080, seed=5):
    """A source frame with a clear pattern (so crops and stretches are visible)."""
    import cv2

    small = np.random.default_rng(seed).integers(0, 255, (18, 32, 3)).astype(np.uint8)
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC)


def draw_into_output(source, panel, part=None):
    """Make a 1080x1920 output frame with `part` of the source drawn where the panel says."""
    import cv2

    output = np.zeros((1920, 1080, 3), dtype=np.uint8)
    picture = source if part is None else part
    output[panel["top"]:panel["top"] + panel["height"], panel["left"]:panel["left"] + panel["width"]] = cv2.resize(
        picture, (panel["width"], panel["height"]), interpolation=cv2.INTER_AREA)
    return output


def test_picture_match_passes_the_whole_frame_and_fails_a_crop():
    """Regression (the payoff zoom cut faces at the sides): a 10% zoom-in is caught by the pixel check."""
    source = textured_frame()
    plan = plan_fit(1920, 1080, 0.45)
    panel = main_picture(plan)
    whole = layout_check.picture_match(draw_into_output(source, panel), plan, source)
    assert whole["passed"] and whole["match"] > 0.95
    cropped = source[54:1026, 96:1824]          # 5% cut from every side, then shown full size
    result = layout_check.picture_match(draw_into_output(source, panel, cropped), plan, source)
    assert not result["passed"]


def test_plan_checks_catch_a_stretched_or_partial_picture():
    """A panel that squashes the picture, or uses only part of the frame, fails the plan checks."""
    plan = plan_fit(1920, 1080, 0.45)
    good = layout_check.plan_problems(single_layout(plan, 10), 1920, 1080, text_positions)
    for check in good:
        assert check["passed"], check["detail"]
    squashed = dict(plan)
    squashed["panels"] = [make_panel("picture", {"x": 0, "y": 0, "width": 1920, "height": 1080}, 0, 560, 1080, 900)]
    assert "shape_kept" in failed_names(layout_check.plan_problems(single_layout(squashed, 10), 1920, 1080,
                                                                   text_positions))
    partial = dict(plan)
    partial["panels"] = [make_panel("picture", {"x": 200, "y": 0, "width": 1520, "height": 1080}, 0, 560, 1080, 608)]
    assert "whole_picture" in failed_names(layout_check.plan_problems(single_layout(partial, 10), 1920, 1080,
                                                                      text_positions))


def failed_names(checks):
    """The names of the checks that failed."""
    names = []
    for check in checks:
        if not check["passed"]:
            names.append(check["name"])
    return names


def test_face_check_reports_a_cut_face(monkeypatch):
    """A face touching the facecam panel's edge is reported as cut off; one inside passes."""
    plan = plan_split(1920, 1080, {"x": 1600, "y": 400, "width": 320, "height": 300}, LayoutSettings())
    panel = facecam_panel(plan)
    found = [[{"x": 10, "y": 10, "w": 30, "h": 30}], [{"x": 0, "y": 40, "w": 120, "h": 140}]]
    monkeypatch.setattr(layout_check, "faces_in_picture", Mock(side_effect=found))
    result = layout_check.face_check(np.zeros((1920, 1080, 3), np.uint8), plan, textured_frame(), object())
    assert result["checked"] and not result["passed"] and "cut off" in result["detail"]
    found = [[{"x": 10, "y": 10, "w": 30, "h": 30}], [{"x": 100, "y": 60, "w": 120, "h": 140}]]
    monkeypatch.setattr(layout_check, "faces_in_picture", Mock(side_effect=found))
    assert layout_check.face_check(np.zeros((1920, 1080, 3), np.uint8), plan, textured_frame(), object())["passed"]
    assert panel["width"] > 120


def test_no_face_in_the_source_webcam_is_not_a_failure(monkeypatch):
    """If the streamer is out of frame in the source too, the face check is skipped for that moment."""
    plan = plan_split(1920, 1080, {"x": 1600, "y": 400, "width": 320, "height": 300}, LayoutSettings())
    monkeypatch.setattr(layout_check, "faces_in_picture", Mock(return_value=[]))
    result = layout_check.face_check(np.zeros((1920, 1080, 3), np.uint8), plan, textured_frame(), object())
    assert not result["checked"] and result["passed"]


# ---------------------------------------------------------------------------
# After-render checks on real FFmpeg renders (built-in test picture)
# ---------------------------------------------------------------------------

def make_source(path, seconds=4):
    """Write a short 1920x1080 test video with a moving pattern."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size=1920x1080:rate=30:duration={seconds}", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)


@pytest.mark.skipif(not HAS_FFMPEG, reason="FFmpeg is not installed")
def test_rendered_fit_clip_passes_and_gets_a_contact_sheet(tmp_path, monkeypatch):
    """Render a real fit clip; the check passes and the contact sheet is saved next to it."""
    monkeypatch.setattr(clip_render, "credit_icon", Mock(return_value=None))
    source = tmp_path / "source.mp4"
    make_source(source)
    settings = load_clip_settings(demo_config())
    layout = single_layout(plan_for_mode("full", 1920, 1080, settings.layout), 3.0)
    output = tmp_path / "out.mp4"
    clip_render.render_clip_video(str(source), 0.5, 3.5, [], "A test", "kick.com/test", settings, str(output),
                                  layout=layout)
    caption_height, hook_height = clip_render.text_heights(settings)

    def positions(plan):
        """The renderer's own text positions."""
        return clip_render.positions_for(plan, settings, caption_height, hook_height)

    sheet = tmp_path / "out.layout.png"
    report = layout_check.check_layout(str(output), str(source), 0.5, layout, 1920, 1080, 3.0, positions, str(sheet))
    assert report["passed"], report["problems"]
    assert sheet.is_file() and len(report["frames"]) == 3


@pytest.mark.skipif(not HAS_FFMPEG, reason="FFmpeg is not installed")
def test_a_cropped_render_is_marked_for_review(tmp_path):
    """Regression for the reframing bug: an output that cut the sides of the stream fails the check."""
    source = tmp_path / "source.mp4"
    make_source(source)
    output = tmp_path / "cropped.mp4"
    # What the old center-crop/zoom did: cut the sides, then fill the panel.
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-vf",
                    "crop=1600:900:160:90,scale=1080:608,pad=1080:1920:0:560", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(output)], check=True)
    layout = single_layout(plan_fit(1920, 1080, 0.45), 3.0)
    report = layout_check.check_layout(str(output), str(source), 0.0, layout, 1920, 1080, 3.0, text_positions)
    assert not report["passed"]
    assert "cropped frame" in " ".join(report["problems"])
