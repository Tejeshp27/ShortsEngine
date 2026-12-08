# CLAUDE.md — ShortsEngine Project Instructions

## Session instructions

Read this file at the start of every session before reviewing or changing code.
Update this file whenever significant behavior or architecture changes.

### Latest: project cleanup, review page checked, recording off (2026-12-01)

Owner: clean up the whole project, get it ready for reviewing clips, turn recording back on
(no new features, nothing works differently); later the same day: stop the recording. Done on a `cleanup` branch, one commit per kind
of cleanup, `pytest` and `pytest -m golden` after each (golden 23/23 every time, ~6 min a run).
- **Dead code removed:** unused functions, constants and imports (old metric fetchers in
  `collector.py`, `scheduler._is_posting_time`, unused `queries.py` helpers, the ASS subtitle
  writer in `captions.py`, the first visual planner `src/video/visual_planner.py`, small
  wrappers only tests called). Code only tests used is kept in `_to_delete/removed_code/`.
- **`_to_delete/`** (git-ignored, ~1.2 GB): things removed that the owner may want to look at
  before deleting for good: service logs, renders that better renders replaced
  (`output/backups/`), one-off database copies from before finished migrations, layout option
  pictures, one orphaned excerpt (clip 8805, its video was deleted by hand). Delete the folder
  when happy.
- **Git:** four large research data files (39 MB) are no longer tracked (they stay in
  `docs/research/` on this computer); `.gitignore` covers `_to_delete/`, `*.log`, `.pytest_cache/`.
- **Settings moved to YAML (same values):** `live_recording.failed_start_seconds`,
  `retry_failed_start_seconds`, `min_seconds_left_today`, `live_clip_tolerance_seconds`,
  `spare_disk_gb`; `config/runtime.yaml` `publish_check_seconds`, `autopilot_retry_seconds`,
  `heartbeat_fresh_seconds`. Every setting in `channels/` and `config/` is read by the code.
- **Secrets:** `.env` was never committed and no key is in a tracked file. The status report no
  longer prints TikTok's tracking query string (it carried the app's client key).
  `.env.example` lists every key the code reads (added `DASHBOARD_PORT`).
- **`requirements.txt`** matches the imports (removed `lottie`; added `starlette`, `av`,
  `faster-whisper` for Python below 3.15: on 3.15 its `onnxruntime` requirement has no build, so
  it is installed by hand with `pip install --no-deps faster-whisper`).
- **Docstrings and headers:** every file has a header and every function, method and class a
  docstring (tests included).
- **Database:** no stuck jobs, sessions, chunks or uploads were found; the only broken record
  was clip 8805 (see above). A backup from before the cleanup is in `cache/backups/`.
- **Review page checked end to end** on the real database with three fake clips (then removed):
  player, contact sheet, QA table, title ideas, on-screen text, layout picker, the three
  decisions and the 12 reject reasons; every decision was saved to `review_decisions` /
  `review_edits`. 35 of 35 checks passed.
- **Recording is OFF** (`live_recording.enabled: false`). It was switched on at 13:01 for the
  check; none of the approved streamers was live, so no test recording could be made, and the
  owner then asked to stop the recording. To record again set it to `true` (the supervisor
  reads the YAML on every tick; no restart needed). Checked while it was on: only streamers
  listed with a permission note and date, enabled and not revoked are recorded (10 of 11; an
  entry without a note or date does not load at all), and used footage is deleted as before
  (`retention.py`).
- **Rules learned (keep):** (1) fixture imports in tests (`portal`, `clip_portal`, `token`,
  `workspace`, `runtime_space`) look unused to a linter but pytest needs them: never remove.
  (2) `find_approved_streamer(...)` in `production.py` is the permission check even though its
  result is not used: never remove the call. (3) `cache/clips/recordings/*.audio_events.json`
  of deleted recordings are read by `moment_benchmark.py`: they are not orphans.
**1121 tests pass; golden 23/23.** $0 spent on AI by the cleanup itself.

Earlier entries (2026-11-17 to 2026-11-29) are in `docs/PROJECT_HISTORY.md`. To keep this file
small (it is read at the start of every session): when you add a new "Latest" entry, move the
previous one to the top of `docs/PROJECT_HISTORY.md`, and add any rule that must always hold
to the list below.

## Standing owner decisions and rules learned (keep)

These come from the project's history (docs/PROJECT_HISTORY.md has the full story behind each).

- **Review and posting:** the owner approves every clip (`automation.require_approval: true`);
  scheduled clip publishing is a dry run (`publish_dry_run: true`); TikTok stays inbox-only
  (Direct Post is not available to this app); YouTube uploads are public on `twitch_clips`.
