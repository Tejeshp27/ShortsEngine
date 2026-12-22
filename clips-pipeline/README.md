# ShortsEngine

ShortsEngine records approved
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

Research behind these rules: [research/VIRAL_CONTENT_RESEARCH.md](../research/VIRAL_CONTENT_RESEARCH.md)
(130 real Shorts measured through the YouTube API). Operating guide:
[docs/stream-clips.md](docs/stream-clips.md). Current status and owner steps:
[AUTOMATION_STATUS.md](docs/archive/AUTOMATION_STATUS.md), [HUMAN_SETUP_GUIDE.md](docs/HUMAN_SETUP_GUIDE.md).
Twitch metadata discovery and manual imports: [docs/source-discovery.md](docs/source-discovery.md).
The supervisor runs under launchd on a Mac that stays awake, online and logged in.

The dashboard manages streamer permissions, review, connected accounts,
publishing, analytics and spending. The old article feeds, script writer,
voice generators and both news renderers have been retired.

## Setup

**Requirements:** Python 3.12+, FFmpeg (`brew install ffmpeg`), Anthropic API key.
The clips channel also needs whisper.cpp and Streamlink (`brew install whisper-cpp streamlink`).

```bash
# 1. Clone the repo
git clone https://github.com/Tejeshp27/ShortsEngine.git
cd ShortsEngine/clips-pipeline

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

## Drafts and feedback

[Owner decisions and permissions](docs/DECISIONS.md) cover the current clips-only setup.
The December reset is complete. Preserve the golden sources and the post archive.
Build a new taste test after 100 new decisions with reasons.

Review clips opens the newest draft. A failed or missing check or incomplete re-cut
blocks posting. Check warnings on the clip page and reload it after a change to the
file, checks, text, credit or destinations. Rejections have their own status.
A renderer reserves one place before making a draft. The context line stays visible
throughout the clip. Streamer and known clipper credit go in the post text.


The Clips page shows how many drafts are waiting. At 40 per channel, new
recordings and draft production pause. Existing recordings can finish. Review
drafts to get below the limit. Automation must also be enabled to resume.

Save a re-cut, title, hook or post caption in the dashboard. ShortsEngine keeps
the before and after values. Post the result to teach the editor. The next
AI selection uses examples from the streamer's latest 20 edited approvals.
Three overlapping timing edits are enough for a median timing suggestion.
Choosing a different segment is counted separately. These are prompt examples,
so the model can still miss a cut. Changes made in external apps are invisible.

## First run

Keep credentials in the ignored local `.env` file. Anthropic powers the clip
scout, editor and judge. Twitch credentials power live checks. Google and TikTok
credentials connect the upload accounts. Kick credentials are optional.
Existing installations can retire their news, voice, stock, music and image API
keys if unused elsewhere. Removing a key does not cancel a subscription.

```bash
python -m src.clips --channel twitch_clips cycle --dry-run
python -m src.main --channel twitch_clips --review
python -m src.main --report
```

The first command previews the pipeline without spending money. Review is
interactive and saves decisions. The report reads recorded costs.

## Streamer clips

The live status is written to `output/runtime/status.md`. Owner actions are in [HUMAN_SETUP_GUIDE.md](docs/HUMAN_SETUP_GUIDE.md).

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
pytest -m golden        # golden layout test set (real clips with known layouts)
```

The default layout stacks the webcam above gameplay and follows the main person
in camera-only shots. IShowSpeed uses the full frame for in-car footage. Preview
a changed webcam with layout-preview --redetect. Use the printed approval command
with its proposal code only after checking the preview. Every render saves layout
checks and a contact sheet. See [layout research](../research/LAYOUT_RESEARCH.md).

