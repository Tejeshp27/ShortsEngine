# =============================================================
# src/clips/autopilot.py — shadow mode and autopilot for clips (Phase 10.4)
#
# docs/AUTOPILOT_PLAN.md step 10.4. Each clips channel has
# `autopilot.mode: off | shadow | on` in its YAML:
#   off    — nothing happens; the owner reviews every clip.
#   shadow — the judge (judge.py) decides on every new clip, but nothing
#            changes: the owner still reviews everything, and the
#            Acceptance page compares the judge's decisions with the owner's.
#   on     — allowed ONLY when shadow mode met the bar (checked here, in code):
#              high confidence → auto-approved, then a veto window before posting;
#              medium → the owner's queue; low → discarded (logged, browsable);
#              a random 10% of would-be approvals go to the owner (spot checks);
#              if the owner accepts < 85% of the last 30 spot checks, the
#              kill switch puts the channel back into shadow and says why.
# Hard rules can never be skipped: streamer permission, credit in the post
# text, value added, the full quality gate, the AI-content label,
# TikTok drafts-only, and no near-identical clips in a row.
#
# Everything here is free except the judge calls (judge.py, ~0.5 cents each).
# =============================================================

import hashlib
import json
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone

from src.clips import reviews
from src.storage.database import get_connection

MODES = ("off", "shadow", "on")

# Used when a channel's autopilot section leaves a setting out (channels/twitch_clips.yaml explains each).
DEFAULTS = {"mode": "off", "measure_since": "", "approve_threshold": 0.8, "discard_threshold": 0.3,
            "veto_hours": 2.0, "spot_check_share": 0.1, "kill_switch_window": 30, "kill_switch_minimum": 0.85,
            "bar_min_days": 14, "bar_min_clips": 100, "bar_min_precision": 0.9, "clips_needed_per_day": 5,
            "examples": 10, "held_back_share": 0.3, "max_judge_calls": 40}

# Two titles sharing at least this share of their words count as near-identical.
SIMILAR_TITLE_SHARE = 0.6

# How many of the channel's latest approved/posted clips a new clip is compared with.
RECENT_CLIPS_COMPARED = 3


def autopilot_settings(config):
    """
    Read a channel's autopilot settings, filling in defaults.

    Args:
        config (dict): The channel YAML.

    Returns:
        dict: Every setting in DEFAULTS.

    Raises:
        ValueError: An unknown mode or thresholds in the wrong order.
    """
    settings = dict(DEFAULTS)
    settings.update((config or {}).get("autopilot") or {})
    if settings["mode"] not in MODES:
        raise ValueError(f"autopilot.mode must be one of {', '.join(MODES)}.")
    if not 0 <= settings["discard_threshold"] < settings["approve_threshold"] <= 1:
        raise ValueError("autopilot thresholds must satisfy 0 <= discard_threshold < approve_threshold <= 1.")
    return settings


