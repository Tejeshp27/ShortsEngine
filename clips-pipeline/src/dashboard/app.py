# =============================================================
# src/dashboard/app.py — the private web dashboard
#
# Runs a web app so you can manage ShortsEngine from a browser:
#   /login        → log in (the only page that works logged out)
#   /             → overview (videos made, cost, status)
#   /channels     → list channels
#   /videos       → review queue (approve / reject in browser)
#   /video/<id>   → detail view for one video
#   /analytics    → views, likes, comments and shares
#   /animated     → the animated shorts project (animated_routes.py)
# The control-center pages (money, library, jobs,
# channel accounts) live in routes.py and are added in create_app().
#
# Privacy: every page is locked by default. A check runs before
# EVERY request, and anything that is not the login page or the
# stylesheet is refused unless the browser is logged in. A page
# added later is therefore private automatically — nobody has to
# remember to protect it. The login rules live in auth.py.
#
# First-time setup:
#   1. Add SESSION_SECRET to .env (see .env.example).
#   2. python -m src.dashboard.set_password
#
# Run with:
#   python -m src.dashboard.app
# Then open http://localhost:8000 in your browser.
# =============================================================

import json
import os
import sqlite3
import threading
from contextlib import asynccontextmanager

import uvicorn
from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from src.analytics.collector import get_metrics_summary
from src.generation.llm import read_out_of_credits
from src.dashboard.accounts import account_platforms_for
from src.dashboard.animated import list_shorts
from src.dashboard.auth import (
    check_form_token,
    get_logged_in_user,
    is_locked_out,
    load_login_settings,
    note_failed_login,
    note_successful_login,
    start_session,
    verify_login,
)
from src.storage.database import create_tables
from src.storage.queries import (
    get_video_by_id,
    get_videos_by_status,
    review_video,
)
from src.storage.users import count_users
from src.publishing.scheduler import PLATFORM_NAMES


# The dashboard's own folder, so templates and the stylesheet are found
# no matter which folder the app is started from.
DASHBOARD_FOLDER = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_FOLDER = os.path.join(DASHBOARD_FOLDER, "templates")
STATIC_FOLDER = os.path.join(DASHBOARD_FOLDER, "static")

# Pages that work without being logged in. Keep this list as short as
# possible: everything not listed here is private.
PUBLIC_PATHS = ["/login"]

# Folders whose files are served without a login. Only public styles and
# browser JavaScript live here — never put anything private in static/.
PUBLIC_PREFIXES = ["/static/"]

# The session secret must be long enough that it cannot be guessed.
MINIMUM_SECRET_LENGTH = 32

# The statuses a video can have, in the order the review page lists them.
VIDEO_STATUSES = ["drafted", "approved", "posted", "rejected", "failed"]

# Jinja2 fills in the HTML templates. It is the standard template
# engine for FastAPI, and it escapes text automatically, so a story
# title containing HTML is shown as plain text instead of being run.
templates = Jinja2Templates(directory=TEMPLATES_FOLDER)
# Platform lists every page may use, so templates never hard-code them.
templates.env.globals["account_platforms_for"] = account_platforms_for
templates.env.globals["platform_names"] = PLATFORM_NAMES
# Every page checks this so an empty Anthropic balance is shown at once.
templates.env.globals["credit_alert"] = read_out_of_credits


def review_reason_config():
    """Return the reject reasons and edit kinds for the review form (config/review_reasons.yaml)."""
    from src.clips.reviews import load_reason_config
    return load_reason_config()


def pending_review_edits(video_id):
    """Return the in-app changes made to a video since its last review decision."""
    from src.clips.reviews import pending_edits
    return pending_edits(video_id)


def autopilot_alert_list():
    """Return tripped autopilot kill switches for the banner on every page."""
    from src.dashboard.acceptance_routes import autopilot_alerts
    try:
        return autopilot_alerts()
    except Exception:
        return []   # a banner must never break a page


templates.env.globals["autopilot_alerts"] = autopilot_alert_list


def health_banner_alerts():
    """
    Give the health warnings for the banner on every page (see src/dashboard/health.py).

    Returns:
        list[dict]: Checks that need a look ({"name", "status", "summary", "detail"});
                    [] when everything is fine.
    """
    from src.dashboard.health import banner_alerts
    return banner_alerts()


def code_spans(text):
    """
    Show `backtick` parts of a message (usually a command to run) as code.

    Check warnings are plain text written for the terminal, for example
    "check it with `layout-preview ddg`". The text is escaped first, so only
    the <code> tags this adds are real HTML.

    Returns:
        Markup: The escaped text with each `...` part wrapped in <code>.
    """
    parts = str(escape(text)).split("`")
    pieces = []
    for index, part in enumerate(parts):
        # Odd-numbered parts sit between a pair of backticks. A lone backtick
        # at the end (no closing pair) is kept as it was.
        if index % 2 == 1 and index < len(parts) - 1:
            pieces.append(f"<code>{part}</code>")
        elif index % 2 == 1:
            pieces.append("`" + part)
        else:
            pieces.append(part)
    return Markup("".join(pieces))


templates.env.filters["code_spans"] = code_spans
templates.env.globals["health_alerts"] = health_banner_alerts
templates.env.globals["review_reason_config"] = review_reason_config
templates.env.globals["pending_review_edits"] = pending_review_edits

