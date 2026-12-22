# =============================================================
# Phase 1 of docs/CLIP_MASTER_PLAN.md: the pure geometry engine.
#
# For every source shape (16:9, 4:3, ultrawide 21:9, vertical 9:16) and
# a facecam in each of the four corners, these tests prove:
#   - the gameplay/picture panel maps to the FULL source frame,
#   - the facecam crop holds the face plus 15% padding,
#   - no panel leaves the 1080x1920 screen and no shape is stretched,
#   - and verify_plan() refuses a plan that breaks a rule.
# No video or FFmpeg is involved: plain numbers in, rectangles out.
# =============================================================

import pytest

from src.clips.settings import LayoutSettings
from src.video.clip_layout import (
    FACE_PADDING,
    FIT,
    FIT_BOTTOM_LIMIT,
    FIT_TOP_LIMIT,
    GAMEPLAY_FOCUS,
    OUTPUT_HEIGHT,
    OUTPUT_WIDTH,
    SPLIT,
    LayoutError,
    aspect_error,
    facecam_panel,
    gameplay_crop,
    main_picture,
    padded_face,
    plan_for_mode,
    plan_split,
    shows_whole_frame,
    text_covering_pictures,
    text_positions,
    verify_plan,
)

# Source shapes from the plan's phase table (width, height).
SOURCE_SHAPES = {
    "16:9": (1920, 1080),
    "4:3": (1440, 1080),
    "ultrawide": (2560, 1080),
    "vertical": (1080, 1920),
}
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def corner_webcam(source_width, source_height, corner):
    """
    Make a typical webcam box (about 15% wide) in one corner, and the face inside it.

    Args:
        source_width (int): Stream width.
        source_height (int): Stream height.
        corner (str): One of CORNERS.

    Returns:
        tuple: (webcam box, face box), both {"x", "y", "width", "height"} pixels.
    """
    width = int(source_width * 0.15)
    height = int(width * 0.9)
    x = 0
    y = 0
    if "right" in corner:
        x = source_width - width
    if "bottom" in corner:
        y = source_height - height
    face = {"x": x + width * 0.3, "y": y + height * 0.2, "width": width * 0.4, "height": height * 0.45}
    return {"x": x, "y": y, "width": width, "height": height}, face


def contains(outer, inner, slack=2):
    """True when box `inner` lies inside box `outer` (both x/y/width/height), give or take `slack` pixels."""
    return (outer["x"] <= inner["x"] + slack and outer["y"] <= inner["y"] + slack
            and outer["x"] + outer["width"] >= inner["x"] + inner["width"] - slack
            and outer["y"] + outer["height"] >= inner["y"] + inner["height"] - slack)


@pytest.mark.parametrize("shape", list(SOURCE_SHAPES))
@pytest.mark.parametrize("corner", CORNERS)
def test_every_shape_and_corner_keeps_the_whole_frame_and_the_face(shape, corner):
    """split (or its fit fallback) always shows the full frame; the facecam crop holds the face + 15%."""
    source_width, source_height = SOURCE_SHAPES[shape]
    webcam, face = corner_webcam(source_width, source_height, corner)
    plan = plan_for_mode(SPLIT, source_width, source_height, LayoutSettings(), webcam, face=face)
    assert shows_whole_frame(plan, source_width, source_height)
    assert main_picture(plan)["crop"] == {"x": 0, "y": 0, "width": source_width, "height": source_height}
    for panel in plan["panels"]:
        assert panel["left"] >= 0 and panel["top"] >= 0
        assert panel["left"] + panel["width"] <= OUTPUT_WIDTH
        assert panel["top"] + panel["height"] <= OUTPUT_HEIGHT
        assert aspect_error(panel) < 0.01
    if shape == "vertical":
        # A phone-shaped stream leaves no room for a facecam panel: the whole picture is shown.
        assert plan["mode"] == FIT and "too tall" in plan["note"]   # the "whole picture" note
        return
    assert plan["mode"] == SPLIT
    camera = facecam_panel(plan)
    assert contains(camera["crop"], padded_face(face, source_width, source_height))
    # Text never covers the facecam or the gameplay.
    assert text_covering_pictures(plan, text_positions(plan)) == []


def test_split_maths_worked_example():
    """The worked example in plan_split()'s docstring: 1920x1080 stream, 280x260 webcam."""
    plan = plan_split(1920, 1080, {"x": 1640, "y": 0, "width": 280, "height": 260}, LayoutSettings())
    camera = facecam_panel(plan)
    game = main_picture(plan)
    assert (game["width"], game["height"]) == (1080, 608)
    assert (camera["width"], camera["height"]) == (476, 442)
    assert camera["top"] == 120 and game["top"] == 120 + 442 + 330
    assert game["top"] + game["height"] == 1500    # gameplay ends above the apps' caption area


