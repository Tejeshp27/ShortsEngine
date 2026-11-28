# =============================================================
# src/clips/layout_preview.py — a picture of a streamer's layout to
#                               approve or adjust before it is used
#
# Command line (see src/clips/__main__.py):
#   python -m src.clips --channel twitch_clips layout-preview jasontheween
#   python -m src.clips --channel twitch_clips layout-approve jasontheween
#
# layout-preview finds the streamer's newest saved video, detects the
# webcam box if the profile (streamers/<username>.yaml) has none (or with
# --redetect), saves the profile with approved: false, and writes
# output/layout_previews/<username>.png:
#   left  — a source frame with the webcam box outlined in red,
#   right — the 1080x1920 frame the clips would get, with the hook and
#           caption areas marked.
# To adjust the box, edit facecam x/y/width/height in the profile and run
# layout-preview again (without --redetect); then run layout-approve.
# =============================================================

from pathlib import Path

from src.clips import facecam
from src.clips.settings import find_approved_streamer
from src.video.clip_layout import SPLIT, facecam_panel, plan_for_mode, text_blocks

PREVIEW_FOLDER = Path("output") / "layout_previews"
# Seconds of video searched for the webcam (from the start of the file).
SEARCH_SECONDS = 120
SOURCE_WIDTH_ON_SHEET = 960
OUTPUT_WIDTH_ON_SHEET = 540