# The animated section lists its shorts in the menu.
templates.env.globals["animated_shorts"] = list_shorts


def waiting_clip_count():
    """Return how many clips wait for review (the number beside "Review clips" in the menu)."""
    from src.dashboard.data import waiting_clips
    return waiting_clips()


templates.env.globals["waiting_clips"] = waiting_clip_count

# A router collects the page functions below. create_app() attaches
# them to the app.
router = APIRouter()


@asynccontextmanager
async def app_lifespan(app):
    """
    Run start-up and shut-down work for the dashboard.

    On start-up, one background thread begins collecting daily follower
    and view statistics (unless DASHBOARD_AUTO_COLLECT=false) and another
    checks channel posting schedules (unless DASHBOARD_AUTO_PUBLISH=false).
    On shut-down, both threads are told to stop.

    FastAPI requires this "lifespan" pattern: everything before "yield"
    runs at start-up, everything after it runs at shut-down. The
    @asynccontextmanager decorator is what makes that pattern work.

    Args:
        app (FastAPI): The app (FastAPI passes it in; not used here).
    """
    from src.analytics.accounts import daily_collection_loop
    from src.publishing.scheduler import publishing_loop
    from src.clips.automation import automation_loop
    stopped = threading.Event()
    if os.getenv("DASHBOARD_AUTO_CLIPS", "true").lower() == "true":
        threading.Thread(target=automation_loop, args=(stopped,), daemon=True).start()
    if os.getenv("DASHBOARD_AUTO_COLLECT", "true").lower() == "true":
        thread = threading.Thread(target=daily_collection_loop, args=(stopped,), daemon=True)
        thread.start()
    # Scheduled posting only does anything for channels with a schedule: block.
    if os.getenv("DASHBOARD_AUTO_PUBLISH", "true").lower() == "true":
        thread = threading.Thread(target=publishing_loop, args=(stopped,), daemon=True)
        thread.start()
    try:
        yield
    finally:
        stopped.set()


# ---------------------------------------------------------------------------
# The login check that runs before every request
# ---------------------------------------------------------------------------

def is_public_path(path):
    """
    Decide whether a page may be seen without logging in.

    Args:
        path (str): The path part of the address, e.g. "/videos".

    Returns:
        bool: True only for the login page and the stylesheet folder.

    Example:
        is_public_path("/login")    # → True
        is_public_path("/videos")   # → False
    """
    if path in PUBLIC_PATHS:
        return True
    for prefix in PUBLIC_PREFIXES:
        if path.startswith(prefix):
            return True
    return False


def add_privacy_headers(response):
    """
    Add instructions that tell the browser to treat a page as private.

    Args:
        response: The response about to be sent to the browser.

    Returns:
        The same response, with the extra headers set.
    """
    # Don't keep copies of private pages on disk or in shared caches.
    response.headers["Cache-Control"] = "no-store"
    # Don't allow the dashboard to be shown inside another website's frame.
    response.headers["X-Frame-Options"] = "DENY"
    # Don't guess file types (stops a text file being run as a script).
    response.headers["X-Content-Type-Options"] = "nosniff"
    # Don't tell other sites which dashboard page a link was clicked on.
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


async def require_login(request, call_next):
    """
    Check every request before it reaches a page: logged in, or refused.

    This is "middleware": code that sits between the browser and the
    page functions and sees every single request. Doing the check here,
    in one place, is what makes the whole dashboard private by default.

    (FastAPI requires middleware to be written with "async" and "await".
    "await call_next(request)" simply means: now run the real page and
    wait for its answer.)

    Args:
        request (Request): The incoming request.
        call_next: A function that runs the real page for this request.

    Returns:
        The page's response if allowed, otherwise a redirect to the
        login page (or a "401 Not logged in" for form submissions).
    """
    path = request.url.path

    if is_public_path(path):
        response = await call_next(request)
        # The stylesheet may be cached by the browser; the login page may not.
        if path in PUBLIC_PATHS:
            add_privacy_headers(response)
        return response

    username = get_logged_in_user(request.session)

    if username is None:
        if request.method == "GET":
            return RedirectResponse(url="/login", status_code=303)
        return PlainTextResponse("Not logged in.", status_code=401)

    # Remember who is logged in so the page can show their name.
    request.state.username = username
    response = await call_next(request)
    return add_privacy_headers(response)


# ---------------------------------------------------------------------------
# Small helpers used by the pages
# ---------------------------------------------------------------------------

def render_page(request, template_name, context=None, status_code=200):
    """
    Fill in an HTML template and return it as a web page.

    Every page automatically receives two extra values: "username" (who
    is logged in, for the top bar) and "form_token" (the secret value
    each form sends back; see auth.check_form_token).

    Args:
        request (Request): The current request.
        template_name (str): The template file, e.g. "home.html".
        context (dict or None): The values the template needs.
        status_code (int): The HTTP status, e.g. 200 (OK) or 401.

    Returns:
        The finished page, ready to send to the browser.
    """
    page_context = {
        "username": getattr(request.state, "username", None),
        "form_token": request.session.get("form_token", ""),
    }
    if context:
        page_context.update(context)
    return templates.TemplateResponse(
        request, template_name, page_context, status_code=status_code
    )


