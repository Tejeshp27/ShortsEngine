# =============================================================
# src/clips/layout_research.py — which LAYOUTS do the most-viewed
#                                 clips of each streamer use?
#
# The owner asked (2026-11-27) for a layout per streamer based on the
# research, because layout grabs attention. The earlier studies compared
# each account's hits with its own flops and found the format the same
# (every account has a house style), so they could not say which layout
# wins ACROSS channels. This study answers that question:
#
#   1. From the saved YouTube Shorts study (docs/research/youtube_channels_
#      2026-11-20.json.gz: 10,263 Shorts from 80 clip channels), pick the
#      Shorts about each of our streamers (title/tags), at most
#      PER_CHANNEL per channel so one channel cannot dominate.
#   2. Download each Short's cover image from the thumbnail address the
#      official YouTube Data API returns ("maxres": the whole 9:16 frame
#      in a 1280x720 picture). Nothing else is downloaded; only numbers are
#      kept (docs/research/youtube_layouts_<date>.jsonl).
#   3. Measure the frame: which rows are sharp picture, blurred fill or
#      black bars; how many separate picture bands there are; whether a
#      straight seam splits two stacked pictures; the largest face's size.
#      From that, a layout label:
#        full_frame   — the picture fills the whole screen (cropped stream / IRL)
#        split_filled — two stacked pictures that fill the screen (face + gameplay, cropped)
#        split_on_fill — two pictures with blurred/black fill around them (our split)
#        one_on_fill  — one horizontal picture on blur or black bars (our fit)
#   4. Compare views fairly: each video's views ÷ the median views of its
#      own channel's videos posted within ±15 days ("relative views"), so
#      channel size and age do not decide. Then per streamer: which layouts
#      the top 10% use, and — inside channels that use two layouts — which
#      one did better; and whether bigger faces did better.
#
# Run:  python -m src.clips.layout_research collect   (downloads covers, ~5 min)
#       python -m src.clips.layout_research report    (writes the tables)
# Free: thumbnails are public images; no API quota or paid call is used.
# =============================================================

import argparse
import gzip
import json
import random
import re
import statistics
import time
from datetime import datetime
from pathlib import Path

import numpy as np

SOURCE_FILE = Path("docs") / "research" / "youtube_channels_2026-11-20.json.gz"
OUTPUT_FILE = Path("docs") / "research" / "youtube_layouts_2026-11-27.jsonl"
REPORT_FILE = Path("docs") / "research" / "youtube_layout_analysis.md"
# Thumbnail addresses as the official API returns them (snippet.thumbnails).
THUMBNAIL_URLS = ("https://i.ytimg.com/vi/{id}/maxresdefault.jpg", "https://i.ytimg.com/vi/{id}/sddefault.jpg")
# Each streamer's name as it appears in clip titles/tags/channel names.
STREAMER_PATTERNS = {
    "jasontheween": r"\bjason\b|jasontheween",
    "kaicenat": r"\bkai\b|kai ?cenat",
    "adinross": r"\badin\b",
    "stableronaldo": r"stable ?ronaldo|\bstable\b",
    "lacy": r"\blacy\b",
    "marlon": r"\bmarlon\b",
    "ddg": r"\bddg\b",
    "notquitelikedub": r"\bdub\b|notquitelikedub",
    "ishowspeed": r"ishowspeed|\bspeed\b",
    "adapt": r"\badapt\b",
}
PER_STREAMER = 200       # Shorts measured per streamer (at most)
PER_CHANNEL = 10         # ...and at most this many from one channel
WINDOW_DAYS = 15         # relative views use the channel's videos within ±15 days
MIN_NEIGHBOURS = 5       # ...when it has at least this many, else all its videos
# Frame analysis size (a 9:16 frame).
FRAME_WIDTH = 270
FRAME_HEIGHT = 480
# A row is "blurred fill" when its sharpness is below this share of the frame's sharp rows.
BLUR_SHARE = 0.22
# A row is a "black bar" when it is this dark and this flat.
BLACK_BRIGHTNESS = 22
BLACK_SPREAD = 10
# A picture band must be at least this share of the height to count.
MIN_BAND = 0.08
LAYOUTS = ("full_frame", "split_filled", "split_on_fill", "one_on_fill")


# ---------------------------------------------------------------------------
# Picking the Shorts
# ---------------------------------------------------------------------------

