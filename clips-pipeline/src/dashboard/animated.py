"""Read the animated-shorts project from disk so the dashboard can show it.

The two projects never share code. This file only reads what the other one saves:
  shorts/<name>/short.json   title, stage, summary, next step, video name and sources
  shorts/<name>/script.md    the narration
  renders/*.mp4              finished videos
Nothing here changes the animated project.
"""

import json
import re
from pathlib import Path

import yaml

from src.dashboard import settings

# The steps of making a short, in order, with the words shown on the page.
STAGES = [("story", "Story"), ("script", "Script"), ("voice", "Voice"),
          ("animation", "Animation"), ("finished", "Finished")]


def animated_folder():
    """Return the animated project's folder, from animated_shorts.folder in config/dashboard.yaml, or None."""
    if not settings.SETTINGS_PATH.exists():
        return None
    config = yaml.safe_load(settings.SETTINGS_PATH.read_text(encoding="utf-8")) or {}
    folder = config.get("animated_shorts", {}).get("folder")
    if not folder:
        return None
    # A relative folder starts at the clips project, so "../animated-shorts" is the neighbour.
    return (settings.PROJECT_ROOT / folder).resolve()


def render_file(name):
    """Return the MP4 called name inside renders/, or None if the name is unsafe or the file is missing."""
    folder = animated_folder()
    if folder is None or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}\.mp4", str(name)):
        return None
    renders = folder / "renders"
    video = (renders / name).resolve()
    # resolve() follows shortcuts, so a link pointing outside renders/ is refused too.
    if not video.is_relative_to(renders) or not video.is_file():
        return None
    return video


def stage_steps(stage):
    """Return the stages as {"label", "state"} rows, where state is done, current or later."""
    names = [name for name, label in STAGES]
    current = names.index(stage) if stage in names else 0
    steps = []
    for position, (name, label) in enumerate(STAGES):
        if position < current or stage == "finished":
            state = "done"
        elif position == current:
            state = "current"
        else:
            state = "later"
        steps.append({"label": label, "state": state})
    return steps


def read_short(folder):
    """Return one short's details for the page, or None if its short.json is missing or broken."""
    try:
        details = json.loads((folder / "short.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(details, dict):
        return None
    sources = []
    for link in details.get("sources", []):
        # Only normal web links may become clickable.
        if str(link).startswith("https://"):
            sources.append(link)
    video = details.get("video", "")
    has_video = render_file(video) is not None
    return {
        "key": folder.name,
        "title": details.get("title") or folder.name,
        "summary": details.get("summary", ""),
        "next_step": details.get("next_step", ""),
        "stage": details.get("stage", "story"),
        "steps": stage_steps(details.get("stage", "story")),
        "video": video if has_video else None,
        "sources": sources,
    }


def list_shorts():
    """Return every short: unfinished ones first, then by title. Empty when the project is not here."""
    folder = animated_folder()
    if folder is None or not (folder / "shorts").is_dir():
        return []
    shorts = []
    for short_folder in (folder / "shorts").iterdir():
        short = read_short(short_folder) if short_folder.is_dir() else None
        if short:
            shorts.append(short)
    shorts.sort(key=lambda short: (short["stage"] == "finished", short["title"]))
    return shorts


def find_short(key):
    """Return one short with its script paragraphs added, or None if there is no short with that key."""
    for short in list_shorts():
        if short["key"] == key:
            script = animated_folder() / "shorts" / key / "script.md"
            text = script.read_text(encoding="utf-8") if script.is_file() else ""
            short["script"] = [part.strip() for part in text.split("\n\n") if part.strip()]
            return short
    return None