def test_the_facecam_crop_grows_to_hold_a_face_near_its_edge():
    """A saved webcam box that the face pokes out of is widened, never left cutting the head."""
    webcam = {"x": 1600, "y": 0, "width": 320, "height": 300}
    face = {"x": 1580, "y": 40, "width": 90, "height": 110}   # the face leans out to the left
    plan = plan_split(1920, 1080, webcam, LayoutSettings(), face=face)
    crop = facecam_panel(plan)["crop"]
    needed = padded_face(face, 1920, 1080)
    assert crop["x"] <= needed["x"] + 2
    assert crop["x"] < webcam["x"]   # widened to the left, past the saved box
    assert needed["x"] == pytest.approx(1580 - FACE_PADDING * 90)


def test_padding_never_goes_past_the_picture_edge():
    """Padding around a face at the very edge stops at the edge."""
    padded = padded_face({"x": 0, "y": 0, "width": 100, "height": 100}, 1920, 1080)
    assert padded["x"] == 0 and padded["y"] == 0
    assert padded["width"] == pytest.approx(115) and padded["height"] == pytest.approx(115)


@pytest.mark.parametrize("shape", list(SOURCE_SHAPES))
def test_fit_shows_the_whole_frame_with_room_for_text(shape):
    """fit/full: the whole frame, centred, with the hook above and captions below inside the text limits."""
    source_width, source_height = SOURCE_SHAPES[shape]
    plan = plan_for_mode(FIT, source_width, source_height, LayoutSettings())
    picture = main_picture(plan)
    assert shows_whole_frame(plan, source_width, source_height)
    assert picture["top"] >= FIT_TOP_LIMIT and picture["top"] + picture["height"] <= FIT_BOTTOM_LIMIT
    assert picture["top"] % 2 == 0 and picture["left"] % 2 == 0
    assert text_covering_pictures(plan, text_positions(plan)) == []


def test_split_is_skipped_when_it_would_not_enlarge_the_webcam():
    """4:3 with a big webcam: the facecam panel could only show it at the gameplay's own size, so fit is used."""
    big_webcam = {"x": 0, "y": 0, "width": 440, "height": 311}       # Adin's box in a 1440x1080 frame
    settings = LayoutSettings()
    plan = plan_for_mode(SPLIT, 1440, 1080, settings, big_webcam, text_band=338)
    assert plan["mode"] == FIT and "bigger" in plan["note"]
    assert plan_for_mode(SPLIT, 1920, 1080, settings, {"x": 0, "y": 0, "width": 588, "height": 312},
                         text_band=338)["mode"] == SPLIT


def test_sixteen_by_nine_fit_is_unchanged():
    """The usual 1920x1080 stream still becomes 1080x608 at the same place."""
    picture = main_picture(plan_for_mode(FIT, 1920, 1080, LayoutSettings()))
    assert (picture["width"], picture["height"], picture["top"]) == (1080, 608, 560)


def test_focus_mode_crops_only_the_gameplay_sides():
    """The opt-in focus mode keeps the full height and the centre 75%, and the facecam stays whole."""
    webcam, face = corner_webcam(1920, 1080, "top-right")
    plan = plan_for_mode(SPLIT, 1920, 1080, LayoutSettings(), webcam, face=face, gameplay_mode=GAMEPLAY_FOCUS)
    game = main_picture(plan)
    assert game["crop"] == gameplay_crop(1920, 1080, GAMEPLAY_FOCUS, 0.75)
    assert game["crop"]["height"] == 1080 and game["crop"]["width"] == 1440
    assert game["height"] > 608   # the game is bigger on the phone
    assert plan["gameplay_mode"] == GAMEPLAY_FOCUS
    assert contains(facecam_panel(plan)["crop"], padded_face(face, 1920, 1080))


def test_blur_patch_follows_the_webcam_inside_the_gameplay():
    """The blurred patch covers the small webcam's spot in the gameplay; none when focus cuts it off."""
    webcam = {"x": 1680, "y": 400, "width": 240, "height": 300}
    plan = plan_split(1920, 1080, webcam, LayoutSettings(hide_facecam_in_gameplay=True))
    patch = plan["patch"]
    assert patch["x"] == pytest.approx(1680 * 1080 / 1920, abs=2)
    assert patch["x"] + patch["width"] <= main_picture(plan)["width"]
    focused = plan_split(1920, 1080, webcam, LayoutSettings(hide_facecam_in_gameplay=True),
                         gameplay_mode=GAMEPLAY_FOCUS)
    assert focused["patch"] is None   # the webcam's corner is outside the kept 75%
    kept = plan_split(1920, 1080, webcam, LayoutSettings(), hide_facecam=False)
    assert kept["patch"] is None


