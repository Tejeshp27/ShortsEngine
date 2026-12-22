"""One-time offline streamer restart. Journal every approved path before moving anything."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from contextlib import closing

from dotenv import load_dotenv

from src.storage.finance import spent_today, utc_now

ROOT = Path(__file__).resolve().parents[2]
DB = "shortsengine.db"
WORK = "backups/restart-v2"
HOLD = "_to_delete/restart-2026-12-19"
KEEP = "accounts users clip_automation twitch_logins".split()
CLEAR = """account_health_events account_snapshots autopilot_actions autopilot_reports autopilot_state
clip_publish_limits collection_locks cost_events job_events judge_results live_chunks login_attempts
metrics money_entries oauth_states platform_posts posting_pauses publishing_checks publishing_deliveries
publishing_slots review_edits review_decisions source_stories stream_status jobs clips live_sessions
recordings videos""".split()
TARGETS = """
output/videos output/golden output/backups output/layout_previews output/twitch_clips
output/clip_decisions output/autopilot output/reports output/news output/cost_log.csv output/runtime
cache/clips/excerpts cache/clips/recordings cache/clips/transcripts cache/clips/evidence
cache/backups cache/llm cache/dashboard cache/news/processed.json cache/stock cache/stock_video
cache/icons cache/articles _to_delete/cache_backups _to_delete/cache_excerpts _to_delete/logs
_to_delete/output_backups _to_delete/output_layout_options _to_delete/removed_code
_to_delete/src _to_delete/tests _to_delete/README.md
""".split()


def require(condition, message):
    """Stop with a readable reason if a safety check fails."""
    if not condition:
        raise RuntimeError(message)


def digest(path):
    """Return a SHA-256 checksum without loading a whole video into memory."""
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def safe(root, name):
    """Return a path only if it stays under the project and crosses no symbolic links."""
    path = root / name
    require(path.is_relative_to(root) and path.resolve() == path and ".." not in path.parts,
            f"Unsafe path {name}")
    return path


def stamp(path):
    """Identify a regular file across same-disk renames."""
    require(path.is_file() and not path.is_symlink(), f"Unexpected entry {path}")
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def inventory(root):
    """List only approved original files, excluding the recovery area and voice profiles."""
    files = {}
    targets = list(TARGETS)
    for pattern in ("*.json", "*.jsonl"):
        targets.extend(str(p.relative_to(root)) for p in safe(root, "cache").glob(pattern))
    for name in targets:
        path = safe(root, name)
        if not path.exists():
            continue
        for item in path.rglob("*") if path.is_dir() else [path]:
            require(not item.is_symlink(), f"Linked file {item}")
            if not item.is_dir():
                files[str(item.relative_to(root))] = stamp(item)
    return files


def check_idle(db):
    """Reject pending work, posting restrictions, unexpected schema or new owner decisions."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    require(tables == set(KEEP + CLEAR), "Unexpected database schema")
    checks = ["jobs WHERE status IN ('queued','running')", "posting_pauses", "collection_locks",
              "publishing_deliveries WHERE status!='succeeded'", "live_sessions WHERE status!='finalized'",
              "live_chunks WHERE status NOT IN ('imported','skipped')", "clip_automation WHERE enabled",
              "review_edits"]
    for query in checks:
        require(not db.execute("SELECT 1 FROM " + query).fetchone(), "Check " + query)


def snapshot(db):
    """Return counts and a digest of every table, including account tokens, without exposing them."""
    result = {}
    for name in KEEP + CLEAR:
        fingerprint = hashlib.sha256()
        count = 0
        for row in db.execute("SELECT * FROM " + name + " ORDER BY rowid"):
            fingerprint.update(repr(tuple(row)).encode())
            count += 1
        result[name] = [count, fingerprint.hexdigest()]
    return result


