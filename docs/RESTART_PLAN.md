# ShortsEngine restart plan (2026-12-19)

Written by Claude Code for the owner, reviewed by GPT-6.3 Astra through Council.
**Historical plan.** The December reset was completed once. Do not rerun it.
Section 7b records the later decisions. The owner raised the queue limit to 40
on December 20. See [current decisions](DECISIONS.md) for operating rules.

**Review status:** 3 of 3 rounds used, last verdict REVISE (not approved). Astra: the fixes can
start after the owner's go; the reset must wait until its findings R51-R55 are handled. This
version answers them, but **Astra has not seen this version**. So before anything is deleted,
Astra inspects the finished reset tool and its test results (section 6).

## 0. Goal, rules and how success is checked

**Goal:** ShortsEngine working again, simpler, and reset to zero: no old videos, no old
statistics, the same code quality checks as before, and one new video per active channel
waiting in the review queue.

**Rules for every step (from the owner's brief and CLAUDE.md):**

- Never remove or weaken: the quality gate and layout check, the permission and credit
  checks, human approval before posting, `--dry-run`, cost logging and the spending limit,
  or a test for code that stays.
- Post nothing to any platform. Touch nothing already published on TikTok, Instagram or
  YouTube.
- No new paid service, account or API key without telling the owner the cost first.
- Beginner-friendly code, a docstring on every function, comments for the "why".
- One commit per step on branch `claude/restart-2026-12-19`. No push.

**Starting point (the safety net):** tag `before-restart-2026-12-19` (commit `db17388`)
holds all code and settings as they were. The database gets its own backup in Part B.

**Proof after every step** (all must hold before the next step starts):

| Check | Command | Expected |
|---|---|---|
| Fast tests | `pytest -q` | all pass (1,185 today, fewer after tests of removed code go) |
| Golden layouts (after any detection, layout or render change) | `pytest -m golden` on the commit in a separate worktree, with `tests/golden/sources` and `models` linked in; stop first if any source file is missing | 23 passed, 0 skipped |
| Dry runs | `python -m src.main --channel news --dry-run`; `python -m src.clips --channel twitch_clips cycle --dry-run`; `python -m src.publishing.scheduler --dry-run`; `python -m src.analytics.accounts --dry-run`; `python -m src.analytics.account_health --dry-run` | exit code 0, "nothing was charged" |
| Dashboard | every page opened with playwright-cli on a logged-in session | HTTP 200, no console errors, no server traceback |
| Working folder | `git status --short` | clean after the commit |

**Where the proof runs:** the dry runs are not free of side effects (the clip cycle creates
a job row, the news run writes a script file, the health check can record an event). So dry
runs and page checks use a throwaway copy of the project with its own database
(`DATABASE_PATH`) and its own `output/` and `cache/`, and the dashboard copy runs with
`DASHBOARD_AUTO_CLIPS`, `DASHBOARD_AUTO_PUBLISH` and `DASHBOARD_AUTO_COLLECT` all `false`.

## 1. Where things stand today (measured 2026-12-19)

**Working:** 1,185 fast tests pass; golden 23 of 23; all five dry runs exit 0; the dashboard
answers on port 8000; the two Mac login services (`com.shortsengine.clips`,
`com.shortsengine.dashboard`) are running; the YouTube and TikTok tokens work (TikTok and
YouTube renew themselves).

**Broken or wrong:**

| # | What | Evidence |
|---|---|---|
| B0 | **No Twitch streamer has been recorded since 2026-12-12** | Every Twitch live check fails with "HTTP 401 Invalid OAuth token" (`stream_status` table, all 8 Twitch streamers, still failing today). `src/clips/live_recorder.py:579` and `src/clips/monitor.py:38` call `twitch_get` with a token kept in memory and never ask for a new one when Twitch rejects it; `app_get` in the same file does. The service has run since 2026-12-08, so only a restart clears it. Kick and YouTube streamers were still recorded (last 2026-12-16 and 2026-12-18). |
| B1 | Instagram (news) token is rejected | Platform refused the profile request; last good sync 2026-11-17. Instagram tokens cannot renew themselves. |
| B2 | The webcam detector saved a bystander as ishowspeed's webcam | `streamers/ishowspeed.yaml` went from "no webcam" to a head-and-shoulders box measured on an in-car stream; the contact sheet of clip 36364 shows the box on a passenger. Same family as the DUB, Jason and Lacy regressions already in the code comments. |
| B3 | Nobody has reviewed since 2026-11-28, but the pipeline kept drafting | 252 drafts wait; 122 decisions on file, all 111 rejections have the reason "unknown", 0 recorded edits. About $6.18 of AI calls since 2026-12-05 ($9.89 all time). |
| B4 | **Workers overlap: a silent worker is declared dead while it is still working** | All 72 "interrupted" jobs since 2026-12-05 have a later "Complete" event (example: job 231f3ea5, interrupted, then Complete at 21:03 UTC). `recover_stale_jobs` (`src/dashboard/jobs.py:126`) frees the slot when the heartbeat is late, so a replacement can start, and spend, beside the first one. What makes the heartbeat late is not proven; the Mac sleeping is likely. |
| B5 | An unlogged paid call exists | `src/video/stock.py:419` calls Stability AI (about $0.03 an image) when `STABILITY_API_KEY` is set, and it is set. Neither file writes to the cost log. Only the classic news renderer reaches it. |
| B6 | A second, older auto-approve switch bypasses autopilot's hard rules | `src/clips/automation.py:160` approves a clip when `automation.require_approval` is false. The dashboard settings form sends `require_approval` and `publish_dry_run` as checkboxes that default to off (`src/dashboard/clip_routes.py:462`). |
| B7 | CLAUDE.md lost project facts when it was shortened | The permission table, the standing owner decisions, the "code rules learned the hard way" and the commands are now only in git history. Other docs still point at CLAUDE.md sections that no longer exist. |
| B8 | Four layout profiles are not approved | adapt, ddg, ishowspeed, notquitelikedub (`approved: false`), so most of their clips should be marked "needs review", but some slip through unmarked: clips without a webcam box skip that warning. |
| B9 | Local `main` is one commit behind GitHub; 13 old local branches remain | `origin/main` has #22 (live recording on). The snapshot commit contains the same change. |
| B10 | Small things | `graphify-out/` and `backups/` are not in `.gitignore`; the news dry run prints "Could not read the ranking answer" although nothing was asked; one test uses a Pillow call that is removed in 2027. |
| B14 | Rendering from the command line keeps the old approval | `src/main.py:510-525` renders an approved script and stores the new MP4 with the status still "approved", so the scheduler could post a video nobody watched. The dashboard path already clears the approval. |
| B15 | A low quality score is not shown to the reviewer and does not stop autopilot | `production.py` writes "QA score … is below …", but fast review and the autopilot hard rule only read warnings that start with "Needs review". The scheduler also accepts a clip with an empty quality record. |
| B16 | Some paid command-line tools are outside the $2 daily limit | `model_benchmark`, `judge`, `improve`, `weekly` and `taste_test` build an `LLMClient` without a `CostTracker`, and the limit is only checked for calls that belong to a dashboard job (`finance.py:361`). |
| B17 | Some commands ignore `--dry-run` | `layout-approve`, `layout-preview --redetect`, `tag-report`, `feedback --write` and `src.main --review` write anyway. |
| B18 | A failed re-cut leaves a mixed clip | The new moment is saved before rendering; if the render fails, the old MP4 stays in the review queue beside the new details. |
| B19 | A known clipper's credit is lost on imported clips | `discovery.py` stores the clipper, but the rows made from the recording do not copy it. 0 rows are affected today. |
| B20 | Revoking a permission ignores the platform | `permissions.streamer_block` matches the username only. No name is listed twice today, so nothing is wrong yet. |
| B21 | **An unfinished recording can be deleted** | `finalize_session` (`src/clips/live_recorder.py:1205-1229`): when the disk is nearly full it stops with "waiting for free disk space", then still deletes the ended recording's folder. A part that failed to import is deleted too. |
| B22 | One TikTok post is linked to the wrong video | The post TikTok confirmed for video 122 is stored under video 124, so 124 has the statistics and 122 has none. Guessing by caption won over the confirmed ID. |
| B23 | Clips that failed the quality check can be approved | Video 331 waits in the queue with both checks failed; the Review queue list has a one-click Approve that shows no warnings. |
| B11 | The working folder can never be clean while the supervisor runs | `src/clips/runtime.py` `write_status` rewrites the "Live supervisor status" block of the tracked file `AUTOMATION_STATUS.md` every few minutes. |
| B12 | `AGENTS.md` (the file Codex reads) describes a CLAUDE.md that no longer exists | It says CLAUDE.md holds the roadmap, "How to write code" and "Current phase". The roadmap is now in `README.md` and `docs/PROJECT_HISTORY.md`. |
| B13 | The channel filter on the review list is ignored | `clips.html:18` links to `/videos?channel=…`, but `videos_page` (`src/dashboard/app.py:528`) only accepts `status`. |

*(Dashboard findings from the click-through are in section 2, F9.)*

**Where each plan really stands:**

| Plan | On paper | In reality |
|---|---|---|
| CLAUDE.md roadmap (news phases 1-7, M and A video engines, control center C.0-C.5) | Built | Built. C.6 (hosting) is still the owner's choice; nothing is deployed. The news channel has 0 videos in the database and a dead Instagram token, so it has not run for real since November. |
| Clip master plan, phases 0-9 | All done (STATUS 2026-11-27) | Code and golden set hold (23 of 23 today). Phase 3 is half-true: 4 of 10 profiles are unapproved. Phase 9 has too little data: 7 posted videos, 11 posts. |
| Autopilot 10.1 Measure | Done | The tool exists, the data does not: 0 decisions with a reason. |
| Autopilot 10.2 Fix top causes | Tooling done | Cannot start without reasons. |
| Autopilot 10.3 Judge | Done | 465 judge results, but its precision table rests on 37 old decisions without reasons. |
| Autopilot 10.4 Shadow mode | Running since 2026-11-28 | 292 shadow actions, 1 owner decision in that time. The bar (2 weeks, 100 reviewed clips, 90%) has not started to fill. "On" is also blocked by the credit-overlay rule. |
| Autopilot 10.5 Weekly job | Done | Runs every Sunday night; last report is for the week of 2026-12-07. |

## 2. Part A — Fixes

Each fix ends with the proof table from section 0.

**F0. Twitch live check renews a rejected token (B0).** The two live checks get the same
"on 401, ask for a new token once and try again" step that `app_get` already has, through
one shared helper in `src/sources/twitch.py`. Test with a fake Twitch that answers 401 once
and then 200, and one that answers 401 twice (the error must still be reported, with no
endless loop). Restarting the clips service clears today's fault; the code change stops it
coming back.

**F1. ishowspeed's false webcam box (B2).** *(Changed after review round 1.)* The first idea,
"never use a frameless box without approval", is dropped: golden cases `jason_corner_cutout`
and `jason_stack` require a fresh frameless webcam to give the split layout. Instead:

- `streamers/ishowspeed.yaml`: remove the box and set both `default_layout: fit`
  and `camera_only_style: fit` (the whole picture, nothing cropped; with only the first one the
  planner may still crop around a person). The detector already skips profiles that are not `split`, the
  same guard that fixed DUB. The owner can pick another layout later.
- `layout-preview` (with or without `--redetect`; today a plain preview of a profile without a
  box also detects and saves one) stops replacing the saved profile. It draws the picture and
  stores the new box as `proposed_facecam` with a short code printed on the picture. A new
  `layout-approve --proposed <code>` makes exactly that box active, keeps the other approved
  boxes, and refuses if the proposal has changed since.
- Tests: the in-car case with the new profile keeps the whole picture; a genuine cut-out
  still gives the split; a preview changes no approved box. Run golden.

**F2. Remove the older auto-approve branch (B6), if the owner agrees (decision D6).**
Delete the `require_approval` branch in `automation.py` and the checkbox, keep
`require_approval: true` as a fixed fact, and keep `publish_dry_run` but make the form
default safe (an unticked box must not switch real publishing on by accident: read the
current value and change it only through an explicit choice). Autopilot stays the only
path to an approval without the owner. This strengthens human approval.

**F3. Paid calls outside the limit (B5, B16).** The five command-line tools get a
`CostTracker`, and `CostTracker.reserve` checks the daily limit for every call, with or
without a job. The benchmark counts the scout's cost too. Tests: a call over the limit is
refused without a job; a model with no price is refused; a dry run reserves nothing; a call
that times out keeps its reserved cost. The Stability call is removed together with the classic news renderer
(cleanup C2). If the owner keeps that renderer, give the call a price in
`config/pricing.yaml` and the same reservation, and test that a dry run never reaches it.

**F4. One worker at a time (B4).** Before a late job is marked interrupted, check whether
its process is still alive (the worker saves its process ID and start time when it begins).
Alive: keep the job and its slot. Gone: mark it interrupted as today; it is still never
restarted automatically. A job that finishes after being marked interrupted records "finished
late" instead of a plain "Complete". Tests: late heartbeat with a live process, dead process,
a process ID reused by another program, and no second worker while the first one lives.
The automatic retry (`src/dashboard/retries.py`) also restarts interrupted jobs: it keeps doing
so for collecting statistics and finding clips, but no longer for re-cuts, which could bring
back a clip the owner has already decided on.

**F4b. Approval and review safety.**

- **B14:** a real command-line render becomes the same tracked job the dashboard starts, so
  the approval is cleared, approving and posting are blocked while it runs, and the result is
  a draft. `--no-paid-visuals` and the voice are passed on to the job. The file is written under a temporary name and swapped in when complete.
- **B15, B23:** one shared function reads the saved quality record and answers "failed",
  "needs a look" or "clean". **Failed or missing: nobody can approve it**, only re-cut or
  reject. **Needs a look:** the owner can approve on a page that shows the warnings; the
  one-click Approve in the list becomes a link to that page. **Clean:** as today. Every clip
  gets a review version number that goes up when the file, the checks, the warnings or the post
  text change; the approval form sends it and is refused if it is out of date. A clip from an
  unapproved profile always "needs a look", with or without a webcam box. The scheduler checks again before posting. Autopilot accepts "clean" only.
- **Saving a decision:** the status and the reason are saved in one database step, so a reason
  can no longer be lost while the approval stays.
- **B17:** each listed command stops before its first write when `--dry-run` is given;
  `--review --dry-run` is refused with a clear message.
- **B18:** before a re-cut changes anything, the clip gets a "render unfinished" mark. Only a
  complete, checked render removes it, so a crash leaves it in place. While marked it cannot be
  approved, exported or posted, and the tidy-up job keeps its source footage.
- **B19:** the clipper's name is copied to every clip made from an imported recording (found
  automatically or cut by time), also when the recording was imported before it was linked.
