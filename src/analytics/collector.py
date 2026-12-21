# =============================================================
# src/analytics/collector.py — the metrics table: save and read
#                              video performance numbers
#
# Views, likes, comments, shares and watch time are saved once a
# day for every posted video. The numbers themselves are fetched
# by the account-aware collector (src/analytics/accounts.py),
# which knows each channel's connected accounts; this file holds
# the metrics table, save_metrics() and the summary query the
# dashboard and the ranking feedback read.
#
# Run once a day from a cron job or scheduler:
#   python -m src.analytics.collector
#
# Data flows:
#   accounts.sync_channel() ─► save_metrics() ─► metrics table in DB
# =============================================================

from datetime import datetime, timezone

from src.storage.database import get_connection


def _ensure_metrics_table():
    """
    Create the metrics table if it doesn't exist yet.

    This table was not part of the original schema (added in Phase 6).
    It's safe to call on every run.
    """
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS metrics (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id        INTEGER REFERENCES videos(id) ON DELETE CASCADE,
            platform        TEXT    NOT NULL,
            platform_post_id TEXT,
            views           INTEGER DEFAULT 0,
            likes           INTEGER DEFAULT 0,
            comments        INTEGER DEFAULT 0,
            shares          INTEGER DEFAULT 0,
            watch_time_sec  REAL    DEFAULT 0.0,
            collected_at    TEXT    NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def save_metrics(video_id, platform, views=0, likes=0,
                 comments=0, shares=0, watch_time_sec=0.0,
                 platform_post_id=None):
    """
    Save one day's performance snapshot for a posted video.

    Args:
        video_id (int): The video row ID.
        platform (str): "tiktok" or "instagram".
        views, likes, comments, shares (int): Engagement counts.
        watch_time_sec (float): Total watch time in seconds.
        platform_post_id (str or None): The ID on the platform (for future fetches).
    """
    _ensure_metrics_table()
    conn = get_connection()
    conn.execute(
        """
        INSERT INTO metrics
            (video_id, platform, platform_post_id, views, likes, comments,
             shares, watch_time_sec, collected_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (video_id, platform, platform_post_id, views, likes, comments,
         shares, watch_time_sec, datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
    conn.commit()
    conn.close()


def collect_all_metrics():
    """Collect daily statistics for connected channels and return nothing.

    Kept as the original CLI entry point; the account-aware collector handles
    per-channel tokens, confirmed post IDs and repeated-run protection.
    """
    from dotenv import load_dotenv
    from src.storage.database import create_tables
    from src.analytics.accounts import sync_channel
    load_dotenv()
    create_tables()
    print(sync_channel())


# Keep only the latest cumulative snapshot for each video and platform.
# The ID breaks ties when two collections happened in the same second.
LATEST_METRICS_JOIN = """
    LEFT JOIN metrics m ON m.video_id = v.id
    AND m.id = (
        SELECT latest.id FROM metrics latest
        WHERE latest.video_id = m.video_id AND latest.platform = m.platform
        AND (latest.platform_post_id IS NULL OR EXISTS (
            SELECT 1 FROM platform_posts p WHERE p.video_id=latest.video_id
            AND p.platform=latest.platform AND p.post_id=latest.platform_post_id
        ))
        ORDER BY latest.collected_at DESC, latest.id DESC LIMIT 1
    )
"""


def get_metrics_summary(channel=None):
    """
    Return aggregated metrics for all posted videos.

    Args:
        channel (str or None): Filter by channel, or None for all.

    Returns:
        list[dict]: One row per video with totals for each metric.
    """
    _ensure_metrics_table()
    conn = get_connection()
    query = f"""
        SELECT v.id, v.story_title, v.channel, v.created_at,
               SUM(m.views) AS total_views,
               SUM(m.likes) AS total_likes,
               SUM(m.comments) AS total_comments,
               SUM(m.shares) AS total_shares
        FROM videos v
        {LATEST_METRICS_JOIN}
        WHERE (v.status = 'posted' OR EXISTS (SELECT 1 FROM platform_posts p WHERE p.video_id = v.id))
    """
    params = ()
    if channel:
        query += " AND v.channel = ?"
        params = (channel,)
    query += " GROUP BY v.id ORDER BY total_views DESC"

    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    collect_all_metrics()