def require_form_token(request, form_token):
    """
    Refuse a form submission that did not come from one of our pages.

    Args:
        request (Request): The current request.
        form_token (str): The hidden token that arrived with the form.

    Raises:
        HTTPException 403: If the token is missing or wrong.
    """
    if not check_form_token(request.session, form_token):
        raise HTTPException(
            status_code=403,
            detail="This form has expired. Go back, reload the page and try again.",
        )


def get_client_address(request):
    """
    Get the network address a request came from.

    Args:
        request (Request): The current request.

    Returns:
        str: The address, e.g. "192.168.1.20", or "unknown".
    """
    if request.client is None:
        return "unknown"
    return request.client.host


def read_text_file(path):
    """
    Read a text file, or return "" if it does not exist.

    Args:
        path (str or None): The file to read.

    Returns:
        str: The file's contents, or "" if there is no such file.
    """
    from src.dashboard.media import output_file
    safe_path = output_file(path, ".md")
    if safe_path is None:
        return ""
    with open(safe_path, "r", encoding="utf-8") as f:
        return f.read()


def safe_web_link(url):
    """
    Return a web address only if it is an ordinary http(s) link.

    A saved "link" could in theory be something else, such as a
    "javascript:" address that runs code when clicked. Those are dropped.

    Args:
        url (str or None): The address saved with a video.

    Returns:
        str: The address, or "" if it is not a normal web link.
    """
    if url and (url.startswith("http://") or url.startswith("https://")):
        return url
    return ""


# ---------------------------------------------------------------------------
# Login and logout
# ---------------------------------------------------------------------------

@router.get("/login")
def login_page(request: Request):
    """Show the login form, or skip it if this browser is already logged in.

    Inputs:
        request: the incoming browser request (holds the session cookie).

    Returns:
        The login page, or a redirect to the overview page when the person
        is already logged in. If no password has been set yet, the page
        explains which terminal command creates one.
    """
    if get_logged_in_user(request.session) is not None:
        return RedirectResponse(url="/", status_code=303)

    error = ""
    if count_users() == 0:
        error = ("No login has been created yet. In the terminal, run: "
                 "python -m src.dashboard.set_password")
    return render_page(request, "login.html", {"error": error})


@router.post("/login")
def login_submit(request: Request, username: str = Form(default=""),
                 password: str = Form(default="")):
    """
    Check a submitted username and password.

    Too many wrong attempts from one address lock that address out for
    a while — even the correct password is refused until the lock ends,
    so there is no point in continuing to guess.
    """
    address = get_client_address(request)

    if is_locked_out(address):
        minutes = load_login_settings()["lockout_minutes"]
        error = f"Too many failed attempts. Try again in {minutes} minutes."
        return render_page(request, "login.html", {"error": error}, status_code=429)

    user = verify_login(username, password)
    if user is None:
        note_failed_login(address)
        # The same message for a wrong username and a wrong password, so
        # the form does not reveal which usernames exist.
        error = "Wrong username or password."
        return render_page(request, "login.html", {"error": error}, status_code=401)

    note_successful_login(address)
    start_session(request.session, user)
    return RedirectResponse(url="/", status_code=303)


@router.post("/logout")
def logout(request: Request, form_token: str = Form(default="")):
    """Log this browser out and send it back to the login page.

    Inputs:
        request: the incoming browser request (holds the session cookie).
        form_token: the secret token from the form, which proves the click
            came from our own page and not from another website.

    Returns:
        A redirect to /login after the session has been cleared.
    """
    require_form_token(request, form_token)
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@router.get("/")
def dashboard_home(request: Request):
    """Show the overview page for all channels together.

    The page shows pending clips, active recordings, recent background jobs
    and the animated shorts that are still being made.

    Inputs:
        request: the incoming browser request.

    Returns:
        The rendered home page.
    """
    # Imported here because data.py and jobs.py import from this file's
    # neighbours; importing them at the top would create an import loop.
    from src.dashboard.data import studio_overview
    from src.dashboard.jobs import recent_jobs, recover_stale_jobs
    recover_stale_jobs()
    context = studio_overview()
    context["jobs"] = recent_jobs(4)
    # Finished shorts need nothing from the owner, so the overview leaves them out.
    context["shorts"] = [short for short in list_shorts() if short["stage"] != "finished"]
    return render_page(request, "home.html", context)


@router.get("/channels")
def channels_page(request: Request):
    """Show a card for every channel config found in the channels/ folder.

    Inputs:
        request: the incoming browser request.

    Returns:
        The rendered channels page.
    """
    from src.dashboard.data import overview
    return render_page(request, "channels.html", overview())


@router.get("/videos")
def videos_page(request: Request, status: str = "drafted", channel: str = ""):
    """Show the review queue: every video that has one chosen status.

    Inputs:
        request: the incoming browser request.
        channel: optional channel key from the recording screen.
        status: which videos to list, taken from the address bar, for
            example /videos?status=approved. Defaults to "drafted".

    Returns:
        The rendered review queue page.
    """
    from src.dashboard.data import clip_list
    videos = clip_list(status, channel)
    return render_page(request, "videos.html", {
        "videos": videos,
        "channel": channel,
        "status": status,
        "statuses": VIDEO_STATUSES,
    })


def publishing_history(video_id):
    """
    Get a video's confirmed public posts and its upload attempts.

    Args:
        video_id (int): The video.

    Returns:
        tuple: (list of platform_posts rows, list of publishing_deliveries rows)
    """
    from src.storage.database import get_connection
    connection = get_connection()
    try:
        public_posts = connection.execute(
            "SELECT * FROM platform_posts WHERE video_id = ?", (video_id,)
        ).fetchall()
        deliveries = connection.execute(
            "SELECT * FROM publishing_deliveries WHERE video_id = ?", (video_id,)
        ).fetchall()
    finally:
        connection.close()
    return public_posts, deliveries