def archive(db):
    """Return every recorded post identifier with its origin and delivery status."""
    rows = db.execute("""
        SELECT DISTINCT v.id,v.story_title,v.posted_at,p.* FROM videos v JOIN (
          SELECT video_id,platform,post_id,'platform_posts' AS origin,'' AS status FROM platform_posts
          UNION SELECT video_id,platform,post_id,'publishing_deliveries',status FROM publishing_deliveries
          UNION SELECT video_id,platform,platform_post_id,'metrics','' FROM metrics
        ) p ON p.video_id=v.id ORDER BY v.id,platform,origin,post_id""")
    checks = db.execute("SELECT * FROM publishing_checks ORDER BY video_id,platform")
    return {"identifiers": [dict(row) for row in rows],
            "publishing_checks": [dict(row) for row in checks]}


def clear(db):
    """Empty the approved tables in the caller's transaction and preserve today's spending."""
    amount = spent_today(db)
    db.execute("PRAGMA defer_foreign_keys=ON")
    for table in CLEAR:
        db.execute("DELETE FROM " + table)
    db.execute("UPDATE accounts SET last_synced_at=NULL")
    if amount:
        db.execute("""INSERT INTO cost_events(channel,purpose,model,cost_usd,created_at)
                      VALUES ('twitch_clips','before restart','carryover',?,?)""", (amount, utc_now()))
    require(spent_today(db) == amount, "Spending changed")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(), "Broken references")


def write(path, data):
    """Persist a new private recovery record before doing the work it describes."""
    with path.open("x") as file:
        json.dump(data, file, indent=2)
        file.flush()
        os.fsync(file.fileno())
    with_directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(with_directory)
    finally:
        os.close(with_directory)


def transfer(root, files, action):
    """Stage, restore or purge only journaled files, stopping on a changed or missing original."""
    pairs = []
    for name, identity in files.items():
        original = safe(root, name)
        held = safe(root, HOLD + "/" + name)
        if action == "undo" and original.exists():
            require(not held.exists() and stamp(original) == identity, f"Restore conflict {name}")
            continue
        if action == "purge" and not held.exists():
            continue
        source, target = (original, held) if action == "apply" else (held, original)
        require(stamp(source) == identity, f"File changed {name}")
        if action != "purge":
            require(not target.exists(), f"Conflict {name}")
        pairs.append((source, target))
    for source, target in pairs:
        if action == "purge":
            source.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)


def connect(path):
    """Open an existing SQLite database with dictionary rows and enforced relationships."""
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    require(db.execute("PRAGMA journal_mode").fetchone()[0] == "delete", "Stop WAL writers first")
    return db


