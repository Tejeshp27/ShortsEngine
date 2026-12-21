# =============================================================
# src/clips/reviews.py — the owner's review decisions, saved so they can be measured
#
# Phase 10 ("Autopilot", docs/AUTOPILOT_PLAN.md) needs to know WHY clips are
# rejected before anything can be improved or automated. This file:
#   - saves every review decision with its reasons, note and edits
#     (table review_decisions);
#   - saves the changes the owner makes in the app before deciding
#     (table review_edits: trim points, hook text, layout, title, caption);
#   - works out the acceptance rate (approved WITHOUT edits ÷ all reviewed),
#     per streamer, per layout, per week, and ranks the reject reasons;
#   - imports older decisions (status only) with the reason "unknown".
#
# The reasons and the pipeline stage each one points to live in
# config/review_reasons.yaml. Everything here is local and free.
#
# Run:  python -m src.clips.reviews import     (bring in old decisions once)
#       python -m src.clips.reviews summary    (print the current numbers)
# =============================================================

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from contextlib import closing

import yaml

from src.storage.database import get_connection

# The file that lists the reject reasons and edit kinds (found from this file's
# place in the project, so it works whatever folder the program runs in).
PROJECT_ROOT = Path(__file__).resolve().parents[2]
REASONS_FILE = PROJECT_ROOT / "config" / "review_reasons.yaml"

# The three decisions the review page can save.
DECISIONS = ("approved", "approved_with_edits", "rejected")

# The reason given to imported decisions, whose reasons were never recorded.
UNKNOWN_REASON = {"code": "unknown", "label": "Unknown (imported)", "stage": "unknown"}