def create_autopilot_tables(connection):
    """
    Add the autopilot tables if they are missing.

    autopilot_actions has one row per decision the autopilot made (or, in
    shadow mode, would have made). autopilot_state remembers a tripped kill switch.

    Args:
        connection: An open SQLite connection owned by the caller.
    """
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS autopilot_actions (
            id INTEGER PRIMARY KEY,
            video_id INTEGER NOT NULL,
            channel TEXT NOT NULL,
            mode TEXT NOT NULL,
            action TEXT NOT NULL,
            probability REAL,
            reason TEXT NOT NULL DEFAULT '',
            veto_until TEXT NOT NULL DEFAULT '',
            cancelled_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS autopilot_actions_video ON autopilot_actions(video_id, id);
        CREATE TABLE IF NOT EXISTS autopilot_state (
            channel TEXT PRIMARY KEY,
            forced_shadow INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '',
            since TEXT NOT NULL DEFAULT ''
        );
    """)


def now_utc():
    """Return the current time (UTC)."""
    return datetime.now(timezone.utc)


def as_text(moment):
    """Return a time as stored text ("2026-11-28T05:10:00+00:00")."""
    return moment.isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Hard rules (never skipped)
# ---------------------------------------------------------------------------

def title_words(title):
    """
    Return the set of meaningful words in a title (3+ letters, lower case).

    Args:
        title (str): A clip title.

    Returns:
        set[str]: The words.
    """
    words = set()
    for word in re.findall(r"[a-z0-9']+", (title or "").lower()):
        if len(word) >= 3:
            words.add(word)
    return words


def title_similarity(first, second):
    """
    Share of words two titles have in common (0 = nothing, 1 = the same words).

    Args:
        first (str): A title.
        second (str): Another title.

    Returns:
        float: Shared words ÷ all words of both.
    """
    first_words = title_words(first)
    second_words = title_words(second)
    if not first_words or not second_words:
        return 0.0
    return len(first_words & second_words) / len(first_words | second_words)


def too_similar_to_recent(connection, video, clip):
    """
    Check a clip against the channel's latest approved/posted clips (no near-identical uploads in a row).

    Args:
        connection: An open SQLite connection.
        video (dict): The videos row.
        clip (dict): The clips row.

    Returns:
        str: Why it is too similar, or "" when it is fine.
    """
    recent = connection.execute("""SELECT v.id, v.story_title, c.recording_id, c.start_seconds, c.end_seconds
        FROM videos v LEFT JOIN clips c ON c.video_id = v.id
        WHERE v.channel = ? AND v.id != ? AND v.status IN ('approved', 'posted')
        ORDER BY COALESCE(v.approved_at, v.created_at) DESC LIMIT ?""",
        (video["channel"], video["id"], RECENT_CLIPS_COMPARED)).fetchall()
    for other in recent:
        same_moment = (clip.get("recording_id") is not None and other["recording_id"] == clip.get("recording_id")
                       and other["start_seconds"] is not None and clip.get("start_seconds") is not None
                       and other["start_seconds"] < clip["end_seconds"]
                       and clip["start_seconds"] < other["end_seconds"])
        if same_moment:
            return f"the same moment as video {other['id']}, approved recently"
        if title_similarity(video["story_title"], other["story_title"]) >= SIMILAR_TITLE_SHARE:
            return f"nearly the same title as video {other['id']} ({other['story_title'][:60]})"
    return ""


def hard_rule_failures(video_id, config):
    """
    Check every rule autopilot may NEVER skip; return the ones that fail.

    Args:
        video_id (int): The video.
        config (dict): The channel YAML.

    Returns:
        list[str]: Plain-English failures ([] = every hard rule passes).
    """
    from src.clips.decisions import clip_value_added
    from src.clips.maker import credit_comment
    from src.clips.settings import credit_for, find_approved_streamer, load_clip_settings
    from src.publishing.scheduler import TIKTOK_DELIVERY_MODE, clip_caption

    connection = get_connection()
    try:
        video = connection.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        clip = connection.execute("SELECT * FROM clips WHERE video_id=?", (video_id,)).fetchone()
        if video is None or clip is None:
            return ["not a clip video"]
        video = dict(video)
        clip = dict(clip)
        failures = []
        # 1. Streamer permission on file (the approved list in the channel YAML, with its date).
        settings = load_clip_settings(config)
        try:
            streamer = find_approved_streamer(settings, clip["streamer"], clip["channel"], clip["platform"])
        except Exception as error:
            failures.append(f"no streamer permission on file ({error})")
        else:
            # The picture can stay clean. Verify the complete credit in the final post text.
            credit = credit_comment(clip)
            correct_streamer = clip.get("credit_text") == credit_for(streamer)
            caption = clip_caption(video, config) or ""
            if not correct_streamer or not credit or credit not in caption:
                failures.append("the post caption does not credit the streamer or a known clipper")
        # 3. Something added to the raw stream (value_added).
        if not clip_value_added(clip):
            failures.append("no value_added recorded (it would be a plain re-upload)")
        # 4. The full quality gate passed, with nothing flagged for review.
        from src.clips.eligibility import review_checks
        if review_checks(clip)["state"] != "clean":
            failures.append("the quality gate did not pass cleanly (failed or 'needs review')")
        framing = (json.loads(clip.get("decision_json") or "{}").get("framing") or {})
        if framing.get("needs_review") or framing.get("check_passed") is False:
            failures.append("the layout check asks for review")
        # 5. The AI-content label when AI voice or images were used.
        metadata = json.loads(clip.get("metadata_json") or "{}")
        if metadata.get("uses_ai_media") and not metadata.get("ai_label"):
            failures.append("AI voice/images were used but the AI-content label is not set")
        # 6. Platform rules: TikTok stays upload-to-drafts until its audit passes.
        if TIKTOK_DELIVERY_MODE != "inbox":
            failures.append("TikTok must stay upload-to-drafts (inbox) until the app passes its audit")
        # 7. No near-identical uploads in a row.
        similar = too_similar_to_recent(connection, video, clip)
        if similar:
            failures.append("too similar to a recent clip: " + similar)
        # 8. The content safety filter checked the clip and found nothing (slurs, personal
        #    information on screen, music, adult pictures). "Not checked" counts as a failure.
        from src.clips import safety
        blocked = safety.autopilot_block(safety.saved_record(clip))
        if blocked:
            failures.append("content safety: " + blocked)
        return failures
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# Deciding what happens to a judged clip
# ---------------------------------------------------------------------------

def is_spot_check(video_id, share):
    """
    Decide, the same way every time, whether a would-be auto-approval goes to the owner anyway.

    A fingerprint of the video number picks about `share` of clips at random,
    but repeatably (so a test, or a re-run, gets the same answer).

    Args:
        video_id (int): The video.
        share (float): E.g. 0.1 for 10%.

    Returns:
        bool: True for a spot check.
    """
    number = int(hashlib.sha256(f"spot-check:{video_id}".encode("utf-8")).hexdigest(), 16) % 1000
    return number < share * 1000


def choose_action(probability, failures, settings, approved_today, spot_check):
    """
    Decide what the judge's answer means for one clip.

    Args:
        probability (float or None): The judge's approve probability (None = no usable answer).
        failures (list[str]): Hard-rule failures (any failure blocks an approval).
        settings (dict): From autopilot_settings().
        approved_today (int): Clips auto-approved (or, in shadow, would-be approved) today.
        spot_check (bool): Whether this clip is picked for a spot check.

    Returns:
        tuple: (action, reason) where action is "approve", "spot_check", "queue" or "discard".
    """
    if probability is None:
        return "queue", "no usable answer from the judge"
    if probability < settings["discard_threshold"]:
        return "discard", f"judge {probability:.2f} is below {settings['discard_threshold']}"
    if probability < settings["approve_threshold"]:
        return "queue", f"judge unsure ({probability:.2f})"
    if failures:
        return "queue", "hard rule: " + "; ".join(failures)
    if spot_check:
        return "spot_check", f"judge {probability:.2f}, picked for a random spot check"
    if approved_today >= settings["clips_needed_per_day"]:
        return "queue", f"judge {probability:.2f}, but today's {settings['clips_needed_per_day']} clips are already approved"
    return "approve", f"judge {probability:.2f} ≥ {settings['approve_threshold']}"


def approvals_today(channel, mode):
    """
    Count today's (UTC) auto-approvals, or would-be approvals in shadow mode.

    Args:
        channel (str): The clips channel.
        mode (str): "shadow" or "on".

    Returns:
        int: How many.
    """
    today = now_utc().date().isoformat()
    connection = get_connection()
    try:
        row = connection.execute("""SELECT COUNT(*) FROM autopilot_actions WHERE channel=? AND mode=?
            AND action='approve' AND cancelled_at='' AND substr(created_at, 1, 10)=?""",
            (channel, mode, today)).fetchone()
    finally:
        connection.close()
    return row[0]


def owner_rejected(connection, video_id):
    """
    Check whether the owner's last word on a video was "rejected".

    A re-cut puts a rejected clip back in the queue as a draft, so the video's
    status alone does not show this.

    Args:
        connection: An open SQLite connection.
        video_id (int): The video.

    Returns:
        bool: True when autopilot must leave the clip alone.
    """
    video = connection.execute("SELECT status FROM videos WHERE id=?", (video_id,)).fetchone()
    if video is not None and video["status"] == "rejected":
        return True
    decision = connection.execute("SELECT decision FROM review_decisions WHERE video_id=? ORDER BY id DESC LIMIT 1",
                                  (video_id,)).fetchone()
    return decision is not None and decision["decision"] == "rejected"


def save_action(connection, video_id, channel, mode, action, probability, reason, veto_until=""):
    """
    Add one row to autopilot_actions. The caller commits.

    Args:
        connection: An open SQLite connection.
        video_id, channel, mode, action, probability, reason: What was decided, and why.
        veto_until (str): When an approved clip may be posted ("" for everything else).
    """
    connection.execute("""INSERT INTO autopilot_actions (video_id, channel, mode, action, probability, reason,
        veto_until, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (video_id, channel, mode, action, probability, reason[:500], veto_until, as_text(now_utc())))


def apply_action(video_id, channel, mode, action, probability, reason, settings):
    """
    Record the action and, ONLY in "on" mode, carry it out.

    The clip's new status and the saved action (with its veto window) are one
    transaction: both are saved or neither is. So an approved clip can never be
    seen by the scheduler without its veto window. A clip the owner rejected is
    never changed.

    Args:
        video_id (int): The video.
        channel (str): The clips channel.
        mode (str): "shadow" (record only) or "on".
        action (str): From choose_action().
        probability (float or None): The judge's probability.
        reason (str): Why.
        settings (dict): From autopilot_settings().

    Returns:
        dict: The saved action.
    """
    from src.storage.queries import approve_video

    veto_until = ""
    with closing(get_connection()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        changes_clip = mode == "on" and action in ("approve", "discard")
        if changes_clip and owner_rejected(connection, video_id):
            action, reason = "queue", "you rejected this clip, so autopilot leaves it alone"
        elif changes_clip and action == "approve":
            veto_until = as_text(now_utc() + timedelta(hours=float(settings["veto_hours"])))
            notes = f"Auto-approved by autopilot ({reason}); posts after {veto_until}."
            if not approve_video(video_id, notes=notes, connection=connection):
                action, reason, veto_until = "queue", "could not approve (status changed)", ""
        elif changes_clip:
            connection.execute("UPDATE videos SET status='discarded' WHERE id=? AND status='drafted'", (video_id,))
        save_action(connection, video_id, channel, mode, action, probability, reason, veto_until)
    return {"video_id": video_id, "mode": mode, "action": action, "probability": probability, "reason": reason,
            "veto_until": veto_until}


# ---------------------------------------------------------------------------
# The bar for "on", the kill switch and the effective mode
# ---------------------------------------------------------------------------

def shadow_pairs(channel):
    """
    Pair each shadow judgement with the owner's later decision on the same clip.

    Args:
        channel (str): The clips channel.

    Returns:
        list[dict]: {"video_id", "probability", "action", "owner", "judged_at"} for reviewed clips.
    """
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT * FROM autopilot_actions WHERE channel=? AND mode='shadow'
            ORDER BY id""", (channel,)).fetchall()
    finally:
        connection.close()
    latest = {}
    for row in rows:
        latest[row["video_id"]] = dict(row)
    pairs = []
    for video_id, action in latest.items():
        owner = reviews.latest_decision_for(video_id)
        if owner is None or owner["decided_at"] < action["created_at"]:
            continue   # not reviewed yet, or reviewed before the judge looked (not a fair test)
        pairs.append({"video_id": video_id, "probability": action["probability"], "action": action["action"],
                      "owner": owner["decision"], "judged_at": action["created_at"], "title": owner["title"]})
    return pairs


def judge_says_yes(pair, threshold):
    """
    Whether the judge wanted to approve a clip (its probability reached the threshold).

    The judge is measured on its own answer: a clip it scored high but a hard
    rule blocked (e.g. the credit is missing) still counts as its "yes".

    Args:
        pair (dict): From shadow_pairs() ({"probability", ...}).
        threshold (float): autopilot.approve_threshold.

    Returns:
        bool: True for a would-be approval.
    """
    return pair["probability"] is not None and pair["probability"] >= threshold


def bar_status(channel, config):
    """
    Check the bar for turning autopilot "on" (measured in shadow mode).

    Bar: at least `bar_min_days` days and `bar_min_clips` reviewed clips in
    shadow mode; at least `bar_min_precision` of the judge's would-be
    approvals approved by the owner (without edits); zero hard-rule violations.

    Args:
        channel (str): The clips channel.
        config (dict): The channel YAML.

    Returns:
        dict: {"met", "days", "clips", "would_approve", "precision", "violations", "missing": [...]}.
    """
    settings = autopilot_settings(config)
    connection = get_connection()
    try:
        first = connection.execute("""SELECT MIN(created_at) FROM autopilot_actions WHERE channel=?
            AND mode='shadow'""", (channel,)).fetchone()[0]
        violations = connection.execute("""SELECT COUNT(*) FROM autopilot_actions WHERE channel=?
            AND action='hard_rule_violation'""", (channel,)).fetchone()[0]
    finally:
        connection.close()
    days = 0.0
    if first:
        days = (now_utc() - datetime.fromisoformat(first)).total_seconds() / 86400
    pairs = shadow_pairs(channel)
    would_approve = 0
    owner_approved = 0
    for pair in pairs:
        if judge_says_yes(pair, settings["approve_threshold"]):
            would_approve += 1
            owner_approved += int(pair["owner"] == "approved")
    precision = owner_approved / would_approve if would_approve else None
    missing = []
    if days < settings["bar_min_days"]:
        missing.append(f"{days:.1f} of {settings['bar_min_days']} days in shadow mode")
    if len(pairs) < settings["bar_min_clips"]:
        missing.append(f"{len(pairs)} of {settings['bar_min_clips']} shadow-judged clips reviewed")
    if precision is None or precision < settings["bar_min_precision"]:
        shown = "n/a" if precision is None else f"{precision:.0%}"
        missing.append(f"precision {shown} (needs {settings['bar_min_precision']:.0%})")
    if violations:
        missing.append(f"{violations} hard-rule violations")
    return {"met": not missing, "days": round(days, 1), "clips": len(pairs), "would_approve": would_approve,
            "precision": precision, "violations": violations, "missing": missing}


def kill_switch(channel, config):
    """
    Check the owner's verdicts on the last spot checks; trip the kill switch when accuracy dropped.

    Args:
        channel (str): The clips channel.
        config (dict): The channel YAML.

    Returns:
        dict: {"checked", "accepted", "share", "tripped"}.
    """
    settings = autopilot_settings(config)
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT video_id, created_at FROM autopilot_actions WHERE channel=?
            AND mode='on' AND action='spot_check' ORDER BY id DESC""", (channel,)).fetchall()
    finally:
        connection.close()
    verdicts = []
    for row in rows:
        owner = reviews.latest_decision_for(row["video_id"])
        if owner is not None and owner["decided_at"] >= row["created_at"]:
            verdicts.append(owner["decision"] == "approved")
        if len(verdicts) >= settings["kill_switch_window"]:
            break
    accepted = sum(verdicts)
    share = accepted / len(verdicts) if verdicts else None
    tripped = len(verdicts) >= settings["kill_switch_window"] and share < settings["kill_switch_minimum"]
    if tripped:
        set_forced_shadow(channel, f"Kill switch: the owner accepted {accepted} of the last {len(verdicts)} spot "
                                   f"checks ({share:.0%}, below {settings['kill_switch_minimum']:.0%}).")
    return {"checked": len(verdicts), "accepted": accepted, "share": share, "tripped": tripped}


def set_forced_shadow(channel, reason):
    """
    Put a channel back into shadow mode (the kill switch), remembering why.

    Args:
        channel (str): The clips channel.
        reason (str): Shown on every dashboard page until the owner clears it.
    """
    connection = get_connection()
    try:
        connection.execute("""INSERT INTO autopilot_state (channel, forced_shadow, reason, since) VALUES (?, 1, ?, ?)
            ON CONFLICT(channel) DO UPDATE SET forced_shadow=1, reason=excluded.reason, since=excluded.since""",
                           (channel, reason, as_text(now_utc())))
        connection.commit()
    finally:
        connection.close()


def clear_forced_shadow(channel):
    """
    The owner clears a tripped kill switch (autopilot may go "on" again if the bar is met).

    Args:
        channel (str): The clips channel.
    """
    connection = get_connection()
    try:
        connection.execute("UPDATE autopilot_state SET forced_shadow=0, reason='', since='' WHERE channel=?",
                           (channel,))
        connection.commit()
    finally:
        connection.close()


def forced_shadow(channel):
    """
    Return the kill switch's reason when it is tripped for a channel, else "".

    Args:
        channel (str): The clips channel.

    Returns:
        str: The reason.
    """
    connection = get_connection()
    try:
        row = connection.execute("SELECT * FROM autopilot_state WHERE channel=? AND forced_shadow=1",
                                 (channel,)).fetchone()
    finally:
        connection.close()
    return row["reason"] if row else ""


def effective_mode(channel, config):
    """
    Decide which mode really applies: "on" needs the bar met and no tripped kill switch.

    Args:
        channel (str): The clips channel.
        config (dict): The channel YAML.

    Returns:
        tuple: (mode, reason) — e.g. ("shadow", "autopilot.mode is on, but the bar is not met: ...").
    """
    settings = autopilot_settings(config)
    if settings["mode"] != "on":
        return settings["mode"], f"autopilot.mode is {settings['mode']}"
    tripped = forced_shadow(channel)
    if tripped:
        return "shadow", tripped
    bar = bar_status(channel, config)
    if not bar["met"]:
        return "shadow", "autopilot.mode is on, but the bar is not met: " + "; ".join(bar["missing"])
    return "on", "the bar is met"


# ---------------------------------------------------------------------------
# Veto window, posting check and the daily digest
# ---------------------------------------------------------------------------

def latest_approval(video_id):
    """
    Return the newest not-cancelled autopilot approval of a video ("on" mode), or None.

    Args:
        video_id (int): The video.

    Returns:
        dict or None: The action row.
    """
    connection = get_connection()
    try:
        row = connection.execute("""SELECT * FROM autopilot_actions WHERE video_id=? AND mode='on'
            AND action='approve' AND cancelled_at='' ORDER BY id DESC LIMIT 1""", (video_id,)).fetchone()
    finally:
        connection.close()
    return dict(row) if row else None


def posting_block_reason(video_id, config, connection=None):
    """
    Refuse to post an auto-approved clip during its veto window, or when a hard rule fails.

    Used by the publishing scheduler before every upload. Clips the owner
    approved by hand are not affected.

    Args:
        video_id (int): The video.
        config (dict): The channel YAML.
        connection: The scheduler's open transaction. When given, a failed hard rule is saved
                    in it (the caller commits). A second connection could not write, because
                    the scheduler already holds the database.

    Returns:
        str: The reason it may not be posted yet, or "".
    """
    approval = latest_approval(video_id)
    if approval is None:
        return ""
    if now_utc() < datetime.fromisoformat(approval["veto_until"]):
        return f"autopilot veto window: it may be posted after {approval['veto_until']} (cancel it in the digest)"
    failures = hard_rule_failures(video_id, config)
    if failures:
        if connection is not None:
            save_action(connection, video_id, approval["channel"], "on", "hard_rule_violation", None, "; ".join(failures))
        return "autopilot hard rule failed: " + "; ".join(failures)
    return ""


def cancel_auto_approval(video_id):
    """
    The owner cancels an auto-approval in the veto window: the clip goes back to the review queue.

    Args:
        video_id (int): The video.

    Returns:
        bool: True when an approval was cancelled.
    """
    approval = latest_approval(video_id)
    if approval is None:
        return False
    connection = get_connection()
    try:
        posted = connection.execute("SELECT 1 FROM publishing_deliveries WHERE video_id=?", (video_id,)).fetchone()
        if posted:
            raise ValueError("This clip was already sent to a platform; it can no longer be cancelled here.")
        connection.execute("UPDATE autopilot_actions SET cancelled_at=? WHERE id=?",
                           (as_text(now_utc()), approval["id"]))
        connection.execute("UPDATE videos SET status='drafted', approved_at=NULL WHERE id=? AND status='approved'",
                           (video_id,))
        connection.commit()
    finally:
        connection.close()
    return True


def digest(channel, hours=24):
    """
    List what the autopilot did (or, in shadow mode, would have done) recently.

    Args:
        channel (str): The clips channel.
        hours (float): How far back.

    Returns:
        list[dict]: Actions, newest first, with the video title.
    """
    since = as_text(now_utc() - timedelta(hours=hours))
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT a.*, v.story_title, v.status FROM autopilot_actions a
            LEFT JOIN videos v ON v.id = a.video_id WHERE a.channel=? AND a.created_at >= ?
            ORDER BY a.id DESC""", (channel, since)).fetchall()
    finally:
        connection.close()
    items = []
    for row in rows:
        item = dict(row)
        item["can_cancel"] = (item["mode"] == "on" and item["action"] == "approve" and not item["cancelled_at"]
                              and item["status"] == "approved")
        items.append(item)
    return items


def discarded_clips(channel, limit=100):
    """
    List the clips autopilot discarded (the owner can still open and approve them).

    Args:
        channel (str): The clips channel.
        limit (int): Most rows.

    Returns:
        list[dict]: {"id", "story_title", "created_at"} newest first.
    """
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT id, story_title, created_at FROM videos WHERE channel=?
            AND status='discarded' ORDER BY id DESC LIMIT ?""", (channel, limit)).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# The job that judges new clips
