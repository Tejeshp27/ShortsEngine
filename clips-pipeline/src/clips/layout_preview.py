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
# --redetect), saves only a proposal, and writes
# output/layout_previews/<username>.png:
#   left  — a source frame with the webcam box outlined in red,
#   right — the 1080x1920 frame the clips would get (with this streamer's
#           profile choices: blurred duplicate webcam, focus mode), with the
#           hook and caption areas and the platform safe zone marked;
#   below — the webcam type, the profile choices and the streamer's
#           permission note from the channel config.
# To adjust the box, edit facecam x/y/width/height in the profile and run
# layout-preview again (without --redetect); then run layout-approve.
# =============================================================

from pathlib import Path

from src.clips import facecam
from src.clips.settings import find_approved_streamer
from src.video.clip_layout import OUTPUT_HEIGHT, OUTPUT_WIDTH, SPLIT, facecam_panel, text_blocks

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
    if profile and not redetect and profile["default_layout"] != SPLIT:
        return {"box": None, "face": None, "samples": samples, "message": "Showing the fixed layout."}
    if profile is not None and profile["facecam"] is not None and not redetect:
        face = facecam.find_streamer_face(samples, framing_settings.full_camera_face_height, profile["facecam"])
        return {"box": profile["facecam"], "face": face, "samples": samples,
                "message": f"Showing the saved box from {profile['path']}."}
    detection = facecam.detect_facecam_box(samples, framing_settings.full_camera_face_height,
                                           framing_settings.facecam_padding)
    if detection is None:
        return {"box": None, "face": None, "samples": samples,
                "message": "No webcam face found in the first two minutes. If this streamer has no webcam, set "
                           "default_layout: fit in the profile; otherwise type the box in by hand."}
    proposal = dict(profile or {"username": username, "facecam": None, "approved": False})
    proposal["proposed_facecam"] = facecam.box_as_yaml_values(detection["box"])
    proposal["proposed_from"] = str(source)
    facecam.save_profile(framing_settings.profiles_directory, proposal)
    code = facecam.proposal_code(proposal)
    return {"box": detection["box"], "face": detection["face"], "samples": samples, "code": code,
            "message": f"Proposed webcam box. Approve this exact box with --proposed {code}."}


