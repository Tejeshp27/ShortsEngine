# =============================================================
# src/clips/ — the clips channel type (stream highlights)
#
# A clips channel turns real moments from approved streamers' streams
# into vertical short videos that wait for the owner's review. The
# files, grouped by the step they belong to:
#
# Settings and permission
#   settings.py        read the channel YAML; refuse streamers who are not approved
#   permissions.py     the permission tracker (who agreed, who took it back)
#
# Getting footage
#   live_recorder.py   record approved streamers while they are live, in chunks
#   live_capture.py    one recording process per stream (Streamlink + FFmpeg)
#   live_chat.py       count chat messages while recording
#   keep_awake.py      stop the Mac sleeping while work is running
#   recordings.py      import a recording, transcribe it and pick its moments
#   acquisition.py     the raw source library (uploads by hand)
#   discovery.py       find viewer-made clips and past broadcasts (details only)
#   monitor.py         who is live right now (official APIs)
#
# Choosing moments
#   transcribe.py      speech → timed words (local Whisper)
#   audio_events.py    laughter, screams, music (local sound model)
#   expressions.py     faces: laughing hard, shocked (local model)
#   ranking.py         find and rank moments; scout.py and editor.py ask the AI models
#   taste.py           the owner's taste, given to the editor model
#   titles.py          titles, captions and hashtags; packaging.py varies them
#   signals.py         the older free scoring (ranking.enabled: false)
#
# Making the clip
#   production.py      one chosen moment → a finished, checked clip
#   trimming.py        tighten the start, end and dead air
#   caption_check.py   remove caption mistakes; speaker_filter.py keeps the streamer's voice
#   profanity.py       which words to bleep; bleep_timing.py puts the bleep on the word
#   editing.py         optional removal of long silent gaps
#   facecam.py         find the webcam and choose the layout; framing.py finds faces and borders
#   maker.py           render and save the draft for review
#
# Checking the clip
#   layout_check.py    the layout check and its contact sheet
#   qa.py, quality.py  the quality gate and the technical file check
#   safety.py          personal info on screen, music (screen_text.py, nsfw.py, local_models.py)
#   post_text.py       the post's words against each platform's rules
#   duplicates.py      the same moment is never posted twice
#
# Review, learning and autopilot
#   reviews.py         the owner's decisions and reasons; decisions.py the "why this clip" log
#   judge.py           predicts the owner's decision; autopilot.py shadow mode and hard rules
#   weekly.py          the weekly report; improve.py and taste_test.py check the judge
#   feedback.py        how published clips performed; tiktok_posts.py links hand-posted TikToks
#   supply.py          warns when the pool of approved clips runs low
#
# Keeping it running
#   runtime.py         the supervisor (python -m src.clips.runtime); service.py installs it on a Mac
#   automation.py      queues the clip pipeline; maintenance.py the daily housekeeping
#   retention.py       delete used footage; cleanup.py tidy untracked renders
#   store.py, schema.py   the clips tables
#   __main__.py        the command line: python -m src.clips ...
#
# Older and manual paths that still work
#   finder.py, moments.py, twitch_login.py   official Twitch clip downloads (find / make / run)
#   launch.py, metadata.py, demo.py          cut and export by hand, older titles, the offline demo
#
# Research and test tools (never part of a pipeline run)
#   golden.py, layout_preview.py, research.py, layout_research.py,
#   tiktok_research.py, tiktok_content_research.py, tiktok_watch_research.py,
#   moment_benchmark.py, model_benchmark.py
# =============================================================
