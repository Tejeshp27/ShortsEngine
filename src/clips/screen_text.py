# =============================================================
# src/clips/screen_text.py — read the text on a video frame and look
#                            for personal information in it
#
# Why: a stream sometimes shows things that must never be reposted: an
# email address, a phone number, a home address, a card number, the
# streamer's IP address, or somebody's private messages. The content
# safety filter (safety.py) samples frames from each clip and asks this
# file what text is on them.
#
# How (all free, all on this computer, through OpenCV, which the project
# already uses for face detection):
#   1. A text DETECTOR finds where the lines of text are
#      (PP-OCRv3 "DB" detector from the OpenCV model zoo, Apache-2.0, 2 MB).
#   2. A text RECOGNISER reads each line
#      (PaddleOCR's English PP-OCRv3 recogniser, Apache-2.0, 9 MB).
#   3. Plain regular expressions look for emails, phone numbers and so on
#      in the lines that were read.
#
# Reading small text is never perfect, so every finding sends the clip
# to the owner's review queue; nothing is thrown away because of it.
# =============================================================

import math
import re
from pathlib import Path

from src.clips.local_models import fetch_model

MODEL_FOLDER = Path("models") / "ocr"
DETECTOR_PATH = MODEL_FOLDER / "text_detection_en_ppocrv3_2023may.onnx"
DETECTOR_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/text_detection_ppocr/"
                "text_detection_en_ppocrv3_2023may.onnx")
DETECTOR_SHA256 = "03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587"
RECOGNISER_PATH = MODEL_FOLDER / "en_PP-OCRv3_rec_infer.onnx"
RECOGNISER_URL = "https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv3/en_PP-OCRv3_rec_infer.onnx"
RECOGNISER_SHA256 = "ef7abd8bd3629ae57ea2c28b425c1bd258a871b93fd2fe7c433946ade9b5d9ea"

# The characters the recogniser can write, in the model's own order: output
# number 1 is "0", number 2 is "1" and so on (number 0 means "nothing here").
# It is PaddleOCR's English list: the codes 48-126 ("0" to "~"), then 33-47
# ("!" to "/"). Any higher number is a space.
CHARACTERS = [chr(code) for code in range(48, 127)] + [chr(code) for code in range(33, 48)]

# The detector looks at the frame shrunk so its longest side is this many
# pixels (both sides must be multiples of 32 for the model).
DETECT_LONGEST_SIDE = 1280
# The recogniser reads lines scaled to this height; the width follows the line.
LINE_HEIGHT = 48
LINE_MAX_WIDTH = 1600
# Text lines lower than this (in source pixels) are too small to read.
MIN_LINE_PIXELS = 10
# A line the recogniser is less sure about than this is ignored (noise).
MIN_CONFIDENCE = 0.6
# At most this many lines are read per frame (a chat-heavy frame has ~80).
MAX_LINES_PER_FRAME = 150

_detector = None
_recogniser = None


def text_models():
    """
    Load the text detector and recogniser (once per process).

    Returns:
        tuple or None: (detector, recogniser), or None when OpenCV or a model
        file is not available. Callers then report the check as "not available".
    """
    global _detector, _recogniser
    if _detector is not None and _recogniser is not None:
        return _detector, _recogniser
    try:
        import cv2
    except ImportError:
        return None
    if not fetch_model(DETECTOR_PATH, DETECTOR_URL, DETECTOR_SHA256):
        return None
    if not fetch_model(RECOGNISER_PATH, RECOGNISER_URL, RECOGNISER_SHA256):
        return None
    detector = cv2.dnn.TextDetectionModel_DB(str(DETECTOR_PATH))
    # Settings from the OpenCV model zoo's example for this detector.
    detector.setBinaryThreshold(0.3)
    detector.setPolygonThreshold(0.5)
    detector.setMaxCandidates(MAX_LINES_PER_FRAME * 2)
    detector.setUnclipRatio(2.0)
    _detector = detector
    _recogniser = cv2.dnn.readNetFromONNX(str(RECOGNISER_PATH))
    return _detector, _recogniser


def detector_size(width, height):
    """
    Choose the size the detector looks at a frame in.

    Args:
        width (int): Frame width in pixels.
        height (int): Frame height in pixels.

    Returns:
        tuple: (width, height), the longest side about 1280 and both sides
               multiples of 32 (the model needs that).

    Example:
        detector_size(1920, 1080)  # → (1280, 736)
    """
    scale = DETECT_LONGEST_SIDE / max(width, height)
    # Round UP to the next multiple of 32, so the picture is never squeezed smaller than asked.
    new_width = max(32, math.ceil(width * scale / 32) * 32)
    new_height = max(32, math.ceil(height * scale / 32) * 32)
    return new_width, new_height


def decode_line(scores):
    """
    Turn the recogniser's raw output for one line into text.

    The model gives, for each small step from left to right, a chance for
    every character. The same character over several steps is ONE letter,
    and the "nothing here" answer separates repeated letters (this way of
    reading is called CTC decoding).

    Args:
        scores (numpy array): Shape (steps, characters) with chances 0-1.

    Returns:
        tuple: (text, confidence) where confidence is the average chance of
               the characters that were kept (0 when nothing was read).
    """
    letters = []
    chances = []
    previous = 0
    for step in scores:
        best = int(step.argmax())
        if best != 0 and best != previous:
            if best - 1 < len(CHARACTERS):
                letters.append(CHARACTERS[best - 1])
            else:
                letters.append(" ")
            chances.append(float(step[best]))
        previous = best
    text = "".join(letters).strip()
    if not chances:
        return "", 0.0
    return text, sum(chances) / len(chances)


