# =============================================================
# Offline tests for the layout maths (src/video/clip_layout.py):
# the whole stream picture is always shown with its shape kept,
# the facecam is enlarged but never cropped, text stays off the
# pictures, and the FFmpeg filter text for one or more layouts.
# =============================================================

import pytest

from src.clips.demo import demo_config
from src.clips.settings import LayoutSettings, load_clip_settings
from src.video import clip_layout
from src.video.clip_layout import (
    aspect_error,
    build_video_filter,
    facecam_panel,
    fit_inside,
    main_picture,
    plan_fit,
    plan_for_mode,
    plan_split,
    shows_whole_frame,
    text_covering_pictures,
    text_positions,
)

# Jason's cut-out webcam on the right edge of a 1920x1080 stream (pixels).
JASON_CAMERA = {"x": 1678, "y": 426, "width": 242, "height": 316}
# A bordered webcam in the top-left corner (Adin Ross style).
CORNER_CAMERA = {"x": 0, "y": 0, "width": 588, "height": 312}


def test_auto_is_the_default_layout():
    """A channel that says nothing about layout gets automatic per-clip layouts (the demo shows the whole picture)."""
    assert load_clip_settings({"type": "clips"}).layout.mode == "auto"
    assert load_clip_settings(demo_config()).layout.mode == "fit"


@pytest.mark.parametrize("mode", ["auto", "split", "fit", "full", "face_crop"])
def test_layout_mode_parses_and_bad_names_are_refused(mode):
    """The five layout names load from YAML; old cropping names are refused."""
    config = demo_config()
    config["layout"] = {"mode": mode}
    assert load_clip_settings(config).layout.mode == mode
    for bad in ("zoom", "center-crop", "fit-blur"):
        config["layout"] = {"mode": bad}
        with pytest.raises(ValueError):
            load_clip_settings(config)


def test_fit_inside_keeps_the_shape_and_never_crops():
    """A 16:9 stream becomes 1080x608 (607.5 rounded to the nearest even number)."""
    assert fit_inside(1920, 1080, 1080, 1920) == (1080, 608)
    assert fit_inside(1280, 720, 1080, 1920) == (1080, 608)
    # A 16:10 picture keeps 16:10.
    assert fit_inside(1920, 1200, 1080, 1920) == (1080, 676)
    # A small webcam is limited by the space's height and by the zoom limit.
    assert fit_inside(300, 250, 1080, 500, max_zoom=4) == (600, 500)
    assert fit_inside(100, 100, 1080, 1080, max_zoom=2) == (200, 200)


def test_fit_shows_the_whole_frame_1080_wide():
    """fit: the complete 1920x1080 frame at 1080x608, centred a little above the middle."""
    plan = plan_fit(1920, 1080, 0.45)
    picture = main_picture(plan)
    assert (picture["width"], picture["height"], picture["left"]) == (1080, 608, 0)
    assert picture["top"] == 560
    assert picture["crop"] == {"x": 0, "y": 0, "width": 1920, "height": 1080}
    assert shows_whole_frame(plan, 1920, 1080)
    assert aspect_error(picture) < 0.001
    assert not picture["enlarged"]


def test_full_draws_the_same_picture_as_fit():
    """full (gameplay without a webcam) is the same picture as fit; only the name differs."""
    fit = plan_fit(1920, 1080, 0.45)
    full = plan_for_mode("full", 1920, 1080, LayoutSettings())
    assert full["mode"] == "full" and full["panels"] == fit["panels"]


@pytest.mark.parametrize("camera", [JASON_CAMERA, CORNER_CAMERA])
def test_split_shows_the_whole_gameplay_and_the_whole_facecam(camera):
    """split: facecam on top (uncropped, enlarged), the complete stream below at 1080x608."""
    settings = LayoutSettings()
    plan = plan_split(1920, 1080, camera, settings)
    face = facecam_panel(plan)
    gameplay = main_picture(plan)
    # The facecam panel uses exactly the webcam box: nothing of it is cut.
    assert face["crop"] == camera
    assert aspect_error(face) < 0.01
    assert face["top"] < gameplay["top"]
    assert face["zoom"] > 1.0
    # The gameplay is the whole frame, shape kept.
    assert (gameplay["width"], gameplay["height"]) == (1080, 608)
    assert shows_whole_frame(plan, 1920, 1080)
    # The band for text sits between them and the gameplay ends above the apps' buttons.
    assert gameplay["top"] - (face["top"] + face["height"]) == settings.split_text_band
    assert gameplay["top"] + gameplay["height"] <= settings.split_bottom_limit
    assert face["top"] >= settings.split_top_margin


def test_split_facecam_zoom_is_limited():
    """A tiny webcam is not blown up beyond max_facecam_zoom."""
    plan = plan_split(1920, 1080, {"x": 100, "y": 100, "width": 60, "height": 50}, LayoutSettings(max_facecam_zoom=3))
    assert facecam_panel(plan)["zoom"] <= 3.0


def test_split_box_sticking_out_is_moved_inside_the_picture():
    """A webcam box reaching past the frame edge is trimmed to the picture (even numbers)."""
    plan = plan_split(1920, 1080, {"x": 1800, "y": 900, "width": 300, "height": 300}, LayoutSettings())
    crop = facecam_panel(plan)["crop"]
    assert crop["x"] + crop["width"] <= 1920 and crop["y"] + crop["height"] <= 1080
    for value in crop.values():
        assert value % 2 == 0


def test_split_without_a_facecam_becomes_fit_with_a_note():
    """Asking for split without a webcam box shows the whole picture and says why."""
    plan = plan_for_mode("split", 1920, 1080, LayoutSettings(), None)
    assert plan["mode"] == "fit" and "facecam" in plan["note"]


