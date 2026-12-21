# =============================================================
# Persistent recording ingestion, signal scores and automation state.
# Called from database.create_tables; existing clips and videos stay intact.
# =============================================================


def create_clip_automation_tables(connection):
    """
    Add recording tables and clip fields to an open SQLite connection; return nothing.

    Args:
        connection: An open SQLite connection owned by the caller.

    Returns:
        Nothing; missing tables and columns are added in place.
    """
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS recordings (
            id INTEGER PRIMARY KEY,
            channel TEXT NOT NULL,
            platform TEXT NOT NULL,
            streamer TEXT NOT NULL,
            fingerprint TEXT NOT NULL UNIQUE,
            file_path TEXT NOT NULL,
            duration REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            retry_at REAL NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT '',
            original_path TEXT NOT NULL DEFAULT '',
            original_size INTEGER NOT NULL DEFAULT 0,
            original_mtime INTEGER NOT NULL DEFAULT 0,
            engagement_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stream_status (
            channel TEXT NOT NULL,
            platform TEXT NOT NULL,
            streamer TEXT NOT NULL,
            state TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '{}',
            checked_at TEXT NOT NULL,
            PRIMARY KEY(channel, platform, streamer)
        );
        CREATE TABLE IF NOT EXISTS clip_automation (
            channel TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            next_check REAL NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS clip_publish_limits (
            channel TEXT NOT NULL,
            day TEXT NOT NULL,
            video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            PRIMARY KEY(channel, day, video_id)
        );
    """)
    fields = {
        "recording_id": "INTEGER REFERENCES recordings(id)",
        "highlight_score": "REAL",
        "signals_json": "TEXT NOT NULL DEFAULT '{}'",
        "review_version": "INTEGER NOT NULL DEFAULT 1",
        "render_unfinished": "INTEGER NOT NULL DEFAULT 0",
        "maker_pid": "INTEGER",
        "maker_started": "TEXT",
        "quality_json": "TEXT NOT NULL DEFAULT '{}'",
        "metadata_json": "TEXT NOT NULL DEFAULT '{}'",
        "render_attempts": "INTEGER NOT NULL DEFAULT 0",
        "render_retry_at": "REAL NOT NULL DEFAULT 0",
        "external_id": "TEXT",
        "source_type": "TEXT NOT NULL DEFAULT 'clip'",
        "streamer_display_name": "TEXT NOT NULL DEFAULT ''",
        "clipper": "TEXT NOT NULL DEFAULT ''",
        "thumbnail_url": "TEXT NOT NULL DEFAULT ''",
        "game_id": "TEXT NOT NULL DEFAULT ''",
        "vod_offset": "REAL",
        "source_video_id": "TEXT NOT NULL DEFAULT ''",
        "permission_confirmed": "INTEGER NOT NULL DEFAULT 0",
        # Every editorial decision for this clip (src/clips/decisions.py).
        "decision_json": "TEXT NOT NULL DEFAULT '{}'",
    }
    existing = set()
    for row in connection.execute("PRAGMA table_info(clips)"):
        existing.add(row["name"])
    for name, definition in fields.items():
        if name not in existing:
            connection.execute(f"ALTER TABLE clips ADD COLUMN {name} {definition}")
    # Upgrade the earlier trigger for installations with archived non-clip videos.
    trigger = connection.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='video_review_changed'").fetchone()
    if trigger and "WHEN EXISTS" not in trigger[0]:
        connection.execute("DROP TRIGGER IF EXISTS video_review_changed")
    connection.executescript("""
        CREATE INDEX IF NOT EXISTS clips_video_id ON clips(video_id);
        CREATE INDEX IF NOT EXISTS clips_recording_id ON clips(recording_id);

        -- Bump the version even if an edit is later reversed. An old tab stays stale.
        CREATE TRIGGER IF NOT EXISTS clip_review_changed AFTER UPDATE OF
            quality_json, decision_json, metadata_json, hook_title, credit_text, clipper,
            platform, streamer, start_seconds, end_seconds, render_unfinished ON clips
        WHEN NEW.video_id IS NOT NULL
        BEGIN
            UPDATE clips SET review_version=review_version+1 WHERE id=NEW.id;
            UPDATE videos SET status='drafted', approved_at=NULL, approved_revision=''
                WHERE id=NEW.video_id AND status='approved'
                AND NOT EXISTS (SELECT 1 FROM publishing_deliveries WHERE video_id=NEW.video_id);
        END;
        CREATE TRIGGER IF NOT EXISTS video_review_changed AFTER UPDATE OF story_title, video_path ON videos
        WHEN EXISTS (SELECT 1 FROM clips WHERE video_id=NEW.id)
        BEGIN
            UPDATE clips SET review_version=review_version+1 WHERE video_id=NEW.id;
            UPDATE videos SET status='drafted', approved_at=NULL, approved_revision=''
                WHERE id=NEW.id AND status='approved'
                AND NOT EXISTS (SELECT 1 FROM publishing_deliveries WHERE video_id=NEW.id);
        END;

        -- Either the discovery or the timestamp/automatic cut can be linked first.
        CREATE TRIGGER IF NOT EXISTS inherit_clipper AFTER UPDATE OF recording_id, clipper ON clips
        WHEN NEW.recording_id IS NOT NULL AND NEW.external_id IS NULL AND NEW.clipper=''
        BEGIN
            UPDATE clips SET clipper=(SELECT clipper FROM clips WHERE recording_id=NEW.recording_id
                AND external_id IS NOT NULL AND clipper<>'' LIMIT 1)
            WHERE id=NEW.id AND EXISTS (SELECT 1 FROM clips WHERE recording_id=NEW.recording_id
                AND external_id IS NOT NULL AND clipper<>'');
        END;
        CREATE TRIGGER IF NOT EXISTS share_clipper AFTER UPDATE OF recording_id, clipper ON clips
        WHEN NEW.recording_id IS NOT NULL AND NEW.external_id IS NOT NULL AND NEW.clipper<>''
        BEGIN
            UPDATE clips SET clipper=NEW.clipper WHERE recording_id=NEW.recording_id
                AND external_id IS NULL AND clipper<>NEW.clipper;
        END;
    """)
    # Preserve the identity of discoveries saved by the earlier clip finder.
    connection.execute("UPDATE clips SET external_id=source_clip_id WHERE source='twitch' AND external_id IS NULL")
    connection.execute("""UPDATE clips SET status='discovered'
        WHERE source='twitch' AND status='found' AND COALESCE(file_path,'')=''""")
    connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS clips_external_identity
        ON clips(platform, external_id) WHERE external_id IS NOT NULL""")
    automation_fields = set()
    for row in connection.execute("PRAGMA table_info(clip_automation)"):
        automation_fields.add(row["name"])
    if "next_discovery" not in automation_fields:
        connection.execute("ALTER TABLE clip_automation ADD COLUMN next_discovery REAL NOT NULL DEFAULT 0")
    existing_recording_fields = set()
    for row in connection.execute("PRAGMA table_info(recordings)"):
        existing_recording_fields.add(row["name"])
    if "engagement_json" not in existing_recording_fields:
        connection.execute("ALTER TABLE recordings ADD COLUMN engagement_json TEXT NOT NULL DEFAULT '[]'")
    # "live" recordings come from the rolling recorder and are deleted once
    # their clips are made; raw_deleted_at records when that happened.
    if "source_kind" not in existing_recording_fields:
        connection.execute("ALTER TABLE recordings ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'import'")
    if "raw_deleted_at" not in existing_recording_fields:
        connection.execute("ALTER TABLE recordings ADD COLUMN raw_deleted_at TEXT NOT NULL DEFAULT ''")
    clip_fields = set()
    for row in connection.execute("PRAGMA table_info(clips)"):
        clip_fields.add(row["name"])
    if "files_released_at" not in clip_fields:
        connection.execute("ALTER TABLE clips ADD COLUMN files_released_at TEXT NOT NULL DEFAULT ''")
    create_live_recording_tables(connection)
    # Review decisions with reasons and edits (Phase 10, src/clips/reviews.py).
    from src.clips.reviews import create_review_tables
    create_review_tables(connection)
    # The owner judge's answers (Phase 10.3, src/clips/judge.py).
    from src.clips.judge import create_judge_tables
    create_judge_tables(connection)
    # What the autopilot did or would have done (Phase 10.4, src/clips/autopilot.py).
    from src.clips.autopilot import create_autopilot_tables
    create_autopilot_tables(connection)
    # Which weeks have a learning report (Phase 10.5, src/clips/weekly.py).
    from src.clips.weekly import create_weekly_tables
    create_weekly_tables(connection)


def create_live_recording_tables(connection):
    """
    Add the tables the rolling live recorder uses; return nothing.

    live_sessions has one row per recorded stream (one capture process).
    live_chunks has one row per finished chunk of that stream, so a chunk
    is never imported twice, even after a crash or restart.

    Args:
        connection: An open SQLite connection owned by the caller.

    Returns:
        Nothing; missing tables and indexes are added in place.
    """
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS live_sessions (
            id INTEGER PRIMARY KEY,
            channel TEXT NOT NULL,
            platform TEXT NOT NULL,
            streamer TEXT NOT NULL,
            folder TEXT NOT NULL,
            pid INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recording',
            started_at REAL NOT NULL,
            ended_at REAL,
            stop_reason TEXT NOT NULL DEFAULT '',
            broadcaster_id TEXT NOT NULL DEFAULT '',
            stream_started_at REAL NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS live_sessions_one_active
            ON live_sessions(channel, platform, streamer) WHERE status = 'recording';
        CREATE TABLE IF NOT EXISTS live_chunks (
            session_id INTEGER NOT NULL REFERENCES live_sessions(id),
            part_index INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'finalizing',
            recording_id INTEGER REFERENCES recordings(id),
            stream_start REAL NOT NULL DEFAULT 0,
            duration REAL NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(session_id, part_index)
        );
    """)
    session_fields = set()
    for row in connection.execute("PRAGMA table_info(live_sessions)"):
        session_fields.add(row["name"])
    if "stream_started_at" not in session_fields:
        connection.execute("ALTER TABLE live_sessions ADD COLUMN stream_started_at REAL NOT NULL DEFAULT 0")