- **B20:** revoke, restore and the permission report use platform plus name; the command asks
  for the platform only when a name is listed twice. The command and the dashboard take turns
  when they change the channel file, so neither overwrites the other's change.
- **One maker per clip:** a clip is claimed in one database step before it is rendered, so a
  hand-made cut and the automatic run can never write the same file.

**F4c. Never delete unfinished recordings (B21).** The folder of an ended recording is deleted
only when every part was imported or deliberately dropped. Waiting or failed parts stay and are
tried again. "Could not measure the length" no longer counts as "too short", so an unreadable
part is kept. Tests: full disk, failed import, unreadable part, a last part missing from the list.

**F4d. Confirmed TikTok IDs win (B22).** A confirmed post ID replaces a guessed one, a
clash is reported, and statistics collected under the wrong ID are not counted. Tests in both
orders. The old wrong row goes with the reset.

**F5. Put the lost project facts back in one place (B7).** New file `docs/DECISIONS.md`
with three short lists copied from the last long CLAUDE.md: standing owner decisions, code
rules learned the hard way, and the streamer permission table. CLAUDE.md gets one pointer
line. Commands go to the README. Fix the doc lines that point at CLAUDE.md sections that no
longer exist, and rewrite `AGENTS.md` (B12) so it points at the files that hold those
sections today.