def streamers_in(video):
    """
    Find which of our streamers a Short is about (from its title, tags and channel name).

    Args:
        video (dict): One Short from the saved study.

    Returns:
        list[str]: Streamer logins found (may be empty).
    """
    text = (video["title"] + " " + " ".join(video.get("tags") or []) + " " + video["channel"]).lower()
    found = []
    for streamer, pattern in STREAMER_PATTERNS.items():
        if re.search(pattern, text):
            found.append(streamer)
    return found


def video_id(video):
    """
    Read a Short's ID from its URL.

    Args:
        video (dict): {"url": "https://www.youtube.com/shorts/<id>", ...}.

    Returns:
        str: The ID.
    """
    return video["url"].rstrip("/").split("/")[-1]


def pick_sample(videos, seed=7):
    """
    Choose up to PER_STREAMER Shorts per streamer, at most PER_CHANNEL from one channel.

    Args:
        videos (list[dict]): All Shorts of the saved study.
        seed (int): Random seed, so the same sample is picked every time.

    Returns:
        list[dict]: Chosen Shorts, each with "streamer" added (one row per streamer it is about).
    """
    chooser = random.Random(seed)
    by_streamer = {}
    for video in videos:
        for streamer in streamers_in(video):
            by_streamer.setdefault(streamer, []).append(video)
    chosen = []
    for streamer, matches in by_streamer.items():
        chooser.shuffle(matches)
        per_channel = {}
        picked = 0
        for video in matches:
            if picked >= PER_STREAMER:
                break
            if per_channel.get(video["channel"], 0) >= PER_CHANNEL:
                continue
            per_channel[video["channel"]] = per_channel.get(video["channel"], 0) + 1
            row = dict(video)
            row["streamer"] = streamer
            chosen.append(row)
            picked += 1
    return chosen


# ---------------------------------------------------------------------------
# Relative views (controls for channel size and age)
# ---------------------------------------------------------------------------

def parse_day(text):
    """
    Read an ISO date-time as a datetime.

    Args:
        text (str): e.g. "2026-11-20T11:11:33Z".

    Returns:
        datetime: The moment.
    """
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def relative_views(video, channel_videos):
    """
    Divide a Short's views by the median of its channel's Shorts posted around the same time.

    Args:
        video (dict): The Short.
        channel_videos (list[dict]): Every Short of the same channel in the study.

    Returns:
        float: 1.0 = typical for that channel at that time; 2.0 = twice as many views.
    """
    posted = parse_day(video["published"])
    nearby = []
    for other in channel_videos:
        if abs((parse_day(other["published"]) - posted).days) <= WINDOW_DAYS:
            nearby.append(other["views"])
    if len(nearby) < MIN_NEIGHBOURS:
        nearby = []
        for other in channel_videos:
            nearby.append(other["views"])
    reference = statistics.median(nearby)
    return round(video["views"] / max(1.0, reference), 3)


# ---------------------------------------------------------------------------
# Measuring one frame (pure numpy/OpenCV, unit-tested)
# ---------------------------------------------------------------------------

def frame_from_thumbnail(picture):
    """
    Cut the 9:16 frame out of a pillarboxed thumbnail and shrink it to the analysis size.

    Args:
        picture (numpy array): The thumbnail, rows x columns x 3 (RGB).

    Returns:
        numpy array: FRAME_HEIGHT x FRAME_WIDTH x 3.
    """
    import cv2

    rows, columns = picture.shape[:2]
    width = int(round(rows * 9 / 16))
    left = max(0, (columns - width) // 2)
    frame = picture[:, left:left + width]
    return cv2.resize(frame, (FRAME_WIDTH, FRAME_HEIGHT), interpolation=cv2.INTER_AREA)


def row_profiles(frame):
    """
    Measure every row of a frame: how sharp, how bright, how flat.

    Args:
        frame (numpy array): FRAME_HEIGHT x FRAME_WIDTH x 3.

    Returns:
        dict: {"sharp": per-row sharpness (0-1 of the frame's sharp rows),
               "brightness": per-row mean, "spread": per-row standard deviation}.
    """
    import cv2

    gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY).astype(np.float32)
    detail = np.abs(cv2.Laplacian(gray, cv2.CV_32F, ksize=3))
    sharp = detail.mean(axis=1)
    # Smooth over 5 rows so one line of text does not count as a picture.
    sharp = np.convolve(sharp, np.ones(5) / 5, mode="same")
    top = float(np.percentile(sharp, 90)) or 1.0
    return {"sharp": sharp / top, "brightness": gray.mean(axis=1), "spread": gray.std(axis=1)}