def draw_preview(source_frame, output_frame, plan, box, positions, title, details=None, safe_zone=None):
    """
    Put the source frame (with the box) and the output frame side by side.

    Args:
        source_frame (PIL.Image): The full source frame.
        output_frame (PIL.Image): The 1080x1920 output frame.
        plan (dict): The plan drawn.
        box (dict or None): Webcam box (fractions).
        positions (dict): {"hook_y", "caption_y"} for the plan.
        title (str): Text written at the top.
        details (list[str] or None): Extra lines written under the pictures.
        safe_zone (dict or None): {"top", "bottom", "left", "right"} outlined in cyan.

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
    if safe_zone:
        overlay_draw.rectangle([safe_zone["left"], safe_zone["top"], OUTPUT_WIDTH - safe_zone["right"],
                                OUTPUT_HEIGHT - safe_zone["bottom"]], outline=(0, 230, 255, 230), width=4)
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
    height = max(small_output.height + 120, 140 + small_source.height + 36 * (3 + len(details or [])))
    sheet = Image.new("RGB", (width, height), (24, 24, 24))
    sheet.paste(small_source, (20, 100))
    sheet.paste(small_output, (SOURCE_WIDTH_ON_SHEET + 40, 100))
    draw = ImageDraw.Draw(sheet)
    draw.text((20, 24), title, font=get_font(32), fill=(255, 255, 255))
    lines = ["Red box = the webcam area copied to the top (the whole stream is shown below it).",
             "Yellow = where the hook and captions go. Cyan = safe zone (outside it the apps' buttons cover the video)."]
    lines += details or []
    if box is not None:
        values = facecam.box_as_yaml_values(box)
        lines.append(f"facecam: x={values['x']} y={values['y']} width={values['width']} height={values['height']}")
    from src.video.animation.drawing import wrap_text

    # Lines are wrapped to the source picture's width so they never run onto the output frame.
    row = 0
    for line in lines:
        for piece in wrap_text(line, 24, SOURCE_WIDTH_ON_SHEET - 20, "bold"):
            draw.text((20, 120 + small_source.height + 20 + 34 * row), piece, font=get_font(24, "bold"),
                      fill=(220, 220, 220))
            row += 1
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
    directory = settings.framing.profiles_directory
    profile = facecam.load_profile(directory, streamer.username)
    candidates = [video]
    if not video:
        candidates = facecam.recent_sources_for(streamer.username)
    if not candidates:
        raise ValueError(f"No saved video of {streamer.username} was found. Pass one with --video FILE.")
    # Show a video where the webcam face really is on screen: the newest one
    # may be IRL, and a webcam box drawn over an IRL crowd cannot be judged.
    source = None
    for candidate in candidates:
        details = probe_video(candidate)
        found = detect_for_preview(candidate, details, settings, streamer.username, profile, redetect)
        source = candidate
        if found["box"] is None or found["face"] is not None or video:
            break
    seconds = at_seconds
    if seconds is None:
        seconds = pick_frame_time(found["samples"], found["box"], found["face"])
    box_pixels = None
    face_pixels = None
    mode = facecam.fixed_mode(settings, profile) or "fit"
    if found["box"] is not None:
        box_pixels = facecam.box_to_pixels(found["box"], details["width"], details["height"])
        mode = SPLIT
    if found["face"] is not None:
        face_pixels = facecam.box_to_pixels(facecam.face_box(found["face"]), details["width"], details["height"])
    # The same plan real clips get (profile choices, face padding, text band).
    profile = facecam.load_profile(directory, streamer.username)
    plan = facecam.plan_for_label(mode, box_pixels, settings, details["width"], details["height"], 0.5,
                                  face_pixels, profile)
    output_frame = render_layout_frame(source, seconds, plan, settings)
    raw = read_rgb_frame(source, seconds, details["width"], details["height"])
    if raw is None:
        raise ValueError(f"Could not read a frame of {source} at {seconds:.1f} s.")
    source_frame = Image.fromarray(raw)
    caption_height, hook_height = text_heights(settings)
    positions = positions_for(plan, settings, caption_height, hook_height)
    profile = facecam.load_profile(directory, streamer.username)
    approved = bool(profile and profile["approved"] and not found.get("code"))
    status = "NOT approved yet"
    if found.get("code"):
        status = f"proposal {found['code']}"
    if approved:
        status = "approved"
    title = f"{streamer.username}: {plan['mode']} layout, box {status} — {Path(source).name} at {seconds:.1f} s"
    lines = preview_details(streamer, profile, plan)
    layout_settings = settings.layout
    safe_zone = {"top": layout_settings.safe_top, "bottom": layout_settings.safe_bottom,
                 "left": layout_settings.safe_left, "right": layout_settings.safe_right}
    picture = draw_preview(source_frame, output_frame, plan, found["box"], positions, title, lines, safe_zone)
    PREVIEW_FOLDER.mkdir(parents=True, exist_ok=True)
    path = PREVIEW_FOLDER / f"{streamer.username.lower()}.png"
    picture.save(path)
    camera = facecam_panel(plan)
    if camera is not None:
        found["message"] += f" Facecam shown {camera['zoom']:.1f}x."
    return {"preview": str(path), "code": found.get("code"), "message": found["message"], "box": found["box"], "approved": approved}


def preview_details(streamer, profile, plan):
    """
    Write the lines under the preview: webcam type, profile choices and permission.

    Args:
        streamer (StreamerSettings): From the channel config (holds the permission note).
        profile (dict or None): The streamer's layout profile.
        plan (dict): The plan drawn.

    Returns:
        list[str]: Plain-English lines.
    """
    lines = []
    if profile is not None:
        hide = "blurred" if plan.get("hide_facecam") else "kept"
        lines.append(f"Webcam type: {profile['facecam_type']} · duplicate webcam in the gameplay: {hide} · "
                     f"gameplay: {profile['gameplay_mode']}")
    lines.append(f"Permission: {streamer.permission_note} ({streamer.permission_date})")
    return lines
