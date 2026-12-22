"""
Move an existing Mac copy of ShortsEngine to the new folder layout.

Git moves the code. This moves what git does not track: keys, the database,
videos, recordings and models. It only shows the plan unless --apply is given.
Nothing is deleted except Python's own __pycache__ folders and empty folders.
"""

import argparse
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

LABELS = ["com.shortsengine.clips", "com.shortsengine.dashboard"]
# Private items that move from the top folder into clips-pipeline/ under the same name.
PRIVATE = [".env", ".venv", "shortsengine.db", "shortsengine.db-wal", "shortsengine.db-shm", "output", "cache",
           "data", "models", "recordings", "permissions", "backups", "_to_delete", "tests/golden/sources",
           "docs/TASTE_GUIDE.proposed.md"]
# Matches a ShortsEngine program in a `ps` line: a number, any Python, then "-m src.<part>".
# Quotes and shell symbols are excluded, so a terminal command that mentions one does not count.
PROGRAM = re.compile(r"""^\s*\d+\s+[^'"&|;]*[Pp]ython[\d.]*\s(-\w+\s)*-m src\.(clips|dashboard|publishing|analytics|storage|main)\b""")
OLD_CODE_FOLDERS = ["src", "tests", "config", "channels", "streamers", "assets", "docs/research"]


def git(root, *words):
    """Run a git command in root and return what it printed; stop if git reports an error."""
    return subprocess.run(["git", *words], cwd=root, check=True, capture_output=True, text=True).stdout


def plan_moves(root):
    """Return (old path, new path) pairs for every private item that exists in the top folder."""
    moves = []
    for name in PRIVATE:
        if (root / name).exists():
            moves.append((root / name, root / "clips-pipeline" / name))
    research = root / "docs/research"
    if research.is_dir():
        tracked = set(git(root, "ls-files", "docs/research").splitlines())
        for path in sorted(research.iterdir()):
            if str(path.relative_to(root)) not in tracked:
                moves.append((path, root / "research/data" / path.name))
    return moves


def find_blockers(root, moves):
    """Return plain-English reasons not to start ([] = safe). Changes nothing."""
    problems = []
    if not (root / ".git").exists():
        problems.append(f"{root} is not the top folder of the project")
        return problems
    if git(root, "status", "--porcelain", "--untracked-files=no").strip():
        problems.append("tracked files have unsaved changes: commit them first (the dashboard edits channel files)")
    for old, new in moves:
        if new.exists():
            problems.append(f"{new} already exists")
    return problems


def project_processes():
    """
    Return the `ps` lines of ShortsEngine programs that are still running.

    Homebrew's Python on a Mac shows its own path, not the project's .venv, so
    the module names are what identify our programs.
    """
    lines = subprocess.run(["ps", "-axwwo", "pid=,command="], check=True, capture_output=True, text=True).stdout.splitlines()
    return [line.strip() for line in lines if PROGRAM.search(line)]


def wait_until_quiet(minutes):
    """Wait for renders and recordings to finish on their own. Return False when the time runs out."""
    deadline = time.monotonic() + minutes * 60
    while project_processes():
        if time.monotonic() > deadline:
            return False
        time.sleep(5)
    return True


def move_all(moves):
    """Move every pair. If one fails, put the finished ones back and raise the error again."""
    finished = []
    try:
        for old, new in moves:
            new.parent.mkdir(parents=True, exist_ok=True)
            os.rename(old, new)
            finished.append((old, new))
    except OSError:
        for old, new in reversed(finished):
            os.rename(new, old)
        raise


def update_database_paths(database, root):
    """
    Rewrite full file paths saved in the database so they point into clips-pipeline/.

    A copy named <database>.before-move is made first. Returns the number of
    changed values. Running it twice changes nothing the second time. The database's
    triggers are lifted meanwhile: they would send approved clips back to review.
    """
    connection = sqlite3.connect(database)
    copy = sqlite3.connect(f"{database}.before-move")
    connection.backup(copy)
    copy.close()
    changed = 0
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        triggers = connection.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'").fetchall()
        for name, _ in triggers:
            connection.execute(f'DROP TRIGGER "{name}"')
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        for (table,) in tables.fetchall():
            for column in connection.execute(f'PRAGMA table_info("{table}")').fetchall():
                for folder in ("output", "cache", "recordings", "models"):
                    old, new = f"{root}/{folder}/", f"{root}/clips-pipeline/{folder}/"
                    result = connection.execute(
                        f'UPDATE "{table}" SET "{column[1]}" = replace("{column[1]}", ?, ?) '
                        f'WHERE typeof("{column[1]}") = \'text\' AND instr("{column[1]}", ?)', (old, new, old))
                    changed += result.rowcount
        for _, definition in triggers:
            connection.execute(definition)
        connection.execute("COMMIT")
    except sqlite3.Error:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    return changed