- **Content checks (owner, 2026-11-29):** slurs and adult content are NOT to be flagged ("if a
  streamer is saying it on stream then it will be ok"): `safety.hate_speech: false` and
  `safety.nsfw: false`. Do not switch them back on or add similar checks without the owner
  asking. Personal info on screen and music still run. Bleeping is unchanged (silent mute).
- **Autopilot:** `twitch_clips` is in shadow mode. "On" is refused in code until the bar is met,
  and the "credit in the overlay" hard rule blocks every approval while `credit.enabled: false`
  (owner decision needed). The judge's score is never shown on a review page.
- **Layouts:** all streamers use `gameplay_mode: stack` + `camera_only_style: face_crop` (owner
  opted in 2026-11-27). An approved webcam box is never replaced automatically: a clip whose
  webcam is elsewhere shows the whole picture, is flagged, and the guess is saved as
  `proposed_facecam`. Only the owner approves boxes (`layout-approve`).
- **Models:** pick by benchmark, not by price tier (`python -m src.clips.model_benchmark`):
  scout Sonnet 5.5 (low effort), editor and judge Haiku 4.5. Stronger editor models dropped the
  moments audiences loved. The Max plan covers Claude Code, not the pipeline's API calls.
- **More clips first:** the owner wants more candidates and teaches taste by rejecting (ranking
  profile v4; roll back by pointing `ranking.profile` at v3). Read the owner's accepts, edits and
  rejects with notes before changing the pipeline.
- **Tried and did NOT help (do not repeat without new evidence):** the "often missed" kinds in
  the scout prompt; more local moments beside the scout's; rescuing scout picks the editor calls
  routine; a single trim rule from TikTok boundaries; a less saturated chat score.
- **Recording:** Streamlink recording of configured, approved public streams is allowed (the
  owner set aside the official-API-only rule for this). Do not repeat requests for Jason's
  account. Chat is read anonymously live (counts only), never scraped from replays.
- **Spending:** $2/day covers the pipeline, the judge and the weekly job together
  (`config/dashboard.yaml`); the daily cap pauses every paid call.
- **Code rules learned the hard way:**
  1. Anything `runtime.tick` runs must take its folder from the caller (`root=`): tests run the
     supervisor in a temp folder, and housekeeping once reached the real project from a test.
  2. `tests/conftest.py` removes real keys and disables `.env` loading for every test. Never remove it.
  3. Fixture imports in tests (`portal`, `clip_portal`, `token`, `workspace`, `runtime_space`)
     look unused to a linter but pytest needs them.
  4. `find_approved_streamer(...)` in `production.py` is the permission check even though its
     result is not used: never remove the call.
  5. `cache/clips/recordings/*.audio_events.json` of deleted recordings are read by
     `moment_benchmark.py`: they are not orphans.
  6. Run `pytest -m golden` after every change to detection, layout or rendering.
- **Accounts:** YouTube NewsMadeSimple and TikTok newssimplified60 are connected to
  `twitch_clips`; Instagram newsmadesimple60s stays with `news`.
- **Hosting:** nothing is deployed. The owner chose a $25/month always-on budget for later; C.6
  (hosting approach) is still the owner's decision. One animated render peaked at 1.1 GB of memory.

## What this project is

**ShortsEngine** is a multi-channel content automation platform. It finds news and other
source material, uses AI to write and produce original short-form videos, sends them
through a human review step, publishes them to TikTok and Instagram, and tracks how
each video performs.

It has two goals:
1. **Portfolio project:** Show real software engineering (APIs, AI integration, OAuth,
   databases, data pipelines, an analytics dashboard). Code quality, structure and
   documentation matter as much as features.
2. **Real channels:** Grow accounts that could eventually earn money. The first channel
   is a news channel that explains politics and current events in an interesting,
   easy-to-understand way.

## About the developer

I am a CS & Data Science student directing this project. I must be able to read,
understand and **explain every part of it in an interview**.

## AI assistants on this project

- **Claude Code is the main assistant.** It does most of the building, reviews any
  changes made elsewhere, and keeps this file up to date.
- **Codex is used now and then** for smaller tasks. `AGENTS.md` (the file Codex reads)
  only points here, so both assistants follow exactly the same rules. Do not copy
  these instructions into `AGENTS.md`; edit this file instead.
- Whichever assistant makes a change must follow the code style below and add tests.
  Claude Code should review Codex-made changes against this file at the start of the
  next session (run the tests, check the style rules, update the docs).

## How to write code

**Priority order:** 1) beginner-friendly, 2) efficient and correct. Write the simplest
version first. Only use a more advanced approach when the simple one would be clearly
slow, wasteful or wrong, and when you do, explain why in a comment.

**Beginner-level syntax and format, always:**
- Clear, descriptive names (`fetch_top_stories`, not `fts` or `get_data`).
- Short functions that each do one thing.
- Plain `for` loops and `if` statements instead of dense comprehensions, lambdas,
  nested ternaries or chained one-liners.
