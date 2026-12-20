"""Count unreviewed drafts across the entire channel."""

from contextlib import closing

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
    """Return whether this channel has reached its configured review limit."""
    return draft_count(channel, connection) >= settings.automation.max_waiting_drafts
