# ShortsEngine

A multi-channel content automation app. Its main channel records approved
Twitch, Kick and YouTube streamers live, finds the genuinely funny or surprising moments, edits
them into vertical clips with the streamer's face kept whole, accurate captions and
natural titles, checks every clip automatically, and sends it to a human review
queue before anything is posted.

**How a stream becomes a clip (2026-11-20 overhaul):**

1. **Record** — the [rolling live recorder](docs/live-recording.md) captures approved
   public streams in 30-minute pieces and counts live chat reactions.
2. **Find moments** — Whisper words, sound labels (laughter, screams, cheering,
   music; local model), chat bursts and motion propose possible payoffs. Seven
   weighted categories (humor, surprise, hook, clarity, pacing, conversation,
   quality) rank them — loudness alone never wins.
3. **Judge like an editor** — for each piece, a scout model (Claude Sonnet) skims the
   whole transcript for moments worth a look, then an editor model (Claude Haiku)
   reads the best few, explains the joke, picks setup-start and payoff-end, and
   rejects anything without a payoff (about 1.5 cents per 30-minute piece). Fewer
   clips (or none) is a valid result.
4. **Edit** — tight start/end, dead air cut but comedic pauses kept; Whisper
   mistakes (stock phrases over silence, loops) removed from captions; other voices
   captioned only when they talk with the streamer.
5. **Frame** — face detection finds the streamer's webcam in every clip and stacks
   it big on top of the gameplay with the whole head visible (camera-only parts
   follow the main person full-screen); a layout that would cut the face falls
   back to the whole picture.
6. **Title** — specific, natural titles from what actually happened; clickbait
   phrases, shouting and invented names are rejected.
7. **Check and record** — automated QA (picture, sound, captions, content) and a
   decision log of every choice, which feeds a performance feedback loop.

Research behind these rules: [docs/VIRAL_CONTENT_RESEARCH.md](docs/VIRAL_CONTENT_RESEARCH.md)
(130 real Shorts measured through the YouTube API). Operating guide:
[docs/stream-clips.md](docs/stream-clips.md). Current status and owner steps:
[AUTOMATION_STATUS.md](AUTOMATION_STATUS.md), [HUMAN_SETUP_GUIDE.md](HUMAN_SETUP_GUIDE.md).
Twitch metadata discovery and manual imports: [docs/source-discovery.md](docs/source-discovery.md).
The supervisor runs under launchd on a Mac that stays awake, online and logged in.

The original news channel (AI-written, fact-checked explainer videos) still works:
it finds stories, writes and renders captioned vertical MP4s, and sends them through
the same review queue. A private dashboard manages channels, accounts,
production, spending and performance. Approved videos post as Instagram and
Facebook Page Reels and YouTube Shorts, and upload to TikTok drafts, from a
"Post now" button or a schedule.

Built as a portfolio project demonstrating real-world software engineering: REST APIs,
AI integration, OAuth, database design, data pipelines, Docker, and CI/CD.

---

## Architecture

**Clips channel (the main one): from a live stream to a reviewed, posted clip.**

```
 approved streamers (permission in channels/<name>.yaml; revoked = switched off everywhere)
        │
        ▼
 live recorder ──► 30-min pieces ──► Whisper words + sound labels + chat bursts
        │                                   │
        │                                   ▼
        │                 local ranking ──► scout (Sonnet) ──► editor (Haiku): keep / reject + start/end
        │                                   │
        ▼                                   ▼
 raw footage deleted            trim ─► captions ─► layout (face never cut) ─► FFmpeg render
 (short excerpt kept)                               │
                                                    ▼
                  ┌──────────────── quality gate (every render) ────────────────┐
                  │ layout check + contact sheet · audio · captions · content   │
                  │ content safety filter: personal info on screen · music      │
                  │ (a hit → "needs review", never auto; slur and adult-picture │
                  │ checks exist and are switched off on this channel)          │
                  └──────────────────────────────┬───────────────────────────────┘
                                                 ▼
                    review queue  ◄── owner: clip page or fast review (/review)
                     │        ▲                 │ decisions + reasons + edits
                     │        └── autopilot judge (shadow mode) learns from them;
                     │            frozen taste test fails if it agrees less
                     ▼
              upload gate (one function, every upload): approved · permission · credit ·
              quality + safety · not the same moment twice · post text fits the platform ·
              channel not paused by the account health monitor · daily limit
                     │
                     ▼
        YouTube Shorts / TikTok drafts (official APIs) ──► daily statistics
                     │                                          │
                     ▼                                          ▼
        account health monitor (removed / claimed / reach drop → pause + alert)   feedback to ranking

 Around it, running 24/7: supervisor (launchd) · job queue with retries and backoff ·
 daily database backups (keep 14) · cleanup of old renders · daily spending cap ·
 Health page + alert banner (/health)
```

**News channel (the original pipeline).**