**F5b. Stop the supervisor from editing a tracked file (B11).** `write_status` writes its
live block to `output/runtime/status.md` (git-ignored) instead of `AUTOMATION_STATUS.md`;
the two tests that read the block follow it. The file is created on the first write (today
the function returns early when it is missing), and the old live block is removed from
`AUTOMATION_STATUS.md` once. Its audit text stays.

**F5c. Review list honours the channel filter (B13).** `videos_page` accepts `channel` and
passes it to `get_videos_by_status`, which already takes it, and the page's own links and
redirects keep it. One test.

**F6. Housekeeping (B9, B10).** Fast-forward local `main` to `origin/main`; delete local
`claude/*` branches whose pull requests are merged (checked with `gh pr list --state
merged`), keep any that are not. Add `graphify-out/` and `backups/` to `.gitignore` and `.dockerignore`. Reword
the news dry-run line. Replace the deprecated Pillow call in the test.

**F7. Owner-only (cannot be done by Claude):** reconnect Instagram on the news channel page
(B1); approve or reject the four layout profiles once new footage exists (B8); update
`current_topics` in `channels/twitch_clips.yaml` (the "GTA 6" entry expires 2026-12-20).

**F8. Model check (no change now).** `claude-haiku-4-5` (clip editor, judge, news ranking)
is past its "not retired sooner than" date (2026-10-15) and `claude-sonnet-4-6` (news
scripts) reaches its own on 2027-02-17. Both are still active today. When a retirement is
announced, pick the replacement with `python -m src.clips.model_benchmark`, as the owner's
rule says. Not part of this job.

