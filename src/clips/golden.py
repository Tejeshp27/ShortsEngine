# =============================================================
# src/clips/golden.py — the golden test set: real clips with known
#                       correct layouts (docs/CLIP_MASTER_PLAN.md §9)
#
# How it fits in: tests/golden/expected.yaml lists each case (a short
# source video, its streamer and the layouts it must get). This module
#   1. cuts the sources from saved, permitted footage
#      (cache/clips/excerpts/) into tests/golden/sources/ (git-ignored),
#   2. runs every case through the REAL pipeline steps: webcam detection
#      (facecam.py, with a temporary profile folder), the renderer
#      (clip_render.py, with test captions and a hook) and the quality
#      gate (layout_check.py + the audio/black/frozen measurements),
#   3. compares the detected layouts with the expected ones and writes
#      contact sheets and a report to output/golden/.
#
# Run it after every change to detection, layout or rendering:
#   python -m src.clips.golden sources        # once: make the source files
#   python -m src.clips.golden run            # all cases (or name some)
#   pytest -m golden                          # the same, as tests
# Everything is local and free (no AI calls).
# =============================================================

import argparse
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

GOLDEN_FOLDER = Path("tests") / "golden"
EXPECTED_FILE = GOLDEN_FOLDER / "expected.yaml"
SOURCES_FOLDER = GOLDEN_FOLDER / "sources"
EXCERPTS_FOLDER = Path("cache") / "clips" / "excerpts"
OUTPUT_FOLDER = Path("output") / "golden"
CHANNEL_FILE = Path("channels") / "twitch_clips.yaml"
# Golden renders use 30 fps and a fast preset: the layout does not depend
# on either, and the whole set renders in minutes instead of half an hour.
GOLDEN_FRAME_RATE = 30
GOLDEN_PRESET = "veryfast"
# Test captions: one word every this many seconds, so caption placement is checked.
TEST_WORD_SECONDS = 0.5
TEST_WORDS = ["GOLDEN", "TEST", "CAPTIONS", "STAY", "IN", "THE", "SAFE", "ZONE"]
REQUIRED_KEYS = ("name", "streamer", "expect")


# ---------------------------------------------------------------------------
# Reading the cases
# ---------------------------------------------------------------------------

def load_cases(path=EXPECTED_FILE):
    """
    Read the golden cases and their shared settings from expected.yaml.

    Args:
        path (str or Path): The YAML file.

    Returns:
        dict: {"tolerance": seconds, "min_segment": seconds, "cases": [case dicts]}.

    Raises:
        ValueError: When a case misses a required field or a name repeats.
    """
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    cases = data.get("cases") or []
    names = []
    for case in cases:
        for key in REQUIRED_KEYS:
            if key not in case:
                raise ValueError(f"{path}: case {case.get('name', '?')} needs '{key}'.")
        if "make" not in case and "source" not in case:
            raise ValueError(f"{path}: case {case['name']} needs 'make' or 'source'.")
        if case["name"] in names:
            raise ValueError(f"{path}: the case name {case['name']} is used twice.")
        names.append(case["name"])
    return {"tolerance": float(data.get("tolerance", 1.5)), "min_segment": float(data.get("min_segment", 2.0)),
            "cases": cases}


def source_path(case):
    """
    Where a case's source video lives.

    Args:
        case (dict): One case; "source" names another case whose video it reuses.

    Returns:
        Path: tests/golden/sources/<name>.mp4.
    """
    return SOURCES_FOLDER / f"{case.get('source') or case['name']}.mp4"


def case_length(case):
    """
    The length of a case's source in seconds (from its recipe).

    Args:
        case (dict): One case.

    Returns:
        float: Seconds.
    """
    if case.get("source"):
        # A case that reuses another case's video has that case's length.
        for other in load_cases()["cases"]:
            if other["name"] == case["source"]:
                return case_length(other)
    make = case["make"]
    if "join" in make:
        total = 0.0
        for part in make["join"]:
            total += float(part["seconds"])
        return total
    return float(make["seconds"])