- Avoid advanced features (decorators, metaclasses, generators, complex inheritance,
  heavy type tricks) unless truly needed. If one is needed, explain it in a comment.
- Type hints are fine when they make the code clearer.

**Descriptions for everything:**
- Every file starts with a comment block: what the file is for and how it fits into
  the project.
- Every function, method, and class must have a docstring written in plain English,
  as if explaining it to someone seeing Python for the first time. Cover: what it does
  in one sentence, what each input means, what it returns, and a short example where
  that helps. Avoid technical jargon in the docstring itself — use a follow-up comment
  if you need to explain an implementation detail.
- Add comments above any step that isn't obvious, explaining *why*, not just *what*.
- Config files (YAML, `.env.example`) have a comment for every setting.

**After each change**, give me a short plain-English summary: what you built, which
files changed, how it works, and how to run or test it.

If a request is unclear or there is a better approach, ask or suggest it before
building.

## Keeping costs as low as possible

API costs must stay minimal. Always choose the cheapest option that does the job well.

- **Use the cheapest model that works.** Use a small, cheap model (e.g. Claude Haiku)
  for simple tasks like ranking headlines, tagging topics and short summaries. Use a
  stronger model (e.g. Claude Sonnet) only for words that get published: the final
  script, and the on-screen text of animated videos (the storyboard). Model names
  live in the channel/config files, not in the code.
- **Send less text.** Trim articles to the relevant parts, strip HTML, and set a
  `max_tokens` limit on every call.
- **Never pay twice for the same thing.** Cache fetched articles and LLM results
  on disk or in the database. Skip stories that were already processed.