**F9. Dashboard faults** (from the click-through of every page on a throwaway copy:
all pages load, nothing returns a 500, no POST button was pressed; screenshots are in the
audit folder named in the summary).

| # | Fault | Fix | Size |
|---|---|---|---|
| F9a | Fast review on a phone: after a decision the next clip plays off-screen | `showClip()` in `static/review.js` scrolls to the top | 1 line |
| F9b | Fast review on a phone: Approve and the reject reasons are below the fold when a clip has warnings (142 of 252 clips) | Size the video by screen height, fold repeated warnings into one line, keep Approve / Reject in a bar at the bottom | CSS and a little JS |
| F9c | `/review` takes 8 seconds to open | Index on `clips(video_id)` (today a scan of 41,241 rows, 252 times) and work out each clip's moment range once instead of 132,311 times in `same_moment_groups` | small, with a test that the groups are unchanged |
| F9d | `/clips/twitch_clips/sources` takes 23-30 seconds | Index on `clips(recording_id)`. Mostly cured by the reset (the 40,860 listings go) and by D11 | 1 line |
| F9e | A missing video or job shows raw JSON (`{"detail":"Video not found"}`) | Styled error page for browser page requests only; JSON requests (fast review, job status) keep their JSON errors and codes | small |
| F9f | Fast review is not in the navigation; "Review queue" opens the slow text list | Add a "Fast review" nav item and keep "Review queue", because fast review shows clips only and would hide news drafts | 1 line |
| F9g | The Acceptance headline says "100%" from one decision | Show "too few decisions yet" under 20 and the all-time figure beside it | small |
| F9h | Analytics prints "1264.0x the channel's usual" | Show "not enough posts to compare" when the usual is under a floor | small |
| F9i | Warning boxes repeat the same line six times ("could not read the frames") | Merge identical lines into one with a count. The check itself is unchanged | small |

**Dashboard items that are the owner's choice** (they change how pages look or what a
status means; recommended, but not done without a yes, decision D12):

- **A rejected clip is stored and shown as "failed"** (`reject_video` sets
  `status = 'failed'`), so a rejection and a real render error look the same. A separate
  "rejected" status touches every place that reads the status, so it needs its own careful
  pass and tests.
- **Three alert banners above every page** fill a phone's first screen. Replace with one
  line that links to Health.
- **Unbounded pages:** the money ledger (844 rows on one page), the clips page and the
  Activity page (shows only the last 20 routine jobs and hides failures). Page them and
  put failed and interrupted jobs first.
- **"New video"** is a nav item and a primary button on four pages, but only works for the
  news channel, which has made 0 videos.

## 3. Part B — Reset to zero

*(Rewritten after review round 1.)*

**Order:** pause → wait until nothing is running → back up → switch autopilot off → move
files aside → delete database rows → check the empty app → delete the moved files.

**B.0 Before any of this:** Astra has inspected the finished reset tool, and its tests pass.

**B.1 Stop everything that can write.** Stopping the two Mac services is not enough: render
workers and live recordings run as separate processes and carry on. So:

1. The clips service was already paused at the start of the job (section 6).
2. Let running jobs and recordings finish (a recording is asked to stop through its normal
   stop path, never killed) and wait until every ended recording has been imported. This needs
   F4c in place.
3. Wait until no statistics collection or account renewal is running, then `launchctl bootout`
   and `launchctl disable` both services. Both are set to start at login, so without "disable" a
   restart of the Mac could bring them back in the middle of the reset.
4. Go on only when no process of this project is left (any `python -m src.…` from this
   folder, not only the services), no job is queued or running, and the live recording folder holds
   no media files. Otherwise stop and report. The owner is asked not to run commands during the reset.

**B.2 Back up.** The reset tool asks the app for its database path (`DATABASE_PATH` counts),
refuses if that is not this project's own database, copies it to
`backups/before-restart-2026-12-19.db`, and refuses to overwrite an existing backup. Proof: `PRAGMA integrity_check` is "ok" and every table's row count matches. The 15
golden source clips (272 MB, git-ignored, only on this Mac) are copied to
`backups/golden_sources/` with checksums. The backup contains the encrypted account tokens,
so the folder is git-ignored and readable by the owner only.

**B.3 Autopilot off:** `mode: "off"` in `channels/twitch_clips.yaml`, **with the quotes**
(without them YAML reads `off` as false and the app refuses to start). The news channel has
no autopilot section, which already means off.

**B.4 Delete these files** (sizes measured today):

| What | Files | Size |
|---|---|---|
| `output/videos/` — finished clips | 260 MP4 | 11.1 GB |
| `output/videos/` — contact sheets | 252 PNG | 1.0 GB |
| `output/videos/` — transcript, bleep, decision and QA files, render logs | about 1,030 | small |
| `output/golden/` — contact sheets from golden runs (made again by `pytest -m golden`) | 48 | 498 MB |
| `output/backups/`, `output/layout_previews/`, `output/twitch_clips/` (per-clip notes), `output/clip_decisions/`, `output/autopilot/` (weekly reports), `output/reports/`, `output/news/`, `output/cost_log.csv`, `output/runtime/` logs | about 430 | 165 MB |
| `cache/clips/excerpts/` — the source cuts each clip was made from | 313 | 24 GB |
| `cache/backups/` — 14 daily database copies, one older copy, research raw data | — | 2.0 GB |
| `cache/clips/recordings/`, `transcripts/`, `evidence/`, `cache/llm/`, `cache/dashboard/` | — | about 500 MB |
| `cache/*.jsonl` and `*.json` — TikTok and YouTube research raw data | 14 | about 200 MB |
| `cache/news/processed.json` (hides 6 old stories from the news channel) and the rest of `cache/` (`stock`, `stock_video`, `icons`, `articles`) | — | small |
| **Total** | about 5,250 files | **about 39 GB** |