def test_verify_plan_refuses_a_cropped_picture():
    """A plan whose gameplay uses only part of the frame is refused (unless focus was opted in)."""
    plan = plan_split(1920, 1080, CORNER_WEBCAM, LayoutSettings())
    plan["panels"][1]["crop"] = {"x": 100, "y": 0, "width": 1720, "height": 1080}
    with pytest.raises(LayoutError, match="cropped"):
        verify_plan(plan, 1920, 1080)


def test_verify_plan_refuses_a_cut_face_and_an_off_screen_panel():
    """A facecam crop that misses the face, or a panel past the screen edge, is refused."""
    plan = plan_split(1920, 1080, CORNER_WEBCAM, LayoutSettings())
    face_elsewhere = {"x": 1500, "y": 800, "width": 100, "height": 120}
    with pytest.raises(LayoutError, match="face"):
        verify_plan(plan, 1920, 1080, face_elsewhere)
    plan["panels"][0]["left"] = 900
    with pytest.raises(LayoutError, match="goes past"):
        verify_plan(plan, 1920, 1080)


def test_verify_plan_refuses_a_stretched_panel():
    """A panel drawn at a different shape than its source part is refused."""
    plan = plan_split(1920, 1080, CORNER_WEBCAM, LayoutSettings())
    plan["panels"][1]["height"] = 700
    with pytest.raises(LayoutError, match="stretched"):
        verify_plan(plan, 1920, 1080)


CORNER_WEBCAM = {"x": 0, "y": 0, "width": 588, "height": 312}


# ---------------------------------------------------------------------------
# Facecam-only punch-in zoom (Phase 6): the gameplay is never zoomed and
# the face always stays whole.
# ---------------------------------------------------------------------------

def test_zoom_view_keeps_the_padded_face_inside():
    """The visible part is centred on the face and always holds it with padding."""
    from src.video.clip_render import zoom_view
    face = {"left": 10, "top": 100, "right": 110, "bottom": 220}   # a face near the left edge
    left, top, width, height = zoom_view(500, 500, 1.12, face)
    assert left <= 10 - 0.15 * 100 + 1e-6 or left == 0
    assert left + width >= 110 and top <= 100 and top + height >= 220
    assert width == pytest.approx(500 / 1.12)


def test_zoom_view_zooms_less_for_a_big_face():
    """A face filling most of the panel lowers the zoom instead of being cut."""
    from src.video.clip_render import zoom_view
    face = {"left": 40, "top": 40, "right": 460, "bottom": 460}
    left, top, width, height = zoom_view(500, 500, 1.12, face)
    assert width == pytest.approx(500) and left == 0   # no room to zoom at all: zoom stays 1.0


def test_facecam_zoom_changes_only_the_facecam_panel():
    """In split, the push-in touches the facecam panel; the gameplay and background stay identical."""
    from PIL import Image

    from src.clips.production import punch_settings
    from src.clips.settings import EffectSettings
    from src.video import clip_render

    webcam, face = corner_webcam(1920, 1080, "top-right")
    plan = plan_split(1920, 1080, webcam, LayoutSettings(), face=face)
    punch = punch_settings(5.0, 0.0, [(0.0, 12.0)], 12.0, EffectSettings(facecam_zoom=1.12))
    frame = Image.new("RGB", (1080, 1920), (10, 10, 10))
    camera = facecam_panel(plan)
    # A striped facecam panel, so a zoom visibly changes it.
    for x in range(camera["left"], camera["left"] + camera["width"], 20):
        frame.paste((250, 250, 250), (x, camera["top"], x + 10, camera["top"] + camera["height"]))
    game = main_picture(plan)
    frame.paste((0, 200, 0), (game["left"], game["top"], game["left"] + game["width"], game["top"] + game["height"]))
    before = frame.copy()
    clip_render.punch_in(frame, punch, 4.0, plan)
    assert frame.tobytes() == before.tobytes()     # nothing before the payoff
    clip_render.punch_in(frame, punch, 6.0, plan)
    box = (camera["left"], camera["top"], camera["left"] + camera["width"], camera["top"] + camera["height"])
    assert frame.crop(box).tobytes() != before.crop(box).tobytes()      # the facecam zoomed
    game_box = (game["left"], game["top"], game["left"] + game["width"], game["top"] + game["height"])
    assert frame.crop(game_box).tobytes() == before.crop(game_box).tobytes()   # gameplay untouched


def test_stack_filter_builds_a_full_size_frame():
    """Golden finding: with no blurred background the first panel must sit on a 1080x1920 canvas."""
    from src.video.clip_layout import build_video_filter, plan_stack
    plan = plan_stack(1920, 1080, {"x": 1675, "y": 421, "width": 245, "height": 313}, LayoutSettings(),
                      {"x": 1700, "y": 470, "width": 95, "height": 110}, text_heights=(133, 150))
    graph = build_video_filter(plan, 30)
    assert "pad=1080:1920:0:0:black" in graph and "overlay=0:864" in graph
    assert plan["panels"][0]["height"] + plan["panels"][1]["height"] == 1920