# ---------------------------------------------------------------------------
# Making the sources from saved footage
# ---------------------------------------------------------------------------

def cut_command(part, output, picture_filter="", crf=18):
    """
    Build the FFmpeg command that cuts one piece of saved footage.

    Args:
        part (dict): {"from": excerpt file name, "start": seconds, "seconds": length}.
        output (str or Path): The file to write.
        picture_filter (str): Extra FFmpeg picture filter ("" = none).
        crf (int): Picture quality (higher = more compressed; 34 makes a "low quality" copy).

    Returns:
        list[str]: The command.

    Example:
        cut_command({"from": "clip_1.mp4", "start": 30, "seconds": 20}, "out.mp4")
        → ["ffmpeg", ..., "-ss", "30.000", "-i", "cache/clips/excerpts/clip_1.mp4", "-t", "20.000", ...]
    """
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{float(part['start']):.3f}",
               "-i", str(EXCERPTS_FOLDER / part["from"]), "-t", f"{float(part['seconds']):.3f}"]
    if picture_filter:
        command += ["-vf", picture_filter]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", str(output)]
    return command


def join_command(pieces, output):
    """
    Build the FFmpeg command that plays several pieces one after another.

    Every piece is first made 1920x1080 at 30 fps with stereo 48 kHz sound,
    so pieces from different streams can be joined.

    Args:
        pieces (list[str or Path]): The files, in order.
        output (str or Path): The joined file.

    Returns:
        list[str]: The command.
    """
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    for piece in pieces:
        command += ["-i", str(piece)]
    steps = ""
    inputs = ""
    for number in range(len(pieces)):
        steps += (f"[{number}:v]scale=1920:1080,setsar=1,fps=30[v{number}];"
                  f"[{number}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{number}];")
        inputs += f"[v{number}][a{number}]"
    steps += f"{inputs}concat=n={len(pieces)}:v=1:a=1[v][a]"
    command += ["-filter_complex", steps, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", str(output)]
    return command


def make_source(case, overwrite=False):
    """
    Cut one case's source video from saved footage (skipped when it already exists).

    Args:
        case (dict): One case.
        overwrite (bool): Make it again even if the file exists.

    Returns:
        dict: {"name", "path", "status": "exists" | "made" | "missing footage", "detail"}.
    """
    output = source_path(case)
    if case.get("source"):
        return {"name": case["name"], "path": str(output), "status": "reuses " + case["source"], "detail": ""}
    if output.is_file() and not overwrite:
        return {"name": case["name"], "path": str(output), "status": "exists", "detail": ""}
    make = case["make"]
    parts = make.get("join") or [make]
    for part in parts:
        if not (EXCERPTS_FOLDER / part["from"]).is_file():
            return {"name": case["name"], "path": str(output), "status": "missing footage",
                    "detail": f"{EXCERPTS_FOLDER / part['from']} is not on this computer"}
    SOURCES_FOLDER.mkdir(parents=True, exist_ok=True)
    if "join" not in make:
        subprocess.run(cut_command(make, output, make.get("filter", ""), int(make.get("crf", 18))), check=True)
        return {"name": case["name"], "path": str(output), "status": "made", "detail": ""}
    with tempfile.TemporaryDirectory() as folder:
        pieces = []
        for number, part in enumerate(parts):
            piece = Path(folder) / f"piece_{number}.mp4"
            subprocess.run(cut_command(part, piece), check=True)
            pieces.append(piece)
        subprocess.run(join_command(pieces, output), check=True)
    return {"name": case["name"], "path": str(output), "status": "made", "detail": ""}


# ---------------------------------------------------------------------------
# Comparing layouts (pure logic, unit-tested)
# ---------------------------------------------------------------------------

def layout_at(segments, seconds):
    """
    Find which layout is shown at a moment.

    Args:
        segments (list[dict]): {"start", "end", "mode"} in time order.
        seconds (float): The moment.

    Returns:
        str: The layout name.
    """
    for segment in segments:
        if segment["start"] <= seconds < segment["end"]:
            return segment["mode"]
    return segments[-1]["mode"]


def compare_layouts(expected, segments, duration, tolerance, min_segment):
    """
    Compare the detected layouts with the expected ones.

    Every 0.25 s inside each expected range (except `tolerance` seconds at
    each end of the range) must show an accepted layout, and no detected
    layout may last less than min_segment seconds (no flicker).

    Args:
        expected (list[dict]): {"layout", "from", "to"}; "split|full" accepts either.
        segments (list[dict]): Detected {"start", "end", "mode"}.
        duration (float): Clip length.
        tolerance (float): Seconds not judged at the edges of each expected range.
        min_segment (float): Shortest allowed detected layout.

    Returns:
        list[str]: Plain-English problems (empty = the layouts match).

    Example:
        expected split 0-12, fit 12-24; detected split 0-12.4, fit 12.4-24 → [] (within tolerance).
    """
    problems = []
    for want in expected:
        accepted = str(want["layout"]).split("|")
        first = float(want["from"])
        last = float(want["to"])
        if first > 0:
            first += tolerance
        if last < duration:
            last -= tolerance
        wrong = []
        moment = first
        while moment < last:
            shown = layout_at(segments, moment)
            if shown not in accepted:
                wrong.append(f"{moment:.1f} s: {shown}")
            moment += 0.25
        if wrong:
            problems.append(f"expected {want['layout']} {want['from']}-{want['to']} s, but got "
                            + ", ".join(wrong[:3]) + (" ..." if len(wrong) > 3 else ""))
    if len(segments) > 1:
        for segment in segments:
            length = segment["end"] - segment["start"]
            if length < min_segment:
                problems.append(f"{segment['mode']} lasts only {length:.1f} s ({segment['start']:.1f}-"
                                f"{segment['end']:.1f} s): shorter than {min_segment} s")
    return problems


def facecam_problems(limits, box):
    """
    Check the detected webcam box against a case's limits.

    Args:
        limits (dict or None): {"left_min", "right_max", "bottom_max"} shares of the frame.
        box (dict or None): The box used, {"left", "top", "right", "bottom"} shares.

    Returns:
        list[str]: Problems (empty when there are no limits or they hold).
    """
    if not limits:
        return []
    if box is None:
        return ["expected a webcam box, but none was used"]
    problems = []
    if "left_min" in limits and box["left"] < limits["left_min"]:
        problems.append(f"webcam box starts at x={box['left']:.2f}, expected at least {limits['left_min']}")
    if "right_max" in limits and box["right"] > limits["right_max"]:
        problems.append(f"webcam box ends at x={box['right']:.2f}, expected at most {limits['right_max']}")
    if "bottom_max" in limits and box["bottom"] > limits["bottom_max"]:
        problems.append(f"webcam box ends at y={box['bottom']:.2f}, expected at most {limits['bottom_max']}")
    return problems


# ---------------------------------------------------------------------------
# Running a case through the real pipeline steps
# ---------------------------------------------------------------------------

def golden_settings(profiles_directory):
    """
    Load the clips channel's settings, adjusted for golden runs.

    Args:
        profiles_directory (str): A temporary folder for webcam profiles (the
                                  real streamers/ profiles are never changed).

    Returns:
        ClipChannelSettings: The channel's own layout/caption/audio settings,
                             with 30 fps, a fast preset and the temporary profiles.
    """
    from src.clips.settings import load_clip_settings

    config = yaml.safe_load(CHANNEL_FILE.read_text(encoding="utf-8"))
    config.setdefault("framing", {})["profiles_directory"] = str(profiles_directory)
    config.setdefault("encoding", {})["frame_rate"] = GOLDEN_FRAME_RATE
    config["encoding"]["preset"] = GOLDEN_PRESET
    return load_clip_settings(config)


def apply_profile_choices(profiles, case):
    """
    Give the case's streamer the layout choices the case tests (e.g. gameplay_mode: stack).

    The webcam box is still detected (or taken from the saved profile); only the
    owner-style choices are set, the way they would be in streamers/<name>.yaml.

    Args:
        profiles (str): The temporary profiles folder.
        case (dict): The case; "profile_choices" holds the choices (may be absent).
    """
    from src.clips import facecam

    choices = case.get("profile_choices")
    if not choices:
        return
    profile = facecam.load_profile(profiles, case["streamer"]) or {"username": case["streamer"], "facecam": None}
    profile.update(choices)
    facecam.save_profile(profiles, profile)


def pretend_caption_words(duration):
    """
    Make pretend caption words, one every TEST_WORD_SECONDS, so caption placement is checked.

    Args:
        duration (float): Clip length.

    Returns:
        list[dict]: {"word", "start", "end"} like Whisper's words.
    """
    words = []
    seconds = 0.2
    number = 0
    while seconds < duration - 0.5:
        words.append({"word": TEST_WORDS[number % len(TEST_WORDS)], "start": round(seconds, 2),
                      "end": round(seconds + TEST_WORD_SECONDS * 0.9, 2)})
        seconds += TEST_WORD_SECONDS
        number += 1
    return words


def describe_segments(segments):
    """
    Write detected layouts as short text, e.g. "split 0.0-12.1, fit 12.1-24.0".

    Args:
        segments (list[dict]): {"start", "end", "mode"}.

    Returns:
        str: The description.
    """
    parts = []
    for segment in segments:
        parts.append(f"{segment['mode']} {segment['start']:.1f}-{segment['end']:.1f}")
    return ", ".join(parts)


def run_case(case, tolerance=1.5, min_segment=2.0, output_folder=OUTPUT_FOLDER):
    """
    Detect, render and check one golden case.

    Args:
        case (dict): One case from expected.yaml.
        tolerance (float): See compare_layouts().
        min_segment (float): See compare_layouts().
        output_folder (Path): Where the MP4, contact sheet and results go.

    Returns:
        dict: {"name", "expected", "detected", "confidence", "needs_review", "layout_problems",
               "layout_ok", "gate_passed", "gate_problems", "face_timeline", "audio", "sheet",
               "video", "seconds"}.
    """
    from src.clips import facecam
    from src.clips.production import check_rendered_layout
    from src.clips.qa import measure_output
    from src.video.clip_render import probe_video, render_clip_video

    began = time.time()
    source = source_path(case)
    details = probe_video(str(source))
    duration = min(case_length(case), facecam.video_length(str(source)) or case_length(case))
    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)
    video = output_folder / f"{case['name']}.mp4"
    sheet = output_folder / f"{case['name']}.layout.png"
    with tempfile.TemporaryDirectory() as profiles:
        if case.get("profile") == "saved":
            saved = Path("streamers") / f"{case['streamer']}.yaml"
            if saved.is_file():
                shutil.copy(saved, Path(profiles) / saved.name)
        apply_profile_choices(profiles, case)
        settings = golden_settings(profiles)
        layout = facecam.plan_clip_layout(str(source), 0.0, duration, details["width"], details["height"],
                                          case["streamer"], settings)
        punch = {"start": round(duration * 0.6, 2), "zoom": 1.0, "facecam_zoom": settings.effects.facecam_zoom,
                 "top": 0, "bottom": 1920, "black_white": False}
        render_clip_video(str(source), 0.0, duration, pretend_caption_words(duration), f"Golden test: {case['name']}",
                          f"twitch.tv/{case['streamer']}", settings, str(video), layout=layout, punch=punch)
        report = check_rendered_layout(str(video), str(source), 0.0, layout, details, duration, settings, str(sheet))
    segments = []
    for segment in layout["segments"]:
        segments.append({"start": segment["start"], "end": segment["end"], "mode": segment["plan"]["mode"]})
    problems = compare_layouts(case["expect"], segments, duration, tolerance, min_segment)
    problems += facecam_problems(case.get("facecam"), layout["facecam_box"])
    measured = measure_output(str(video))
    expected_text = []
    for want in case["expect"]:
        # "split|full" is written "split/full" (a "|" would break the Markdown table).
        expected_text.append(f"{str(want['layout']).replace('|', '/')} {want['from']}-{want['to']}")
    timeline = report.get("face_timeline") or {}
    return {"name": case["name"], "covers": case.get("covers", ""), "expected": ", ".join(expected_text),
            "detected": describe_segments(segments), "confidence": layout.get("confidence"),
            "facecam_box": layout["facecam_box"], "found_by": layout.get("found_by", ""),
            "needs_review": layout["needs_review"], "notes": layout["notes"],
            "layout_problems": problems, "layout_ok": not problems,
            "gate_passed": report["passed"], "gate_problems": report["problems"],
            "face_timeline": timeline.get("detail", ""),
            "audio": {"loudness": measured["loudness"], "true_peak": measured["true_peak"],
                      "black_seconds": measured["black_seconds"], "frozen_seconds": measured["frozen_seconds"]},
            "sheet": str(sheet), "video": str(video), "seconds": round(time.time() - began, 1)}