def run(root, action, plan=None):
    """Run one offline step. Return a comparison digest for dry runs and no value after changes."""
    path = safe(root, DB)
    work = safe(root, WORK)
    journal = work / "manifest.json"
    backup = work / "before.db"
    with closing(connect(path)) as db:
        db.execute("BEGIN EXCLUSIVE")
        check_idle(db)
        state = snapshot(db)
        if action in ("dry-run", "apply"):
            files = inventory(root)
            token = hashlib.sha256(json.dumps([files, state], sort_keys=True).encode()).hexdigest()
            if action == "dry-run":
                print(len(files), "files,", sum(item[2] for item in files.values()), "bytes")
                print({name: item[0] for name, item in state.items()})
                print("Plan", token)
                return token
            require(plan == token, "Changed since dry run")
            require(not safe(root, HOLD).exists(), "Quarantine exists")
            work.mkdir(parents=True, mode=0o700)
            # The exclusive lock and rollback journal mode make a byte copy safe before any writes.
            with backup.open("xb") as output, path.open("rb") as source:
                import shutil
                shutil.copyfileobj(source, output)
                output.flush()
                os.fsync(output.fileno())
            with closing(connect(backup)) as copy:
                require(copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Bad backup")
                require(snapshot(copy) == state and archive(copy) == archive(db), "Backup mismatch")
                write(work / "posts.json", archive(copy))
            clear(db)
            write(journal, {"files": files, "before": state, "after": snapshot(db), "backup": digest(backup)})
            safe(root, HOLD).mkdir(mode=0o700, parents=True)
            transfer(root, files, action)
            db.commit()
            db.execute("VACUUM")
            return
        require(action in ("undo", "purge"), "Unknown step")
        record = json.loads(journal.read_text())
        require(digest(backup) == record["backup"], "Backup changed")
        require(state == record["after"] or (action == "undo" and state == record["before"]),
                "Database changed. Preserve new credentials and work before proceeding.")
        marker = work / "purging.json"
        if action == "purge":
            require(plan == digest(journal), "Verify empty dashboard and confirm manifest digest")
            if not marker.exists():
                write(marker, {"approved": plan})
            transfer(root, record["files"], action)
            return
        require(not marker.exists(), "Purge already started")
        transfer(root, record["files"], action)
        if state != record["before"]:
            db.execute("ATTACH DATABASE ? AS prior", (str(backup),))
            db.execute("PRAGMA defer_foreign_keys=ON")
            for name in CLEAR:
                db.execute("DELETE FROM " + name)
            for name in reversed(CLEAR):
                db.execute(f"INSERT INTO {name} SELECT * FROM prior.{name}")
            db.execute("UPDATE main.accounts AS current SET last_synced_at=(SELECT old.last_synced_at FROM prior.accounts AS old WHERE old.id=current.id)")
            db.execute("DELETE FROM sqlite_sequence")
            db.execute("INSERT INTO sqlite_sequence SELECT * FROM prior.sqlite_sequence")
            require(not db.execute("PRAGMA main.foreign_key_check").fetchall(), "Restore references failed")
            restored = snapshot(db)
            changed = [name for name in restored if restored[name] != record["before"][name]]
            require(not changed, f"Restore verification failed {changed}")
            db.commit()


def main():
    """Parse a single offline action and refuse an unexpected project, service or live file."""
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group(required=True)
    for name in ("dry-run", "apply", "undo", "purge"):
        options.add_argument("--" + name, dest="action", action="store_const", const=name)
    parser.add_argument("--plan")
    args = parser.parse_args()
    os.umask(0o077)
    load_dotenv(ROOT / ".env")
    require(Path.cwd() == ROOT and Path(os.getenv("DATABASE_PATH", DB)).resolve() == ROOT / DB, "Wrong database")
    require(not any(p.is_file() or p.is_symlink() for p in safe(ROOT, "recordings/live").rglob("*")), "Live files remain")
    services = subprocess.check_output(["launchctl", "list"], text=True)
    disabled = subprocess.check_output(["launchctl", "print-disabled", f"gui/{os.getuid()}"], text=True)
    for suffix in ("dashboard", "clips"):
        label = "com.shortsengine." + suffix
        require(label not in services and f'"{label}" => disabled' in disabled, "Stop and disable " + label)
    for line in subprocess.check_output(["ps", "-axo", "pid=,command="], text=True).splitlines():
        pid, command = line.split(maxsplit=1)
        if int(pid) != os.getpid():
            require(" -m src." not in command, "Another ShortsEngine command is running")
    if args.action == "apply":
        folder = safe(ROOT, "backups/golden_sources")
        checks = (folder / "SHA256SUMS").read_text().splitlines()
        require(len(checks) == 15, "Missing reference clips")
        names = set()
        for line in checks:
            expected, name = line.split()
            names.add(name)
            original = safe(ROOT, "tests/golden/sources/" + name)
            require(digest(original) == expected == digest(folder / name), "Golden backup changed")
        require(names == {p.name for p in (ROOT / "tests/golden/sources").glob("*.mp4")}, "Reference set changed")
        require(safe(ROOT, "backups/service-state.json").is_file(), "Save prior service choices first")
    run(ROOT, args.action, args.plan)


if __name__ == "__main__":
    main()
