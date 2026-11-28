# =============================================================
# Offline tests for the golden test tools (src/clips/golden.py):
# expected.yaml parses, layouts are compared correctly, and the
# FFmpeg commands that make the sources are right. No video needed.
# =============================================================

import pytest

from src.clips import golden


def test_expected_yaml_parses_and_every_case_is_complete():
    """Every golden case has a name, streamer, recipe and expected layouts; names are unique."""
    data = golden.load_cases()
    assert data["tolerance"] > 0 and data["min_segment"] == 2.0
    assert len(data["cases"]) >= 10
    for case in data["cases"]:
        assert golden.case_length(case) > 5
        for want in case["expect"]:
            for layout in str(want["layout"]).split("|"):
                assert layout in ("split", "fit", "full", "face_crop")


def test_repeated_or_incomplete_cases_are_refused(tmp_path):
    """A case without expected layouts, or a repeated name, stops with a clear message."""
    path = tmp_path / "expected.yaml"
    path.write_text("cases:\n  - {name: a, streamer: x, make: {from: c.mp4, start: 0, seconds: 5}}\n")
    with pytest.raises(ValueError, match="expect"):
        golden.load_cases(path)
    case = "  - {name: a, streamer: x, make: {from: c.mp4, start: 0, seconds: 5}, expect: []}\n"
    path.write_text("cases:\n" + case + case)
    with pytest.raises(ValueError, match="twice"):
        golden.load_cases(path)


def test_compare_layouts_accepts_a_match_within_tolerance():
    """split 0-12 / fit 12-24 expected; the switch landed at 12.4 s: that is a match."""
    expected = [{"layout": "split", "from": 0, "to": 12}, {"layout": "fit", "from": 12, "to": 24}]
    detected = [{"start": 0.0, "end": 12.4, "mode": "split"}, {"start": 12.4, "end": 24.0, "mode": "fit"}]
    assert golden.compare_layouts(expected, detected, 24.0, 1.5, 2.0) == []


def test_compare_layouts_reports_wrong_layouts_and_flicker():
    """A wrong layout in the middle, and a layout lasting under 2 s, are both reported."""
    expected = [{"layout": "split", "from": 0, "to": 20}]
    detected = [{"start": 0.0, "end": 8.0, "mode": "split"}, {"start": 8.0, "end": 9.5, "mode": "fit"},
                {"start": 9.5, "end": 20.0, "mode": "split"}]
    problems = golden.compare_layouts(expected, detected, 20.0, 1.5, 2.0)
    assert "expected split 0-20 s, but got 8.0 s: fit" in problems[0]
    assert "lasts only 1.5 s" in problems[1]
    either = [{"layout": "split|full", "from": 0, "to": 20}]
    assert golden.compare_layouts(either, [{"start": 0.0, "end": 20.0, "mode": "full"}], 20.0, 1.5, 2.0) == []


def test_facecam_limits():
    """The webcam box must respect the case's limits (e.g. Jason's webcam is on the right)."""
    box = {"left": 0.87, "top": 0.39, "right": 1.0, "bottom": 0.68}
    assert golden.facecam_problems({"left_min": 0.6}, box) == []
    assert "starts at x=0.46" in golden.facecam_problems({"left_min": 0.6}, dict(box, left=0.46))[0]
    assert golden.facecam_problems({"bottom_max": 0.7}, dict(box, bottom=0.82))
    assert golden.facecam_problems({"left_min": 0.6}, None) == ["expected a webcam box, but none was used"]
    assert golden.facecam_problems(None, None) == []


def test_source_commands():
    """Cutting uses the excerpt, start, length and optional filter; joining scales every piece alike."""
    command = golden.cut_command({"from": "clip_1.mp4", "start": 30, "seconds": 20}, "out.mp4", "crop=1440:1080:0:0", 34)
    assert command[command.index("-ss") + 1] == "30.000" and command[command.index("-t") + 1] == "20.000"
    assert command[command.index("-vf") + 1] == "crop=1440:1080:0:0" and command[command.index("-crf") + 1] == "34"
    joined = golden.join_command(["a.mp4", "b.mp4"], "joined.mp4")
    graph = joined[joined.index("-filter_complex") + 1]
    assert "concat=n=2:v=1:a=1" in graph and graph.count("scale=1920:1080") == 2


def test_pretend_captions_cover_the_clip():
    """One test word every half second, ending before the clip does."""
    words = golden.pretend_caption_words(10.0)
    assert len(words) == 19 and words[0]["start"] == 0.2 and words[-1]["end"] < 10.0