```
RSS feeds ──► dedupe + filter ──► Claude Haiku (rank) ──► Claude Sonnet (write)
                                                                    │
                                                           output/*.md + DB (drafted)
                                                                    │
                                        FastAPI dashboard ──► human review ──► approved
                                                                                    │
                                        edge-tts (voiceover) + Pillow (frames) + FFmpeg
                                                                                    │
                                                                              9:16 MP4
                                                                                    │
                                        TikTok Content Posting API / Instagram Graph API
```

---

## What it does

1. **Fetches** stories from RSS feeds (NPR, PBS NewsHour, BBC)
2. **Ranks** them with Claude Haiku (~$0.001/run) to find the most newsworthy story
3. **Writes** a neutral, sourced script with Claude Sonnet in the channel's style ("News Made
   Simple": hook → what happened → simple explanation/analogy → why it matters → each side →
   what's next → slogan), then **self-checks** it with Claude Haiku (hook, clarity, neutrality,
   accuracy against the source, plus word-count checks in code) and rewrites once if needed
4. **Saves** every script to the database as `drafted` for human review
5. **Renders** a fully animated 9:16 MP4: a new shot every 1–3 seconds (licensed stock footage
   or real Creative Commons photos of named people and places), an animated graphic for every
   sentence, keyword captions in the safe zone, naturally paced voice, ducking music and sound
   effects at -14 LUFS — after an automatic **quality gate** (see below)
6. **Approves** scripts and videos through a FastAPI web dashboard
7. **Publishes** approved videos as Instagram and Facebook Page Reels (Meta Graph API)
   and YouTube Shorts (YouTube Data API), using resumable uploads so no public
   hosting is needed, and uploads them to TikTok drafts
8. **Collects daily account and public-post metrics** from connected accounts and
   feeds saved performance back into ranking; live connections require approved platform access

A typical full run costs **$0.05–$0.08** in AI API calls (script + self-check ≈ 2–4¢, animated storyboard ≈ 3–4¢), plus the voice (free, or ~$0.30 with ElevenLabs at the configured rate).

---

## Tech stack

| Layer | Technology | Why |
|-------|-----------|-----|
| Language | Python 3.12 | Industry standard for data/AI pipelines |
| AI | Anthropic Claude (Haiku 4.5, Sonnet 4.6, Sonnet 5.5; chosen per task by benchmark) | Cheapest model that does each job well; model names live in the channel YAML |
| News | RSS + feedparser | Free; no scraping ToS issues |
| Web framework | FastAPI + uvicorn | Industry standard, async, auto-docs, used at scale |
| Database | SQLite (Postgres upgrade path) | Zero-setup for development; easy migration |
| Video | edge-tts, Pillow, FFmpeg; optional ElevenLabs | Free voice/rendering path, with tracked estimates for optional paid voice |
| Stream clips | Streamlink, whisper.cpp, OpenCV (YuNet faces), sherpa-onnx (voices, sounds) | Recording, speech-to-text and detection all run locally for free |
| Publishing | TikTok Content Posting API, Meta Graph API, YouTube Data API v3 | Official APIs only |
| Auth | bcrypt passwords, signed sessions and encrypted per-channel OAuth tokens | Platform flows still need approved apps and live credential testing |
| Testing | pytest | Industry standard Python test framework |
| CI/CD | GitHub Actions | Runs tests on every push; green checkmarks on the repo |
| Deployment | Docker + Docker Compose | Same setup locally and on the server |

---

## Setup

**Requirements:** Python 3.12+, FFmpeg (`brew install ffmpeg`), Anthropic API key.
The clips channel also needs whisper.cpp and Streamlink (`brew install whisper-cpp streamlink`).

```bash
# 1. Clone the repo
git clone https://github.com/Tejeshp27/ShortsEngine.git
cd ShortsEngine

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate      # Mac / Linux
# .venv\Scripts\activate       # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Add your API key
cp .env.example .env
# Open .env and add your ANTHROPIC_API_KEY
```

---

## Running the pipeline

```bash
# See today's new stories (free — no AI calls)
python -m src.main --channel news --list

# Test the whole pipeline without spending anything
python -m src.main --channel news --dry-run

# Real run: AI picks a story and writes the script (~$0.01–0.03)
python -m src.main --channel news

# Choose the story yourself (number from --list)
python -m src.main --channel news --pick 3

# Review and approve drafted scripts
python -m src.main --channel news --review

# Render an approved script into a fully animated video (~3 cents)
python -m src.main --channel news --render --animated

# Classic render: one still picture per caption (free, no AI call)
python -m src.main --channel news --render

# Print a cost and activity report (every channel; add --channel news for one)
python -m src.main --report
```

---

## Animated videos

`--render --animated` builds every frame of the video in three layers:

| Layer | What it is | Code |
|-------|-----------|------|
| 1. Background | A new shot at least every 2.8 s: a freely licensed photo of the person/place named (Wikimedia Commons, slow zoom) or a hand-checked stock clip (slow pan) | `photos.py`, `footage.py`, `shots.py` |
| 2. Graphic | One animated graphic per sentence — ten templates: headline, name card (with photo), icon label, counting number, versus, analogy, bullet list, timeline, bar chart, stamp | `src/video/animation/scenes.py` |
| 3. Overlays | 1–3-word captions with the keyword in the accent colour, inside the platforms' safe zone; brand bug, section label, progress bar, section wipes and an end card | `src/video/animation/overlays.py` |
| Sound | Paced voice, quiet music that ducks under it, whooshes and pops — CC0 or your own licensed tracks only, mixed to -14 LUFS | `src/video/pacing.py`, `src/video/sound_design.py` |

**How it works**

1. **Storyboard** (`storyboard.py`) — the script is split into "beats" (a sentence, or part of a
   long one). One AI call picks a footage topic and a graphic for every beat. The result is
   saved as `<script>_storyboard.json` next to the script, so re-rendering is free and any
   scene can be edited by hand.
2. **Accuracy checks** — the AI's answer is never trusted blindly. On-screen words must come
   from the sentence being spoken, numbers and names must be in the script, and a claim must
   keep its "says" / "argues" (so *"Massie argues the law was broken"* can never appear as
   *"THE LAW WAS BROKEN"*). Anything that fails is replaced by a plain headline of the spoken
   words. The render then prints every graphic beside its spoken words for the human fact-check.
3. **Footage** (`footage.py`) — stock video search is unreliable (searching "white house" on
   Pixabay returns cats), so each channel lists hand-checked `footage_topics` in its YAML and
   the AI may only choose from that list.
4. **Render loop** (`renderer.py`) — for each of the ~30 frames per second: take the next
   picture from the footage clip, draw the graphic and overlays on it with Pillow, and pipe it
   straight to FFmpeg. A 95-second video renders in about 90 seconds.

5. **Quality gate** (`quality_gate.py`) — before drawing any frame, the plan is checked: no shot
   over 3 s, every scene has a visual, every clip/photo/sound has a licence and credit, captions
   stay in the safe zone, the soundtrack is about -14 LUFS, and the video is near the target
   length. Errors stop the render; warnings are saved in `<video>_quality.json`. Credits are
   saved in `<video>_credits.txt`. See `docs/video-quality-upgrade.md` for the full audit.

Colours, frame rate, footage topics and the storyboard model are all per-channel settings
under `video.animation` and `models.storyboard` in the channel YAML. Icons are Google's
Noto Emoji (Apache 2.0) and the font is Montserrat (SIL Open Font License) — both free for
commercial use.

---

## Clips channel (Twitch + Kick highlights)

Current status, counts and owner actions are in [AUTOMATION_STATUS.md](AUTOMATION_STATUS.md)
and [HUMAN_SETUP_GUIDE.md](HUMAN_SETUP_GUIDE.md).

The **Stream clips** dashboard manages the approved streamers, written
permissions, live status, recordings, scored highlights and automation.
It reuses the existing encrypted accounts, review queue and publishing scheduler.

```bash
source .venv/bin/activate
brew install ffmpeg whisper-cpp                 # if missing
python -m src.clips.demo                        # original sample + real Whisper on macOS; never uploads
python -m src.dashboard.app                     # open http://localhost:8000/clips/twitch_clips
python -m src.clips --channel twitch_clips decisions          # why moments were kept or skipped
python -m src.clips --channel twitch_clips feedback           # performance by length/layout/title style
python -m src.clips --channel twitch_clips layout-preview jasontheween   # picture of a streamer's layout (detects their webcam box)
python -m src.clips --channel twitch_clips layout-approve jasontheween   # approve that webcam box after checking the picture
python -m src.clips --channel twitch_clips tag-report         # every 2 weeks: which layouts/hooks/lengths win, A/B proposals
python -m src.clips.golden sources && pytest -m golden        # golden layout test set (real clips with known layouts)
python -m src.clips.research --channel twitch_clips           # refresh the YouTube Shorts research data
```