def clip_review_details(video):
    """
    Get what the review page needs for a video made from a stream clip.

    Args:
        video (dict): The video row.

    Returns:
        tuple: (clip row or None, longest allowed moment in seconds or None).
    """
    from src.clips.settings import load_clip_settings
    from src.clips.store import get_clip_for_video
    from src.dashboard.settings import channel_config

    clip = get_clip_for_video(video["id"])
    if clip is None:
        return None, None
    try:
        settings = load_clip_settings(channel_config(video["channel"]))
    except ValueError:
        return clip, None
    return clip, settings.clips.moment_max_seconds


def caption_to_paste(video, clip):
    """
    Write the caption you paste in the TikTok app (drafts carry no caption).

    Args:
        video (dict): The video row.
        clip (dict or None): Its clip row, if it was made from a stream clip.

    Returns:
        str: The caption, or "" if the channel's settings can't be read.
    """
    from src.dashboard.settings import channel_config
    try:
        config = channel_config(video["channel"])
    except ValueError:
        return ""
    if clip is not None:
        from src.clips.metadata import publishing_caption
        return publishing_caption(clip, video["story_title"],
                                  config.get("publishing", {}).get("hashtags", []))
    return ""


def review_queue_position(video):
    """
    Find where a video sits among the videos that share its status and channel.

    The order is the review queue's own (newest first), so "Next" on the clip
    page opens the row under this one in the queue.

    Args:
        video (dict): The video row.

    Returns:
        dict: {"position": 3, "total": 50, "previous_id": 181 or None, "next_id": 179 or None,
               "nearby": the rows shown beside the player};
              position is 0 when the video is not in that list.

    Example:
        Drafts 180, 179, 178 (newest first): for 179 → position 2 of 3,
        previous_id 180, next_id 178.
    """
    from src.dashboard.data import clip_list
    rows = clip_list(video["status"], video["channel"])
    ids = [row["id"] for row in rows]
    place = {"position": 0, "total": len(ids), "previous_id": None, "next_id": None, "nearby": []}
    if video["id"] not in ids:
        return place
    index = ids.index(video["id"])
    place["position"] = index + 1
    # A long list (say, every posted clip) is cut to the clips around this one.
    place["nearby"] = rows[max(index - 10, 0):index + 40]
    if index > 0:
        place["previous_id"] = ids[index - 1]
    if index < len(ids) - 1:
        place["next_id"] = ids[index + 1]
    return place


def next_waiting_clip(channel, after_id=None):
    """
    Pick the waiting clip to review next, for Review clips (/review) and after Post or Reject.

    Clips below `after_id` in the queue come first (the queue is newest first), then the
    ones above it, nearest first. Clips a job is still working on (a re-cut or a post in
    progress) are skipped: their page would show an old video or a clip already sent.

    Args:
        channel (str): The channel.
        after_id (int or None): The clip just decided; None starts at the top of the queue.

    Returns:
        int or None: The video ID, or None when nothing else is waiting.

    Example:
        Drafts 180, 179, 178 (newest first) and 179 was just posted → 178; then 180.
    """
    ids = []
    for row in get_videos_by_status("drafted", channel):
        ids.append(row["id"])
    order = ids
    if after_id in ids:
        index = ids.index(after_id)
        order = ids[index + 1:] + list(reversed(ids[:index]))
    for video_id in order:
        if video_id != after_id and active_job_for(video_id) is None:
            return video_id
    return None


def active_job_for(video_id):
    """
    Find a job that is still working on a video (for example a re-cut).

    Args:
        video_id (int): The video.

    Returns:
        str or None: The job's ID, or None when nothing is running.
    """
    from src.storage.database import get_connection
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT id FROM jobs WHERE video_id = ? AND status IN ('queued', 'running') LIMIT 1", (video_id,)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    return row["id"]


# What the clip page says after a decision moved you on to the next clip.
SAVED_MESSAGES = {
    "approved": "Saved: you approved the last clip. This is the next one.",
    "approved_with_edits": "Saved: you approved the last clip with edits. This is the next one.",
    "rejected": "Saved: you rejected the last clip. This is the next one.",
    "posting": "Posting the last clip. This is the next one.",
}


def post_text_checks(video, clip):
    """
    Check a clip's post text against the rules of every platform it goes to.

    Args:
        video (dict): The video row.
        clip (dict): Its clips row.

    Returns:
        list[dict]: One entry per platform with "platform", "errors" and "warnings"
                    (see src/clips/post_text.py); [] when the settings cannot be read.
    """
    from src.clips.post_text import post_text_report
    from src.dashboard.settings import channel_config

    try:
        config = channel_config(video["channel"])
        return post_text_report(dict(video), dict(clip), config, clip_posting_destinations(video))
    except ValueError:
        return []