def run_broken_proof(case_name="jason_corner_cutout", output_folder=OUTPUT_FOLDER):
    """
    Prove the gate catches a broken render: a hidden crop and captions over the face.

    The clip is rendered with a TAMPERED plan — the gameplay panel secretly
    shows only the centre 70% of the frame (what an FFmpeg filter mistake or
    the old centre-crop would do) — and the captions are moved onto the
    face. The check is then run against the HONEST plan (which says "whole
    frame"), as it would be after a real bug. It must fail, with reasons.

    Args:
        case_name (str): The golden case whose source is used.
        output_folder (Path): Where the broken MP4 and its contact sheet go.

    Returns:
        dict: {"passed": bool (must be False), "problems": [...], "sheet", "video"}.
    """
    import copy

    from src.clips import facecam
    from src.clips.production import check_rendered_layout
    from src.video.clip_layout import facecam_panel, main_picture
    from src.video.clip_render import probe_video, render_clip_video

    case = None
    for candidate in load_cases()["cases"]:
        if candidate["name"] == case_name:
            case = candidate
    source = source_path(case)
    details = probe_video(str(source))
    duration = case_length(case)
    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)
    video = output_folder / f"broken_{case_name}.mp4"
    sheet = output_folder / f"broken_{case_name}.layout.png"
    with tempfile.TemporaryDirectory() as profiles:
        settings = golden_settings(profiles)
        honest = facecam.plan_clip_layout(str(source), 0.0, duration, details["width"], details["height"],
                                          case["streamer"], settings)
        tampered = copy.deepcopy(honest)
        plan = tampered["segments"][0]["plan"]
        width = details["width"]
        height = details["height"]
        # The hidden bug: the gameplay shows the centre 70% only (the plan still claims the whole frame).
        main_picture(plan)["crop"] = {"x": round(width * 0.15) // 2 * 2, "y": round(height * 0.15) // 2 * 2,
                                      "width": round(width * 0.7) // 2 * 2, "height": round(height * 0.7) // 2 * 2}
        plan["patch"] = None
        # The second bug: captions drawn across the middle of the facecam (over the face).
        camera = facecam_panel(plan)
        captions = settings.captions.model_copy(update={"center_y": camera["top"] + camera["height"] // 2})
        settings = settings.model_copy(update={"captions": captions})
        render_clip_video(str(source), 0.0, duration, pretend_caption_words(duration), "Broken on purpose",
                          f"twitch.tv/{case['streamer']}", settings, str(video), layout=tampered)
        report = check_rendered_layout(str(video), str(source), 0.0, honest, details, duration, settings, str(sheet))
    return {"passed": report["passed"], "problems": report["problems"], "sheet": str(sheet), "video": str(video)}


def write_report(results, output_folder=OUTPUT_FOLDER):
    """
    Save the golden results as report.json and a readable report.md table.

    Args:
        results (list[dict]): From run_case().
        output_folder (Path): Where to write.

    Returns:
        Path: The Markdown report.
    """
    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)
    (output_folder / "report.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    lines = ["# Golden test report", "",
             "| Case | Covers | Expected | Detected | Confidence | Layout | Gate | Loudness |",
             "|---|---|---|---|---|---|---|---|"]
    for result in results:
        layout_mark = "ok" if result["layout_ok"] else "MISMATCH"
        gate_mark = "passed" if result["gate_passed"] else "FAILED"
        confidence = result["confidence"]
        loudness = result["audio"]["loudness"]
        lines.append(f"| {result['name']} | {result['covers']} | {result['expected']} | {result['detected']} | "
                     f"{confidence:.2f} | {layout_mark} | {gate_mark} | {loudness} |")
    lines.append("")
    for result in results:
        problems = result["layout_problems"] + result["gate_problems"]
        lines.append(f"## {result['name']}")
        lines.append(f"- Contact sheet: `{result['sheet']}`")
        lines.append(f"- Face check: {result['face_timeline'] or 'no face to check'}")
        for reason in result["needs_review"]:
            lines.append(f"- Needs review: {reason}")
        for problem in problems:
            lines.append(f"- PROBLEM: {problem}")
        lines.append("")
    path = output_folder / "report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run_all(names=None):
    """
    Run every golden case whose source exists (or only the named ones).

    Args:
        names (list[str] or None): Case names to run (None = all).

    Returns:
        dict: {"results": [...], "skipped": [names without a source], "report": path}.
    """
    data = load_cases()
    results = []
    skipped = []
    for case in data["cases"]:
        if names and case["name"] not in names:
            continue
        if not source_path(case).is_file():
            skipped.append(case["name"])
            continue
        print(f"Running {case['name']} ...", flush=True)
        result = run_case(case, data["tolerance"], data["min_segment"])
        print(f"  expected {result['expected']} | detected {result['detected']} | "
              f"layout {'ok' if result['layout_ok'] else 'MISMATCH'} | "
              f"gate {'passed' if result['gate_passed'] else 'FAILED'} | {result['seconds']} s", flush=True)
        results.append(result)
    report = write_report(results)
    return {"results": results, "skipped": skipped, "report": str(report)}


def main(arguments=None):
    """
    Command line: `sources` makes the source files, `run [names]` runs the cases.

    Args:
        arguments (list[str] or None): Command-line words (None = the real ones).

    Returns:
        int: 0 when everything ran and passed, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description="Golden layout test set (docs/CLIP_MASTER_PLAN.md section 9)")
    commands = parser.add_subparsers(dest="command", required=True)
    sources = commands.add_parser("sources", help="Cut the golden source videos from saved footage")
    sources.add_argument("--overwrite", action="store_true", help="Make them again even if they exist")
    run = commands.add_parser("run", help="Render and check the golden cases")
    run.add_argument("names", nargs="*", help="Only these cases (default: all)")
    commands.add_parser("broken", help="Prove the gate fails a deliberately broken render (hidden crop, caption on face)")
    options = parser.parse_args(arguments)
    if options.command == "broken":
        result = run_broken_proof()
        print(f"Broken render {'PASSED (bad!)' if result['passed'] else 'failed the gate, as it must'}: {result['sheet']}")
        for problem in result["problems"]:
            print("  - " + problem)
        return 1 if result["passed"] else 0
    if options.command == "sources":
        failed = False
        for case in load_cases()["cases"]:
            result = make_source(case, options.overwrite)
            print(f"{result['name']}: {result['status']} {result['detail']}")
            failed = failed or result["status"] == "missing footage"
        return 1 if failed else 0
    outcome = run_all(options.names or None)
    for name in outcome["skipped"]:
        print(f"Skipped {name}: no source (run `python -m src.clips.golden sources`).")
    print(f"Report: {outcome['report']}")
    for result in outcome["results"]:
        if not (result["layout_ok"] and result["gate_passed"]):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