def test_face_crop_is_the_only_layout_that_cuts_the_sides():
    """face_crop (opt-in) uses a tall slice, so it does not show the whole frame."""
    plan = plan_for_mode("face_crop", 1920, 1080, LayoutSettings(), focus_x=0.8)
    picture = main_picture(plan)
    assert picture["width"] == 1080 and picture["height"] == 1920
    assert not shows_whole_frame(plan, 1920, 1080)
    assert picture["crop"]["x"] + picture["crop"]["width"] <= 1920


def test_split_text_sits_in_the_band_and_never_covers_a_picture():
    """In split the hook sits under the face and the captions just above the gameplay."""
    plan = plan_split(1920, 1080, JASON_CAMERA, LayoutSettings())
    positions = text_positions(plan)
    face = facecam_panel(plan)
    gameplay = main_picture(plan)
    assert face["top"] + face["height"] < positions["hook_y"] < positions["caption_y"] < gameplay["top"]
    assert text_covering_pictures(plan, positions) == []


def test_fit_text_frames_the_picture_instead_of_covering_it():
    """In fit the hook is above the picture and the captions below it, inside the safe area."""
    plan = plan_fit(1920, 1080, 0.45)
    positions = text_positions(plan)
    picture = main_picture(plan)
    assert positions["hook_y"] < picture["top"] and positions["caption_y"] > picture["top"] + picture["height"]
    for y in positions.values():
        assert clip_layout.TEXT_TOP_LIMIT <= y <= clip_layout.TEXT_BOTTOM_LIMIT < 1920 * 0.8
    assert text_covering_pictures(plan, positions) == []


def test_text_covering_a_picture_is_reported():
    """Captions placed in the middle of the gameplay are reported as a problem."""
    plan = plan_fit(1920, 1080, 0.45)
    problems = text_covering_pictures(plan, {"hook_y": 400, "caption_y": 860})
    assert problems == ["captions cover the picture"]


def test_fit_filter_text_is_exact():
    """One fit layout: background blur copy plus the whole picture overlaid, no sharpening."""
    text = build_video_filter(plan_fit(1920, 1080, 0.45), 60, blur=20, darken=0.12)
    assert text == (
        "[0:v]fps=60[in0];[in0]split=2[abg][a0];"
        "[abg]scale=270:480:force_original_aspect_ratio=increase:flags=lanczos,crop=270:480,"
        "boxblur=20:2,eq=brightness=-0.12,scale=1080:1920:flags=lanczos,setsar=1[aback];"
        "[a0]crop=1920:1080:0:0,scale=1080:608:flags=lanczos+accurate_rnd+full_chroma_int,setsar=1[ap0];"
        "[aback][ap0]overlay=0:560[al0];[al0]format=rgb24[out]")


def test_split_filter_enlarges_and_sharpens_only_the_facecam():
    """The enlarged webcam gets clean-up + sharpening; the shrunk gameplay does not."""
    plan = plan_split(1920, 1080, JASON_CAMERA, LayoutSettings())
    text = build_video_filter(plan, 60)
    face_steps = clip_layout.panel_steps(facecam_panel(plan))
    game_steps = clip_layout.panel_steps(main_picture(plan))
    assert face_steps.startswith("crop=242:316:1678:426,") and "unsharp" in face_steps
    assert "unsharp" not in game_steps and "scale=1080:608" in game_steps
    assert "split=3" in text and text.endswith("format=rgb24[out]")


def test_hiding_the_small_facecam_adds_a_blurred_patch():
    """hide_facecam_in_gameplay blurs the webcam's spot inside the gameplay picture."""
    plan = plan_split(1920, 1080, JASON_CAMERA, LayoutSettings(hide_facecam_in_gameplay=True))
    assert plan["hide_facecam"] and plan["patch"]["x"] + plan["patch"]["width"] <= 1080
    assert "gblur=sigma=" in build_video_filter(plan, 30)
    kept = LayoutSettings(hide_facecam_in_gameplay=False)
    assert "gblur" not in build_video_filter(plan_split(1920, 1080, JASON_CAMERA, kept), 30)


def test_a_clip_that_switches_layout_draws_both_and_switches_by_time():
    """split then full: both layouts are drawn, the second shown only during its time range."""
    split = plan_split(1920, 1080, JASON_CAMERA, LayoutSettings())
    full = plan_for_mode("full", 1920, 1080, LayoutSettings())
    layout = {"segments": [{"start": 0.0, "end": 10.0, "plan": split},
                           {"start": 10.0, "end": 20.0, "plan": full},
                           {"start": 20.0, "end": 30.0, "plan": split}]}
    text = build_video_filter(layout, 30)
    assert text.startswith("[0:v]fps=30,split=2[in0][in1];")
    assert "enable='between(t,10.000,20.000)'" in text
    assert clip_layout.plan_at(layout, 15)["mode"] == "full"
    assert clip_layout.plan_at(layout, 25)["mode"] == "split"


def test_fit_and_full_parts_share_one_drawing():
    """fit and full look the same, so a clip using both draws the picture only once."""
    fit = plan_fit(1920, 1080, 0.45)
    full = plan_for_mode("full", 1920, 1080, LayoutSettings())
    layout = {"segments": [{"start": 0.0, "end": 5.0, "plan": fit}, {"start": 5.0, "end": 9.0, "plan": full}]}
    assert len(clip_layout.distinct_plans(layout)) == 1
    assert "split=2[in0][in1]" not in build_video_filter(layout, 30)