def row_kinds(profiles):
    """
    Label every row: "picture", "blur" (blurred fill) or "black" (black bar).

    Args:
        profiles (dict): From row_profiles().

    Returns:
        list[str]: One label per row.
    """
    kinds = []
    for sharp, brightness, spread in zip(profiles["sharp"], profiles["brightness"], profiles["spread"]):
        if brightness < BLACK_BRIGHTNESS and spread < BLACK_SPREAD:
            kinds.append("black")
        elif sharp < BLUR_SHARE:
            kinds.append("blur")
        else:
            kinds.append("picture")
    return kinds


def picture_bands(kinds):
    """
    Find the separate picture bands (runs of picture rows at least MIN_BAND tall).

    Short runs of fill inside a picture (a dark sky, a plain wall) are ignored:
    two picture runs separated by fewer than 3% of the height are joined.

    Args:
        kinds (list[str]): From row_kinds().

    Returns:
        list[tuple]: (first row, last row) of each band, top to bottom.
    """
    rows = len(kinds)
    runs = []
    start = None
    for number, kind in enumerate(kinds):
        if kind == "picture" and start is None:
            start = number
        if kind != "picture" and start is not None:
            runs.append([start, number - 1])
            start = None
    if start is not None:
        runs.append([start, rows - 1])
    joined = []
    for run in runs:
        if joined and run[0] - joined[-1][1] <= rows * 0.03:
            joined[-1][1] = run[1]
        else:
            joined.append(run)
    bands = []
    for first, last in joined:
        if last - first + 1 >= rows * MIN_BAND:
            bands.append((first, last))
    return bands


def full_width_edges(frame, margin=0.03, coverage=0.8, strength=24):
    """
    Find straight left-to-right edges: where a picture meets fill or another picture.

    A horizontal stream shown whole on blur or black bars has such an edge
    above and below it; two stacked pictures have one where they meet. A
    full-screen picture has none — even with a blurry (out-of-focus)
    background, which fooled a sharpness-only rule in the pilot.

    Args:
        frame (numpy array): FRAME_HEIGHT x FRAME_WIDTH x 3.
        margin (float): Ignore this share of the height at the very top and bottom.
        coverage (float): Share of the width that must change sharply.
        strength (int): Brightness change (0-255) that counts.

    Returns:
        list[float]: Edge heights as shares of the frame, top to bottom (nearby rows joined).
    """
    import cv2

    gray = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY), (3, 3), 0).astype(np.float32)
    # Compare each row with the row two below, so slightly soft edges still count.
    step = np.abs(gray[2:, :] - gray[:-2, :])
    rows = len(step)
    edges = []
    for row in range(int(rows * margin), int(rows * (1 - margin))):
        if float(np.mean(step[row] > strength)) >= coverage:
            share = round((row + 1) / FRAME_HEIGHT, 3)
            if edges and share - edges[-1] < 0.02:
                continue
            edges.append(share)
    return edges


def segment_detail(frame, edges):
    """
    Split the frame at its edges and measure how detailed each piece is.

    Args:
        frame (numpy array): FRAME_HEIGHT x FRAME_WIDTH x 3.
        edges (list[float]): From full_width_edges().

    Returns:
        list[dict]: {"top", "bottom" (shares), "detail" (0-1 of the most detailed piece),
                     "dark" (True for a black bar)} per piece, top to bottom.
    """
    import cv2

    gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY).astype(np.float32)
    detail = np.abs(cv2.Laplacian(gray, cv2.CV_32F, ksize=3))
    cuts = [0.0] + list(edges) + [1.0]
    pieces = []
    for number in range(len(cuts) - 1):
        top = int(cuts[number] * FRAME_HEIGHT)
        bottom = max(top + 1, int(cuts[number + 1] * FRAME_HEIGHT))
        part = gray[top:bottom]
        pieces.append({"top": cuts[number], "bottom": cuts[number + 1],
                       "detail": float(detail[top:bottom].mean()),
                       "dark": float(part.mean()) < BLACK_BRIGHTNESS and float(part.std()) < BLACK_SPREAD * 2})
    most = 1.0
    for piece in pieces:
        most = max(most, piece["detail"])
    for piece in pieces:
        piece["detail"] = round(piece["detail"] / most, 3)
    return pieces


