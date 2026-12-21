# The shared command line only accepts reports and human clip review.

from unittest.mock import Mock

import pytest

from src import main
from src.generation.llm import LLMError, create_anthropic_client


@pytest.mark.parametrize("arguments", [
    ["--channel", "news", "--render"],
    ["--channel", "news", "--list"],
    ["--channel", "news", "--review"],
    ["--channel", "twitch_clips", "--review", "--dry-run"],
    ["--review"],
])
def test_invalid_requests_leave_database_untouched(monkeypatch, arguments):
    """Reject obsolete or unsafe arguments before creating tables or prompting for a decision."""
    monkeypatch.setattr(main, "create_tables", Mock())
    monkeypatch.setattr(main, "run_review_queue", Mock())
    with pytest.raises(SystemExit) as error:
        main.main(arguments)
    assert error.value.code == 2
    main.create_tables.assert_not_called()
    main.run_review_queue.assert_not_called()


def test_clip_review_and_cost_report(monkeypatch):
    """Keep both clip commands available and send the selected channel to the correct reader."""
    for name in ("load_dotenv", "create_tables", "run_review_queue", "print_cost_report"):
        monkeypatch.setattr(main, name, Mock())
    main.main(["--channel", "twitch_clips", "--review"])
    main.run_review_queue.assert_called_once_with("twitch_clips")
    main.main(["--report", "--dry-run"])
    main.print_cost_report.assert_called_once_with(channel=None)
    main.create_tables.assert_called_once()


def test_missing_clip_ai_key_is_reported(monkeypatch):
    """A live model call without credentials fails locally before contacting Anthropic."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        create_anthropic_client()


def test_clip_client_uses_configured_key(monkeypatch):
    """Pass a fake API key to the local client without making a request."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-test-key")
    assert create_anthropic_client().api_key == "fake-test-key"