# ---------------------------------------------------------------------------

def clips_to_judge(channel):
    """
    List drafted clip videos the judge has not looked at since they last changed.

    A clip is judged again after an edit in the app or a new render (its
    video file is newer than the last judgement).

    Args:
        channel (str): The clips channel.

    Returns:
        list[int]: Video IDs, oldest first.
    """
    import os

    connection = get_connection()
    try:
        rows = connection.execute("""SELECT v.id, v.video_path,
                (SELECT MAX(a.created_at) FROM autopilot_actions a WHERE a.video_id = v.id) AS judged_at,
                (SELECT MAX(e.made_at) FROM review_edits e WHERE e.video_id = v.id) AS edited_at
            FROM videos v JOIN clips c ON c.video_id = v.id
            WHERE v.channel=? AND v.status='drafted' AND v.video_path IS NOT NULL ORDER BY v.id""",
            (channel,)).fetchall()
    finally:
        connection.close()
    ids = []
    for row in rows:
        if not os.path.isfile(row["video_path"]):
            continue   # still rendering, or the file was released
        if row["judged_at"] is None:
            ids.append(row["id"])
            continue
        if row["edited_at"] and row["edited_at"] > row["judged_at"]:
            ids.append(row["id"])
            continue
        rendered_at = datetime.fromtimestamp(os.path.getmtime(row["video_path"]), timezone.utc)
        if as_text(rendered_at) > row["judged_at"]:
            ids.append(row["id"])
    return ids