Empty folders the services need (`output/runtime/`) are created again. Counts move while
the app runs; the dry run just before the reset gives the final ones. The raw research files
in `docs/research/` are docs and stay.

**Gone for good:** the database backup holds file paths, not video. Four recordings were
imported by hand (jasontheween 2, stableronaldo 2; 408 MB) and their original files no
longer exist, so the cached copies are the last ones this plan knows of (decision D13).

**B.5 Delete every row in these database tables** (counts today):

| Table | Rows | Table | Rows |
|---|---|---|---|
| clips (40,860 are Twitch clip listings never used) | 41,241 | job_events | 20,400 |
| jobs | 10,201 | cost_events | 841 |
| judge_results | 465 | videos | 374 |
| live_chunks | 323 | recordings | 322 |
| metrics | 318 | autopilot_actions | 292 |
| source_stories | 142 | **review_decisions** | **122** |
| live_sessions | 72 | account_snapshots | 68 |
| publishing_deliveries | 14 | publishing_checks | 14 |
| platform_posts | 11 | stream_status | 11 |
| clip_publish_limits | 7 | autopilot_reports | 4 |
| money_entries | 4 | review_edits, autopilot_state, account_health_events, publishing_slots, posting_pauses, collection_locks, login_attempts, oauth_states | 0 |

**How rows are deleted:** in one transaction, children first (`publishing_deliveries` and
`publishing_checks` block deleting `videos`), then `PRAGMA foreign_key_check`, then commit,
then `VACUUM` (shrinks the 176 MB file).

**One row is added, so the spending limit keeps working:** the $2 daily limit adds up AI
calls, hand-entered expenses and old video costs. The reset writes today's total (UTC) as a
single "carried over from before the reset" cost row, and checks that the app's own
"spent today" figure is the same before and after. It stops counting the next day.

**The reset refuses to run** while a posting pause is active or an upload is unfinished
(today: none). `accounts` keeps its tokens, but the last-sync
times are cleared so statistics are collected again.

**Review decisions wiped: 122** (9 approved, 2 approved with edits, 111 rejected). None has
a reason or a note and there are no recorded edits, so the judge loses its examples but no
written taste. `docs/TASTE_GUIDE.md`, which was written from them, stays.

**B.6 Keep:** all code, tests and docs; `.env`; `channels/*.yaml`, `streamers/*.yaml` and
`config/` (with permission notes); database tables `accounts` (3 connected accounts and
their encrypted tokens), `users` (1 login), `clip_automation` (the Start/Stop choice) and
`twitch_logins`; `tests/golden/sources/` (15 clips used by the 23 golden tests, 272 MB); `docs/TASTE_GUIDE.md`;
`models/` (566 MB of downloaded AI models).

**B.7 On a server:** nothing is deployed (README phase 7: "no server deployed yet"), so
there is no second copy to clean. This rests on the docs; no server could be checked.

**How the delete is done:** one small module, `src/storage/reset.py`.

- `--dry-run` prints the counts and changes nothing. It is run first and shown to the owner's
  approved list.
- `--apply` needs the verified backup, checks again that nothing is running, takes the
  database's exclusive lock, and compares files and rows with the dry run just made. Any
  difference: stop.
- Tables and folders are written out by name. Anything not on the list is left alone. A
  folder that is a link, lies outside the project or contains the database is refused.
- Files are first **moved** to `_to_delete/restart-2026-12-19/` (same disk, so instant; already
  ignored by git and Docker; readable by the owner only). A list in `backups/` records
  each move before it is made.
- `--undo` puts everything back: the files from that list and the database from the backup. It
  works at any point until the last step, also after the rows were deleted, and stops if the
  account tokens were renewed since the backup.
- `--purge` is the separate last step, run only after the empty app has passed every check. It
  deletes only what is on the list, can be repeated if interrupted, and cannot be undone.
- Tests on a temporary database and folder: a full run, undo after a failure before and
  after the database commit, an interrupted purge, an existing backup, an unexpected new file,
  and a running job.

**Things the reset breaks that the brief does not mention** (each needs a yes or no):

1. **Voice profiles** (`cache/clips/voices/`, 8 files, 64 KB) let captions show only the
   streamer's words. They are learned from earlier clips. Recommendation: keep this one
   folder (decision D2).
2. **The frozen taste test** (`tests/taste/frozen_set.json`, in git) scores the judge on 37
   old decisions by video ID. After the reset those videos do not exist. Recommendation:
   remove the frozen set and its saved result in the same commit, keep the tool, and freeze
   a new set after 100 new decisions with reasons (decision D3).
3. **Golden sources cannot be cut again.** `python -m src.clips.golden sources` cuts them
   from `cache/clips/excerpts/`. The 15 existing clips stay and still run; B.2 makes a
   second copy, on the same Mac.
4. **The app forgets what it posted** (posts of 7 videos) and stops
   collecting their views. The posts themselves are not touched. Three TikTok uploads (videos 8,
   110 and 127) still show as "sent to your TikTok inbox", so they may be waiting there
   unpublished. Before the delete, a readable list is saved to
   `backups/posted_before_restart.json`, built from all three tables that hold post IDs: together
   they know 12 posts (7 YouTube, 5 TikTok), one more than `platform_posts`. Keeping the rows instead would mean keeping their
   videos, clips and recordings, so it is not offered (decision D4).
5. **Research and benchmark tools lose their input** (`moment_benchmark`,
   `model_benchmark`, the TikTok research tools). The model benchmark
   needs labelled TikTok data that C1's tools produced, so it is marked "unavailable until new
   labelled data exists" in the README.
6. **Webcam proposals point at deleted clips.** `proposed_facecam` / `proposed_from` in
   jasontheween, kaicenat and lacy, and `detected_from` paths to deleted files, are cleared in
   the same commit; approved boxes stay.