def repair_venv(venv, root):
    """Point the scripts in a moved virtual environment at its new folder. Returns how many files changed."""
    changed = 0
    for path in [venv / "pyvenv.cfg", *(venv / "bin").glob("*")]:
        if path.is_symlink() or not path.is_file():
            continue
        content = path.read_bytes()
        updated = content.replace(f"{root}/.venv".encode(), str(venv).encode())
        if b"\0" not in content and updated != content:
            path.write_bytes(updated)
            changed += 1
    return changed


def tidy_old_folders(root):
    """Remove leftover __pycache__ folders, then any old code folder that is completely empty."""
    for name in OLD_CODE_FOLDERS:
        folder = root / name
        if not folder.is_dir():
            continue
        for cache in list(folder.rglob("__pycache__")):
            shutil.rmtree(cache)
        for path in sorted([*folder.rglob("*"), folder], reverse=True):
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()


def loaded_services():
    """Return the ShortsEngine login services that are loaded on this Mac right now."""
    loaded = []
    for label in LABELS:
        if subprocess.run(["launchctl", "list", label], capture_output=True).returncode == 0:
            loaded.append(label)
    return loaded


def installed_root(root):
    """
    Return root spelled the way the login service spells it.

    Mac folder names ignore capital letters but the saved database paths do not,
    so ShortsEngine and shortsengine must not be mixed up.
    """
    settings = Path.home() / f"Library/LaunchAgents/{LABELS[0]}.plist"
    if settings.is_file():
        folder = Path(plistlib.loads(settings.read_bytes())["WorkingDirectory"])
        if folder.exists() and folder.samefile(root):
            return folder
    return root


def restart_services(labels):
    """Load the existing login services again from their unchanged settings files."""
    for label in labels:
        settings = Path.home() / f"Library/LaunchAgents/{label}.plist"
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(settings)], check=False)


def apply(root, branch, moves, wait_minutes):
    """Stop the services, take the new code, move the private files and start the services again."""
    services = loaded_services()
    for label in services:
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], check=True)
    print(f"Waiting up to {wait_minutes} minutes for running work to finish. This can look frozen.", flush=True)
    if not wait_until_quiet(wait_minutes):
        restart_services(services)
        raise SystemExit("A recording or render is still running, so nothing was moved. Try again later.")

    before = git(root, "rev-parse", "HEAD").strip()
    try:
        git(root, "merge", "--ff-only", branch)
        move_all(moves)
    except (subprocess.CalledProcessError, OSError) as error:
        git(root, "reset", "--keep", before)
        restart_services(services)
        raise SystemExit(f"Stopped, and everything was put back: {getattr(error, 'stderr', '') or error}")

    clips = root / "clips-pipeline"
    if (clips / "shortsengine.db").is_file():
        print("Database paths updated:", update_database_paths(clips / "shortsengine.db", root))
    if (clips / ".venv").is_dir():
        repair_venv(clips / ".venv", root)
    tidy_old_folders(root)
    if services:
        subprocess.run([str(clips / ".venv/bin/python"), "-m", "src.clips.service", "install"], cwd=clips, check=True)
    print("Done. The clips app now lives in", clips)


def main():
    """Show the plan, or carry it out with --apply."""
    parser = argparse.ArgumentParser(description="Move a Mac copy of ShortsEngine to the new folders")
    parser.add_argument("--root", default=".", help="the ShortsEngine folder (default: this folder)")
    parser.add_argument("--branch", default="origin/main", help="where the new layout is (default: origin/main)")
    parser.add_argument("--wait-minutes", type=int, default=45, help="how long to wait for running work")
    parser.add_argument("--apply", action="store_true", help="really do it")
    args = parser.parse_args()
    root = installed_root(Path(args.root).resolve())
    moves = plan_moves(root) if (root / ".git").exists() else []
    problems = find_blockers(root, moves)
    for old, new in moves:
        print(f"  {old.relative_to(root)}  ->  {new.relative_to(root)}")
    if problems:
        raise SystemExit("Not started:\n  - " + "\n  - ".join(problems))
    print("ShortsEngine programs running now:", len(project_processes()))
    if not args.apply:
        print("Nothing was changed. Add --apply to do this.")
        return
    if sys.platform != "darwin":
        raise SystemExit("--apply is for the Mac that runs ShortsEngine.")
    apply(root, args.branch, moves, args.wait_minutes)


if __name__ == "__main__":
    main()