# ---------------------------------------------------------------------------
# The research "stack" layout (research/LAYOUT_RESEARCH.md): fills the screen,
# face never cut or covered.
# ---------------------------------------------------------------------------

STACK_CASES = {
    "jason (small frameless webcam, right edge)": ({"x": 1675, "y": 421, "width": 245, "height": 313},
                                                   {"x": 1700, "y": 470, "width": 95, "height": 110}),
    "adin (webcam at the very top)": ({"x": 0, "y": 0, "width": 588, "height": 312},
                                      {"x": 250, "y": 60, "width": 85, "height": 100}),
    "kai (bordered, mid-left)": ({"x": 0, "y": 420, "width": 400, "height": 235},
                                 {"x": 140, "y": 540, "width": 56, "height": 72}),
    "stable (bottom-left)": ({"x": 0, "y": 480, "width": 470, "height": 400},
                             {"x": 160, "y": 560, "width": 80, "height": 100}),
}


@pytest.mark.parametrize("name", list(STACK_CASES))
def test_stack_fills_the_screen_and_keeps_the_face_clear(name):
    """Facecam fills the top 45%, gameplay the rest; the padded face is inside the crop and under no text."""
    from src.video.clip_layout import plan_stack, text_covering_pictures, text_positions, verify_plan
    box, face = STACK_CASES[name]
    plan = plan_stack(1920, 1080, box, LayoutSettings(), face, text_heights=(133, 150))
    verify_plan(plan, 1920, 1080, face)
    camera, game = plan["panels"]
    assert (camera["top"], camera["height"], camera["width"]) == (0, 864, 1080)
    assert (game["top"], game["height"], game["width"]) == (864, 1056, 1080)
    assert not plan["background"]                     # no blurred fill anywhere
    positions = text_positions(plan, 133, 150)
    assert text_covering_pictures(plan, positions, 133, 150) == []
    assert contains(camera["crop"], padded_face(face, 1920, 1080))


def test_stack_moves_the_hook_when_the_face_sits_high():
    """A face at the top of its webcam leaves no room for the hook above it: the hook goes under the captions."""
    from src.video.clip_layout import plan_stack, text_positions
    box, face = STACK_CASES["adin (webcam at the very top)"]
    plan = plan_stack(1920, 1080, box, LayoutSettings(), face, text_heights=(133, 150))
    positions = text_positions(plan, 133, 150)
    assert positions["hook_y"] > positions["caption_y"] > 0   # hook under the captions, over the game


def test_stack_lowers_the_facecam_when_the_head_reaches_the_top_of_the_stream():
    """Regression (draft 156): Jason's Valorant webcam is at the very top of the stream and he sat up
    out of it; the crop cannot go higher, so the panel moves down 78 rows (bottom still on the seam)
    and the face keeps the check's 4% margin from the top of the screen."""
    from src.video.clip_layout import (FACE_SCREEN_MARGIN, build_video_filter, plan_stack, text_covering_pictures,
                                       text_positions, verify_plan)
    box = {"x": 0, "y": 0, "width": 532, "height": 296}
    face = {"x": 180, "y": 0, "width": 110, "height": 150}
    plan = plan_stack(1920, 1080, box, LayoutSettings(), face, text_heights=(133, 150))
    verify_plan(plan, 1920, 1080, face)
    camera, game = plan["panels"]
    assert camera["top"] == 78 and camera["top"] + camera["height"] == game["top"] == 864
    assert camera["crop"]["y"] == 0 and contains(camera["crop"], padded_face(face, 1920, 1080))
    assert plan["face_on_screen"]["top"] >= 1920 * FACE_SCREEN_MARGIN
    positions = text_positions(plan, 133, 150)
    assert text_covering_pictures(plan, positions, 133, 150) == []
    assert "pad=1080:1920:0:78:black" in build_video_filter(plan, 30)


def test_stack_keeps_the_facecam_at_the_top_when_the_face_has_room():
    """A face lower in a top-edge webcam (Adin) keeps the panel at the top of the screen (no black strip)."""
    from src.video.clip_layout import plan_stack
    box, face = STACK_CASES["adin (webcam at the very top)"]
    plan = plan_stack(1920, 1080, box, LayoutSettings(), face, text_heights=(133, 150))
    assert plan["panels"][0]["top"] == 0


def test_the_layout_and_the_check_use_the_same_face_margin():
    """The stack layout lowers its panel by the same margin the layout check asks for."""
    from src.clips.layout_check import SCREEN_MARGIN
    from src.video.clip_layout import FACE_SCREEN_MARGIN
    assert SCREEN_MARGIN == FACE_SCREEN_MARGIN
