"""Count unreviewed drafts across the entire channel."""

import os
from contextlib import closing, contextmanager

from src.storage.database import get_connection


def draft_count(channel, connection=None):
    """Return the number of drafts, using the caller's transaction when supplied."""
    if connection is None:
        with closing(get_connection()) as database:
            return draft_count(channel, database)
    row = connection.execute(
        "SELECT COUNT(*) FROM videos WHERE channel=? AND status='drafted'", (channel,)
    ).fetchone()
    return row[0]


def queue_full(channel, settings, connection=None):
    """Count finished drafts and slots held by live renderers against the channel limit."""
    from src.dashboard.jobs import worker_alive

    if connection is None:
        with closing(get_connection()) as database:
            return queue_full(channel, settings, database)
    count = draft_count(channel, connection)
    claims = connection.execute("""SELECT maker_pid, maker_started FROM clips
        WHERE channel=? AND maker_pid IS NOT NULL AND video_id IS NULL""", (channel,))
    for claim in claims:
        if worker_alive(claim["maker_pid"], claim["maker_started"]):
            count += 1
    return count >= settings.automation.max_waiting_drafts


class DraftUnavailable(ValueError):
    """Signal that no draft slot is available or another process owns the cut."""


@contextmanager
def reserve_draft(channel, settings, clip_id):
    """Claim one unlinked clip and queue slot together. Release both even if preparation fails."""
    from src.dashboard.jobs import process_start, worker_alive

    pid = os.getpid()
    started = process_start(pid)
    with closing(get_connection()) as database, database:
        database.execute("BEGIN IMMEDIATE")
        clip = database.execute("SELECT * FROM clips WHERE id=? AND channel=?", (clip_id, channel)).fetchone()
        if not clip or clip["video_id"] or worker_alive(clip["maker_pid"], clip["maker_started"]):
            raise DraftUnavailable("Another job has already claimed or finished this cut.")
        if queue_full(channel, settings, database):
            raise DraftUnavailable("Review queue full. Review drafts before making more.")
        database.execute("UPDATE clips SET maker_pid=?, maker_started=? WHERE id=?", (pid, started, clip_id))
    try:
        yield dict(clip)
    finally:
        with closing(get_connection()) as database, database:
            database.execute("""UPDATE clips SET maker_pid=NULL, maker_started=NULL
                WHERE id=? AND maker_pid=? AND maker_started IS ?""", (clip_id, pid, started))
