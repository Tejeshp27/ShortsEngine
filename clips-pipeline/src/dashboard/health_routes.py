# =============================================================
# src/dashboard/health_routes.py — the Health page (/health)
#
# Shows every check from src/dashboard/health.py in one table, with the
# recent failed jobs and the daily backups, so "is it all still running?"
# is answered at a glance. Nothing paid is called. The one thing that can be
# changed here is lifting a posting pause (the "Resume posting" button). Like every page, it needs the dashboard login.
# =============================================================

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from src.dashboard import health

router = APIRouter()


def recent_problem_jobs(limit=10):
    """
    List the newest failed or interrupted jobs, for the page's table.

    Args:
        limit (int): How many at most.

    Returns:
        list[dict]: {"id", "channel", "kind", "status", "error", "updated_at", "attempt", "retry_state"}.
    """
    from src.storage.database import get_connection

    connection = get_connection()
    try:
        rows = connection.execute("""SELECT id, channel, kind, status, error, updated_at, attempt, retry_state
            FROM jobs WHERE status IN ('failed', 'interrupted') ORDER BY updated_at DESC LIMIT ?""",
            (limit,)).fetchall()
    finally:
        connection.close()
    jobs = []
    for row in rows:
        jobs.append(dict(row))
    return jobs


def backup_rows():
    """
    List the daily database backups, newest first.

    Returns:
        list[dict]: {"name", "megabytes"}.
    """
    from src.clips.maintenance import ROOT, backup_settings
    from src.storage import backups

    rows = []
    for item in backups.list_backups(ROOT / backup_settings()["folder"]):
        rows.append({"name": item["path"].name, "megabytes": round(item["bytes"] / 1e6, 1)})
    return rows


@router.get("/health")
def health_page(request: Request):
    """The Health page: every check, recent failed jobs and the daily backups."""
    from src.dashboard.app import render_page

    report = health.collect()
    return render_page(request, "health.html", {"report": report, "problem_jobs": recent_problem_jobs(),
                                                "backups": backup_rows()})


@router.post("/health/resume-posting")
def resume_posting(request: Request, channel: str = Form(...), form_token: str = Form(default="")):
    """
    The owner's "Resume posting" button: lift a channel's pause and clear its findings.

    Inputs:
        channel: the paused channel.
        form_token: the secret token that proves the form came from our page.

    Returns:
        A redirect back to the Health page.
    """
    from src.analytics import account_health
    from src.dashboard.app import require_form_token

    require_form_token(request, form_token)
    account_health.resume_posting(channel)
    health._cache["report"] = None   # show the change at once, not in a minute
    return RedirectResponse(url="/health", status_code=303)