- **Use prompt caching** for long system prompts that repeat on every call.
- **Use batch processing** (e.g. Anthropic's Message Batches API, about 50% cheaper)
  for any work that doesn't need an instant result.
- **Prefer free or local tools** when the quality is good enough: free RSS feeds,
  local Whisper for transcription, FFmpeg for video, and a free or local text-to-speech
  option before a paid voice service.
- **Spending guards:** a `--dry-run` mode that makes no paid API calls, a maximum
  number of LLM calls per run, and a log of the estimated cost of every run
  (tokens in/out × price) so I can see what I'm spending.
- Before adding any new paid API or service, tell me what it costs and suggest a
  free or cheaper alternative if one exists.

## Core design rule: everything is per channel

The system must support **many channels**, not just the news channel. Never hard-code
channel-specific details (topics, tone, sources, models, voice, schedule) in Python
code. They belong in a channel config file, for example:

```yaml
# channels/news.yaml
name: "News Explained"                  # display name of the channel
niche: "US politics and current events" # what the channel covers
audience: "College students who don't follow the news closely"
tone: "Neutral, clear, engaging; explain jargon; present each side fairly"
target_length_seconds: 75               # target video length
models:
  ranking: "claude-haiku-4-5"           # cheap model for picking stories
  writing: "claude-sonnet-4-6"          # stronger model for the final script
sources:
  - type: rss
    url: "https://feeds.npr.org/1001/rss.xml"
platforms: [tiktok, instagram]
```

Adding a new channel should only mean adding a new YAML file.

## Tech stack

Always choose the tool that is **most widely used in the industry** for that job, and note why
when a less popular one is chosen (cost, licence). The packages in use are in `requirements.txt`
(each with a comment); the choices that are not obvious from it:

- Python 3.12+ (PyAV 19 needs it).
- All LLM calls go through one module (`src/generation/llm.py`) so costs are tracked in one place.
- Database access is raw SQL (not an ORM) so the queries are readable and easy to explain;
  SQLite locally, PostgreSQL later.
- The dashboard is server-rendered (FastAPI + Jinja2 templates), not React, to stay explainable.
- Config is YAML, one file per channel; secrets only in `.env`.
- Prefer free local tools: whisper.cpp, FFmpeg, OpenCV, Streamlink.

## Content rules (news channel)

- **Accuracy first.** Scripts may only use facts found in the source articles provided.
  Never invent quotes, numbers, names or events. If something is unclear, say so in the
  script notes instead of guessing.
- **Every script lists its sources** (title and URL) at the bottom, for my fact-check.
- **Neutral and fair.** Explain what happened, why it matters and what each major side
  says. No opinions, no loaded language, no telling viewers what to think.
- **Script format:** a hook (first 3 seconds), the story, why it matters, what happens
  next, and a closing line. Aim for the channel's `target_length_seconds`.
- **Human review is mandatory.** Nothing is ever published without my approval.

## Safety and security rules

- **Never commit secrets.** API keys live only in `.env`, which is in `.gitignore`.
  Keep `.env.example` updated with key *names* only.
- Only use official APIs and content we have rights to use. Do not scrape sites in ways
  that break their terms, and do not download copyrighted video (for example, network
  news broadcasts).
- Respect platform rules: only post through official APIs the app is allowed to use.
  Meta apps in Development mode may post to accounts with a role on the app (the
  user's own); other people's accounts need App Review. TikTok stays inbox-only
  until its audit passes.

## Streamer clips

For any work on streamer clips, follow docs/CLIP_MASTER_PLAN.md (non-negotiables,
quality gate, phase order). For review decisions, the judge and autopilot, follow
docs/AUTOPILOT_PLAN.md (its STATUS section says where each step stands). Never let
autopilot skip a hard rule, never weaken a check to make something pass, and never
show the judge's score on the review page while a channel is in shadow mode.

## Clip layout rule (owner, 2026-11-27)

Nothing from the original stream may ever be cut off: every clip shows the whole
stream picture with its shape kept (split / fit / full). Cropping layouts and zooms
are allowed only when the owner opts in (`face_crop`, a profile's `gameplay_mode:
focus` / `stack`). On 2026-11-27 the owner opted ALL streamers in to `stack` +
`face_crop` (docs/LAYOUT_RESEARCH.md); the face is still never cut or covered. The one exception the owner's master plan asks for: a short push-in on the
FACECAM PANEL only after the payoff (`effects.facecam_zoom`; the gameplay is never
zoomed and the zoom shrinks rather than cut the face). Every render runs the layout
check and saves its contact sheet; a failed check marks the clip "needs review".

## Content permissions

I have permission from every streamer whose clips this project uses to download,
edit, and repost their clips to TikTok and YouTube Shorts with credit.

**Rules:**
- When a new streamer is added to a clips channel config (e.g.
  `channels/twitch_clips.yaml`), add their name and the date permission was given
  to the list below in the same change. The config's `permission_date` must match.
- Every published video must credit the streamer: their channel name in the
  caption/description (`🎥 Clip: twitch.tv/name`, added by
  `maker.build_post_caption`), and the clipper where known (`✂️ Clipped by name`).

**Streamers with permission** (name, platform, date permission was given as
recorded in `permission_date`; the owner confirmed these on that date, and earlier
original agreement dates were not supplied):

| Streamer | Platform | Permission date |
|---|---|---|
| kaicenat | Twitch | 2026-11-17 |
| adinross | Kick | 2026-11-17 |
| stableronaldo | Twitch | 2026-11-17 |
| adapt | Twitch | 2026-11-17 |
| marlon | Twitch | 2026-11-17 |
| lacy | Twitch | 2026-11-17 |
| jasontheween | Twitch | 2026-11-17 |
| silky | Twitch | 2026-11-17 (recording off since 2026-11-20: not on the focus list) |
| ishowspeed | YouTube | 2026-11-20 |
| ddg | Twitch | 2026-11-20 |
| notquitelikedub (DUB) | Twitch | 2026-11-20 |

## How to work

1. Default to small, explainable features. When the user authorizes a broader pass,
   complete that scope without waiting between roadmap steps. Explain how to run
   and test the finished work.
2. Prefer simple, working code over a big framework.
3. Handle errors with clear messages (for example, "Missing ANTHROPIC_API_KEY in .env").
4. Add a basic test for any core logic you write.
5. Suggest a git commit with a clear message after each working step.
6. Keep `README.md` up to date: what the project does, setup steps and how to run it.
   It is part of my portfolio.
7. **Updating this file:** You may update `CLAUDE.md` at any time without asking
   permission. Always tell me after you do, and briefly explain what changed and why.

## Current phase

News pipeline (phases 1-7), the M-series and A-series video engines, the control center
(C.0-C.5), the clips channel with its rolling live recorder, the clip master plan (phases 0-9)
and Phase 10 autopilot (shadow mode) are all built. The newest state is the "Latest" entry at the
top of this file. Everything before it, entry by entry, with the roadmap as it was written, is in
**`docs/PROJECT_HISTORY.md`**: read the entries for an area there before changing that area.

## Commands

Setup and the everyday news commands are in `README.md`. The ones that are not obvious:

```bash
source .venv/bin/activate                                      # every session
python -m src.clips.runtime --health                           # is the clips supervisor alive?
launchctl kickstart -k gui/$UID/com.shortsengine.clips         # restart it (Mac login service)
launchctl kickstart -k gui/$UID/com.shortsengine.dashboard     # restart the dashboard service
python -m src.clips --channel twitch_clips decisions           # why moments were kept or skipped
python -m src.clips --channel twitch_clips layout-preview <streamer>   # picture of a webcam box
python -m src.clips --channel twitch_clips layout-approve <streamer>   # approve it (owner only)
pytest                                                         # fast offline tests (about a minute)
pytest -m golden                                               # golden layout tests (about 6 minutes)
```
Review clips at http://localhost:8000/review or http://localhost:8000/videos?status=drafted.