def safety_block(video_id, config):
    """
    Ask the content safety filter whether a clip may be handled automatically.

    A clip made before the filter existed (or by a channel that had it off)
    has no safety record; it is checked now, on this computer, for free.

    Args:
        video_id (int): The video.
        config (dict): The channel YAML.

    Returns:
        str: Why the clip must go to the owner's queue, or "" when the filter
             checked it and found nothing.
    """
    from src.clips import safety
    from src.clips.store import get_clip_for_video

    clip = get_clip_for_video(video_id)
    if clip is None:
        return "not a clip video"
    record = safety.saved_record(dict(clip))
    if not record.get("checks") and (config.get("safety") or {}).get("enabled"):
        try:
            record = safety.check_existing_clip(video_id, config) or {}
        except Exception as error:   # a broken check must never let a clip through unchecked
            return f"the content safety filter failed ({error})"
    return safety.autopilot_block(record)


def run_autopilot(channel, config, llm):
    """
    Judge new clips and apply (in "on") or record (in "shadow") what autopilot decides.

    Args:
        channel (str): The clips channel.
        config (dict): The channel YAML.
        llm (LLMClient): The metered AI client (the job's spending allowance).

    Returns:
        dict: {"mode", "reason", "judged", "actions": {action: count}, "kill_switch": {...}}.
    """
    from src.clips import judge
    from src.generation.llm import CallLimitReached

    settings = autopilot_settings(config)
    mode, reason = effective_mode(channel, config)
    summary = {"mode": mode, "reason": reason, "judged": 0, "actions": {}}
    if mode == "off":
        return summary
    if mode == "on":
        summary["kill_switch"] = kill_switch(channel, config)
        mode, reason = effective_mode(channel, config)
        summary.update({"mode": mode, "reason": reason})
    # In production the judge may learn from every decision (the held-back split is for the honest test).
    pool = reviews.latest_decisions(channel)
    for video_id in clips_to_judge(channel)[:int(settings["max_judge_calls"])]:
        # The content safety filter comes BEFORE the judge. A flagged clip goes to the owner's
        # queue whatever the judge would say (never approved, never discarded), so no judge
        # call is paid for it.
        blocked = safety_block(video_id, config)
        if blocked:
            apply_action(video_id, channel, mode, "queue", None, "content safety: " + blocked, settings)
            summary["actions"]["queue"] = summary["actions"].get("queue", 0) + 1
            summary["safety_blocked"] = summary.get("safety_blocked", 0) + 1
            continue
        try:
            result = judge.judge_video(video_id, config, llm, pool, mode=mode)
        except CallLimitReached:
            break
        summary["judged"] += 1
        failures = []
        if result["probability"] is not None and result["probability"] >= settings["approve_threshold"]:
            failures = hard_rule_failures(video_id, config)
        spot = mode == "on" and is_spot_check(video_id, settings["spot_check_share"])
        action, why = choose_action(result["probability"], failures, settings, approvals_today(channel, mode), spot)
        apply_action(video_id, channel, mode, action, result["probability"], why, settings)
        summary["actions"][action] = summary["actions"].get(action, 0) + 1
    return summary


def agreement_summary(channel, threshold=DEFAULTS["approve_threshold"]):
    """
    Compare the judge's shadow decisions with the owner's (for the Acceptance page).

    Args:
        channel (str): The clips channel.
        threshold (float): autopilot.approve_threshold (the judge's "yes").

    Returns:
        dict: {"pairs", "agreement", "would_approve", "precision"}; agreement counts the
              judge's yes (probability ≥ threshold) vs the owner's "approved".
    """
    pairs = shadow_pairs(channel)
    same = 0
    would_approve = 0
    good = 0
    for pair in pairs:
        judge_yes = judge_says_yes(pair, threshold)
        owner_yes = pair["owner"] == "approved"
        same += int(judge_yes == owner_yes)
        if judge_yes:
            would_approve += 1
            good += int(owner_yes)
    return {"pairs": pairs, "agreement": same / len(pairs) if pairs else None, "would_approve": would_approve,
            "precision": good / would_approve if would_approve else None}
