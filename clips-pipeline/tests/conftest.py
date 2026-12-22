# =============================================================
# tests/conftest.py — safety rules for EVERY test (pytest loads this file automatically)
#
# Tests must never talk to a real service with a real key. Two things
# could let that happen, and both are closed here for the whole test run:
#
#   1. Real keys in the environment (exported in the shell, or loaded from
#      the project's .env file). Before each test, every known secret
#      setting is removed from the environment. A test that needs a key
#      sets its own fake one.
#   2. Code under test calling load_dotenv(), which reads the real .env
#      file and would put the real keys straight back. While tests run,
#      loading a .env file does nothing.
#
# Why this file exists (2026-11-29): a new test ran a command-line tool
# that called load_dotenv(). The real keys then stayed in the environment
# for the rest of the test run, and three later tests fetched a real
# stock clip and photo from the free stock sites instead of using their
# stand-ins. Nothing paid was called, but nothing stopped it either.
# =============================================================

import dotenv.main
import pytest

# Settings that hold a key, a secret or a token for an outside service.
SECRET_SETTINGS = (
    "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "STABILITY_API_KEY", "PEXELS_API_KEY", "PIXABAY_API_KEY",
    "NEWS_API_KEY", "FREESOUND_API_KEY", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "META_APP_ID",
    "META_APP_SECRET", "TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET",
    "INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_ACCOUNT_ID", "TIKTOK_ACCESS_TOKEN", "ACCOUNT_TOKEN_KEY",
)


@pytest.fixture(autouse=True)
def no_real_secrets(monkeypatch):
    """
    Run every test without real keys and with .env loading switched off.

    `autouse=True` means pytest applies this to every test without the test
    asking for it. `monkeypatch` undoes each change when the test ends.
    """
    for name in SECRET_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    # load_dotenv() ends by copying the file's values into the environment
    # through this one method, however the function was imported. Replacing
    # it makes every load_dotenv() call harmless during tests.
    monkeypatch.setattr(dotenv.main.DotEnv, "set_as_environment_variables", lambda self: True)