def player_time_offset(clip, edit):
    """
    Work out how the video player's clock lines up with the saved footage's clock.

    The time boxes on the clip page count seconds in the SAVED FOOTAGE (the clip row's
    start_seconds / end_seconds). The decision log's times can count from the start of the
    whole recording instead: the footage is cut down to a short excerpt after the first
    render, and the log is not rewritten. So the log is only used for how much quiet was
    trimmed off the start, which is the same on both clocks.

    Args:
        clip (dict): The clips row.
        edit (dict): The "edit" part of the clip's decision log.

    Returns:
        float or None: Seconds to add to the player's time to get the time in the saved
                       footage. None when pauses were cut out of the clip (the two clocks
                       then do not run side by side) or the times are not known.

    Example:
        The clip starts at 30.5 s of the saved footage and 1.5 s of quiet was trimmed:
        the player's 0:00 is 32.0 s of the footage, so this returns 32.0.
    """
    if edit.get("cuts") != 0 or edit.get("final_start") is None or clip.get("start_seconds") is None:
        return None
    chosen_start = edit.get("chosen_start")
    if chosen_start is None:
        chosen_start = edit["final_start"]
    trimmed_from_start = edit["final_start"] - chosen_start
    return round(clip["start_seconds"] + trimmed_from_start, 2)


def saved_moment_for_form(clip, start, end):
    """
    Turn re-cut form times the owner left as shown back into the saved moment.

    The form shows the finished video's start and end (shown_clip_bounds). A time sent
    back unchanged means "keep this side as it is", so the saved moment, with its trim
    room, is kept for that side. Otherwise a layout-only re-cut would count as a trim edit.

    Args:
        clip (dict): The clips row before the re-cut.
        start (float): Start from the form, in seconds of the saved footage.
        end (float): End from the form.

    Returns:
        tuple[float, float]: The (start, end) to save.
    """
    from src.clips.decisions import shown_clip_bounds
    edit = json.loads(clip.get("decision_json") or "{}").get("edit") or {}
    shown_start, shown_end = shown_clip_bounds(clip, edit)
    # The form shows hundredths of a second, so anything closer than that is unchanged.
    if clip.get("start_seconds") is not None and abs(start - shown_start) < 0.006:
        start = float(clip["start_seconds"])
    if clip.get("end_seconds") is not None and abs(end - shown_end) < 0.006:
        end = float(clip["end_seconds"])
    return start, end


def clip_group_streamers(video, clip):
    """
    List the other approved streamers named in what is said in a clip (src/clips/names.py).

    The same group-stream moment is often recorded from several streams, and the transcript
    cannot say who spoke, so the page asks the owner to check who the texts credit.

    Args:
        video (dict): The video row (its notes file).
        clip (dict): Its clips row (whose stream it is).

    Returns:
        list[str]: For example ["Lacy", "Marlon"]; empty when unknown or a solo stream.
    """
    from src.clips.names import group_stream_names
    from src.clips.settings import (StreamerNotApproved, display_name_for, find_approved_streamer,
                                    load_clip_settings)
    from src.dashboard.settings import channel_config
    try:
        settings = load_clip_settings(channel_config(video["channel"]))
        streamer = find_approved_streamer(settings, clip["streamer"], platform=clip["platform"])
    except (ValueError, StreamerNotApproved):
        # A streamer removed from the list, or a broken channel file: show no notice.
        return []
    return group_stream_names(read_text_file(video["script_path"]) or "", settings, display_name_for(streamer))


def clip_page_values(request, video, clip, clip_decision):
    """
    Work out the extra values only the clip review page (clip_detail.html) shows.

    Args:
        request (Request): The browser request (?saved=... after a decision).
        video (dict): The video row.
        clip (dict): Its clips row.
        clip_decision (dict): The clip's decision log (decision_json).

    Returns:
        dict: "queue" (position, previous/next), "saved_message", "active_job_id",
              "on_screen_text", "clip_seconds" (finished length or None),
              "title_ideas" (other titles the title step considered),
              "player_offset": seconds to add to the player's time to get the time
              in the saved footage, or None when pauses were cut out of the clip
              (then the two clocks do not run side by side), and
              "safety": the content safety filter's record ({} = never checked) and
              "same_moment": other live videos that show the same moment,
              "shown_bounds": the finished video's (start, end) in the saved footage, and
              "posting_job_id": the job posting the previous clip ("" when none), and
              "group_streamers": other approved streamers named in what is said (a group
              stream: check who the title and caption credit).
    """
    from src.clips.duplicates import similar_videos
    from src.clips.maker import on_screen_text

    from src.clips.decisions import shown_clip_bounds
    edit = clip_decision.get("edit") or {}
    player_offset = player_time_offset(clip, edit)
    from src.clips.metadata import mask_post_text

    ideas = []
    for idea in (clip_decision.get("titles") or {}).get("title_candidates", {}).get("youtube", []):
        # The decision log keeps the ideas as the model wrote them; mask swear words like the
        # chosen title (draft 146: an unmasked slur was one click away from the post title).
        text = mask_post_text(str(idea.get("text") or "").strip())
        if text and text != video["story_title"] and text not in ideas and len(ideas) < 4:
            ideas.append(text)
    return {
        "queue": review_queue_position(video),
        "saved_message": SAVED_MESSAGES.get(request.query_params.get("saved", ""), ""),
        "active_job_id": active_job_for(video["id"]),
        "on_screen_text": on_screen_text(clip),
        "clip_seconds": edit.get("final_seconds"),
        # The re-cut form starts at the finished video's own start and end.
        "shown_bounds": shown_clip_bounds(clip, edit),
        "group_streamers": clip_group_streamers(video, clip),
        # After Post, the next clip's page links to the posting job's progress.
        "posting_job_id": request.query_params.get("job", "") if request.query_params.get("saved") == "posting" else "",
        "title_ideas": ideas,
        "player_offset": player_offset,
        # The content safety filter's four checks (src/clips/safety.py); {} = never checked.
        "safety": clip_decision.get("safety") or {},
        # Other waiting/approved/posted videos of the same moment (src/clips/duplicates.py).
        "same_moment": similar_videos(video["id"]),
        # The title/caption checked against each platform's rules (src/clips/post_text.py).
        "post_text_checks": post_text_checks(video, clip),
    }