def pick_frame_time(samples, box, face):
    """
    Choose a moment to show: one where the streamer's face is in the box, if any.

    Args:
        samples (list[dict]): From facecam.read_samples() (times from 0).
        box (dict or None): Webcam box (fractions).
        face (dict or None): The streamer's median face.

    Returns:
        float: Seconds into the video.
    """
    if not samples:
        return 1.0
    if box is not None:
        for sample in samples[len(samples) // 3:]:
            if facecam.any_similar_face(sample["faces"], face, box):
                return sample["time"]
    return samples[len(samples) // 2]["time"]


def detect_for_preview(source, details, settings, username, profile, redetect):
    """
    Get the webcam box to preview: the saved one, or a fresh detection.

    Args:
        source (str): The video.
        details (dict): From probe_video(source) (width, height).
        settings (ClipChannelSettings): Framing settings.
        username (str): The streamer's login.
        profile (dict or None): The saved profile.
        redetect (bool): True = detect again even when a box is saved.

    Returns:
        dict: {"box", "face", "samples", "message"}.
    """
    framing_settings = settings.framing
    end = SEARCH_SECONDS
    length = facecam.video_length(source)
    if length > 0:
        end = min(length, SEARCH_SECONDS)
    samples = facecam.read_samples(source, 0.0, end, framing_settings.sample_every_seconds)
    if profile is not None and profile["facecam"] is not None and not redetect:
        face = facecam.find_streamer_face(samples, framing_settings.full_camera_face_height)
        return {"box": profile["facecam"], "face": face, "samples": samples,
                "message": f"Showing the saved box from {profile['path']}."}
    detection = facecam.detect_facecam_box(samples, framing_settings.full_camera_face_height,
                                           framing_settings.facecam_padding)
    if detection is None:
        return {"box": None, "face": None, "samples": samples,
                "message": "No webcam face found in the first two minutes. If this streamer has no webcam, set "
                           "default_layout: fit in the profile; otherwise type the box in by hand."}
    path = facecam.save_profile(framing_settings.profiles_directory,
                                facecam.new_profile(username, detection, source, details["width"],
                                                    details["height"], profile))
    return {"box": detection["box"], "face": detection["face"], "samples": samples,
            "message": f"Detected a webcam box ({detection['found_by']}) and saved it to {path} (approved: false)."}


def draw_preview(source_frame, output_frame, plan, box, positions, title):
    """
    Put the source frame (with the box) and the output frame side by side.

    Args:
        source_frame (PIL.Image): The full source frame.
        output_frame (PIL.Image): The 1080x1920 output frame.
        plan (dict): The plan drawn.
        box (dict or None): Webcam box (fractions).
        positions (dict): {"hook_y", "caption_y"} for the plan.
        title (str): Text written at the top.

    Returns:
        PIL.Image: The preview picture.
    """
    from PIL import Image, ImageDraw

    from src.video.animation.drawing import get_font

    marked = output_frame.convert("RGBA")
    overlay = Image.new("RGBA", marked.size, (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    for block in text_blocks(positions):
        overlay_draw.rectangle([60, block["top"], 1020, block["bottom"]], fill=(255, 220, 0, 70),
                               outline=(255, 220, 0, 220), width=4)
        overlay_draw.text((80, block["top"] + 8), block["name"], font=get_font(40), fill=(255, 220, 0, 255))
    marked = Image.alpha_composite(marked, overlay).convert("RGB")

    scale = SOURCE_WIDTH_ON_SHEET / source_frame.width
    small_source = source_frame.resize((SOURCE_WIDTH_ON_SHEET, int(source_frame.height * scale)))
    if box is not None:
        draw = ImageDraw.Draw(small_source)
        draw.rectangle([box["left"] * small_source.width, box["top"] * small_source.height,
                        box["right"] * small_source.width - 1, box["bottom"] * small_source.height - 1],
                       outline=(255, 60, 60), width=4)
    small_output = marked.resize((OUTPUT_WIDTH_ON_SHEET, int(OUTPUT_WIDTH_ON_SHEET * 1920 / 1080)))
    width = SOURCE_WIDTH_ON_SHEET + OUTPUT_WIDTH_ON_SHEET + 60
    height = small_output.height + 120
    sheet = Image.new("RGB", (width, height), (24, 24, 24))
    sheet.paste(small_source, (20, 100))
    sheet.paste(small_output, (SOURCE_WIDTH_ON_SHEET + 40, 100))
    draw = ImageDraw.Draw(sheet)
    draw.text((20, 24), title, font=get_font(32), fill=(255, 255, 255))
    lines = ["Red box = the webcam area copied to the top (the whole stream is shown below it).",
             "Yellow = where the hook and captions go."]
    if box is not None:
        values = facecam.box_as_yaml_values(box)
        lines.append(f"facecam: x={values['x']} y={values['y']} width={values['width']} height={values['height']}")
    for number, line in enumerate(lines):
        draw.text((20, 120 + small_source.height + 20 + 36 * number), line, font=get_font(24, "bold"),
                  fill=(220, 220, 220))
    return sheet


def make_layout_preview(username, settings, video=None, at_seconds=None, redetect=False):
    """
    Make the preview picture for one streamer (and a profile if none exists).

    Args:
        username (str): The streamer's login.
        settings (ClipChannelSettings): Channel settings.
        video (str or None): Video to use; None = the streamer's newest saved video.
        at_seconds (float or None): Moment to show; None = picked automatically.
        redetect (bool): Detect the box again even when one is saved.

    Returns:
        dict: {"preview": path, "message": str, "box": fractions or None, "approved": bool}.

    Raises:
        ValueError: When there is no video for this streamer.
    """
    from PIL import Image

    from src.clips.layout_check import read_rgb_frame
    from src.video.clip_render import positions_for, probe_video, render_layout_frame, text_heights

    streamer = find_approved_streamer(settings, username)
    source = video or facecam.latest_source_for(streamer.username)
    if not source:
        raise ValueError(f"No saved video of {streamer.username} was found. Pass one with --video FILE.")
    directory = settings.framing.profiles_directory
    profile = facecam.load_profile(directory, streamer.username)
    details = probe_video(source)
    found = detect_for_preview(source, details, settings, streamer.username, profile, redetect)
    seconds = at_seconds
    if seconds is None:
        seconds = pick_frame_time(found["samples"], found["box"], found["face"])
    box_pixels = None
    mode = "fit"
    if found["box"] is not None:
        box_pixels = facecam.box_to_pixels(found["box"], details["width"], details["height"])
        mode = SPLIT
    plan = plan_for_mode(mode, details["width"], details["height"], settings.layout, box_pixels)
    output_frame = render_layout_frame(source, seconds, plan, settings)
    raw = read_rgb_frame(source, seconds, details["width"], details["height"])
    if raw is None:
        raise ValueError(f"Could not read a frame of {source} at {seconds:.1f} s.")
    source_frame = Image.fromarray(raw)
    caption_height, hook_height = text_heights(settings)
    positions = positions_for(plan, settings, caption_height, hook_height)
    profile = facecam.load_profile(directory, streamer.username)
    approved = bool(profile and profile["approved"])
    status = "NOT approved yet"
    if approved:
        status = "approved"
    title = f"{streamer.username}: {plan['mode']} layout, box {status} — {Path(source).name} at {seconds:.1f} s"
    picture = draw_preview(source_frame, output_frame, plan, found["box"], positions, title)
    PREVIEW_FOLDER.mkdir(parents=True, exist_ok=True)
    path = PREVIEW_FOLDER / f"{streamer.username.lower()}.png"
    picture.save(path)
    camera = facecam_panel(plan)
    if camera is not None:
        found["message"] += f" Facecam shown {camera['zoom']:.1f}x."
    return {"preview": str(path), "message": found["message"], "box": found["box"], "approved": approved}
