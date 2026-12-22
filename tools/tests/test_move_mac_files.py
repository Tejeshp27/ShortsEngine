"""Tests for the Mac move script. Every test uses a throwaway git project; no real service is touched."""

import plistlib
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import move_mac_files as mover


def git(folder, *words):
    """Run git in folder with a fake author."""
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *words], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Return an old-layout project whose branch `new` has the code in clips-pipeline/."""
    root = (tmp_path / "shortsengine").resolve()
    (root / "src").mkdir(parents=True)
    (root / "docs/research").mkdir(parents=True)
    (root / "src/app.py").write_text("code")
    (root / "docs/research/small.md").write_text("tracked")
    (root / ".gitignore").write_text(".env\n*.db\ncache/\n.venv/\n*.jsonl\n__pycache__/\n")
    git(root, "init", "-b", "main")
    git(root, "add", ".")
    git(root, "commit", "-m", "old")
    git(root, "checkout", "-b", "new")
    (root / "clips-pipeline").mkdir()
    (root / "research/data").mkdir(parents=True)
    git(root, "mv", "src", "clips-pipeline/src")
    git(root, "mv", "docs/research/small.md", "research/data/small.md")
    git(root, "commit", "-m", "new layout")
    git(root, "checkout", "main")
    # Private files that git does not know about.
    (root / ".env").write_text("KEY=fake")
    (root / "cache").mkdir()
    (root / "cache/a.mp4").write_text("video")
    (root / "src/__pycache__").mkdir()
    (root / "src/__pycache__/app.pyc").write_text("x")
    (root / "docs/research/big.jsonl").write_text("numbers")
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/streamlink").write_text(f"#!{root}/.venv/bin/python\n")
    database = sqlite3.connect(root / "shortsengine.db")
    database.execute("CREATE TABLE recordings (file_path TEXT, note TEXT)")
    database.execute("INSERT INTO recordings VALUES (?, 'cache/clips/relative.mp4')", (f"{root}/cache/a.mp4",))
    database.commit()
    database.close()
    monkeypatch.setattr(mover, "loaded_services", lambda: [])
    monkeypatch.setattr(mover, "project_processes", lambda: [])
    return root


def test_everything_arrives_and_still_works(project):
    """Private files, database paths and venv scripts all follow the code to its new folder."""
    mover.apply(project, "new", mover.plan_moves(project), 0)
    clips = project / "clips-pipeline"
    assert (clips / ".env").read_text() == "KEY=fake"
    assert (clips / "cache/a.mp4").read_text() == "video"
    assert (project / "research/data/big.jsonl").is_file()
    assert (clips / ".venv/bin/streamlink").read_text() == f"#!{clips}/.venv/bin/python\n"
    row = sqlite3.connect(clips / "shortsengine.db").execute("SELECT * FROM recordings").fetchone()
    assert row == (f"{clips}/cache/a.mp4", "cache/clips/relative.mp4")
    assert Path(row[0]).is_file()
    assert (clips / "shortsengine.db.before-move").is_file()
    assert not (project / "src").exists()
    assert mover.update_database_paths(clips / "shortsengine.db", project) == 0


def test_failed_move_puts_everything_back(project, monkeypatch):
    """If one move fails, the private files and the old code both return."""
    moves = mover.plan_moves(project) + [(project / "missing", project / "clips-pipeline/missing")]
    with pytest.raises(SystemExit, match="put back"):
        mover.apply(project, "new", moves, 0)
    assert (project / ".env").is_file()
    assert (project / "src/app.py").is_file()
    assert (project / "cache/a.mp4").is_file()


def test_running_work_blocks_the_move(project, monkeypatch):
    """A render in progress means nothing moves."""
    monkeypatch.setattr(mover, "project_processes", lambda: ["1 python -m src.clips"])
    with pytest.raises(SystemExit, match="still running"):
        mover.apply(project, "new", mover.plan_moves(project), 0)
    assert (project / ".env").is_file()


def test_unsaved_changes_and_existing_files_block(project):
    """Edited tracked files, or something already at the destination, are reported before starting."""
    assert mover.find_blockers(project, mover.plan_moves(project)) == []
    (project / "src/app.py").write_text("edited")
    (project / "clips-pipeline").mkdir(exist_ok=True)
    (project / "clips-pipeline/.env").write_text("already here")
    assert len(mover.find_blockers(project, mover.plan_moves(project))) == 2


def test_path_update_keeps_review_approvals(tmp_path):
    """Rewriting a path must not fire the trigger that sends approved clips back to review."""
    database = tmp_path / "app.db"
    connection = sqlite3.connect(database)
    connection.executescript(f"""
        CREATE TABLE videos (status TEXT, video_path TEXT);
        INSERT INTO videos VALUES ('approved', '{tmp_path}/output/a.mp4');
        CREATE TRIGGER changed AFTER UPDATE OF video_path ON videos
        BEGIN UPDATE videos SET status='drafted'; END;
    """)
    connection.close()
    assert mover.update_database_paths(database, tmp_path) == 1
    connection = sqlite3.connect(database)
    assert connection.execute("SELECT * FROM videos").fetchone() == ("approved", f"{tmp_path}/clips-pipeline/output/a.mp4")
    assert connection.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger'").fetchone() == (1,)


def test_root_uses_the_service_spelling(tmp_path, monkeypatch):
    """The folder name saved in the login service wins when it is the same folder."""
    home, real = tmp_path / "home", tmp_path / "ShortsEngine"
    (home / "Library/LaunchAgents").mkdir(parents=True)
    real.mkdir()
    link = tmp_path / "shortsengine-link"
    link.symlink_to(real)
    settings = home / f"Library/LaunchAgents/{mover.LABELS[0]}.plist"
    settings.write_bytes(plistlib.dumps({"WorkingDirectory": str(link)}))
    monkeypatch.setattr(mover.Path, "home", lambda: home)
    assert mover.installed_root(real) == link


def test_running_programs_are_found_whatever_python_is_called(monkeypatch):
    """Mac Python shows its Homebrew path, so a recording must be found by its module name."""
    listing = ("  11 /opt/homebrew/Cellar/python/Python.app/Contents/MacOS/Python -m src.clips.live_capture --x\n"
               "  12 /Users/me/shortsengine/.venv/bin/python -m src.dashboard.app\n"
               "  13 /usr/bin/python3 -m http.server\n"
               "  14 /bin/zsh -c 'python -m src.clips.runtime'\n")
    monkeypatch.setattr(mover.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, listing, ""))
    assert [line.split()[0] for line in mover.project_processes()] == ["11", "12"]