7. **`_to_delete/`** (1.2 GB, left by the 2026-12-01 cleanup) is not on the brief's list.
   Recommendation: delete it too (decision D5). Its present contents are listed by name; the
   folder itself is never deleted, because the moved files wait inside it.

**Done when:** the dashboard loads every page with zero videos and no errors, the dry run
of the reset reports 0 rows left in the deleted tables (except the one carried-over cost row),
and the proof table passes. Then `--purge`.

**B.8 Start again:** start the real dashboard service and check its pages (not only the
throwaway copy). The clips service starts, and its Start/Stop choice is put back, only as
decided in D1. `publish_dry_run` stays on throughout.

## 4. Part C — Cleanup (simplify without changing what the app does)

Source: two read-only audits (import graph, name-reachability scan, grep across code,
config, docs and the service files, read-only database queries). Lines are estimates.

**Proposed for this job:**

| # | Remove | Lines | Risk | Why it is safe |
|---|---|---|---|---|
| C1 | Five research modules: `src/clips/research.py`, `layout_research.py`, `tiktok_research.py`, `tiktok_content_research.py`, `tiktok_watch_research.py`, and their tests | 3,255 + about 440 test | low | No importer anywhere in `src/`; each only has its own `__main__`. Their reports in `docs/` stay; their raw data in `cache/` goes in the reset. `tests/test_golden_tools.py` is shared: only the research tests leave it. |
| C2 | The classic (non-animated) news renderer: `frames.py`, `animated_frames.py`, `charts.py`, `stock.py`, `article_images.py`, `scene_planner.py`, `ai_image.py`, `captions.py`, `music.py`, `sound_effects.py`, the classic half of `render.py`, the `--visuals/--style/--music` flags, and their tests | 3,050 + about 600 test | medium | The dashboard always renders animated. Only `python -m src.main --render` without `--animated` reaches it. **Changes one command-line behaviour, so it needs the owner's yes (D7).** Also removes the unlogged Stability call and the `matplotlib` dependency. `--no-paid-visuals` stays (the animated renderer uses it to skip downloads), and the shared `_get_audio_duration` and the animation tests are kept. |
| C3 | The old Twitch clip download path (`twitch_login.py`, the download half of `finder.py` and `src/sources/twitch.py`, `maker.make_videos`, the `connect/find/make/run` commands) | about 720 + tests | medium | `twitch_logins` has 0 rows, no clip was ever made this way, all 381 rendered clips came from recordings. `file_fingerprint`, `clip_file_path` and `UPLOAD_EXTENSIONS` stay (live users). `make_videos` also handles hand-uploaded clips, so first prove with a test that the recording import covers that, or keep it. The "discovery never downloads" test is rewritten, not dropped. Help texts and dashboard messages that name the removed commands are corrected, and the wrong `/videos/{id}` link too. |
| C4 | Kokoro voice engine (`tts_kokoro.py` and its branches) | about 230 | low | Needs Python 3.13 or older; this project runs 3.15 and the package is not installed. |
| C5 | Six copies of "ask ffprobe for the duration" → one helper | about 85 | low | Only the ffprobe call is shared. Each caller keeps its own timeout, cache and error handling. `facecam.video_length` measures the picture, not the sound, and is left alone. |
| C6 | `facecam.add_approved_box` | 21 | low | The only unreferenced function the scan found. Its test also covers choosing between two approved boxes, so that half is kept with a hand-made profile. |

Tests that mix old and kept behaviour are edited case by case, never deleted whole:
`test_golden_tools.py`, `test_clip_overhaul.py`, `test_animation.py` (its ffmpeg check moves to
the animated renderer), `test_video.py`, `test_clips.py`, `test_layout_detection.py`. The frame
extraction in `stock_video.py` that only the classic renderer used goes with C2.

Estimated total: about 7,360 source lines (13% of the backend) and about 1,300 test lines.

