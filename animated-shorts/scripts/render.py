"""Render one animated short to MP4 and check the finished file. Runs locally and costs nothing."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from scripts.make_score import write_score

# HyperFrames sends anonymous usage statistics unless this is set.
QUIET = {**os.environ, "HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1"}


def prepare(short):
    """Copy the animation library and font, and write the music, into the short's vendor folder."""
    vendor = short / "vendor"
    vendor.mkdir(exist_ok=True)
    shutil.copy(PROJECT / "node_modules/gsap/dist/gsap.min.js", vendor)
    shutil.copy(PROJECT / "assets/fonts/Montserrat-Black.ttf", vendor)
    write_score(vendor / "score.wav")


def find_problems(details):
    """Return a list of plain-English problems in ffprobe's details of a finished short ([] = good)."""
    problems = []
    streams = {stream["codec_type"]: stream for stream in details["streams"]}
    video = streams.get("video", {})
    if (video.get("width"), video.get("height")) != (1080, 1920):
        problems.append("the picture is not 1080x1920")
    if "audio" not in streams:
        problems.append("there is no sound")
    if not 10 <= float(details["format"]["duration"]) <= 90:
        problems.append("the length is not between 10 and 90 seconds")
    return problems


def read_details(video):
    """Return ffprobe's description of a video file as a dictionary."""
    command = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)]
    return json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)


def main():
    """Render the short named on the command line into renders/, then report its path or its problems."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("short", help="folder name inside shorts/, for example sleepy-moon")
    parser.add_argument("--quality", default="standard", choices=["draft", "standard", "high"])
    args = parser.parse_args()

    short = PROJECT / "shorts" / args.short
    if not (short / "index.html").is_file():
        raise SystemExit(f"No short called {args.short!r} in {PROJECT / 'shorts'}")
    prepare(short)
    output = PROJECT / "renders" / f"{args.short}.mp4"
    output.parent.mkdir(exist_ok=True)
    program = PROJECT / "node_modules/.bin/hyperframes"
    subprocess.run([program, "render", str(short), "--output", str(output), "--fps", "30", "--quality", args.quality],
                   check=True, env=QUIET)
    problems = find_problems(read_details(output))
    if problems:
        raise SystemExit("Render finished but needs fixing: " + "; ".join(problems))
    print(f"Ready to watch: {output}")


if __name__ == "__main__":
    main()
