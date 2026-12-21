# Test the filenames used to fetch emoji for clip titles.

from src.video.animation.icons import emoji_to_filename


class TestEmojiToFilename:
    """Tests for turning an emoji into its Noto Emoji file name."""

    def test_simple_emoji(self):
        """A one-part emoji becomes one hexadecimal number."""
        assert emoji_to_filename("🗳") == "emoji_u1f5f3.png"

    def test_invisible_marker_is_dropped(self):
        """The invisible "colour emoji" marker is not part of the file name."""
        assert emoji_to_filename("🏛️") == "emoji_u1f3db.png"

    def test_flag_has_two_parts(self):
        """A flag is two code points joined by an underscore."""
        assert emoji_to_filename("🇺🇸") == "emoji_u1f1fa_1f1f8.png"

    def test_empty_text(self):
        """Empty input gives an empty file name instead of crashing."""
        assert emoji_to_filename("") == ""