**Config-only (owner's choice):** switch `discovery.enabled` off. The discovery job ran 133
times and stored 40,860 Twitch clip listings that only the dashboard Sources page reads
(used for 4 manual imports ever). The code stays.

**Looked at and deliberately NOT in this job:**

- **The old clip render branch and the old moment scoring** (`maker.render_and_save` lines
  406-487, most of `signals.py`, the `editing:` settings). The real channel never takes
  these paths, but `src/clips/demo.py` switches framing, trimming and ranking off, and about
  11 test files use it. So most integration tests exercise the path the channel does not
  use. Removing it means moving those tests onto the real path first. That is worth doing,
  but it is its own job with its own review.
- **Benchmark tools** (`model_benchmark.py`, `moment_benchmark.py`): kept, because the owner
  picks models by benchmark. They cannot run again until new recordings exist.
- **The safety checks the owner switched off** (`nsfw.py`, hate-speech check): about 210
  lines, kept until the owner says they will never come back.
- **macOS voice, Facebook publisher, loading channel YAML in one place, splitting the large
  files** (`facecam.py` 2,108 lines, `clip_layout.py` 1,570…): small gain or real golden-test
  risk. Splitting moves complexity around without removing any.
- **Three caption-grouping functions:** different rules and data shapes; one disappears
  with C2.

**Dashboard, settings, dependencies and documents** (second audit: all 59 routes, 25
templates, 5 macros, every YAML key and every `.env.example` name were traced):

The dashboard, the settings and `requirements.txt` are already tight. No template is
unrendered, no macro uncalled, no setting unread, no config file unloaded, and none of the
26 packages is unused (`matplotlib` goes only if C2 is approved).

| # | Change | Lines | Risk | Evidence |
|---|---|---|---|---|
| C7 | Remove `posting_destinations()` | 18 | low | `src/dashboard/app.py:546`, no reference in code, tests or templates. |
| C8 | One `clips_channels()` helper instead of five copies | about 40 | low | Same function in `review_routes.py:32` and `acceptance_routes.py:22`; same loop in `clip_routes.py:277`, `health.py:386`, `src/clips/runtime.py:211`. Only copies with the same result and error handling are merged. |
| C9 | Small leftovers: an unused template global, three inline copies of `new_submission_id()`, two unused CSS classes | about 25 | low | `app.py:94`, `app.py:888`, `clip_routes.py:47,316`, `.stack` and `.visually-hidden` in `style.css`. |
| C10 | Remove stale documents: `docs/OVERNIGHT_LOG.md`, `docs/OVERNIGHT_REPORT.md` (one night's session log), `docs/resume.md` (résumé bullets for the early news-only project), `PROMPTS.md` (the original prompt list) | 1,020 | low | Referenced only by each other, by `docs/PROJECT_HISTORY.md` and by three lines that name `PROMPTS.md` (`.env.example:20`, `src/publishing/tiktok.py:20,150`), which are reworded. |

**Owner's choice, not recommended for this job:**

- **Retire `/videos` in favour of `/review` and `/library?status=drafted`, and drop the
  `/channels` list page** (it repeats the cards on the home page). About 100 lines, but it
  changes pages the owner uses to review.
- **The Docker files** (`Dockerfile`, `docker-compose.yml`, `.dockerignore`,
  `docs/deploy.md`, 374 lines). Nothing is deployed and the Compose file would not run the
  clips pipeline as written (it does not mount `streamers/`). It is a portfolio piece.
- **The legacy `.env` token path** (`publishing.use_legacy_env_tokens`, off in both
  channels, about 25 lines and three `.env.example` names). Publishing credentials: leave
  unless the owner asks.
- **Channel YAML that repeats code defaults** (113 of 173 values in `twitch_clips.yaml`).
  The lines carry the owner-facing comments; trimming them hides settings.
- **Moving `render_page` out of `app.py`** to end 43 function-local imports. Readability
  only, wide diff.

**Kept on purpose:** `POST /video/{id}/reject` (nothing posts to it, but it is part of the
review step); `docs/index.html`, `docs/privacy.html`, `docs/tiktok-callback.html` (the
pages behind TikTok sign-in); `PRIVACY.md`, `TERMS.md`; `config/clip_ranking/v1-v3.yaml`
(loaded by tests; v3 is the documented rollback); the unused price rows in
`config/pricing.yaml` (the "no price, no paid call" guard reads that file).

**Never touched by cleanup:** `qa.py`, `layout_check.py`, `quality.check_export`,
`production.check_rendered_layout`, `animation/quality_gate.py`; every
`find_approved_streamer(...)` call (also where its result is unused), `permissions.py`,
`credit_for`; `src/review.py`, `approve_video`, autopilot's hard rules and veto window;
every `--dry-run`; `CostTracker`, `storage/finance.py`, `max_calls_per_run`;
`tests/conftest.py` and the fixture imports that look unused; `golden.py` and
`tests/golden/`; `demo.py`; `taste_test.py`, `improve.py`; `layout_preview.py`.

## 5. Part D — Improvements most likely to raise views or the acceptance rate

Evidence is thin and it is labelled. The two research runs returned little that is
specific to these channels; the strongest inputs are the owner's own numbers.

| # | Change | Why | Evidence | Effort | Cost |
|---|---|---|---|---|---|
| I1 | **A review-queue cap.** At most 20 drafts wait for review. One shared check ("how many more drafts may this channel make?", counting running jobs) is asked before recording, before analysis and before each draft, so a run that starts at 19 makes 1, not 5. Places are reserved in one database step, hand-made cuts count too, and moments already picked are made before new ones are looked for. Recordings in progress finish normally. The owner's Start/Stop choice is not changed, and the dashboard says why it is paused. | 252 drafts piled up in three weeks unreviewed, for about $6 of AI calls. The channel's own study found the first post of a moment usually wins (61 of 102 pairs), so a three-week-old draft is worth little. Reviewing 20 fresh clips with reasons is what the autopilot judge needs. | Own data (strong) | about a day, with tests | saves money |
| I2 | **On-screen streamer credit back on** (`credit.enabled: true`, 4 seconds, top-left). | It unblocks the autopilot hard rule "credit in the overlay", which today makes "on" impossible. Paid clipping briefs require the streamer's name on every clip, and Meta's content protection (Reels, 2026-11-17) lets a creator hide uploads without a credit. The owner switched it off on 2026-11-19, so this is the owner's call (D8). The hook text can be drawn over the credit in stacked layouts, so the credit's place is first added to the text placement and the layout check. | One live brief described in a video, trade press (weak to medium) | half a day plus a golden run | $0 |
| I3 | **Something of our own on every clip, on screen for the whole clip:** make the context line (`context_line: [whole]`) the default and keep rotating title styles. | Since 2026-10-01 YouTube Shorts lowers the reach of re-uploaded footage "without adding anything of your own"; template-style edits do not count and permission is not named as an exemption. YouTube is this channel's only public platform. The `value_added` gate already exists; this makes the added value visible. | Platform statement through trade press (medium) | 1-2 hours, config plus golden | $0 |
| I4 | **Test shorter, one-moment clips against today's up-to-90-second clips** as an A/B variant (target 30-60 s, end right after the punchline), using the existing variants setting. **Do this last:** today a variant is not remembered through rendering and QA, and extra seconds are allowed, so the chosen variant and its real length must be saved first. | The owner's 53-draft review found endings that drag (about 20) and dead starts (about 9). But the channel's own TikTok study found breakouts run longer, so the two disagree and it must be measured, not switched. | Own review (medium) against own study (medium) | about half a day | $0 |
| I5 | **News channel: statement hooks and the Instagram AI label.** Remove "a direct question to the viewer" from the hook types in `channels/news.yaml`; send `is_ai_generated` to Instagram when a video contains realistic AI-made pictures (not needed if C2 removes the only AI-picture maker). | A study of 1.2M brand posts found question-led hooks lower engagement on all seven networks. Instagram (2026-12-02) stops recommending unlabelled realistic AI content. Nothing in `src/publishing/` sends the label today. Only matters once Instagram is reconnected. | Measured study on brand accounts (medium); press coverage of Meta (medium) | 2 hours | $0 |

**Looked at, not proposed:** HyperFrames for clip captions (an estimated 2-5 times slower,
adds Node and headless Chrome, and the layout check would test a prediction instead of the
drawn pixels; its command-line tool does not even start here today because the plugin pins
a version that is not published). HyperFrames for news scenes is worth a 4-6 hour, $0 pilot
on one scene type later, when the news channel is active again. Also parked: weekly
Shorts-feed view tracking, same-day priority for big streams, a caption pop-in.

## 6. Order of work after "go"

0. Pause: switch the clips Start/Stop choice off (its present value, on, is noted) at a moment
   when nothing is being recorded, let running jobs finish, and stop the clips service. It stays
   stopped until D1 is settled, so nothing records or spends while the code changes. The
   dashboard is restarted after changes so it runs the new code.
1. Fixes, starting with F5b and F6 (so the working folder can be clean), then F0-F5 and F9, one commit each, proof table after each.
2. Build and test the reset tool; Astra inspects it. Then the reset (Part B), the proof table and the empty-dashboard check.
3. Cleanup C1-C10, one commit each, proof table and a
   playwright pass over every dashboard page after each.
4. The improvements the owner approved.
5. Astra inspects everything since the tag in a fresh session; its findings are fixed or
   answered.
6. Fresh-start test: one news video and one clip (the run is limited to one draft) through
   the real pipeline into the review queue. The allowance is shown before each run, and the
   real cost after it. For one animated news video the app reserves about $0.88 with the free
   voice or $1.56 with the ElevenLabs voice; the real charge should be lower. The free voice is
   used unless the owner says otherwise. The clip costs a few cents and needs an approved
   streamer to be live; if none is, that test is skipped and reported.

**Not in this job:** hosting (C.6), turning autopilot on, any posting, new paid services,
moving the integration tests onto the production render path.

**Must be done before autopilot is ever switched on** (found in review; harmless while it is
off): approving a clip and recording its veto window must be one database step, an automatic
decision must never undo an owner's rejection, and a failed hard rule must not write to the
database while the scheduler holds it. This goes into `docs/AUTOPILOT_PLAN.md` as a blocker.

**Also left for later:** storing a re-cut as one complete version (F4b makes an unfinished
re-cut safe, it does not bring the old one back).

## 7. Decisions only the owner can make

| # | Decision | Recommendation |
|---|---|---|
| D1 | After the reset, should the clips service record again by itself? | Yes, but only with the queue cap (I1). Until I1 is built, only for the fresh-start test. |
| D2 | Keep the 8 voice profiles (64 KB)? | Keep. |
| D3 | Remove the frozen taste set with the reset? | Yes; freeze a new one after 100 decisions with reasons. |
| D4 | Let the app forget its 12 recorded posts and 3 TikTok inbox uploads? | Yes, a list is saved first. Please look in the TikTok inbox for the three. |
| D5 | Delete `_to_delete/` (1.2 GB)? | Yes. |
| D6 | Remove the older auto-approve switch? | Yes. |
| D7 | Remove the classic news renderer (animated becomes the only mode)? | Yes. |
| D8 | Turn the on-screen credit back on? | Yes. |
| D9 | Is the news channel active? If yes, reconnect Instagram. | Owner's call; I5 and half of the fresh-start test depend on it. |
| D10 | `docs/TASTE_GUIDE.proposed.md` is a pending proposal written from the old decisions. Apply it, or discard it with the reset? | Discard; `docs/TASTE_GUIDE.md` stays as it is. |
| D12 | The four dashboard design changes listed under F9 (a real "rejected" status, one alert line, paged long lists, hide "New video" while news is dormant)? | Yes to the first three; the fourth follows D9. |
| D13 | Delete the four hand-imported recordings whose originals are gone (408 MB)? | Yes, unless you want to keep them; then they are copied to `backups/` first. |
| D11 | Switch Twitch clip-listing discovery off (`discovery.enabled: false`)? | Yes; it stored 40,860 rows nothing uses. |

## 7b. The owner's answers (2026-12-19, "go")

- D13: delete the four hand-imported recordings.
- D7: remove the classic news renderer, and more: **remove the whole news channel** (code,
  dashboard pages, settings, tests and dependencies that only news uses). ShortsEngine is a
  streamer-clips app from now on. This replaces C2, F3's Stability part, F8's news models, I5 and
  the news half of the fresh-start test. The old code stays available at the tag.
- D8: the on-screen credit stays off. Autopilot's hard rule asks for the streamer's credit in the
  post text instead. The credit itself stays required on every post. I2 is not done.
- D9: news is not active; Instagram does not need reconnecting.
- All other decisions: the recommendation in the table.

## 8. For the reviewer: audit the repository yourself

Do not only check this plan against itself. Read the repository at tag
`before-restart-2026-12-19` and tell us what the plan missed or got wrong. In particular:

1. **Anything broken that section 1 does not list**, with file and line.
2. **The reset:** a table, file or folder the reset deletes that live code needs to start or
   to pass its tests; a table that holds old content and is missing from B.5; anything in
   B.6 "keep" that still holds old content; whether `src/storage/reset.py` as described can
   lose data that the backup does not cover.
3. **The cleanup:** for C1-C10, a caller, a string reference (job kind, command name, YAML
   key, `python -m` path, launchd plist) or a test the audits missed. And dead code or
   duplicated logic the audits did not find.
4. **Protected checks:** any step in this plan that would weaken the quality gate, the
   permission or credit checks, human approval before posting, `--dry-run`, cost logging or
   a test for code that stays.
5. **F1 and F4:** are the new versions the smallest safe fixes?
6. **The improvements:** which of I1-I5 would you drop, and what would you add that is more
   likely to raise views or the owner's acceptance rate at no extra cost?

Mark each point as checked in the files or as a guess.
