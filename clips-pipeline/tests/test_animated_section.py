"""The dashboard's Animated section reads the neighbour project's files and never exposes anything else."""

import json

import pytest

from src.dashboard import animated
from tests.test_control_center import draft, portal  # noqa: F401  (portal is a pytest fixture)


@pytest.fixture
def shorts(portal):  # noqa: F811
    """Add a temporary animated project with one unfinished and one finished short; return (client, folder)."""
    client, root = portal
    folder = root / "animated-shorts"
    (folder / "renders").mkdir(parents=True)
    (folder / "renders" / "car.mp4").write_bytes(b"fake mp4")
    (folder / "secret.mp4").write_bytes(b"private")
    for key, stage, title in (("car", "script", "The <b>car</b>"), ("moon", "finished", "The moon")):
        short = folder / "shorts" / key
        short.mkdir(parents=True)
        (short / "short.json").write_text(json.dumps({
            "title": title, "stage": stage, "summary": "A test story.", "next_step": f"Next for {key}",
            "video": f"{key}.mp4", "sources": ["https://www.example.com/story", "javascript:alert(1)"]}))
    (folder / "shorts" / "car" / "script.md").write_text("First line.\n\nSecond line.\n")
    with (root / "dashboard.yaml").open("a") as config:
        config.write(f"animated_shorts:\n  folder: {folder}\n")
    return client, folder


def test_section_lists_shorts_with_unfinished_first(shorts):
    """Both shorts are listed, unfinished work first, and titles are shown as plain text."""
    client, _ = shorts
    page = client.get("/animated").text
    assert page.index("Next for car") < page.index("Next for moon")
    assert "The &lt;b&gt;car&lt;/b&gt;" in page
    assert "<b>car</b>" not in page


def test_short_page_shows_script_video_and_safe_sources(shorts):
    """The detail page shows the narration and the player, and links only to https sources."""
    client, _ = shorts
    page = client.get("/animated/car").text
    assert "<p>First line.</p><p>Second line.</p>" in page
    assert 'src="/animated/video/car.mp4"' in page
    assert "https://www.example.com/story" in page and "javascript:alert" not in page
    assert client.get("/animated/video/car.mp4").content == b"fake mp4"
    # The moon has no rendered file, so its page says so instead of showing a broken player.
    assert "No video yet" in client.get("/animated/moon").text
    assert client.get("/animated/nothing").status_code == 404


def test_only_files_in_renders_can_be_opened(shorts):
    """Paths, other folders, other file types and shortcuts out of renders/ are refused."""
    client, folder = shorts
    (folder / "renders" / "shortcut.mp4").symlink_to(folder / "secret.mp4")
    for name in ("../secret.mp4", "/etc/hosts", "car.mov", "shortcut.mp4", "missing.mp4", ""):
        assert animated.render_file(name) is None, name
    assert client.get("/animated/video/..%2Fsecret.mp4").status_code == 404


def test_animated_pages_need_a_login(shorts):
    """Logged-out browsers are sent to the login page."""
    client, _ = shorts
    client.cookies.clear()
    for path in ("/animated", "/animated/car", "/animated/video/car.mp4", "/animated/thumbnail/car.mp4"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == "/login", path


def test_overview_shows_only_unfinished_shorts(shorts):
    """The overview links to the short being made and leaves finished ones out."""
    client, _ = shorts
    page = client.get("/").text
    assert "/animated/car" in page and "/animated/moon" not in page


def test_missing_project_and_broken_file_do_not_break_pages(shorts, portal):  # noqa: F811
    """A damaged short.json is skipped, and a missing folder gives a helpful empty page."""
    client, folder = shorts
    (folder / "shorts" / "car" / "short.json").write_text("{not json")
    assert client.get("/animated").status_code == 200
    assert client.get("/animated/car").status_code == 404
    folder.rename(folder.with_name("moved"))
    assert "No animated shorts found" in client.get("/animated").text
    assert client.get("/").status_code == 200


def test_overview_says_when_the_queue_is_full(portal, monkeypatch):  # noqa: F811
    """A full review queue is explained on the overview, because it stops recording."""
    client, root = portal
    draft(root)
    assert "The queue is full" not in client.get("/").text
    monkeypatch.setattr("src.dashboard.data.review_queue_full", lambda channel: True)
    assert "The queue is full" in client.get("/").text