def classify_from_pieces(pieces):
    """
    Name the layout from the frame's pieces (between full-width edges).

    A piece is "fill" when it is a black bar or much less detailed than the
    sharpest piece (a blurred copy); otherwise it is a picture.

    Args:
        pieces (list[dict]): From segment_detail().

    Returns:
        tuple: (layout name, share of the height that is picture, share that is fill).

    Example:
        no edges → one piece → ("full_frame", 1.0, 0.0);
        blur | picture (31%) | blur → ("one_on_fill", 0.31, 0.69).
    """
    pictures = []
    fill = 0.0
    for piece in pieces:
        height = piece["bottom"] - piece["top"]
        if piece["dark"] or piece["detail"] < 0.35:
            fill += height
        elif height >= MIN_BAND:
            pictures.append(piece)
    picture_share = 0.0
    for piece in pictures:
        picture_share += piece["bottom"] - piece["top"]
    if fill < 0.15:
        if len(pictures) >= 2:
            return "split_filled", round(picture_share, 3), round(fill, 3)
        return "full_frame", round(picture_share, 3), round(fill, 3)
    if len(pictures) >= 2:
        return "split_on_fill", round(picture_share, 3), round(fill, 3)
    return "one_on_fill", round(picture_share, 3), round(fill, 3)


def largest_face(frame_full, detector):
    """
    Measure the largest face in a frame.

    Args:
        frame_full (numpy array): The 9:16 frame at its thumbnail size (RGB).
        detector: YuNet from src.clips.framing.face_detector() (or None).

    Returns:
        dict: {"face_height": share of the frame height (0 = none), "face_center_y": share,
               "faces": how many faces at least 4% tall}.
    """
    import cv2

    from src.clips import framing

    if detector is None:
        return {"face_height": 0.0, "face_center_y": None, "faces": 0}
    bgr = cv2.cvtColor(np.ascontiguousarray(frame_full), cv2.COLOR_RGB2BGR)
    faces = framing.faces_in_frame(detector, bgr)
    big = []
    for face in faces:
        if face["h"] >= 0.04 and face["score"] >= 0.6:
            big.append(face)
    if not big:
        return {"face_height": 0.0, "face_center_y": None, "faces": 0}
    main = big[0]
    for face in big:
        if face["h"] > main["h"]:
            main = face
    return {"face_height": round(main["h"], 3), "face_center_y": round(main["y"] + main["h"] / 2, 3),
            "faces": len(big)}


