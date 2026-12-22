"""Exercise restart and recovery with synthetic records and disposable footage."""

import pytest

from src.storage import database, reset
from src.storage.finance import utc_now


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Return a temporary project containing one draft and an older quarantine."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / reset.DB))
    database.create_tables()
    db = database.get_connection()
    # Older installations retain a news table and create analytics tables on first use.
    for name in ("source_stories", "posting_pauses", "account_health_events"):
        db.execute(f"CREATE TABLE IF NOT EXISTS {name}(id INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS metrics(video_id INTEGER,platform TEXT,platform_post_id TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS publishing_checks(video_id INTEGER,platform TEXT,details TEXT)")
    db.execute("INSERT INTO publishing_checks VALUES (1,'tiktok','public-id')")
    db.execute("INSERT INTO videos(channel,story_title,story_url,script_path,created_at) VALUES ('demo','Example','url','path',?)", (utc_now(),))
    db.execute("INSERT INTO cost_events(channel,purpose,model,cost_usd,created_at) VALUES ('demo','clip','fake',0.03,?)", (utc_now(),))
    db.commit()
    db.close()
    for name in ("output/videos/a.mp4", "_to_delete/logs/a.log", "cache/clips/voices/keep"):
        path = tmp_path / name
        path.parent.mkdir(parents=True)
        path.write_text(name)
    return tmp_path


def test_restart_and_undo(project):
    """Restoring after commit brings back the draft, spending and old quarantine."""
    reset.run(project, "apply", reset.run(project, "dry-run"))
    assert not (project / "output/videos/a.mp4").exists()
    reset.run(project, "undo")
    assert (project / "_to_delete/logs/a.log").exists()
    with reset.connect(project / reset.DB) as db:
        assert db.execute("SELECT count(*) FROM videos").fetchone()[0] == 1
        assert reset.spent_today(db) == 0.03


def test_change_and_link_block_restart(project):
    """Unexpected files or links prevent changes to the original data."""
    token = reset.run(project, "dry-run")
    path = project / "output/videos/new.mp4"
    path.touch()
    with pytest.raises(RuntimeError):
        reset.run(project, "apply", token)
    path.unlink()
    path.symlink_to(project / reset.DB)
    with pytest.raises(RuntimeError):
        reset.run(project, "dry-run")


def test_partial_move(project, monkeypatch):
    """An exception between file renames leaves enough information for undo."""
    rename = reset.Path.rename
    def interrupt(path, target):
        """Raise after the first move to simulate a worker crash."""
        rename(path, target)
        raise InterruptedError
    with monkeypatch.context() as patch:
        patch.setattr(reset.Path, "rename", interrupt)
        with pytest.raises(InterruptedError):
            reset.run(project, "apply", reset.run(project, "dry-run"))
    reset.run(project, "undo")
    assert (project / "output/videos/a.mp4").exists()


def test_purge_restart(project):
    """A partial purge can be repeated, and unrelated files stay untouched."""
    reset.run(project, "apply", reset.run(project, "dry-run"))
    token = reset.digest(project / reset.WORK / "manifest.json")
    (project / reset.HOLD / "output/videos/a.mp4").unlink()
    reset.run(project, "purge", token)
    reset.run(project, "purge", token)
    assert (project / "cache/clips/voices/keep").exists()
    assert not (project / reset.HOLD / "_to_delete/logs/a.log").exists()
    with pytest.raises(RuntimeError):
        reset.run(project, "undo")


def test_changed_data_prevents_reset_and_undo(project):
    """Stop on new draft edits or changed automation choices during rollback."""
    with reset.connect(project / reset.DB) as db:
        db.execute("UPDATE videos SET story_title='First revision'")
    token = reset.run(project, "dry-run")
    with reset.connect(project / reset.DB) as db:
        db.execute("UPDATE videos SET story_title='Second revision'")
    with pytest.raises(RuntimeError, match="Changed since"):
        reset.run(project, "apply", token)
    reset.run(project, "apply", reset.run(project, "dry-run"))
    with reset.connect(project / reset.DB) as db:
        db.execute("INSERT INTO clip_automation(channel,enabled) VALUES ('demo',0)")
    with pytest.raises(RuntimeError, match="Database changed"):
        reset.run(project, "undo")