Editing rules (ranking weights, framing, trimming, caption style, titles, QA) are
in the `ranking`, `framing`, `trimming`, `titles`, `qa` and `captions` sections of
`channels/twitch_clips.yaml` and the versioned profile `config/clip_ranking/v4.yaml`
(earlier versions v1-v3 are kept for rollback); see
[how moments are chosen and edited](docs/stream-clips.md#how-moments-are-chosen-and-edited-overhaul-2026-11-20).
The rules come from watching about 13,900 TikTok streamer clips and comparing each
account's breakouts with its own flops: [CLIP_PLAYBOOK.md](docs/CLIP_PLAYBOOK.md).

Add approved streamers in the dashboard or `channels/twitch_clips.yaml`. Public
Twitch clip/VOD discovery uses app credentials and never calls Get Clips Download.
Listing discovery is off. Use approved recordings or supplied files with the
upload command. The cycle command processes those uploads.

The approved streamers are listed in `channels/twitch_clips.yaml`: **Kai Cenat, StableRonaldo, Adapt, Marlon, Lacy,
JasonTheWeen, DDG and DUB on Twitch, Adin Ross on Kick and IShowSpeed on YouTube**
(Silky is listed but switched off). Every entry needs a permission note and date;
a streamer without them, switched off, or marked `permission_revoked` is refused
everywhere (recording, rendering and posting). Their live streams are recorded by
the [rolling live recorder](docs/live-recording.md); recordings can also be
imported by hand from `recordings/<platform>/<username>/`. The owner approves
every clip before it can be posted (`automation.require_approval: true`), and
scheduled clip publishing is a dry run (`automation.publish_dry_run: true`).

```bash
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
publishing is a dry run. Manual Post actions send real uploads. The channel has its own YouTube and TikTok connections; YouTube uploads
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
`output/runtime/`. The live report is `output/runtime/status.md`.

For another Mac installation, the assistant can run
`python -m src.clips.service install`; `python -m src.clips.runtime --health`
checks the process and heartbeat. Installed login agents restart on process exit
and next login. No reboot test or always-on cloud operation is implied.
Docker Compose includes a separate `clips_runtime` service and healthcheck;
its build still needs validation on a Docker host. No paid resources were provisioned.

Use record for full recordings and upload for short clips. Semantic gameplay recognition is not implemented (the
picker works from speech, sound, faces, chat and motion). Live Twitch chat activity is counted by the rolling
live recorder ([docs/live-recording.md](docs/live-recording.md)).

[Complete Mac/server setup, API research, configuration, recovery, demo and limitations](docs/stream-clips.md).

### Names, pronouns and captions (added 2026-12-20)

- **Names list** (`people:` in `channels/twitch_clips.yaml`, code in `src/clips/names.py`).
  Each person has the right spelling and the ways speech recognition mishears it
  (`heard_as`; `heard_as_capitalized` for mishearings that are also ordinary words,
  like "Clicks" for Clix). Misheard names are fixed in the transcript the editor model
  reads, in titles and captions, and in the words on screen. Entries marked
  `confirmed: false` are guesses for the owner to check.
- **Group streams.** When other approved streamers are named in a recording, the editor
  is told it is probably a group stream and must not credit everything to the stream's
  owner. The clip page shows a "Group stream" notice so you check who the texts credit:
  the transcript cannot tell voices apart.
- **Pronouns** (`pronouns: "he"` on a streamer). Titles and captions may then say he/his
  for that streamer; without it a pronoun the clip never says still counts as a guess.
- **Captions.** When the editor's caption sentence fails the fact checks, its one-line
  summary is tried before the title is reused.
- **Re-title waiting drafts:** `python -m src.clips.retitle --channel twitch_clips --dry-run`,
  then without `--dry-run` (about 0.7 cent a draft, at most `llm.max_calls_per_run` per run).
  Drafts whose title, caption or on-screen text you edited are skipped, the current title
  competes with the new ideas, and the replaced texts are kept in the decision log. The
  words on screen are not changed; the command prints a suggestion for a re-cut.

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
- **Review clips** (`/review`). Opens the newest waiting clip on the full clip page
  (re-cut, title, caption, checks). After Post or Reject the next waiting clip opens;
  clips a re-cut or a post is still working on are skipped. The review queue list
  (`/videos`) is for looking at the queue.
- **Health page** (`/health`) and a banner on every page: supervisor heartbeat, disk,
  power, failed jobs, spending, backups, account tokens, stuck uploads, posting
  pauses, clip supply, streamer permissions, safety filter.
- **Retries with backoff** (`src/dashboard/retries.py`). Free, repeat-safe jobs
  (finding clips and collecting statistics) are retried automatically with a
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
| `config/review_reasons.yaml` | `short:` per reason | short reason labels (not shown since Review clips uses the full clip page) |

---

## Dashboard

```bash
python -m src.dashboard.set_password   # first time only: create your login
python -m src.dashboard.app
# Open http://localhost:8000 and log in
```

Features: an overview with channel totals and history charts, per-channel account
connections, daily statistics, a private searchable video library with playback,
a review queue, stream monitoring, payouts and spending.

- Open **Stream clips** to manage permissions, import recordings and check sources.
- Open **Review clips** to review one draft after another on the full clip page,
  with re-cuts, post text and the copyable credit comment. The re-cut times start
  at the finished clip's own start and end. A full-length context line
  stays visible. The streamer credit overlay stays off. Post text credits the
  approved streamer and any known clipper. TikTok inbox uploads contain video
  only. Paste the caption in the app and add a comment manually if desired.
- Open **Channels** to connect the clips channel's TikTok and YouTube accounts.
  The collector skips accounts whose channel has been removed.
- Open **Money** to check estimates and enter manual expenses. The default
  daily limit is $2 UTC. Clip processing and re-cutting share one worker slot.
- Open **Video library** to search, watch, and review files. MP4s without database
  records are flagged. Videos and thumbnails require login.

[Full control-center setup, spending rules, account requirements and architecture](docs/control-center.md).
No hosting was enabled. Only a confirmed manual Post or Post now action sends an upload from the dashboard.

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

- `src/clips/` handles approved sources, recording, selection, review and safety.
- `src/video/` handles audio, framing, captions, layout and encoding.
- `src/sources/` checks stream platforms. `src/generation/llm.py` meters model calls.
- `src/dashboard/` serves the private dashboard and runs background jobs.
- `src/storage/`, `src/publishing/` and `src/analytics/` manage persistence,
  approved uploads and account statistics.

## Running tests

```bash
pytest -v                       # fast offline tests
pytest -m golden                # golden layout tests: renders 23 cases from real clips (about 6 minutes)
```

Tests cover the whole pipeline offline (database, captions, layouts, detection,
quality gate, publishing safeguards, dashboard). The golden tests need their
15 preserved source videos in tests/golden/sources. Restore them from the local golden backup if missing.
GitHub Actions runs the suite automatically on every push.

---

## Deploying to a server

See [docs/deploy.md](docs/deploy.md) for a step-by-step guide to deploying on a
$6/month DigitalOcean server with Docker and optional HTTPS.

```bash
docker compose up -d dashboard
docker compose run --rm pipeline  # dry run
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

Analytics uses the latest cumulative snapshot per video and platform.
Each paid model call reserves its estimated cost before the request. If a
request times out, its reservation remains visible as an uncertain charge.

Run the offline regression tests with the virtual environment activated:

```bash
python -m pytest tests/test_review_fixes.py -q
python -m pytest -q
```

## How this project is built

I design and direct ShortsEngine and review every change. **Claude Code is the main
AI coding assistant**; **Codex is used occasionally** for smaller tasks. Both follow the
same rules in [`CLAUDE.md`](../CLAUDE.md): `AGENTS.md`, the file Codex reads, simply points
there. Every change needs tests and plain-English documentation so I can explain any
part of the code.

## Dashboard

Open the [local dashboard](http://127.0.0.1:8000). Overview shows how many clips
need a decision. Use Stream clips to manage recording, Review clips to go
through drafts one after another, and Review queue to see the whole queue. On a phone, use Menu to open the full
navigation. Insights groups analytics, acceptance and costs. Manage contains
channel accounts, activity and health.

Switch between **Clips** and **Animated** at the top of the menu. Animated shows each
short's video, script, progress and news sources. It only reads the files in the
folder set by `animated_shorts: folder` in `config/dashboard.yaml`.

The one-time offline reset in `src/storage/reset.py` is specific to the
December 2026 database. Its recovery journal, original SQLite snapshot and
post identifiers are private files under `backups/restart-v2/`. The snapshot
does not contain media. After purge, the old videos cannot be restored from it.


Overview shows the review queue, recording sessions and recent activity. Trends
live in Analytics. From a draft choose **Reject** with a reason or **Post** and
confirm the destinations. Uploads use the saved version of the clip. TikTok
delivery goes to your inbox, where you still publish it in TikTok. Acceptance
is saved after every selected destination succeeds. A blocked send stays in
review if nothing was delivered. For partial or uncertain uploads, check the
job and the clip's delivery history before retrying. Edited posts count toward
acceptance and are tracked separately for the no-edit rate.

Each auto-picked moment includes five seconds of extra source footage before and
after its suggested bounds when available. Trim the opening and ending in review.

The dashboard allows two heavy jobs at once so one manual re-cut can run while
the clip pipeline analyzes recordings. Each clip still has its own duplicate
render lock, and other heavy work remains limited by `max_in_progress`.