def measure_thumbnail(picture, detector):
    """
    Measure one thumbnail: layout label, fill shares, seam and largest face.

    Args:
        picture (numpy array): The thumbnail (RGB).
        detector: The face detector (or None).

    Returns:
        dict: {"layout", "picture_share", "fill_share", "edges", "pieces",
               "face_height", "face_center_y", "faces"}.
    """
    rows, columns = picture.shape[:2]
    width = int(round(rows * 9 / 16))
    left = max(0, (columns - width) // 2)
    full = picture[:, left:left + width]
    frame = frame_from_thumbnail(picture)
    edges = full_width_edges(frame)
    pieces = segment_detail(frame, edges)
    layout, picture_share, fill_share = classify_from_pieces(pieces)
    result = {"layout": layout, "picture_share": picture_share, "fill_share": fill_share,
              "edges": edges, "pieces": len(pieces)}
    result.update(largest_face(full, detector))
    return result


# ---------------------------------------------------------------------------
# Collecting
# ---------------------------------------------------------------------------

def download_thumbnail(identifier):
    """
    Download one Short's cover image from the API's thumbnail address.

    Args:
        identifier (str): The video ID.

    Returns:
        numpy array (RGB) or None when no thumbnail could be read.
    """
    import io

    import httpx
    from PIL import Image

    for pattern in THUMBNAIL_URLS:
        try:
            response = httpx.get(pattern.format(id=identifier), timeout=20,
                                 headers={"User-Agent": "shortsengine-layout-research/1.0"})
        except httpx.HTTPError:
            continue
        if response.status_code == 200 and len(response.content) > 3000:
            return np.array(Image.open(io.BytesIO(response.content)).convert("RGB"))
    return None


def collect(source=SOURCE_FILE, output=OUTPUT_FILE, pause=0.15):
    """
    Measure the sampled Shorts' covers and save one JSON line per Short (numbers only).

    Already-measured Shorts are skipped, so an interrupted run can continue.

    Args:
        source (Path): The saved YouTube study.
        output (Path): The JSON-lines file to write.
        pause (float): Seconds between downloads (be gentle with the image server).

    Returns:
        int: How many Shorts were measured in this run.
    """
    from src.clips import framing

    data = json.load(gzip.open(source))
    by_channel = {}
    for video in data["videos"]:
        by_channel.setdefault(video["channel"], []).append(video)
    done = set()
    if Path(output).is_file():
        for line in Path(output).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            done.add((row["id"], row["streamer"]))
    detector = framing.face_detector()
    measured = 0
    with open(output, "a", encoding="utf-8") as handle:
        for video in pick_sample(data["videos"]):
            identifier = video_id(video)
            if (identifier, video["streamer"]) in done:
                continue
            picture = download_thumbnail(identifier)
            if picture is None:
                continue
            row = {"id": identifier, "streamer": video["streamer"], "channel": video["channel"],
                   "views": video["views"], "published": video["published"], "seconds": video["seconds"],
                   "relative_views": relative_views(video, by_channel[video["channel"]])}
            row.update(measure_thumbnail(picture, detector))
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            measured += 1
            time.sleep(pause)
    return measured


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def load_rows(path=OUTPUT_FILE):
    """
    Read the measured Shorts.

    Args:
        path (Path): The JSON-lines file.

    Returns:
        list[dict]: One row per measured Short.
    """
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def share_table(rows):
    """
    Count each layout's share among a group of Shorts.

    Args:
        rows (list[dict]): Measured Shorts.

    Returns:
        dict: layout → share (0-1).
    """
    shares = {}
    for layout in LAYOUTS:
        count = 0
        for row in rows:
            if row["layout"] == layout:
                count += 1
        shares[layout] = round(count / max(1, len(rows)), 3)
    return shares


def top_and_rest(rows, top_share=0.1):
    """
    Split a streamer's Shorts into the most-viewed 10% and the rest (by raw views).

    Args:
        rows (list[dict]): One streamer's measured Shorts.
        top_share (float): The share counted as "top".

    Returns:
        tuple: (top rows, rest rows).
    """
    ordered = sorted(rows, key=views_of, reverse=True)
    cut = max(1, int(len(ordered) * top_share))
    return ordered[:cut], ordered[cut:]


def views_of(row):
    """Sort key: raw views."""
    return row["views"]


def within_channel_layouts(rows, minimum=3):
    """
    Compare layouts INSIDE channels that use more than one (the fair comparison).

    For each channel and each pair of layouts it used at least `minimum` times,
    the layout with the higher median relative views gets a "win".

    Args:
        rows (list[dict]): Measured Shorts.
        minimum (int): Shorts needed per layout inside a channel.

    Returns:
        dict: "a vs b" → {"a": wins, "b": wins, "channels": n}.
    """
    by_channel = {}
    for row in rows:
        by_channel.setdefault(row["channel"], {}).setdefault(row["layout"], []).append(row["relative_views"])
    results = {}
    for layouts in by_channel.values():
        usable = []
        for layout in LAYOUTS:
            if len(layouts.get(layout, [])) >= minimum:
                usable.append(layout)
        for first_number in range(len(usable)):
            for second_number in range(first_number + 1, len(usable)):
                first = usable[first_number]
                second = usable[second_number]
                key = f"{first} vs {second}"
                entry = results.setdefault(key, {first: 0, second: 0, "channels": 0})
                entry["channels"] += 1
                if statistics.median(layouts[first]) >= statistics.median(layouts[second]):
                    entry[first] += 1
                else:
                    entry[second] += 1
    return results


def within_channel_split(rows, key, minimum=6):
    """
    Inside each channel, compare the Shorts with a bigger `key` with those with a smaller one.

    Args:
        rows (list[dict]): Measured Shorts.
        key (str): A number field, e.g. "face_height" or "blur_share".
        minimum (int): Shorts a channel needs to be compared.

    Returns:
        dict: {"higher_wins": channels where the bigger half had higher median relative views,
               "lower_wins": the opposite, "channels": n}.
    """
    by_channel = {}
    for row in rows:
        by_channel.setdefault(row["channel"], []).append(row)
    higher = 0
    lower = 0
    for channel_rows in by_channel.values():
        if len(channel_rows) < minimum:
            continue
        values = []
        for row in channel_rows:
            values.append(row[key] or 0.0)
        middle = statistics.median(values)
        big = []
        small = []
        for row in channel_rows:
            if (row[key] or 0.0) > middle:
                big.append(row["relative_views"])
            else:
                small.append(row["relative_views"])
        if not big or not small:
            continue
        if statistics.median(big) > statistics.median(small):
            higher += 1
        else:
            lower += 1
    return {"higher_wins": higher, "lower_wins": lower, "channels": higher + lower}


def report_text(rows):
    """
    Write the layout study's tables as Markdown.

    Args:
        rows (list[dict]): Measured Shorts.

    Returns:
        str: The report.
    """
    lines = ["# YouTube Shorts layout study (2026-11-27)", "",
             f"{len(rows)} Shorts about our streamers, measured from their cover frames. "
             "Relative views = views ÷ the channel's median for Shorts posted within ±15 days.", "",
             "## Layout shares per streamer: all Shorts vs the most-viewed 10%", "",
             "| Streamer | Shorts | Channels | " + " | ".join(LAYOUTS) + " | Top 10%: " + " | ".join(LAYOUTS) + " |",
             "|---|---|---|" + "---|" * (len(LAYOUTS) * 2)]
    by_streamer = {}
    for row in rows:
        by_streamer.setdefault(row["streamer"], []).append(row)
    for streamer, group in sorted(by_streamer.items()):
        channels = set()
        for row in group:
            channels.add(row["channel"])
        top, _ = top_and_rest(group)
        everyone = share_table(group)
        best = share_table(top)
        cells = []
        for layout in LAYOUTS:
            cells.append(f"{everyone[layout]:.0%}")
        for layout in LAYOUTS:
            cells.append(f"{best[layout]:.0%}")
        lines.append(f"| {streamer} | {len(group)} | {len(channels)} | " + " | ".join(cells) + " |")
    lines += ["", "## Median relative views by layout (all streamers)", "",
              "| Layout | Shorts | Median relative views | Median face height |", "|---|---|---|---|"]
    for layout in LAYOUTS:
        values = []
        faces = []
        for row in rows:
            if row["layout"] == layout:
                values.append(row["relative_views"])
                faces.append(row["face_height"])
        if values:
            lines.append(f"| {layout} | {len(values)} | {statistics.median(values):.2f} | {statistics.median(faces):.2f} |")
    lines += ["", "## Inside channels that use two layouts (the fair comparison)", "",
              "| Pair | Channels | Wins |", "|---|---|---|"]
    for pair, entry in sorted(within_channel_layouts(rows).items()):
        wins = []
        for name, value in entry.items():
            if name != "channels":
                wins.append(f"{name} {value}")
        lines.append(f"| {pair} | {entry['channels']} | {' / '.join(wins)} |")
    lines += ["", "## Inside each channel: bigger vs smaller (median split)", "",
              "| Measure | Channels | Bigger did better | Smaller did better |", "|---|---|---|---|"]
    for key in ("face_height", "picture_share", "fill_share", "faces"):
        result = within_channel_split(rows, key)
        lines.append(f"| {key} | {result['channels']} | {result['higher_wins']} | {result['lower_wins']} |")
    return "\n".join(lines) + "\n"


def main(arguments=None):
    """
    Command line: `collect` measures the covers, `report` writes the tables.

    Args:
        arguments (list[str] or None): Command-line words.

    Returns:
        int: 0 when it worked.
    """
    parser = argparse.ArgumentParser(description="Which layouts do the most-viewed clips use?")
    parser.add_argument("command", choices=["collect", "report"])
    options = parser.parse_args(arguments)
    if options.command == "collect":
        print(f"Measured {collect()} Shorts → {OUTPUT_FILE}")
        return 0
    REPORT_FILE.write_text(report_text(load_rows()), encoding="utf-8")
    print(f"Report: {REPORT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
