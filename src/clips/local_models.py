# =============================================================
# src/clips/local_models.py — download a free local model file once
#
# Several checks run small AI models on this computer (no paid
# service): reading text on screen, spotting adult pictures. Their
# files are too big for git, so each one is downloaded the first time
# it is needed and then kept in the models/ folder.
#
# Every download is compared with a known fingerprint (SHA-256), so a
# changed or broken file is never used.
# =============================================================

import hashlib
import os
from pathlib import Path


def file_fingerprint(path):
    """
    Work out the SHA-256 fingerprint of a file.

    Args:
        path (Path or str): The file.

    Returns:
        str: 64 hexadecimal characters; two files with the same content always
             give the same answer.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        # Read in pieces so a large model file never has to fit in memory at once.
        while True:
            piece = file.read(1024 * 1024)
            if not piece:
                break
            digest.update(piece)
    return digest.hexdigest()


def fetch_model(path, url, sha256):
    """
    Make sure a model file is on disk, downloading it the first time.

    Args:
        path (Path or str): Where the file lives, e.g. "models/ocr/detect.onnx".
        url (str): Where to download it from.
        sha256 (str): The fingerprint the file must have.

    Returns:
        bool: True when the file is there and is the expected one. False when
              it could not be downloaded or was not the expected file (the
              caller then reports the check as "not available").
    """
    import httpx

    path = Path(path)
    if path.is_file():
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    # Download to a ".part" name first, so a half-finished download is never
    # mistaken for the real file.
    partial = path.with_suffix(path.suffix + ".part")
    try:
        response = httpx.get(url, follow_redirects=True, timeout=180)
        response.raise_for_status()
        partial.write_bytes(response.content)
    except (httpx.HTTPError, OSError):
        partial.unlink(missing_ok=True)
        return False
    if file_fingerprint(partial) != sha256:
        partial.unlink(missing_ok=True)
        return False
    os.replace(partial, path)
    return True
