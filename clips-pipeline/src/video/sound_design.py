# Measure the loudness and peak of a finished clip with FFmpeg.

import re
import subprocess


def measure_loudness(audio_path):
    """
    Measure a file's loudness the way social platforms do (EBU R128).

    Args:
        audio_path (str): Any audio or video file.

    Returns:
        dict: {"lufs": integrated loudness, "true_peak": highest peak in dBTP}.
              Values are None if they could not be measured.
    """
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-i", audio_path,
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    # The summary at the end of FFmpeg's log holds the final numbers.
    summary = result.stderr[result.stderr.rfind("Summary:"):]
    lufs = re.search(r"I:\s+(-?[\d.]+) LUFS", summary)
    peak = re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary)
    return {"lufs": float(lufs.group(1)) if lufs else None,
            "true_peak": float(peak.group(1)) if peak else None}