**Layouts never crop the stream.** Every clip shows the complete stream picture
with its shape kept: `split` puts the streamer's webcam (found automatically, saved
per streamer in `streamers/<username>.yaml`) enlarged on top and the full gameplay
(1080x608 for 16:9) below, with the hook and captions in the band between; `fit`
(camera only) and `full` (gameplay without a webcam) show the whole frame on a
blurred copy. A clip can switch layout part-way through (on a real scene cut). The
layout maths refuses any plan that would crop, stretch or cut the face. After every
render, `src/clips/layout_check.py` compares the finished frames with the source
(whole picture shown, shape kept, the face whole and uncovered about 4 times a
second, text inside the platforms' safe zone) and saves a contact sheet next to the
video (`<video>.layout.png`, also on the video page) plus `<video>.qa.json`; any
failure marks the clip "needs review". A golden test set of 23 cases cut from real clips with
known correct layouts (`tests/golden/`, `pytest -m golden`) proves it, and a
deliberately broken render fails it. Since 2026-11-27 every streamer uses the
research layouts ([docs/LAYOUT_RESEARCH.md](docs/LAYOUT_RESEARCH.md)): gameplay
fills the screen with the facecam big on top ("stack"), and IRL parts follow the
main person full-screen, as the most-viewed clips do. The face is never cut. The plan behind this is
[docs/CLIP_MASTER_PLAN.md](docs/CLIP_MASTER_PLAN.md). Details:
[layouts](docs/stream-clips.md#layouts--the-whole-stream-is-never-cropped-2026-11-27).

Editing rules (ranking weights, framing, trimming, caption style, titles, QA) are
in the `ranking`, `framing`, `trimming`, `titles`, `qa` and `captions` sections of
`channels/twitch_clips.yaml` and the versioned profile `config/clip_ranking/v4.yaml`
(earlier versions v1-v3 are kept for rollback); see
[how moments are chosen and edited](docs/stream-clips.md#how-moments-are-chosen-and-edited-overhaul-2026-11-20).
The rules come from watching about 13,900 TikTok streamer clips and comparing each
account's breakouts with its own flops: [CLIP_PLAYBOOK.md](docs/CLIP_PLAYBOOK.md).

Add approved streamers in the dashboard or `channels/twitch_clips.yaml`. Public
Twitch clip/VOD discovery uses app credentials and never calls Get Clips Download.
The older explicit `find`/`run` commands retain their broadcaster/editor-only
download workflow; the supervisor no longer calls that finder. Kick uses
creator-supplied recordings or a completed-recording inbox; its published API has
no clip/VOD-download endpoint. Neither platform grants arbitrary footage access.

The approved streamers are listed in `channels/twitch_clips.yaml` (and in the
permission table in `CLAUDE.md`): **Kai Cenat, StableRonaldo, Adapt, Marlon, Lacy,
JasonTheWeen, DDG and DUB on Twitch, Adin Ross on Kick and IShowSpeed on YouTube**
(Silky is listed but switched off). Every entry needs a permission note and date;
a streamer without them, switched off, or marked `permission_revoked` is refused
everywhere (recording, rendering and posting). Their live streams are recorded by
the [rolling live recorder](docs/live-recording.md); recordings can also be
imported by hand from `recordings/<platform>/<username>/`. The owner approves
every clip before it can be posted (`automation.require_approval: true`), and
scheduled clip publishing is a dry run (`automation.publish_dry_run: true`).

```bash
python -m src.clips --channel twitch_clips connect TWITCH_USERNAME
python -m src.clips --channel twitch_clips record /path/session.mp4 \
  --streamer APPROVED_NAME --platform kick --i-own-this
python -m src.clips --channel twitch_clips cycle --dry-run   # no external requests/paid calls
python -m src.clips --channel twitch_clips cycle             # one persistent worker cycle
python -m src.clips --channel twitch_clips watch             # continuous checks until Ctrl-C
```

If scoring misses a known highlight, make an exact 15–60 second cut for free:

```bash
python -m src.clips --channel twitch_clips cut /path/authorized-session.mp4 \
  --streamer jasontheween --platform twitch --start 120 --end 155 \
  --title "A truthful title for this moment" --i-own-this
```

This uses local Whisper and the existing renderer, saves a draft for review, and
refuses overlapping/repeated moments. It never calls paid AI or uploads. Use
`--dry-run` to preview without reading/transcribing footage.

If API access is delayed, package actual video IDs from the review queue:

```bash
python -m src.clips --channel twitch_clips export 12 13 14 \
  --output output/today_uploads
```

The new folder contains checked MP4s, per-clip title/description/caption text,
source review notes, a manifest, and official Studio upload instructions. Existing
folders are never overwritten. Review drafts before publication. The exporter
rejects silent/invalid media, duplicate bytes, overlapping source moments, revoked
sources and active/uncertain/completed uploads to the requested destination.
Use `--platform tiktok` for a TikTok-only bundle after YouTube has received the
clips, or `--platform youtube` for the reverse. Exporting never marks a video
approved or uploaded; only platform confirmations and public URLs count.

The local pipeline fingerprints footage, caches Whisper word timings, ranks
multiple moments from speech/audio/frame-change signals, preserves context,
suppresses overlapping/similar clips, renders 1080×1920 H.264/AAC with highlighted
captions and attribution, and checks the export before review. The whole stream
picture is never cropped: `split` (webcam enlarged on top, the complete gameplay
below), `fit`/`full` (whole picture on a blurred copy), chosen per part of each clip
by free local webcam detection with per-streamer profiles (`streamers/<name>.yaml`,
`layout-preview` / `layout-approve` commands). After every render a layout check
compares output frames with the source and saves a contact sheet; any failure marks
the clip "needs review". Profanity is bleeped. Optional true-silence removal
remaps caption times. Optional cached Claude calls assess speech and generate
metadata; the default is free. Scores are estimates, not virality guarantees.
Corrupt files and unreadable inboxes are reported on the cycle's job page while
other recordings continue. Renamed duplicates do not use the per-cycle import
limit, and moving an inbox to another creator reports any attribution conflicts.

New channels default to review and publishing dry runs, and the configured clips
channel keeps both: every clip waits for the owner's approval and scheduled
publishing is a dry run ("Post now" on an approved clip is the only way one is
sent). The channel has its own YouTube and TikTok connections; YouTube uploads
use the `youtube.privacy` setting (public on this channel).
TikTok uses the authorized inbox/manual workflow: current Direct Post guidelines
restrict private upload utilities and cross-platform copying, so this app does not
promise unattended public TikTok posts. You can export every MP4 manually.

The supervisor reuses those same queues, checks stale workers, pauses heavy work
below the configured free-disk threshold and frees disk space as it goes: each
recorded piece is deleted once its clips are made (a short excerpt around every
clip is kept for re-cuts), a clip's files are deleted 24 hours after it was
posted everywhere or rejected, and old temporary render fragments are removed
while idle (`src/clips/retention.py`). Recordings imported by hand, and clips
waiting for review or approved, are never deleted. Official API
status polling records accepted uploads, TikTok inbox states and verified public
URLs separately; it never resends a file to resolve an uncertain outcome.
Runtime settings: `config/runtime.yaml`; health and rotating events:
`output/runtime/`. The marked live section of `AUTOMATION_STATUS.md` updates automatically.

For another Mac installation, the assistant can run
`python -m src.clips.service install`; `python -m src.clips.runtime --health`
checks the process and heartbeat. Installed login agents restart on process exit
and next login. No reboot test or always-on cloud operation is implied.
Docker Compose includes a separate `clips_runtime` service and healthcheck;
its build still needs validation on a Docker host. No paid resources were provisioned.

The older `find`, `make`, `run`, `upload`, `list` commands still work; `make`/`run`
use the older per-clip Claude picker and its configured API costs. Use `record` and
`cycle` for the newer path. Semantic gameplay recognition is not implemented (the
picker works from speech, sound, faces, chat and motion). Live Twitch chat activity is counted by the rolling
live recorder ([docs/live-recording.md](docs/live-recording.md)).

[Complete Mac/server setup, API research, configuration, recovery, demo and limitations](docs/stream-clips.md).

### Autopilot (Phase 10): learning the owner's taste

Goal: clips the owner accepts **90% of the time without edits**, so the pipeline can
run with little review ([docs/AUTOPILOT_PLAN.md](docs/AUTOPILOT_PLAN.md)).

- **Structured reviews.** Every decision on the review page is saved with its reject
  reasons (12 checkboxes, each mapped to the pipeline stage that causes it in
  `config/review_reasons.yaml`), a note, and the exact edits made in the app (trim,
  hook, layout, title, caption). The **Acceptance** page shows the acceptance rate
  per streamer, layout and week, and ranks the reasons.
- **The owner judge** (`src/clips/judge.py`): a cheap model reads each finished clip
  (transcript, scores, quality results and its layout contact sheet) plus
  `docs/TASTE_GUIDE.md` and ~10 real decisions, and predicts the approve
  probability (~0.5 cents per clip). Tested honestly on the newest 30% of
  decisions, which it never sees as examples.
- **Shadow mode → autopilot** (`src/clips/autopilot.py`, `autopilot:` in the channel
  YAML): in shadow the judge decides on every clip while the owner still reviews
  everything; "on" is refused in code until shadow mode reaches the bar (2 weeks,
  100 clips, 90% precision). Then: auto-approval with a 2-hour veto window, 10%
  spot checks, a kill switch back to shadow below 85%, and hard rules that can
  never be skipped (permission, credit, value added, quality gate, TikTok drafts-only).
- **Weekly learning job** (`src/clips/weekly.py`): proposes taste-guide updates
  (applied only with the owner's click), re-runs the held-back test, turns repeated
  edits into proposed rules and keeps the audience's views separate from acceptance.

```bash
python -m src.clips.reviews summary          # acceptance numbers (import old decisions with: import)
python -m src.clips.improve reasons          # top reject reasons with example clips (free)
python -m src.clips.improve replay           # today's editor on past decisions (~$0.50)
python -m src.clips.judge test               # the judge's honest held-back test (~0.3-0.5 cents per clip)
python -m src.clips.weekly                   # write this week's learning report now
```

### Safety, reliability and operations (added 2026-11-29)

Everything in this section runs on this computer for free (the one optional paid
part, an AI second opinion for hate speech, is off by default).

- **Content safety filter** (`src/clips/safety.py`, `safety:` in the channel YAML,
  word lists in `config/safety.yaml`). Runs on every finished clip before the
  autopilot judge: slurs and hateful phrases in everything that was said; emails,
  phone numbers, addresses, card numbers, IP addresses and private messages readable
  on screen (local text reading with OpenCV, `src/clips/screen_text.py`); music that
  plays for 5+ seconds (`safety.music_action`: `review`, `mute` or `skip`); and
  adult pictures (local classifier, `src/clips/nsfw.py`). A hit never deletes a
  clip: it stays in the review queue with the reason, and autopilot can neither
  approve nor discard it. A model file that is missing is reported as
  "not available", never hidden. Each check has its own on/off switch; on
  `twitch_clips` the owner switched the slur and adult-picture checks off on
  2026-11-29 (what a streamer says or shows on their own stream is fine to post),
  so personal information and music are the two checks that run there.
- **Frozen taste test** (`src/clips/taste_test.py`, `tests/taste/`). A locked set of
  the owner's past decisions; the judge is scored on it (agreement and precision)
  and the command exits with code 1 when agreement is lower than the last saved result.
- **Fast review page** (`/review`). One clip at a time, built for a phone: swipe
  right or tap to approve, swipe left for the reject reasons, one tap per reason,
  keyboard shortcuts on a desktop. It saves through the same function as the normal
  clip page, so every review rule holds.
- **Health page** (`/health`) and a banner on every page: supervisor heartbeat, disk,
  power, failed jobs, spending, backups, account tokens, stuck uploads, posting
  pauses, clip supply, streamer permissions, safety filter.
- **Retries with backoff** (`src/dashboard/retries.py`). Free, repeat-safe jobs
  (re-cutting a clip, finding clips, statistics) are retried automatically with a
  doubling wait; posting and paid jobs never are. Scheduled jobs that keep failing
  are tried less often.
- **Daily database backups** (`src/storage/backups.py`, newest 14 kept, each one
  verified) and **cleanup of old renders** (`src/clips/cleanup.py`: only files no
  record points to, moved to the Trash, never anything waiting for review).
- **Daily spending cap.** `jobs.daily_limit_usd` in `config/dashboard.yaml` now
  pauses every paid call (jobs, supervisor and command line) once reached.
- **Account health monitor** (`src/analytics/account_health.py`). Daily, official
  APIs only: removed posts, copyright rejections, restrictions and a sudden drop in
  reach pause that channel's posting until the owner resumes it on the Health page.
- **Permissions, supply and duplicates.** A streamer marked `permission_revoked` in
  the channel YAML is switched off everywhere (`src/clips/permissions.py` shows the
  tracker and edits the YAML without losing comments); the Health page warns when
  the pool of approved clips runs low (`src/clips/supply.py`); the same moment is
  never uploaded to a platform twice (`src/clips/duplicates.py`).
- **Post text check and posting times.** Title, caption, credit and hashtags are
  checked against each platform's limits (`src/clips/post_text.py`,
  `config/platform_rules.yaml`) before upload; the Analytics page suggests posting
  times from past posts (`src/analytics/posting_times.py`; suggestions only).

```bash
python -m src.clips.safety --channel twitch_clips --waiting      # safety-check every waiting draft
python -m src.clips.taste_test run                               # frozen taste test (free; --live asks the judge again)
python -m src.clips.permissions --channel twitch_clips           # the permission tracker
python -m src.clips.post_text --channel twitch_clips --waiting   # check every draft's post text
python -m src.analytics.posting_times --channel twitch_clips     # posting-time suggestions
python -m src.analytics.account_health                           # the daily account check, now
python -m src.storage.backups                                    # today's database backup, now
python -m src.clips.cleanup                                      # preview the cleanup (--apply to act)
```

**Settings added (every one is commented where it lives):**

| File | Section | What it controls |
|---|---|---|
| `channels/<name>.yaml` | `safety:` | which safety checks run, frame sampling, NSFW and music limits, `music_action` |
| `channels/<name>.yaml` | `supply:` | posts per day, the low-pool warning, duplicate limits |
| `channels/<name>.yaml` | `streamers: … permission_revoked*` | a streamer who took permission back |
| `channels/<name>.yaml` | `models.clip_safety` | the optional hate-speech second opinion's model |
| `config/safety.yaml` | — | slurs, hateful phrases, casual words, private-message markers |
| `config/platform_rules.yaml` | — | each platform's text limits |
| `config/runtime.yaml` | `retries:` `backups:` `cleanup:` `health:` `account_health:` | the reliability features |
| `config/review_reasons.yaml` | `short:` per reason | the fast review page's button labels |

---

## Dashboard

```bash
python -m src.dashboard.set_password   # first time only: create your login
python -m src.dashboard.app
# Open http://localhost:8000 and log in
```

Features: an overview with channel totals and history charts, per-channel account
connections, daily statistics, a private searchable video library with playback,
a review queue, stream-clip monitoring/automation, payouts and spending, and source-based video creation in background
jobs. The interface uses warm neutral colors and a restrained olive accent.

**Restart the dashboard after upgrading** and install the updated requirements.
Your existing login and videos remain intact. New tables are added automatically.

- Open **New video** to find stories or paste an article URL. Typing a topic (e.g.
  "NVIDIA") searches recent news across the web as well as the channel's feeds,
  using free services (GDELT, and NewsAPI when a key is set). Choose a script or
  an animated video; every result stays drafted until you review it.
- Browser jobs default to a free voice, show a conservative cost allowance, and
  support a free dry run. Default limits: **$2 per UTC day**, **one video being written or rendered at a
  time** (finding stories and collecting statistics can run alongside it).
- Open **Channels** to connect verified TikTok/Instagram accounts. New tokens are
  encrypted per channel. Live OAuth still needs your approved developer apps.
- Open **Money** to record payouts and expenses. New AI/voice estimates are tracked
  in the database; earlier untracked costs may require manual reconciliation.
- Open **Video library** to search, watch, and review files. MP4s without database
  records are flagged. Videos and thumbnails require login.

[Full control-center setup, spending rules, account requirements and architecture](docs/control-center.md).
No hosting was enabled. The only browser job that posts is **Post now** on an approved video.

**The dashboard is private by default.** A single check runs before every request, and
anything other than the login page and public static assets is refused unless the browser is
logged in — so a page added later is protected automatically.

| Protection | How |
|-----------|-----|
| Password stored safely | Hashed with bcrypt in the `users` table; never in a file or in git |
| Login sessions | Signed cookie (`SESSION_SECRET` in `.env`), `HttpOnly`, `SameSite=Lax`, optional `Secure` |
| Guessing limit | 5 wrong passwords lock that address out for 15 minutes (`config/dashboard.yaml`) |
| Forged requests | Every form carries a secret token; forms without it are refused |
| Injected HTML | Jinja2 templates escape all text from the database |
| Old sessions | Changing the password signs out every device |
| Network | Listens on `127.0.0.1` only unless `DASHBOARD_HOST` says otherwise |

The login rules are in `src/dashboard/auth.py`, with tests in `tests/test_dashboard_auth.py`.

---

## Project structure

```
shortsengine/
  channels/             # one YAML config per channel (news.yaml, twitch_clips.yaml)
  streamers/            # per-streamer layout profiles (webcam box, default layout, approved)
  config/               # shared settings: prices, dashboard limits, runtime (retries, backups, cleanup,
                        # health), review reasons, safety word lists, platform text rules
  src/
    sources/            # RSS, web news search and the official Twitch API
    generation/         # Claude script writing (llm.py, prompts.py, ranking.py, writer.py)
    video/              # voiceover (tts.py), captions, Pillow frames, FFmpeg render
      animation/        # animated video engine: storyboard, footage, scenes, renderer
    publishing/         # TikTok, Instagram, Facebook and YouTube clients, scheduler
    clips/              # clips channel: record, rank, edit, layout, quality gate, safety filter,
                        # judge/autopilot, taste test, permissions, supply, duplicates, cleanup
    storage/            # SQLite schema, all queries in one place, cost reports, daily backups
    analytics/          # metrics collector, feedback loop, account health monitor, posting times
    dashboard/          # FastAPI web app: login, pages, job queue + retries, health, fast review
    main.py             # command-line entry point
  assets/fonts/         # Montserrat font (open licence) used for on-screen text
  docs/                 # operating guides, the clip master plan and autopilot plan, research reports
  tests/                # 1,100+ offline pytest tests, golden layout set (tests/golden), taste test set (tests/taste)
  Dockerfile            # containerised build
  docker-compose.yml    # dashboard + pipeline services
  .github/workflows/    # GitHub Actions CI
```

---

## Multi-channel design

Every channel-specific detail (niche, tone, models, voice, sources, schedule) lives in a
YAML file. Adding another channel of an existing type (news, or `type: clips`) requires
only a new config file — no Python changes.

```yaml
# channels/news.yaml (excerpt)
name: "News Made Simple"
niche: "US politics and current events"
audience: "College students who don't follow the news closely"
models:
  ranking: "claude-haiku-4-5"   # cheap — just picks headlines
  writing: "claude-sonnet-4-6"  # stronger — final script
sources:
  - type: rss
    url: "https://feeds.npr.org/1001/rss.xml"
```

---

## Cost controls

| Guard | Location |
|-------|----------|
| Cheap model for ranking, stronger model only for words that get published (script, on-screen text) | `models:` in channel YAML |
| Storyboard saved next to the script — re-rendering a video is free | `<script>_storyboard.json` |
| Stock footage and icons downloaded once and reused | `cache/stock_video/`, `cache/icons/` |
| `max_tokens` and `effort` level on every API call | `llm:` in channel YAML |
| Max AI calls per run guard | `llm.max_calls_per_run` |
| Cached AI answers reused (never pay twice for the same input) | `cache/llm/` |
| Articles downloaded once, HTML stripped, trimmed | `cache/articles/` |
| Already-processed stories skipped | `src/storage/history.py` |
| Prompt caching for the system prompt | `src/generation/llm.py` |
| `--dry-run` mode: full pipeline, zero API spend | `src/main.py` |
| Per-run cost log | `output/cost_log.csv` |

---

## Roadmap

| Phase | Status | Description |
|-------|--------|-------------|
| 0 | ✅ Done | Project setup |
| 1 | ✅ Done | News script generator (Claude AI) |
| 2 | ✅ Done | Video production (TTS + Pillow + FFmpeg) |
| 3 | ✅ Done | SQLite database + human review queue |
| 4 | ✅ Done | Instagram + Facebook Reels, YouTube Shorts, TikTok drafts, "Post now" + schedule |
| 5 | ✅ Done | FastAPI dashboard |
| 6 | ✅ Done | Analytics + feedback loop |
| L | ✅ Running | Stream clips channel: live recorder → moments → clips → review queue (posting is a dry run until the owner turns it on) |
| 7 | ✅ Done | Dockerfile + GitHub Actions CI + portfolio polish (no server deployed yet) |
| Clips 0-9 | ✅ Done | Clip master plan: layouts that never cut the face, quality gate, golden test set ([plan](docs/CLIP_MASTER_PLAN.md)) |
| 10 | 🟡 Shadow mode | Autopilot: structured reviews, owner judge, shadow mode, weekly learning ([plan](docs/AUTOPILOT_PLAN.md)) |

---

## Running tests

```bash
pytest -v                       # 1,100+ fast offline tests (under a minute)
pytest -m golden                # golden layout tests: renders 23 cases from real clips (about 6 minutes)
python -m src.clips.taste_test run   # frozen taste test: fails if the judge agrees with the owner less than before
```

Tests cover the whole pipeline offline (database, captions, layouts, detection,
quality gate, publishing safeguards, dashboard). The golden tests need their
source videos, made once from saved footage with `python -m src.clips.golden sources`.
GitHub Actions runs the suite automatically on every push.

---

## Deploying to a server

See [docs/deploy.md](docs/deploy.md) for a step-by-step guide to deploying on a
$6/month DigitalOcean server with Docker, cron scheduling, and optional HTTPS.

```bash
docker compose up -d dashboard
docker compose run --rm pipeline --channel news
```

## Scheduler and spending safeguards

The scheduler reserves one video per channel and scheduled time slot in SQLite.
Repeated runs reuse that reservation and skip destinations that already succeeded.
Set `schedule.timezone` to a named zone such as `America/New_York`; daylight saving
changes and posting windows across midnight are handled automatically. Existing
`utc_offset_hours` settings still work when no named zone is supplied.

A video is marked `posted` only when every configured destination succeeds. For
TikTok this means uploaded to the inbox, not publicly posted. Instagram and Facebook
Reels are public as soon as they succeed. The Instagram Reel ID is saved as a
confirmed public post, so the daily collector gathers its statistics.

The same code runs for the dashboard's **Post now** button and for the schedule.
While the dashboard runs it checks schedules every 5 minutes
(`DASHBOARD_AUTO_PUBLISH=false` turns this off). A failure before Meta's final
publish step left nothing public, so its reservation is released and the next try
repeats only that platform.

Uploads with uncertain outcomes are not automatically repeated: check the platform
first. `publishing_deliveries` records `sending`, `uncertain`, or `succeeded`. After
confirming that an upload did not arrive, delete only its video/platform delivery row
using SQLite to allow a later scheduler run to retry. Interrupted `sending` rows need
the same check. Successful destinations must be kept to prevent duplicate uploads.
A dry run prints the slot without reserving it or uploading anything:

```bash
python -m src.publishing.scheduler --dry-run
```

Analytics totals use the latest cumulative snapshot per video/platform, rather than
adding daily snapshots. Render AI spending is added to the video's database total
even if rendering fails. ElevenLabs voice spending is tracked as an estimate from the
number of characters sent (`video.elevenlabs_usd_per_1000_chars` in the channel YAML).

Run the offline regression tests with the virtual environment activated:

```bash
python -m pytest tests/test_review_fixes.py -q
python -m pytest -q
```

## How this project is built

I design and direct ShortsEngine and review every change. **Claude Code is the main
AI coding assistant**; **Codex is used occasionally** for smaller tasks. Both follow the
same rules in [`CLAUDE.md`](CLAUDE.md): `AGENTS.md`, the file Codex reads, simply points
there. Every change needs tests and plain-English documentation so I can explain any
part of the code.