def create_review_tables(connection):
    """
    Add the review tables to the database if they are missing.

    review_decisions has one row per decision (the newest row for a video is
    the one that counts, so a change of mind is kept as history).
    review_edits has one row per change made in the app; decision_id stays
    empty until a decision uses it.

    Args:
        connection: An open SQLite connection owned by the caller.
    """
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS review_decisions (
            id INTEGER PRIMARY KEY,
            video_id INTEGER NOT NULL,
            channel TEXT NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('approved', 'approved_with_edits', 'rejected')),
            reasons_json TEXT NOT NULL DEFAULT '[]',
            note TEXT NOT NULL DEFAULT '',
            edits_json TEXT NOT NULL DEFAULT '[]',
            streamer TEXT NOT NULL DEFAULT '',
            layout TEXT NOT NULL DEFAULT '',
            pipeline_version TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'review',
            decided_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS review_decisions_video ON review_decisions(video_id, id);
        CREATE TABLE IF NOT EXISTS review_edits (
            id INTEGER PRIMARY KEY,
            video_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            before_value TEXT NOT NULL DEFAULT '',
            after_value TEXT NOT NULL DEFAULT '',
            made_at TEXT NOT NULL,
            decision_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS review_edits_video ON review_edits(video_id, decision_id);
    """)


def now_text():
    """Return the current UTC time as text, e.g. "2026-11-28T05:10:00+00:00"."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_reason_config(path=None):
    """
    Read the reject reasons and edit kinds from config/review_reasons.yaml.

    Args:
        path (str or Path or None): Another file to read (tests); None = the usual file.

    Returns:
        dict: {"reasons": [{"code", "label", "stage"}, ...], "edit_kinds": [{"code", "label"}, ...]}.
    """
    data = yaml.safe_load(Path(path or REASONS_FILE).read_text(encoding="utf-8")) or {}
    return {"reasons": list(data.get("reasons") or []), "edit_kinds": list(data.get("edit_kinds") or [])}


def reason_lookup(config=None):
    """
    Map each reason code to its label and stage (including "unknown").

    Args:
        config (dict or None): From load_reason_config(); None = read the file.

    Returns:
        dict: code → {"code", "label", "stage"}.
    """
    config = config or load_reason_config()
    lookup = {UNKNOWN_REASON["code"]: UNKNOWN_REASON}
    for reason in config["reasons"]:
        lookup[reason["code"]] = reason
    return lookup


def check_decision(decision, reasons, edit_kinds=(), config=None):
    """
    Check a decision from the review page before anything is saved.

    Args:
        decision (str): "approved", "approved_with_edits" or "rejected".
        reasons (list[str]): Ticked reason codes.
        edit_kinds (list[str]): Ticked kinds of change made outside the app.
        config (dict or None): From load_reason_config().

    Returns:
        tuple: (decision, reasons, edit_kinds) cleaned up (no repeats; a plain
               approval keeps no reasons).

    Raises:
        ValueError: An unknown decision or reason, or a rejection with no reason.
    """
    config = config or load_reason_config()
    if decision not in DECISIONS:
        raise ValueError("Choose approve, approve with edits or reject.")
    known = []
    for reason in config["reasons"]:
        known.append(reason["code"])
    clean_reasons = []
    for code in reasons:
        if code not in known:
            raise ValueError(f"Unknown reject reason: {code}.")
        if code not in clean_reasons:
            clean_reasons.append(code)
    known_kinds = []
    for kind in config["edit_kinds"]:
        known_kinds.append(kind["code"])
    clean_kinds = []
    for code in edit_kinds:
        if code not in known_kinds:
            raise ValueError(f"Unknown kind of edit: {code}.")
        if code not in clean_kinds:
            clean_kinds.append(code)
    if decision == "rejected" and not clean_reasons:
        # A rejection without a reason teaches the system nothing.
        raise ValueError("Tick at least one reason for the rejection.")
    if decision == "approved":
        clean_reasons = []
        clean_kinds = []
    return decision, clean_reasons, clean_kinds


def record_edit(video_id, kind, before, after):
    """
    Save one change the owner made in the app (it waits for the next decision).

    Nothing is saved when the value did not really change.

    Args:
        video_id (int): The video.
        kind (str): "trim", "hook", "layout", "title", "post_caption" (the post text)
            or "credit" (the streamer credit).
        before: The old value (any type; saved as text).
        after: The new value.

    Returns:
        bool: True when an edit was saved.
    """
    before_text = str(before if before is not None else "").strip()
    after_text = str(after if after is not None else "").strip()
    if before_text == after_text:
        return False
    connection = get_connection()
    try:
        connection.execute("""INSERT INTO review_edits (video_id, kind, before_value, after_value, made_at)
            VALUES (?, ?, ?, ?, ?)""", (video_id, kind, before_text, after_text, now_text()))
        connection.commit()
    finally:
        connection.close()
    return True


def replaced_segment(edit):
    """Return True when saved timing ranges have no shared footage."""
    try:
        start, end = map(float, edit["before"].split("-"))
        new_start, new_end = map(float, edit["after"].split("-"))
    except (ValueError, AttributeError, KeyError):
        return False
    return new_start >= end or new_end <= start


def trim_shift(edit):
    """
    Read how far a trim edit moved the start and end, in seconds.

    Args:
        edit (dict): A "trim" edit with before/after like "12.00-40.00".

    Returns:
        tuple or None: (start shift, end shift); None when the values cannot be read.
    """
    if replaced_segment(edit):
        return None
    try:
        before_start, before_end = edit["before"].split("-")
        after_start, after_end = edit["after"].split("-")
        return float(after_start) - float(before_start), float(after_end) - float(before_end)
    except (ValueError, AttributeError, KeyError):
        return None


def describe_edit(edit, max_length=90):
    """
    Say in words what one of the owner's edits changed, for the models that learn from it.

    Args:
        edit (dict): {"kind", "before", "after"} from review_edits.
        max_length (int): Longest old/new text shown.

    Returns:
        str: E.g. 'start 2.0 s later, end 3.5 s earlier' or 'title "old" → "new"'.
    """
    if edit["kind"] == "trim":
        if replaced_segment(edit):
            return "chose a different segment"
        shift = trim_shift(edit)
        if shift is None:
            return "timing"
        parts = []
        for edge, seconds in (("start", shift[0]), ("end", shift[1])):
            if abs(seconds) >= 0.05:
                direction = "later" if seconds > 0 else "earlier"
                parts.append(f"{edge} {abs(seconds):.1f} s {direction}")
        return ", ".join(parts) or "timing"
    name = edit["kind"].replace("_", " ")
    if edit.get("before") and edit.get("after"):
        return f'{name} "{edit["before"][:max_length]}" → "{edit["after"][:max_length]}"'
    return name


def pending_edits(video_id):
    """
    List the in-app changes made since the video's last decision.

    Args:
        video_id (int): The video.

    Returns:
        list[dict]: {"id", "kind", "before", "after", "made_at"} oldest first.
    """
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT * FROM review_edits WHERE video_id=? AND decision_id IS NULL
            ORDER BY id""", (video_id,)).fetchall()
    finally:
        connection.close()
    edits = []
    for row in rows:
        edits.append({"id": row["id"], "kind": row["kind"], "before": row["before_value"],
                      "after": row["after_value"], "made_at": row["made_at"]})
    return edits


def clip_layout_name(clip):
    """
    Name the layout a clip was rendered with, e.g. "split" or "face_crop+split".

    Args:
        clip (dict or None): The clips row.

    Returns:
        str: The layout(s) of its parts in order, or "unknown".
    """
    if not clip:
        return "unknown"
    decision = json.loads(clip.get("decision_json") or "{}")
    names = []
    for segment in (decision.get("framing") or {}).get("segments") or []:
        mode = segment.get("mode", "")
        if mode and mode not in names:
            names.append(mode)
    if names:
        return "+".join(names)
    metadata = json.loads(clip.get("metadata_json") or "{}")
    return metadata.get("layout") or "unknown"


def clip_pipeline_version(clip):
    """
    Return the ranking profile version that chose a clip (e.g. "v4"), or "".

    Args:
        clip (dict or None): The clips row.

    Returns:
        str: The version, so the Acceptance page can compare pipeline versions.
    """
    if not clip:
        return ""
    decision = json.loads(clip.get("decision_json") or "{}")
    return str((decision.get("selection") or {}).get("profile_version") or "")


def video_facts(connection, video_id):
    """
    Read what a decision row stores about its video: channel, streamer, layout, version, title.

    Args:
        connection: An open SQLite connection.
        video_id (int): The video.

    Returns:
        dict: {"channel", "streamer", "layout", "pipeline_version", "title"}.

    Raises:
        ValueError: When the video does not exist.
    """
    video = connection.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if video is None:
        raise ValueError("Video not found.")
    clip = connection.execute("SELECT * FROM clips WHERE video_id=?", (video_id,)).fetchone()
    clip = dict(clip) if clip else None
    return {"channel": video["channel"], "streamer": (clip or {}).get("streamer", ""),
            "layout": clip_layout_name(clip) if clip else "", "pipeline_version": clip_pipeline_version(clip),
            "title": video["story_title"] or ""}


def record_decision(video_id, decision, reasons=(), note="", edit_kinds=(), source="review", config=None,
                    connection=None):
    """
    Save the owner's decision on a video, with its reasons, note and edits.

    In-app edits made since the last decision are attached to it; an approval
    that has any edits counts as "approved with edits" automatically.

    Args:
        video_id (int): The video.
        decision (str): "approved", "approved_with_edits" or "rejected".
        reasons (list[str]): Reason codes (see config/review_reasons.yaml).
        note (str): Optional short note.
        edit_kinds (list[str]): Kinds of change made outside the app (ticked).
        source (str): "review" (the review page), "imported" or "spot_check".
        connection: Optional transaction that also saves the status change.
        config (dict or None): From load_reason_config().

    Returns:
        dict: The saved decision {"id", "decision", "reasons", "edits", ...}.

    Example:
        record_decision(131, "rejected", ["boring"], "nothing happens")
    """
    if connection is None:
        with closing(get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return record_decision(video_id, decision, reasons, note, edit_kinds, source, config, db)
    decision, reasons, edit_kinds = check_decision(decision, list(reasons), list(edit_kinds), config)
    edits = pending_edits(video_id)
    for kind in edit_kinds:
        edits.append({"kind": kind, "before": "", "after": "", "made_at": now_text(), "outside_app": True})
    if decision == "approved" and edits:
        decision = "approved_with_edits"
    facts = video_facts(connection, video_id)
    cursor = connection.execute("""INSERT INTO review_decisions (video_id, channel, decision, reasons_json,
        note, edits_json, streamer, layout, pipeline_version, title, source, decided_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (video_id, facts["channel"], decision, json.dumps(reasons), (note or "").strip()[:2000],
         json.dumps(edits), facts["streamer"], facts["layout"], facts["pipeline_version"],
         facts["title"][:200], source, now_text()))
    decision_id = cursor.lastrowid
    connection.execute("UPDATE review_edits SET decision_id=? WHERE video_id=? AND decision_id IS NULL",
                       (decision_id, video_id))
    return {"id": decision_id, "video_id": video_id, "decision": decision, "reasons": reasons,
            "note": note, "edits": edits, **facts}


def row_to_decision(row):
    """
    Turn a review_decisions row into a plain dictionary with lists decoded.

    Args:
        row: A database row.

    Returns:
        dict: The decision with "reasons" and "edits" as lists.
    """
    item = dict(row)
    item["reasons"] = json.loads(item.pop("reasons_json") or "[]")
    item["edits"] = json.loads(item.pop("edits_json") or "[]")
    return item


def latest_decisions(channel=None, since=None, until=None):
    """
    Return the newest decision for each video (a change of mind replaces the old one).

    Args:
        channel (str or None): Only this channel; None = every channel.
        since (str or None): Only decisions on or after this date ("YYYY-MM-DD").
        until (str or None): Only decisions before this date.

    Returns:
        list[dict]: One decision per video, oldest first.
    """
    connection = get_connection()
    try:
        rows = connection.execute("SELECT * FROM review_decisions ORDER BY id").fetchall()
    finally:
        connection.close()
    newest = {}
    for row in rows:
        newest[row["video_id"]] = row_to_decision(row)
    chosen = []
    for decision in newest.values():
        if channel and decision["channel"] != channel:
            continue
        if since and decision["decided_at"][:10] < since:
            continue
        if until and decision["decided_at"][:10] >= until:
            continue
        chosen.append(decision)
    chosen.sort(key=decision_time)
    return chosen


def decision_time(decision):
    """Return a decision's time text (used to sort decisions oldest first)."""
    return decision["decided_at"]


def latest_decision_for(video_id):
    """
    Return a video's newest decision, or None when it was never reviewed.

    Args:
        video_id (int): The video.

    Returns:
        dict or None: The decision.
    """
    connection = get_connection()
    try:
        row = connection.execute("SELECT * FROM review_decisions WHERE video_id=? ORDER BY id DESC LIMIT 1",
                                 (video_id,)).fetchone()
    finally:
        connection.close()
    return row_to_decision(row) if row else None


def acceptance_numbers(decisions):
    """
    Work out the acceptance rate of a group of decisions.

    Acceptance rate = clips approved WITHOUT edits ÷ all clips reviewed.
    "Approved with edits" is counted separately and is NOT accepted.

    Args:
        decisions (list[dict]): From latest_decisions().

    Returns:
        dict: {"reviewed", "accepted", "with_edits", "rejected", "rate"};
              rate is None when nothing was reviewed (not 0%).

    Example:
        acceptance_numbers([{"decision": "approved"}, {"decision": "rejected"}])["rate"]  # → 0.5
    """
    accepted = 0
    with_edits = 0
    rejected = 0
    for decision in decisions:
        if decision["decision"] == "approved":
            accepted += 1
        elif decision["decision"] == "approved_with_edits":
            with_edits += 1
        else:
            rejected += 1
    reviewed = accepted + with_edits + rejected
    rate = None
    if reviewed:
        rate = accepted / reviewed
    return {"reviewed": reviewed, "accepted": accepted, "with_edits": with_edits, "rejected": rejected,
            "rate": rate}


def rates_by(decisions, field):
    """
    Work out the acceptance rate for each value of one field (streamer, layout ...).

    Args:
        decisions (list[dict]): From latest_decisions().
        field (str): The decision field to group by, e.g. "streamer".

    Returns:
        list[dict]: {"name", "reviewed", "accepted", "with_edits", "rejected", "rate"},
                    the most-reviewed group first.
    """
    groups = {}
    for decision in decisions:
        name = decision.get(field) or "unknown"
        groups.setdefault(name, []).append(decision)
    rows = []
    for name, members in groups.items():
        rows.append({"name": name, **acceptance_numbers(members)})
    rows.sort(key=reviewed_count, reverse=True)
    return rows


def reviewed_count(row):
    """Return how many decisions a group holds (used to sort groups)."""
    return row["reviewed"]


def week_start(time_text):
    """
    Return the Monday that starts the week of a decision, e.g. "2026-11-23".

    Args:
        time_text (str): A decision time ("2026-11-27T22:00:00+00:00").

    Returns:
        str: The Monday's date.
    """
    day = datetime.fromisoformat(time_text[:10])
    monday = day - timedelta(days=day.weekday())
    return monday.date().isoformat()


def weekly_rates(decisions):
    """
    Work out the acceptance rate for each week, oldest week first.

    Args:
        decisions (list[dict]): From latest_decisions().

    Returns:
        list[dict]: {"week", "reviewed", "accepted", "with_edits", "rejected", "rate"}.
    """
    weeks = {}
    for decision in decisions:
        weeks.setdefault(week_start(decision["decided_at"]), []).append(decision)
    rows = []
    for week in sorted(weeks):
        rows.append({"week": week, **acceptance_numbers(weeks[week])})
    return rows


def reason_ranking(decisions, config=None):
    """
    Count how often each reject reason was ticked, most common first.

    Only rejected clips count. A clip with three reasons adds one to each.

    Args:
        decisions (list[dict]): From latest_decisions().
        config (dict or None): From load_reason_config().

    Returns:
        list[dict]: {"code", "label", "stage", "count", "share"} where share is the
                    part of rejected clips that had this reason.
    """
    lookup = reason_lookup(config)
    counts = {}
    rejected = 0
    for decision in decisions:
        if decision["decision"] != "rejected":
            continue
        rejected += 1
        for code in decision["reasons"] or ["unknown"]:
            counts[code] = counts.get(code, 0) + 1
    rows = []
    for code, count in counts.items():
        reason = lookup.get(code, {"code": code, "label": code, "stage": "other"})
        rows.append({"code": code, "label": reason["label"], "stage": reason["stage"], "count": count,
                     "share": count / rejected if rejected else 0.0})
    rows.sort(key=reason_count, reverse=True)
    return rows


def reason_count(row):
    """Return a reason's count (used to sort reasons)."""
    return row["count"]


def stage_ranking(reasons):
    """
    Add up the reject reasons per pipeline stage (selection, editing, ...).

    Args:
        reasons (list[dict]): From reason_ranking().

    Returns:
        list[dict]: {"stage", "count"}, the stage with the most reasons first.
    """
    totals = {}
    for reason in reasons:
        totals[reason["stage"]] = totals.get(reason["stage"], 0) + reason["count"]
    rows = []
    for stage, count in totals.items():
        rows.append({"stage": stage, "count": count})
    rows.sort(key=reason_count, reverse=True)
    return rows


def import_old_decisions():
    """
    Bring in decisions made before reasons were recorded (once; repeats change nothing).

    Approved and posted videos become "approved" ("approved with edits" when the
    owner re-cut them in the app); rejected videos become "rejected"
    with the reason "unknown". The old review note is kept.

    Returns:
        int: How many decisions were imported.
    """
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        videos = connection.execute("""SELECT v.* FROM videos v WHERE v.status IN ('approved', 'posted', 'rejected')
            AND NOT EXISTS (SELECT 1 FROM review_decisions d WHERE d.video_id = v.id)
            ORDER BY v.id""").fetchall()
        imported = 0
        for video in videos:
            recut = connection.execute("""SELECT 1 FROM jobs WHERE video_id=? AND kind='clip_render'
                AND status='succeeded' LIMIT 1""", (video["id"],)).fetchone()
            if video["status"] == "rejected":
                decision = "rejected"
                reasons = ["unknown"]
                decided_at = video["created_at"]
            else:
                decision = "approved_with_edits" if recut else "approved"
                reasons = []
                decided_at = video["approved_at"] or video["posted_at"] or video["created_at"]
            edits = []
            if recut:
                edits.append({"kind": "trim", "before": "", "after": "", "made_at": decided_at,
                              "outside_app": False, "imported": True})
            facts = video_facts(connection, video["id"])
            connection.execute("""INSERT INTO review_decisions (video_id, channel, decision, reasons_json, note,
                edits_json, streamer, layout, pipeline_version, title, source, decided_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'imported', ?)""",
                (video["id"], facts["channel"], decision, json.dumps(reasons), video["reviewer_notes"] or "",
                 json.dumps(edits), facts["streamer"], facts["layout"], facts["pipeline_version"],
                 facts["title"][:200], normalise_time(decided_at)))
            imported += 1
        connection.commit()
    finally:
        connection.close()
    return imported


def normalise_time(text):
    """
    Make an old timestamp comparable with new ones ("YYYY-MM-DDTHH:MM:SS+00:00").

    Args:
        text (str or None): A stored time, possibly without a time zone.

    Returns:
        str: The time in the standard form (now, when missing).
    """
    if not text:
        return now_text()
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return now_text()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def summary_text(channel=None, since=None):
    """
    Write the current acceptance numbers as plain text (for the command line).

    Args:
        channel (str or None): Only this channel.
        since (str or None): Only decisions from this date.

    Returns:
        str: A few lines of numbers.
    """
    decisions = latest_decisions(channel, since)
    numbers = acceptance_numbers(decisions)
    lines = [f"Reviewed {numbers['reviewed']}: accepted {numbers['accepted']}, with edits {numbers['with_edits']}, "
             f"rejected {numbers['rejected']} → acceptance "
             f"{'n/a' if numbers['rate'] is None else format(numbers['rate'], '.0%')}"]
    for row in rates_by(decisions, "streamer"):
        lines.append(f"  {row['name']}: {row['accepted']}/{row['reviewed']}")
    for reason in reason_ranking(decisions)[:5]:
        lines.append(f"  reason {reason['label']} ({reason['stage']}): {reason['count']}")
    return "\n".join(lines)


def main(arguments=None):
    """
    Command line: import old decisions or print the acceptance numbers.

    Args:
        arguments (list[str] or None): Command-line words (None = the real ones).

    Returns:
        int: 0.
    """
    from src.storage.database import create_tables

    parser = argparse.ArgumentParser(description="Review decisions and the acceptance rate (Phase 10).")
    parser.add_argument("command", choices=["import", "summary"])
    parser.add_argument("--channel", help="Only this channel.")
    parser.add_argument("--since", help="Only decisions from this date (YYYY-MM-DD).")
    options = parser.parse_args(arguments)
    create_tables()
    if options.command == "import":
        print(f"Imported {import_old_decisions()} old decisions (reasons: unknown).")
    print(summary_text(options.channel, options.since))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
