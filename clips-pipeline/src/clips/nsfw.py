# =============================================================
# src/clips/nsfw.py — spot adult (NSFW) pictures in a clip's frames
#
# Why: streamers react to other people's videos, photos and websites. A
# frame with nudity would get the account a strike, so the content safety
# filter (safety.py) scores sampled frames before a clip can be approved
# automatically.
#
# How: Yahoo's "open_nsfw" picture classifier (BSD 2-Clause licence, so
# commercial use is allowed; 23 MB; runs on the CPU through OpenCV, which
# the project already uses). It answers with one number per picture:
# 0 = safe, 1 = adult content. Nothing is sent anywhere and nothing costs
# money.
#
# Honest limits: the model was trained on photographs. It can miss
# drawings and small pictures inside the stream, and it sometimes scores
# harmless frames high (a lot of skin tone or pink light). That is why a
# high score only sends the clip to the owner's review queue.
# =============================================================

from pathlib import Path

from src.clips.local_models import fetch_model

MODEL_PATH = Path("models") / "nsfw" / "open_nsfw.onnx"
# An ONNX conversion of Yahoo's original Caffe model (same weights, same licence).
MODEL_URL = "https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/open_nsfw.onnx"
MODEL_SHA256 = "922b01d7b5b1b6aea5875c36564f5e13bdcf4e945b13175ae42bdf7fea5b44c7"

# The model looks at a 224x224 picture with these average colours taken
# away (blue, green, red), exactly as it was trained.
PICTURE_SIZE = 224
AVERAGE_COLOUR = (104.0, 117.0, 123.0)

_model = None


def nsfw_model():
    """
    Load the classifier (once per process).

    Returns:
        cv2.dnn.Net or None: The model, or None when OpenCV or the model file
        is not available (the check is then reported as "not available").
    """
    global _model
    if _model is not None:
        return _model
    try:
        import cv2
    except ImportError:
        return None
    if not fetch_model(MODEL_PATH, MODEL_URL, MODEL_SHA256):
        return None
    _model = cv2.dnn.readNetFromONNX(str(MODEL_PATH))
    return _model


def score_picture(picture):
    """
    Score one picture.

    Args:
        picture (numpy array): A picture in OpenCV's BGR colour order.

    Returns:
        float or None: 0.0 (safe) to 1.0 (adult content); None when the model
        is not available.
    """
    model = nsfw_model()
    if model is None:
        return None
    import cv2
    import numpy as np

    small = cv2.resize(picture, (PICTURE_SIZE, PICTURE_SIZE)).astype(np.float32)
    small = small - np.array(AVERAGE_COLOUR, dtype=np.float32)
    # This model wants one picture as (1, height, width, colours).
    model.setInput(small[None])
    answer = model.forward()
    return float(answer[0][1])


def score_frame(frame):
    """
    Score a whole stream frame AND its middle half.

    A stream frame is busy (game, chat, webcam), so a photo in the middle
    of it is only a small part of the whole picture. Scoring the middle on
    its own as well gives such a photo a fairer chance of being noticed.

    Args:
        frame (numpy array): A video frame (BGR).

    Returns:
        float or None: The higher of the two scores, or None without the model.
    """
    whole = score_picture(frame)
    if whole is None:
        return None
    height, width = frame.shape[:2]
    middle = frame[height // 4: 3 * height // 4, width // 4: 3 * width // 4]
    return max(whole, score_picture(middle))
