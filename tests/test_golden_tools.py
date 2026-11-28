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
        if "source" in case:
            assert golden.source_path(case).name == case["source"] + ".mp4"
        for key in (case.get("profile_choices") or {}):
            assert key in ("gameplay_mode", "camera_only_style", "hide_facecam_in_gameplay")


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


def test_model_benchmark_counts_a_moment_found_by_overlap():
    """A nominated window sharing 8+ seconds with a proven moment finds it."""
    from src.clips.model_benchmark import found_moments, model_settings
    moments = [{"start": 100, "end": 130, "views": 5}, {"start": 400, "end": 420, "views": 9}]
    windows = [{"start": 110, "end": 150}, {"start": 415, "end": 440}]
    assert found_moments(moments, windows) == [moments[0]]          # 20 s vs 5 s of overlap
    assert model_settings("claude-fable-5-2:low") == ("claude-fable-5-2", "low")
    assert model_settings("claude-haiku-4-5") == ("claude-haiku-4-5", None)


def test_layout_study_classifies_pieces():
    """No edges = full frame; a picture between fill = one on fill; two filled pictures = stacked."""
    from src.clips.layout_research import classify_from_pieces
    assert classify_from_pieces([{"top": 0.0, "bottom": 1.0, "detail": 1.0, "dark": False}])[0] == "full_frame"
    on_fill = [{"top": 0.0, "bottom": 0.34, "detail": 0.1, "dark": False},
               {"top": 0.34, "bottom": 0.66, "detail": 1.0, "dark": False},
               {"top": 0.66, "bottom": 1.0, "detail": 0.1, "dark": False}]
    assert classify_from_pieces(on_fill)[0] == "one_on_fill"
    stacked = [{"top": 0.0, "bottom": 0.45, "detail": 0.8, "dark": False},
               {"top": 0.45, "bottom": 1.0, "detail": 1.0, "dark": False}]
    assert classify_from_pieces(stacked)[0] == "split_filled"


def test_within_channel_comparison_counts_wins():
    """Inside each channel, the layout with the higher median relative views wins."""
    from src.clips.layout_research import within_channel_layouts
    rows = []
    for value in (2.0, 2.2, 1.8):
        rows.append({"channel": "a", "layout": "split_filled", "relative_views": value})
    for value in (0.8, 1.0, 0.9):
        rows.append({"channel": "a", "layout": "one_on_fill", "relative_views": value})
    result = within_channel_layouts(rows)
    assert result["split_filled vs one_on_fill"] == {"split_filled": 1, "one_on_fill": 0, "channels": 1}


def test_benchmark_holds_back_every_third_recording():
    """The editor is tuned on the train split and judged on recordings it never saw (every third one)."""
    from src.clips.model_benchmark import in_split
    test_ids = [number for number in range(1, 13) if in_split(number, "test")]
    train_ids = [number for number in range(1, 13) if in_split(number, "train")]
    assert test_ids == [3, 6, 9, 12] and len(train_ids) == 8
    assert set(test_ids).isdisjoint(train_ids) and in_split(7, "all")


def test_profile_v4_is_v3_with_lower_thresholds():
    """v4 (more clips) only lowers the bars; everything else matches v3, so rolling back is one line."""
    from src.clips.ranking import load_profile
    v3 = load_profile("config/clip_ranking/v3.yaml")
    v4 = load_profile("config/clip_ranking/v4.yaml")
    assert v4["minimum_score"] < v3["minimum_score"] and v4["payoff_floor"] < v3["payoff_floor"]
    for key in ("weights", "require_event", "lengths"):
        assert v4.get(key) == v3.get(key)
