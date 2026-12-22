"""Measure a whole media file, including the audio and video streams."""

import subprocess


def duration_seconds(path, timeout=None):
    """Return the container length in seconds. Raise on unreadable input or a caller's timeout."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, timeout=timeout, check=True,
    )
    return float(result.stdout.strip())