# Layouts the owner can choose when re-cutting a clip (value, label shown).
LAYOUT_CHOICES = [
    ("auto", "Detect automatically (recommended)"),
    ("split", "Split: facecam on top, the whole stream below"),
    ("fit", "Fit: the whole picture (camera only / IRL)"),
    ("full", "Full: the whole picture (gameplay, no webcam)"),
    ("face_crop", "Face crop: tall crop around the face (CUTS the sides)"),
]


@router.get("/video/{video_id}")
def video_detail(request: Request, video_id: int):
    """Show everything about one video so it can be reviewed.

    The page shows the player, source, notes and upload history. A clip gets its
    own page (clip_detail.html): previous/next clip, the decision next to
    the player, and forms to change the title, caption, timing, on-screen
    text and layout.

    Inputs:
        request: the incoming browser request.
        video_id: the video's number in the database, from the address,
            for example /video/12.

    Returns:
        The rendered video page, or a "not found" error (404).
    """
    from src.clips.decisions import clip_value_added
    from src.clips.maker import credit_comment
    from src.dashboard.media import layout_sheet, relative_video

    video = get_video_by_id(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    relative = relative_video(video["video_path"])
    public_posts, deliveries = publishing_history(video_id)
    clip, clip_max_seconds = clip_review_details(video)
    clip_decision = json.loads(clip.get("decision_json", "{}") or "{}") if clip else {}
    template = "video_detail.html"
    extras = {}
    if clip:
        template = "clip_detail.html"
        extras = clip_page_values(request, video, clip, clip_decision)

    from src.dashboard.routes import new_submission_id
    from src.dashboard.review_post import post_options
    from src.clips.eligibility import review_checks
    return render_page(request, template, dict({
        "video": video,
        "source_url": safe_web_link(video["story_url"]),
        "script_text": read_text_file(video["script_path"]),
        "has_video_file": bool(relative),
        "relative": relative,
        "has_layout_sheet": bool(relative) and layout_sheet(video["video_path"]) is not None,
        "public_posts": public_posts,
        "deliveries": deliveries,
        "submission_id": new_submission_id(),
        "destinations": clip_posting_destinations(video),
        "review_post": post_options(video, clip) if video["status"] in ("drafted", "rejected", "discarded") else None,
        "review_checks": review_checks(clip) if clip else {},
        "clip": clip,
        "clip_metadata": json.loads(clip.get("metadata_json", "{}") or "{}") if clip else {},
        "clip_quality": json.loads(clip.get("quality_json", "{}") or "{}") if clip else {},
        "clip_decision": clip_decision,
        "clip_value_added": clip_value_added(clip) if clip else [],
        "layout_choices": LAYOUT_CHOICES,
        "clip_max_seconds": clip_max_seconds,
        "post_caption": caption_to_paste(video, clip),
        "credit_comment": credit_comment(clip) if clip else "",
    }, **extras))


def clip_posting_destinations(video):
    """
    Read channel defaults and a clip's destination choices; return platform names for the review page.

    Args:
        video: The finished video's database row, including its ID and channel.

    Returns:
        The platform names shown on the review page.
    """
    from src.dashboard.settings import channel_config
    from src.publishing.scheduler import video_platforms
    try:
        return video_platforms(video, channel_config(video["channel"]))
    except ValueError:
        return []


@router.post("/video/{video_id}/approve")
def approve(request: Request, video_id: int, notes: str = Form(default=""), revision: str = Form(""),
            form_token: str = Form(default="")):
    """Save a checked approval from the full review form and return to the queue.

    A drafted video can be approved, and so can one that was rejected
    earlier (a change of mind). Approving never publishes anything. The
    decision is saved for the Acceptance page; edits made in the app since
    the last review make it "approved with edits" automatically.

    Inputs:
        request: the incoming browser request.
        video_id: the video's number in the database.
        notes: optional review notes typed into the form.
        form_token: the secret token that proves the form came from our page.

    Returns:
        A redirect to the review queue. Shows an error instead if the video
        does not exist, is being rendered, or could not be changed.
    """
    require_form_token(request, form_token)
    save_review(video_id, "approved", [], notes, [], revision)
    return RedirectResponse(url="/videos", status_code=303)


@router.post("/video/{video_id}/reject")
def reject(request: Request, video_id: int, notes: str = Form(default=""),
           reasons: list[str] = Form(default=[]), form_token: str = Form(default="")):
    """Reject a video (at least one reason ticked) and go back to the review queue.

    Inputs:
        request: the incoming browser request.
        video_id: the video's number in the database.
        notes: optional review notes.
        reasons: the ticked reject reasons (config/review_reasons.yaml).
        form_token: the secret token that proves the form came from our page.

    Returns:
        A redirect to the review queue. Shows an error instead if no reason was
        ticked, the video does not exist, is being rendered, or could not be changed.
    """
    require_form_token(request, form_token)
    save_review(video_id, "rejected", reasons, notes, [])
    return RedirectResponse(url="/videos", status_code=303)


@router.post("/video/{video_id}/decide")
def decide(request: Request, video_id: int, decision: str = Form(...), notes: str = Form(default=""),
           revision: str = Form(""),
           reasons: list[str] = Form(default=[]), edit_kinds: list[str] = Form(default=[]),
           form_token: str = Form(default="")):
    """Save a decision from the video page's review form: approve, approve with edits or reject.

    Inputs:
        request: the incoming browser request.
        video_id: the video's number in the database.
        decision: "approved", "approved_with_edits" or "rejected" (the button pressed).
        notes: optional short note.
        reasons: ticked reject reasons (required for a rejection).
        edit_kinds: kinds of change made outside the app (for "approved with edits").
        form_token: the secret token that proves the form came from our page.

    Returns:
        A redirect to the next video waiting for review (so a whole queue can be
        reviewed without going back to the list), or to the review queue when
        this was the last one or the video was not waiting for review.
    """
    require_form_token(request, form_token)
    # Looked up BEFORE saving: afterwards this video has left the queue.
    video = get_video_by_id(video_id)
    next_id = None
    if video and video["status"] == "drafted":
        next_id = next_waiting_clip(video["channel"], video_id)
    save_review(video_id, decision, reasons, notes, edit_kinds, revision)
    if next_id is not None:
        return RedirectResponse(url=f"/video/{next_id}?saved={decision}", status_code=303)
    return RedirectResponse(url="/videos", status_code=303)


def save_review(video_id, decision, reasons, notes, edit_kinds, revision=""):
    """
    Check a review decision, change the video's status and save the decision.

    The decision is checked BEFORE the status changes, so a missing reason never
    leaves a half-saved review.

    Args:
        video_id (int): The video.
        decision (str): "approved", "approved_with_edits" or "rejected".
        reasons (list[str]): Reject reason codes.
        notes (str): Optional note (also kept as the video's review notes).
        edit_kinds (list[str]): Kinds of change made outside the app.

    Raises:
        HTTPException: 404 when the video does not exist.
        ValueError: A bad decision/reason, or the video cannot be reviewed now.
    """
    from src.clips.reviews import check_decision

    if not get_video_by_id(video_id):
        raise HTTPException(status_code=404, detail="Video not found")
    check_decision(decision, reasons, edit_kinds)
    ensure_review_available(video_id)
    if not review_video(video_id, decision, notes, reasons, edit_kinds, revision):
        raise ValueError("This clip changed or failed a check. Reload and review the current version.")


def ensure_review_available(video_id):
    """
    Refuse an approve/reject decision that is not allowed right now.

    Args:
        video_id (int): The video being reviewed.

    Raises:
        ValueError: If a job is still writing/rendering the video (its
                    output isn't final yet), or it was already published.
    """
    from src.storage.database import get_connection
    connection = get_connection()
    try:
        active = connection.execute(
            "SELECT 1 FROM jobs WHERE video_id = ? AND status IN ('queued', 'running')", (video_id,)
        ).fetchone()
        posted = connection.execute(
            "SELECT 1 FROM platform_posts WHERE video_id = ?", (video_id,)
        ).fetchone()
    finally:
        connection.close()

    if active:
        raise ValueError("Wait for this video's job to finish before reviewing its output.")
    if posted or get_video_by_id(video_id)["status"] == "posted":
        raise ValueError("This video already has publishing history. Its review decision is locked.")


@router.get("/analytics")
def analytics_page(request: Request, channel: str = None):
    """
    Analytics: views, likes, comments and shares per posted video.

    Add ?channel=twitch_clips to the address to show one channel only.
    """
    summary = get_metrics_summary(channel=channel)
    posting_times = posting_time_reports(channel)

    # The longest bar belongs to the video with the most views; the
    # others are drawn in proportion to it.
    most_views = 1
    for item in summary:
        most_views = max(most_views, item["total_views"] or 0)

    rows = []
    for item in summary:
        views = item["total_views"] or 0
        rows.append({
            "id": item["id"],
            "title": item["story_title"][:55],
            "channel": item["channel"],
            "views": views,
            "bar_width": max(1, int(views / most_views * 200)),
            "likes": item["total_likes"] or 0,
            "comments": item["total_comments"] or 0,
            "shares": item["total_shares"] or 0,
            "date": (item["created_at"] or "")[:10],
        })

    from src.dashboard.data import history_chart
    return render_page(request, "analytics.html", {
        "rows": rows, "posting_times": posting_times,
        "followers_chart": history_chart("followers", channel),
        "views_chart": history_chart("views", channel),
    })


def posting_time_reports(channel=None):
    """
    Build the posting-time suggestions for the Analytics page (src/analytics/posting_times.py).

    Args:
        channel (str or None): Only this channel; None = every channel that has a schedule.

    Returns:
        list[dict]: One report per channel; channels whose settings cannot be read are skipped.
                    These are suggestions only: nothing here changes a setting.
    """
    from src.analytics.posting_times import suggest
    from src.dashboard.settings import channel_config, list_channels

    reports = []
    for item in list_channels():
        if channel and item["key"] != channel:
            continue
        try:
            reports.append(suggest(item["key"], channel_config(item["key"])))
        except (ValueError, KeyError):
            continue
    return reports


# ---------------------------------------------------------------------------
# Building and starting the app
# ---------------------------------------------------------------------------

def create_app():
    """
    Build the dashboard web app, with the login check switched on.

    The app is built by a function (instead of at the top of the file)
    so that it reads SESSION_SECRET at the moment it is created. That
    lets the tests build a fresh app with their own settings.

    Returns:
        FastAPI: The app, ready to be run by uvicorn.

    Raises:
        RuntimeError: If SESSION_SECRET is missing or too short. The
                      dashboard refuses to start rather than run unprotected.

    Example:
        app = create_app()
    """
    session_secret = os.getenv("SESSION_SECRET", "")
    if len(session_secret) < MINIMUM_SECRET_LENGTH:
        raise RuntimeError(
            "Missing SESSION_SECRET in .env (it must be at least "
            f"{MINIMUM_SECRET_LENGTH} characters). Create one with:\n"
            '  python -c "import secrets; print(secrets.token_urlsafe(48))"\n'
            "and add it to .env as SESSION_SECRET=<that value>."
        )

    create_tables()
    from src.analytics.collector import _ensure_metrics_table
    _ensure_metrics_table()
    settings = load_login_settings()

    # The automatic API documentation pages are switched off: this is a
    # private dashboard, not a public API.
    app = FastAPI(title="ShortsEngine Dashboard", lifespan=app_lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    # Middleware runs in the reverse of the order it is added: the LAST
    # one added sees the request FIRST. Sessions must be read before the
    # login check can look at them, so the session middleware goes last.
    app.add_middleware(BaseHTTPMiddleware, dispatch=require_login)
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        session_cookie="shortsengine_session",
        # How long a login lasts, in seconds.
        max_age=settings["session_days"] * 24 * 60 * 60,
        # "lax": the cookie is not sent when another website submits a
        # form to us, which blocks most cross-site attacks on its own.
        same_site="lax",
        # On the real server (HTTPS) set SESSION_COOKIE_SECURE=true so
        # the cookie is never sent over an unencrypted connection.
        https_only=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
    )

    app.mount("/static", StaticFiles(directory=STATIC_FOLDER), name="static")
    app.include_router(router)
    from src.dashboard.routes import router as control_router
    app.include_router(control_router)
    from src.dashboard.clip_routes import router as clip_router
    app.include_router(clip_router)
    from src.dashboard.acceptance_routes import router as acceptance_router
    app.include_router(acceptance_router)
    from src.dashboard.health_routes import router as health_router
    app.include_router(health_router)
    from src.dashboard.review_routes import router as review_router
    app.include_router(review_router)
    from src.dashboard.animated_routes import router as animated_router
    app.include_router(animated_router)
    from starlette.exceptions import HTTPException as HTTPError
    app.add_exception_handler(HTTPError, page_error)
    app.add_exception_handler(ValueError, input_error_page)
    app.add_exception_handler(sqlite3.IntegrityError, database_conflict_page)
    return app


async def page_error(request, error):
    """Render missing pages for browser navigation and keep JSON for status requests and APIs."""
    from fastapi.exception_handlers import http_exception_handler

    if (error.status_code == 404 and request.method == "GET"
            and "text/html" in request.headers.get("accept", "")
            and not request.url.path.endswith("/status")):
        return render_page(request, "error.html", {"message": error.detail}, status_code=404)
    return await http_exception_handler(request, error)


async def input_error_page(request, error):
    """
    Show a friendly error page when a page raises ValueError.

    Pages raise ValueError for problems the user can fix (a bad amount,
    a job already running...). This turns the message into a page
    instead of a crash.

    Args:
        request (Request): The current request.
        error (ValueError): The problem.

    Returns:
        The error page, with status 400 ("bad request").
    """
    from src.dashboard.accounts import safe_error
    return render_page(request, "error.html", {"message": safe_error(error)}, status_code=400)


async def database_conflict_page(request, error):
    """
    Show a friendly page when saving would break a database "unique" rule.

    The raw database message is not shown, because it can include SQL
    or values from the form.

    Args:
        request (Request): The current request.
        error (sqlite3.IntegrityError): The database error.

    Returns:
        The error page, with status 409 ("conflict").
    """
    return render_page(request, "error.html", {
        "message": "This record is already connected elsewhere or conflicts with saved data. Check the existing entry first."
    }, status_code=409)


def main():
    """
    Start the dashboard web server.

    By default it only listens on this computer (127.0.0.1), so other
    devices on your Wi-Fi cannot reach it. Set DASHBOARD_HOST=0.0.0.0
    (as the Docker setup does) to accept connections from outside.

    Example:
        python -m src.dashboard.app
    """
    load_dotenv()

    try:
        app = create_app()
    except RuntimeError as error:
        print(f"ERROR: {error}")
        raise SystemExit(1)

    if count_users() == 0:
        print("NOTE: No login exists yet. Create one with:")
        print("  python -m src.dashboard.set_password")

    host = os.getenv("DASHBOARD_HOST", "127.0.0.1")
    port = int(os.getenv("DASHBOARD_PORT", "8000"))
    # OAuth callback query strings contain one-use login codes; keep them out of access logs.
    uvicorn.run(app, host=host, port=port, access_log=False)


if __name__ == "__main__":
    main()