def read_frame_text(frame):
    """
    Read every line of text on one video frame.

    Args:
        frame (numpy array): A picture in OpenCV's BGR colour order.

    Returns:
        list[str] or None: The lines that were read (top to bottom), or None
        when the text models are not available.
    """
    models = text_models()
    if models is None:
        return None
    import cv2

    detector, recogniser = models
    height, width = frame.shape[:2]
    detector.setInputParams(1.0 / 255.0, detector_size(width, height),
                            (122.67891434, 116.66876762, 104.00698793), True)
    boxes, _ = detector.detectTextRectangles(frame)
    found = []
    for box in list(boxes)[:MAX_LINES_PER_FRAME]:
        # Each box is a (possibly slightly turned) rectangle; a straight
        # cut-out around it is enough for on-screen text.
        corners = cv2.boxPoints(box)
        left = max(0, int(corners[:, 0].min()))
        right = min(width, int(corners[:, 0].max()))
        top = max(0, int(corners[:, 1].min()))
        bottom = min(height, int(corners[:, 1].max()))
        if bottom - top < MIN_LINE_PIXELS or right - left < MIN_LINE_PIXELS:
            continue
        line = frame[top:bottom, left:right]
        line_width = int(round((right - left) * LINE_HEIGHT / (bottom - top)))
        line_width = max(LINE_HEIGHT, min(LINE_MAX_WIDTH, line_width))
        blob = cv2.dnn.blobFromImage(line, 1 / 127.5, (line_width, LINE_HEIGHT), (127.5, 127.5, 127.5),
                                     swapRB=False)
        recogniser.setInput(blob)
        scores = recogniser.forward()
        text, confidence = decode_line(scores.reshape(-1, scores.shape[-1]))
        if text and confidence >= MIN_CONFIDENCE:
            found.append((top, left, text))
    found.sort()
    lines = []
    for _, _, text in found:
        lines.append(text)
    return lines


# ---------------------------------------------------------------------------
# Looking for personal information in the lines that were read
# ---------------------------------------------------------------------------

EMAIL = re.compile(r"[A-Za-z0-9._%+-]{2,}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# A US-style phone number WITH separators: (555) 123-4567, 555-123-4567,
# +1 555.123.4567. Plain runs of digits (viewer counts, scores) do not match.
PHONE = re.compile(r"(?<![\d.])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![\d.])")
# "1428 Elm Street": a house number, one to three words, then a street word.
ADDRESS = re.compile(r"\b\d{1,5}\s+(?:[A-Za-z][A-Za-z.'-]*\s+){1,3}"
                     r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Court|Ct|Place|Pl|"
                     r"Terrace|Circle|Highway|Hwy|Parkway|Pkwy)\b", re.IGNORECASE)
# Sixteen digits in four groups, as printed on a payment card.
CARD = re.compile(r"(?<!\d)(?:\d{4}[\s-]){3}\d{4}(?!\d)")
# Four numbers with dots, e.g. 73.162.4.19 (checked further in ip_addresses()).
IP_ADDRESS = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])")


def mask_middle(text):
    """
    Hide the middle of a found value, so the safety record itself does not
    store somebody's full email or phone number.

    Args:
        text (str): For example "john.smith42@gmail.com".

    Returns:
        str: For example "joh****************com".
    """
    if len(text) <= 6:
        return text[:1] + "*" * (len(text) - 1)
    return text[:3] + "*" * (len(text) - 6) + text[-3:]


def ip_addresses(line):
    """
    Find real-looking internet addresses in a line of text.

    Args:
        line (str): One line read from the screen.

    Returns:
        list[str]: Addresses such as "73.162.4.19". Version numbers and other
                   look-alikes are left out: every part must be 0-255, and
                   addresses starting with 0 or 127 (not real ones) are skipped.
    """
    found = []
    for match in IP_ADDRESS.finditer(line):
        parts = []
        for part in match.groups():
            parts.append(int(part))
        if max(parts) > 255 or parts[0] in (0, 127):
            continue
        # "1.2.3.4" style version numbers: all parts tiny. Real home
        # addresses almost never look like that.
        if max(parts) < 10:
            continue
        found.append(match.group(0))
    return found


def find_personal_info(lines, markers=None):
    """
    Look for personal information in the text read from one frame.

    Args:
        lines (list[str]): Lines from read_frame_text().
        markers (list[str] or None): Lower-case phrases that mean a private
            conversation is on screen (from config/safety.yaml).

    Returns:
        list[dict]: One entry per finding: {"kind", "text", "certain"}.
            kind: "email", "phone", "address", "card_number", "ip_address"
                  or "private_message".
            text: What was found, with its middle hidden.
            certain: True for a definite pattern (email, phone...), False for
                     a "please look" hint (a private-message marker).

    Example:
        find_personal_info(["Call (555) 867-5309"])
        # → [{"kind": "phone", "text": "(55********309", "certain": True}]
    """
    findings = []
    patterns = [("email", EMAIL), ("phone", PHONE), ("address", ADDRESS), ("card_number", CARD)]
    for line in lines:
        for kind, pattern in patterns:
            for match in pattern.finditer(line):
                findings.append({"kind": kind, "text": mask_middle(match.group(0)), "certain": True})
        for address in ip_addresses(line):
            findings.append({"kind": "ip_address", "text": mask_middle(address), "certain": True})
        lowered = line.lower()
        for marker in markers or []:
            if marker in lowered:
                findings.append({"kind": "private_message", "text": marker, "certain": False})
                break   # one finding per line is enough ("direct message" is inside "direct messages")
    return findings
