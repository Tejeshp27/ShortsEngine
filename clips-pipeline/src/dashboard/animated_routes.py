"""The Animated shorts pages (/animated). They are read-only and need the dashboard login like every page."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from src.dashboard import animated, media

router = APIRouter()


@router.get("/animated")
def animated_page(request: Request):
    """Show every animated short with its preview and how far along it is."""
    from src.dashboard.app import render_page
    return render_page(request, "animated.html", {"shorts": animated.list_shorts()})


@router.get("/animated/video/{name}")
def animated_video(name: str):
    """Send one rendered MP4 to the browser's player, or a 404."""
    video = animated.render_file(name)
    if video is None:
        raise HTTPException(404, "Video not found")
    return FileResponse(video, media_type="video/mp4")


@router.get("/animated/thumbnail/{name}")
def animated_thumbnail(name: str):
    """Send a small preview picture of one rendered MP4, or an empty answer if FFmpeg cannot make it."""
    video = animated.render_file(name)
    if video is None:
        raise HTTPException(404, "Video not found")
    preview = media.thumbnail(video)
    if preview is None:
        return Response(status_code=204)
    return FileResponse(preview, media_type="image/jpeg")


@router.get("/animated/{key}")
def animated_detail(request: Request, key: str):
    """Show one short: its video, script, next step and news sources."""
    from src.dashboard.app import render_page
    short = animated.find_short(key)
    if short is None:
        raise HTTPException(404, "There is no animated short with that name.")
    return render_page(request, "animated_detail.html", {"short": short})
