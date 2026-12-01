# Overnight report (night of 2026-11-28 → 29)

Written by Claude Code while you slept. It is updated as the work goes; if it stops in the
middle of a task, `docs/OVERNIGHT_LOG.md` says where. Nothing was committed, pushed or
posted, and no setting that changes what gets posted was touched.

## Summary (5 lines)

1. **All nine tasks are done**, plus four caption and webcam fixes from the old "known, not fixed" list. 1140 tests pass (was 1006), the golden layout set passes 23 of 23 after the changes, and I spent $0 on AI.
2. **New and live now:** a content safety filter on every clip, a Health page with alerts, a fast phone-style review page (`/review`), daily database backups, automatic retries, an account health monitor that pauses posting on trouble, a permission tracker, a duplicate-moment check and a post-text check.
3. **It found real things tonight:** 8 of your 53 drafts are flagged for safety (2 real slur hits, 1 music, the rest look like false alarms), drafts 131 and 140 are the same moment, the news channel's Instagram connection is rejected, and only 4 approved clips are ready (0.8 days) while live recording is off.
4. **Two mistakes of mine, both caught and fixed with tests:** new housekeeping code reached the real project folders from a test run, and a new test leaked the real `.env` keys into the test run. Nothing of yours was lost and no money was spent; details are under "Bugs found and fixed".
5. **Nothing was committed, pushed or posted, and no posting setting was changed.** 11 questions need your answer below; the most useful next step for you is to open `/review` and go through the queue.

## Task 1 — Health check: DONE

**What I did.** Ran every offline test and the golden layout set, looked through the job
history, the clip errors and the recordings, and finished the re-renders of the flagged drafts.

- Offline tests: **1006 passed** at the start of the night (`pytest`), 0 failed.
- Golden layout set: **23 of 23 passed** (`pytest -m golden`, 2 h 41 min at background
  priority; finished 22:26). It is run again at the end of the night, after the new safety
  checks were added to the quality gate (see "Final checks").
- Jobs since 11-26: 773 clip-pipeline jobs succeeded, 5 failed and 3 were interrupted. All 8
  were from the evening of 11-27 while layout code was being changed (messages like
  `cannot import name 'plan_layout'`); none since. No job is stuck. All 106 recordings are
  complete, including the three that were waiting (104, 105, 106), which gave drafts 181-183.
- Re-renders of the 12 flagged drafts (made in a scratch folder, swapped in only when better;
  each old file is in `output/backups/rerender-2026-11-28-evening/<id>/`):

| Draft | Result | What I saw on the contact sheet |
|---|---|---|
| 134 (Lacy) | **swapped**, passes | Face whole in both layouts; the text that covered the face at 19-20 s is gone |
| 178 (DUB) | **swapped**, passes | Whole kitchen picture on a blurred background, all 163 face frames whole (was 35 cut) |
| 179 (DUB) | **swapped**, passes | Follow-crop on DUB in the red cap, 136 of 136 frames whole (was 41 cut) |
| 148 (StableRonaldo) | **swapped**, passes | Webcam panel on top with the face whole, game below, 172 of 172 frames whole |
| 172 (StableRonaldo) | **swapped**, passes | Same layout, 175 of 175 frames whole (was 1 cut) |
| 180, 177 | not swapped | The new render was WORSE (5 and 4 cut frames against 0 and 1) |
| 146, 144, 156, 138, 169 | not swapped | No better than the old one (same flagged frames) |
| 165 (Jason) | not swapped | Needs its own webcam box, which only you approve (see Questions) |

**How to test.** `pytest` (45 s) and `pytest -m golden` (long).

## Task 2 — Content safety filter: DONE (one honest limit on the NSFW check)

**What I built.** A filter that runs on every finished clip *before* the autopilot judge.
Any hit keeps the clip in your review queue with the reason written on it; autopilot may
neither approve nor discard such a clip, and no judge call is paid for it. Four checks:

| Check | How (all free, on this Mac) | A hit means |
|---|---|---|
| Hate speech | Word list in `config/safety.yaml` (same spelling-trick matching as the bleeper); optional cheap-model second opinion, built and tested with a fake model, **off** | a listed slur or phrase was said |
| Personal info on screen | OpenCV reads the text on a frame every 3 s (PP-OCRv3 models, Apache-2.0, 11 MB), then patterns for emails, phone numbers, street addresses, card numbers, IP addresses and "Direct Messages"-style markers | something private is readable |
| Music | The sound model the project already uses (CED-tiny); 5+ seconds of music in a row | music that may be copyrighted; `safety.music_action` = `review` (default), `mute` or `skip` |
| NSFW frames | Yahoo open_nsfw (BSD 2-Clause, commercial use allowed, 23 MB) through OpenCV | a frame scored high for adult content |

Each check answers `clear`, `hit`, `uncertain`, `not_available` or `off`. A missing model
file is reported as `not_available`, never hidden; a clip that was never checked counts as
blocked ("not checked" is never "safe").

**Files.** New: `src/clips/safety.py`, `src/clips/screen_text.py`, `src/clips/nsfw.py`,
`src/clips/local_models.py`, `config/safety.yaml`, `tests/test_safety.py` (36 tests).
Changed: `src/clips/settings.py` (`SafetySettings`), `channels/twitch_clips.yaml` (`safety:`
section, `models.clip_safety`), `src/clips/production.py` (`run_safety_filter`, runs before
the render), `src/clips/qa.py` (group "safety", no points, never rejects),
`src/clips/autopilot.py` (hard rule 8, `safety_block` before the judge),
`src/video/clip_audio.py` (silent mute spans), `src/clips/profanity.py` (`build_word_list`),
`src/dashboard/app.py` + `templates/clip_detail.html` (a "Safety checks" table on the clip page).

**How to test.**
```
pytest tests/test_safety.py -v
python -m src.clips.safety --channel twitch_clips --video 146     # one clip, about 10 s
python -m src.clips.safety --channel twitch_clips --waiting       # every unchecked draft
```

**Proof.**
- 36 tests, including deliberately bad inputs: a slur plain / stretched / with number swaps /
  inside a longer word / behind a bleep mask; a picture with an email and a phone number drawn
  on it, read by the real text models; ten seconds of music; a frame the classifier scores
  0.97; and look-alikes that must NOT trip it (raccoon, spices, viewer counts, version
  numbers, `127.0.0.1`).
- I ran it on all **53 waiting drafts** (free, about 20 minutes): **45 clear, 8 flagged**.
  The flags now show on those clips' pages under "Needs review".

| Draft | Flag | What I checked |
|---|---|---|
| 146, 150 | hate speech (hit) | Real: the word "retard" is said ("just a f***ing r*****", "the biggest f***ing r***** ever"). It is on the list; remove it from `config/safety.yaml` if you do not want it flagged |
| 137 | music, 15 s | Real music stretch according to the sound model |
| 134 | music 6 s + NSFW 0.73 | The shirtless photo Lacy reacts to; a fair "please look" |
| 156 | NSFW 0.95 | **False alarm.** I looked at the frame: a TikTok of two clothed men in an apartment |
| 176 | NSFW 0.86 | **False alarm.** A clothed woman in a pink-lit room |
| 145, 182 | NSFW 0.80, 0.83 | Not looked at frame by frame; likely the same kind of false alarm |

**Known limits.**
- The NSFW model flags skin tones and pink light. 6 of 53 drafts were flagged and the ones I
  looked at were harmless. It only sends a clip to you, so nothing is lost, but it will keep
  those clips away from autopilot. I could not test it on real adult pictures (I will not
  fetch any), so its ability to catch the real thing rests on the model's published record,
  not on my own test. See Questions.
- Music: the model hears THAT music plays, not WHICH music. It cannot tell a copyrighted song
  from a game's own soundtrack.
- Text reading works on the full-size stream picture; very small or stylised text can be missed.
- The casual word list (`nigga`) is only counted, not flagged, because these streamers use
  it constantly and it is already bleeped. See Questions.

## Task 3 — Frozen taste test: DONE (real data, not sample data)

**What I built.** A command that scores the judge against a *locked* set of your past
decisions and fails when agreement drops. There were enough real decisions, so the locked
set is real: your newest 37 (9 approved without edits). A clearly marked sample set also
exists for demos and for the tests.

**Files.** New: `src/clips/taste_test.py`, `tests/taste/frozen_set.json` (the locked set),
`tests/taste/last_result.json` (the baseline), `tests/taste/sample_set.json` (SAMPLE DATA,
every entry says so), `tests/test_taste_test.py` (10 tests).

**How to test.**
```
python -m src.clips.taste_test run            # free: uses the judge's saved test answers
python -m src.clips.taste_test run --sample   # demo on made-up data, no database needed
python -m src.clips.taste_test run --live     # asks the judge again: about 19 cents at most
pytest tests/test_taste_test.py -v
```
Exit code 0 = passed, 1 = agreement dropped, 2 = could not run.

**Proof (first baseline, saved, cost $0).**
```
Frozen set: 37 decisions (owner approved 9 without edits); judge answers from: saved.
Agreement (judge yes/no at 0.5 vs owner): 76%
Precision at autopilot's threshold 0.8: 100% (1 clip(s) would be auto-approved)
| 0.6 | 16 | 8 | 50% |   | 0.7 | 16 | 8 | 50% |   | 0.8 | 1 | 1 | 100% |   | 0.9 | 0 | 0 | — |
Highlight score: 58% over 252 pairs    QA score: 33% over 21 pairs
```
These match the 11-28 honest test exactly, which is the cross-check that the harness reads
the data correctly. The two "scoring" lines say the pipeline's own highlight score barely
separates the clips you approved from the ones you rejected (58%; 50% is a coin flip).

**How it grows.** The set is locked on purpose. When you have reviewed ~100 clips with
reasons, run `python -m src.clips.taste_test freeze --force` once to lock a bigger, newer set
(the old baseline is kept as `last_result.json.old`), then `run --live` after every change to
`docs/TASTE_GUIDE.md` or the judge.

## Task 4 — 24/7 reliability: DONE

Most of the queue already existed (job table, separate worker processes, heartbeats, the
$2/day limit for browser jobs, stale-job recovery, upload reservations that prevent double
posts). I added the missing pieces and did not rebuild what was there.

| Asked for | What exists now |
|---|---|
| Queue with retries and backoff | `src/dashboard/retries.py`. Failed one-off jobs that are free and repeat-safe (`clip_render`, `clip_discovery`, `sync`) are started again automatically, at most 2 times, after 1 min / 2 min (doubling, capped at 1 h). Scheduled jobs that keep failing (pipeline, discovery, autopilot) now wait 2, 4, 8 min... instead of failing every poll. `publish` and paid kinds are refused in code even if someone lists them |
| Recovery after a crash or reboot | Stale jobs are marked interrupted (existing); the free ones are then retried (new); an interrupted **publish** job is never repeated and its upload reservation stays, so nothing posts twice (new test); launchd restarts both services at login (existing) |
| Health page | `/health` in the dashboard ("Health" in the menu): supervisor heartbeat, disk, power, jobs, spending, backups, account tokens, stuck uploads, safety filter; plus the failed jobs and the backup list |
| Alerts | The same checks feed a banner on every page (at most 3 lines, linking to `/health`): expiring or rejected tokens, low disk (< 25 GB), repeated failures (3 in a row), supervisor silent, backup overdue, cap reached, on battery |
| Cleanup of old renders | `src/clips/cleanup.py`, daily, only while no job runs. An MP4 that **no record points to** and is 14+ days old is **moved to the Trash** (not deleted); orphan cache files are deleted. Anything waiting for review, approved or posted is never touched. It refuses to act if the database knows none of the folder's videos |
| Daily database backups, keep 14 | `src/storage/backups.py`: SQLite's online backup, checked with `PRAGMA integrity_check`, in `cache/backups/daily/`. Only files it made itself are ever thinned out |
| Daily spending cap that pauses all paid calls | The cap already stopped browser jobs. Now `LLMClient.ask` checks it before **every** real paid call (supervisor, jobs, command line) and raises `DailyCapReached`; cached answers and dry runs keep working |

**Files.** New: `src/dashboard/retries.py`, `src/dashboard/health.py`,
`src/dashboard/health_routes.py`, `templates/health.html`, `src/storage/backups.py`,
`src/clips/cleanup.py`, `src/clips/maintenance.py`, `tests/test_reliability.py` (32 tests).
Changed: `src/clips/runtime.py` (housekeeping each tick, backoff for autopilot jobs),
`src/clips/automation.py` (backoff for the pipeline), `src/generation/llm.py`
(`DailyCapReached`), `src/storage/finance.py` (`daily_cap_status`),
`src/storage/control_schema.py` (three new `jobs` columns), `config/runtime.yaml`
(`retries`, `backups`, `cleanup`, `health` sections, every setting commented),
`templates/base.html` (menu entry, banner).

**Database migration.** Three columns were added to `jobs` (`attempt`, `retry_of`,
`retry_state`). I backed the database up first
(`cache/backups/shortsengine-before-retry-columns-2026-11-29.db`), ran the migration on a
copy (row counts unchanged in 5 tables, integrity check ok, safe to run twice), then on the
real one.

**How to test.**
```
pytest tests/test_reliability.py -v
open http://localhost:8000/health
python -m src.storage.backups          # says "today's backup already exists"
python -m src.clips.cleanup            # preview only; add --apply to act
```

**Proof (live, tonight).**
- Supervisor log: `"backup": {"made": true, ... "reason": "backup made and checked"}`;
  the file `cache/backups/daily/shortsengine-2026-11-29.db` is 60 MB.
- Cleanup's first real run: `"moved": [], "deleted": []` (nothing is old and untracked).
- The Health page's first real report: 8 checks ok, 1 problem, and the problem is real:
  **the news channel's Instagram connection was rejected at its last sync** (see Questions).

**Known limits.** Spending by command-line runs is still not recorded in the Money ledger
(that was already so), so the cap sees only recorded spending; once recorded spending
reaches the cap, command-line calls are refused too. Alerts are shown in the dashboard
only: no push/e-mail channel is set up, so nothing reaches you while the page is closed.

## Task 5 — Fast mobile review page: DONE (one thing needs you: reaching it from the phone)

**What I built.** `/review`: one waiting clip at a time, made for a phone screen.
The clip plays at the top; **swipe right or tap Approve** to approve; **swipe left** brings
the reject reasons forward and **one tap on a reason rejects** (the same 12 reasons as the
normal page, from `config/review_reasons.yaml`). No page reloads between clips: the queue is
inside the page and each decision is saved in the background, so the next clip starts at once
(and is pre-loaded). There is Back (to change a decision made too fast), Skip, an optional
note, a "More than one reason" switch, and your average seconds per clip in the header.

Desktop keys: `A` / `→` approve · `R` / `←` reasons · `1`-`9`, `0`, `-`, `=` reject with that
reason · `Space` play/pause · `M` sound · `S` skip · `B` back · `E` open the full edit page.

Decisions go through the same function as the normal page, so every rule holds: a rejection
needs a reason, an approval after an in-app edit is "approved with edits", the Acceptance
page counts it, and the judge's score is never sent to the page (there is a test for that).
"Needs review" notes (layout, safety) are shown under the clip so a flagged clip is not
approved by reflex.

**Files.** New: `src/dashboard/review_routes.py`, `templates/review.html`,
`static/review.js`, `static/review.css`, `tests/test_fast_review.py` (8 tests).
Changed: `src/dashboard/app.py` (route), `templates/videos.html` (a "Fast review" button on
the queue), `config/review_reasons.yaml` (a `short:` label per reason for the buttons).

**How to test.** Open http://localhost:8000/review on the Mac (make the window narrow to
see the phone layout), or `pytest tests/test_fast_review.py -v`.

**Proof.** Screenshots of the real queue, taken with headless Chrome from a database copy
(they are in the session's scratch folder and will not survive a reboot; the page itself is
the lasting proof). Phone size (500 px wide): header "Clip 1 of 53", the 9:16 clip filling
the top half, the title, a full-width Approve button and the 12 reason buttons in a 3 × 4
grid, all on one screen without scrolling. Desktop: clip on the left at full height,
decision column on the right. I found and fixed one flaw from the screenshot: a "Reject"
button that should have been hidden was showing.

**Behaviour proof (a real browser engine, pretend server).** I loaded the page with the real
queue in headless Chrome, replaced the network call with a stand-in, and pressed keys, tapped
buttons and sent real touch events:

```
start=Clip 1 of 53        after A=Clip 2 of 53        after 2=Clip 3 of 53 (rejected: needs_context)
after skip=Clip 4 of 53   after B, B=Clip 2 of 53  "You rejected this clip. Decide again to change it."
several reasons: "Reject with 2 reasons" → Enter → sent rejected:boring+bad_start
a failed save stays on the clip and shows the server's reason; typing "a" in the note approves nothing
swipe right → Clip 2 (approved)      swipe left → reasons highlighted, nothing decided
40-pixel drag → nothing              swipe on the player's control strip → nothing
tap "Boring" → rejected:boring       every request carried the form token
```

**Known limits.**
- **I could not try it on a real phone.** The dashboard only listens on this Mac
  (`127.0.0.1`), and how to reach it from outside (the C.6 hosting decision: Tailscale or a
  server) is still yours. The swipes were tested with simulated touch events in desktop
  Chrome, not with a finger on a phone. See Questions.
- Phones block sound until the first touch; the page then shows a "Tap for sound" button
  once, and later clips play with sound.
- Ten seconds per clip is the design goal; the header shows your real average so you can
  see whether it is met.

## Task 6 — Account health monitor: DONE

**What I built.** Once a day the supervisor asks the platforms' **official APIs** (with the
account's own token; no scraping) about the posts the app made in the last 90 days, and looks
at the statistics it already collects:

| Finding | How it is detected | Where |
|---|---|---|
| Post removed | YouTube `videos.list` no longer returns the video, or marks it rejected / deleted / failed; TikTok `video/query` no longer returns it | YouTube, TikTok |
| Copyright problem | YouTube `status.rejectionReason` is `copyright`, `claim` or `trademark` | YouTube |
| Restricted | YouTube blocks the video in some countries (`regionRestriction.blocked`) or age-restricted it | YouTube |
| Sudden reach drop | the newest 5 posts' early views (first reading 36 h after posting) are below 30% of the 20 posts before them; needs 13 measured posts | all platforms, no request |

Any new finding **pauses that channel's posting** and shows a red line in the banner and an
"Account findings" section on the Health page with a button **"I have checked the platform:
resume posting"**. While paused, `scheduler.claim_delivery` (the one gate every upload goes
through: scheduled, autopilot and "Post now") refuses, and the reason shown says why.
"Could not reach the platform" is recorded as an error and is never mistaken for "removed".

**Files.** New: `src/analytics/account_health.py`, `tests/test_account_health.py` (13 tests,
every platform answer mocked). Changed: `src/publishing/scheduler.py`
(`channel_posting_pause`, the refusal and its reason), `src/clips/maintenance.py` (daily
task), `src/dashboard/health.py` + `health_routes.py` + `templates/health.html` ("Posting"
check, findings table, resume button), `config/runtime.yaml` (`account_health:` section).
Two new tables (`account_health_events`, `posting_pauses`); no existing table changed.

**How to test.**
```
pytest tests/test_account_health.py -v
python -m src.analytics.account_health            # the real check, now (free)
python -m src.analytics.account_health --dry-run  # reach check only, no requests
```

**Proof (live, tonight).** The first real run asked about all 11 posts of `twitch_clips`
(7 on YouTube, 4 on TikTok): `"new_events": [], "errors": [], "paused": false,
"checked_posts": 11`. Nothing is wrong and nothing is paused. Cost: $0 (official APIs; one
YouTube quota unit).

**Known limits (the APIs' limits, not hidden).** TikTok's API says whether a video still
exists but nothing about copyright claims or strikes. YouTube's API shows rejections and
country blocks but not a Content ID claim that only takes the ad money. Instagram's API
answers the same for "post removed" and "token rejected", so Instagram posts are not checked
for removal. The reach check cannot run yet: it needs 13 posts with statistics per platform
(there are 7 and 4). If you delete one of your own posts, the monitor will report it as
removed and pause the channel; press the resume button.

## Task 7 — Supply and permissions: DONE

**Permission tracker.** The record stays where it already was, the channel YAML, with three
new optional keys per streamer: `permission_revoked`, `permission_revoked_date`,
`permission_revoked_note`. A revoked streamer is switched off in ONE place
(`settings.load_clip_settings` sets `enabled` to false), and every part of the program that
fetches, records, renders or posts already skips switched-off streamers, so no part can
forget the flag. An already-approved clip of a revoked streamer is refused at the upload
gate. The Health page has a "Streamer permissions" table (date granted, proof note, proof
file, status, clips waiting / approved / posted). To revoke without hand-editing:
`python -m src.clips.permissions --channel twitch_clips revoke NAME --note "..."` changes
only that streamer's lines, keeps every comment, saves `<file>.bak` first, and refuses to
save a file that would not load. (Not run tonight: no setting was changed.)

**Clip pool warning.** `src/clips/supply.py` counts approved-and-ready clips against
`supply.posts_per_day` (5) and warns below `supply.warn_below_days` (2). Two levels: few
ready but many drafts → "review some"; few of both → "the pipeline is short" (and it says so
when live recording is switched off).

**Duplicate check.** `src/clips/duplicates.py`: two videos are the same moment when they
come from the same source clip, or from the same recording with 50%+ time overlap, or when
60%+ of their three-word phrases match. The upload gate refuses a video when the same moment
was already sent to that platform, with the reason; the clip page shows "Same moment as
another clip: approve only one".

**Files.** New: `src/clips/permissions.py`, `src/clips/supply.py`, `src/clips/duplicates.py`,
`tests/test_supply_permissions.py` (11 tests). Changed: `src/clips/settings.py`
(revoked fields, `SupplySettings`), `src/publishing/scheduler.py` (duplicate refusal and
reason), `src/dashboard/health.py` + `templates/health.html` (two checks, the table),
`src/dashboard/app.py` + `templates/clip_detail.html` (same-moment note),
`channels/twitch_clips.yaml` (`supply:` section, the revoked keys explained).

**How to test.**
```
pytest tests/test_supply_permissions.py -v
python -m src.clips.permissions --channel twitch_clips      # the tracker table
open http://localhost:8000/health
```

**Proof (live data, read-only).**
- Tracker: 11 streamers, 10 active, 1 switched off (silky), 0 revoked. **No streamer has a
  proof file on record** (`permission_proof` is empty for all of them); see Questions.
- Supply: `4 ready to post (0.8 days at 5 a day), 53 waiting for review` → a warning that
  says to review some. Live recording is off, so no new drafts are being made.
- Duplicates: of the 57 waiting or approved clips, one pair is the same moment:
  **drafts 131 and 140** (64% of their phrases match). Open either one and the note is
  there; approve only one.

## Task 8 — Post text and posting times: DONE (the time analysis needs more posts)

**Post text.** The caption, credit and hashtags were already generated when a clip is made
(title, your caption, `🎥 Clip: twitch.tv/name — follow them at …`, at most five hashtags).
What was missing was the **check against each platform's rules**, now in
`src/clips/post_text.py` with the limits in `config/platform_rules.yaml` (every number
commented, the stricter value taken where sources differ):

| Rule | TikTok | YouTube | Instagram |
|---|---|---|---|
| Caption / description length | 2,200 | 5,000 | 2,200 |
| Title length | — | 100 | — |
| Hashtags (hard limit / recommended) | 5 / 5 | 15 / 5 | 30 / 5 |
| Rejected characters | — | `<` `>` | — |
| Streamer credit in the caption | required | required | required |
| Swear words starred | required | required | required |

Errors stop the upload at the gate, with the reason and "change the title or caption on the
clip's page". Warnings are notes only (title will be cut, no hashtags, streamer not named,
all capitals). The clip page's "Post title and caption" section shows the result per
platform. If the rules file cannot be read, nothing is uploaded: unchecked text does not go out.

**Posting times.** `src/analytics/posting_times.py` groups past posts by weekday/weekend and
3-hour block in the channel's own time zone and compares each slot's usual early views (first
reading 36 h after posting) with the channel's usual. A slot is only recommended with 3+
posts in it and 15+ posts overall. **Suggestions only: no setting is changed** (there is a
test that the channel YAML is byte-for-byte the same afterwards). It is on the Analytics page
under "Best posting times so far".

**Files.** New: `src/clips/post_text.py`, `config/platform_rules.yaml`,
`src/analytics/posting_times.py`, `tests/test_post_text.py` (10 tests). Changed:
`src/publishing/scheduler.py` (refusal + reason), `src/dashboard/app.py`,
`templates/clip_detail.html`, `templates/analytics.html`.

**How to test.**
```
pytest tests/test_post_text.py -v
python -m src.clips.post_text --channel twitch_clips --video 178   # the text per platform + checks
python -m src.clips.post_text --channel twitch_clips --waiting     # every draft
python -m src.analytics.posting_times --channel twitch_clips
```

**Proof (live data).**
- All **53 waiting drafts pass every platform rule: 0 errors, 0 warnings.** Example, draft
  178 on YouTube: title `dub's brutal pizza rating and life lecture 😭`, caption with the
  credit line, hashtags `#notquitelikedub #twitch #Shorts`.
- Posting times, honestly: **not enough data yet.** YouTube has 7 measured posts (15 needed),
  TikTok 2 (2 more were left out because only the time they were *linked* is known, not when
  you posted them). What exists: the 3 YouTube posts made 15:00-18:00 on weekdays got about
  1,264 early views each; the 4 made 18:00-21:00 got almost none. That is the first week's
  uploads, several of them private at first, so I would not read anything into it. Your
  current `12:00` and `19:00` stay as they are.

## Task 9 — Polish: DONE

- **Test gaps.** `tests/test_overnight_tools.py` (9 tests) runs every new command-line tool
  end to end in a temporary folder (safety, taste test, cleanup, permissions, post text,
  posting times, backups). Writing them found two real weaknesses, both fixed with tests:
  the permission editor only found a streamer when `username:` was the first line of the
  entry, and the swear-word check silently did nothing when run from another folder.
- **Every new setting is documented** where it lives: `safety:` and `supply:` in
  `channels/twitch_clips.yaml`, the `permission_revoked*` keys in its streamer example,
  `config/safety.yaml`, `config/platform_rules.yaml`, and five new sections in
  `config/runtime.yaml` (`retries`, `backups`, `cleanup`, `health`, `account_health`).
  The README has a table of them.
- **README.** New architecture diagram for the clips channel (stream → quality gate with the
  safety filter → review → upload gate → monitors, plus the 24/7 parts around it), a
  "Safety, reliability and operations" section with every new command, the settings table,
  and updated project structure and test commands.
- **Other docs.** `CLAUDE.md` ("Latest" entry, including two rules learned the hard way),
  `docs/AUTOPILOT_PLAN.md` (hard rule 8, the taste test), `docs/stream-clips.md`
  (a short operations section).
- **New safety rule for tests:** `tests/conftest.py` removes real keys and switches off
  `.env` loading for every test (see bug 5).

## After the nine tasks — the next most useful improvements (DONE)

**Why these.** The project's goal is clips you accept without edits. The four flaws below
were already on the "known, not fixed" list, each one is a visible reason to reject a clip
("Caption error", "Layout / face / crop problem"), seven waiting drafts showed them, and all
could be fixed and proven offline for free.

| Flaw | Where it showed | Cause | Fix |
|---|---|---|---|
| A sound label as a caption: "MUMBLING)", "CREAKS)", "CHATTER]" | drafts 139, 147, 169 | Whisper glued a speaker-change dash onto the label's end ("mumbling)-"), so the bracket check missed it | `transcribe.remove_sound_labels` sets the dash aside first |
| Empty boxes after sung words | draft 171 ("come outside□□") | music notes (♪) from Whisper; the caption font has no such character | `caption_check.tidy_word` removes them (`SYMBOLS_NOT_DRAWN`) |
| Half quote marks on single-word captions | drafts 160, 170 (26 words) | quote marks around something read aloud, split over several captions | same function; apostrophes are kept |
| Game-card art shown as Jason's webcam | draft 166 | with several approved webcam boxes, the FIRST box with any face won; a tiny drawn face sat in his GTA box while his real webcam was in his Valorant box | `facecam.best_face_in_saved_boxes`: the box with the strongest evidence wins (frames seen × face area) |

**Proof.**
- Three regression tests built from the real drafts' words and numbers
  (`test_a_label_tail_with_a_joining_dash_is_removed`,
  `test_music_notes_and_half_quote_marks_are_not_drawn_as_captions`,
  `test_with_several_approved_boxes_the_strongest_face_wins_not_the_first_box`).
- Caption words of the six drafts after the fix: odd marks 7 / 1 / 1 / 1 / 15 / 11 → 0 in all six.
- I cut the caption area out of draft 171's old and new video at the same three moments and
  looked at them side by side: old "come outside□□", new "come outside".
- The webcam rule was compared with the old rule on the same frames for all 12 live clips of
  streamers with several approved boxes: **exactly one changed, draft 166**.
- **Golden layout set after these changes: 23 of 23** (third run of the night).
- All seven drafts were re-rendered in a scratch folder and swapped in only after checking
  that none was worse on the layout check (old files in
  `output/backups/rerender-2026-11-29-captions/<id>/`). Draft 166's new contact sheet,
  as I saw it: whole picture for the first 6 s, then Jason's real webcam on top from 6 to
  49.5 s (at 12.5 s his chair is empty, at 25 s only the top of his head is in the webcam
  because he is leaning down, at 37.5 s his whole face with the green face box), then the
  whole picture again for the broken-monitor footage. 171 face frames whole, 0 cut. The card
  art is gone. Please look at it yourself before approving: an empty chair in the top panel
  for a few seconds is correct but may not be what you want.

**Files.** `src/clips/transcribe.py`, `src/clips/caption_check.py`, `src/clips/facecam.py`,
`tests/test_speaker_filter.py`, `tests/test_clip_overhaul.py`, `tests/test_layout_system.py`.

**Drafts replaced tonight, all together:** 134, 178, 179, 148, 172 (layout fixes) and 139,
147, 160, 166, 169, 170, 171 (caption and webcam fixes). Each will be re-judged by the
shadow-mode job (about 0.4 cents each, ~5 cents in total).

**Still on the list (not touched):** draft 165 needs its own webcam box (your approval);
draft 150 shows a strip beside the webcam; drafts 173 and 174 show a couch at the end;
draft 151 says "herself" in its title.

## Final checks

| Check | Result |
|---|---|
| Offline tests (`pytest`) | **1140 passed**, 0 failed (was 1006 at the start of the night: +134) |
| Golden layout set (`pytest -m golden`), run three times: at the start, after the quality gate changed, and after the webcam-box rule changed | **23 of 23 passed** each time (6 to 9 minutes at normal priority) |
| Frozen taste test (`python -m src.clips.taste_test run`) | passes: agreement 76% = the baseline |
| Safety filter on the 53 waiting drafts | 45 clear, 8 flagged for you |
| Post text on the 53 waiting drafts | 0 errors, 0 warnings |
| Account health check on the 11 real posts | no findings, nothing paused |
| Database | integrity ok; three backups from tonight in `cache/backups/` plus the first daily one |
| Services | dashboard and supervisor restarted on the new code and running (see `/health`) |

## Bugs found and fixed

| # | Bug | Fix | Test |
|---|---|---|---|
| 1 | A finished render was thrown away: the encoder got 20 s to finish after the last frame, too short at background priority (draft 169 failed one second before its end) | `clip_render.wait_or_stop`, `ENCODER_FINISH_SECONDS` 900 | `test_encoder_gets_time_to_finish_but_a_stuck_program_is_stopped`; 169 then rendered |
| 2 | The clip page's "where the video is paused" buttons used the whole recording's clock on clips never re-cut (times far outside the footage) | `app.player_time_offset` | `test_player_time_buttons_are_offered_only_when_no_pauses_were_cut` (now with a recording-clock log); checked on all 33 drafts that show the buttons |
| 3 | One line with "Direct Messages" gave two findings ("direct messages" and "direct message") | one finding per line (`screen_text.find_personal_info`) | `test_a_private_message_marker_asks_for_a_look` |
| 4 | **My own near miss.** The first version of the new housekeeping used the installation's folders even when the supervisor ran in a test's temporary folder: a test run made a "backup" of a test database in the real backup folder and ran the cleanup against the real video folder with a test database. Nothing of yours was moved (all 61 videos checked; the only file removed was one orphan cache file that can be worked out again) | Housekeeping now only touches the folder the supervisor hands it (`run_due_maintenance(root=...)`), and the cleanup refuses to move anything when the database points at none of the folder's videos (`database_knows_this_folder`). The stray file was set aside, and the real backup was then made | `test_housekeeping_stays_inside_its_own_folder`, `test_cleanup_refuses_when_the_database_knows_none_of_the_videos`, `test_supervisor_tick_runs_the_housekeeping_in_its_own_folder` |
| 5 | **My own second mistake.** A new test ran a command-line tool that calls `load_dotenv()`, which put the real keys from `.env` into the test run; three later tests then fetched one stock clip and one photo from the free stock sites for real. **No paid service was reached**: I traced each key (the Anthropic key was blank in that run, the paid image service was only reached through a test's stand-in, and nothing was generated) | `tests/conftest.py`: before every test all known secret settings are removed and `.env` loading does nothing. The downloaded files were set aside | The whole suite now passes without my blanking any key by hand, and the stock caches stay empty afterwards |
| 6 | The permission editor only found a streamer whose entry starts with `username:` | `permissions.streamer_block` now reads the whole entry | `test_revoking_works_whatever_order_the_keys_are_in` |
| 7 | The post-text swear-word check did nothing when the program was started from another folder (the list was looked up relative to the working folder), and said nothing about it | the list is found from the project folder; if it cannot be read, a warning says the check did not run | `test_a_missing_swear_word_list_is_said_not_hidden` |

## Real API calls and cost

**Paid calls: none. $0.00 spent by me tonight.** Every model I ran was local, and the frozen
taste test used the judge's saved answers.

Free calls that did happen, for completeness:
- **YouTube and TikTok official APIs**, by the new account health monitor: two runs asking
  about the 11 real posts (free; one YouTube quota unit each).
- **Pixabay (free stock site)**: one clip and one photo, fetched by accident during a test
  run (bug 5). Free, no account effect; the cause is fixed.
- Model files downloaded once (free, open licences): two text-reading models (11 MB) and the
  picture classifier (23 MB), now in `models/ocr` and `models/nsfw`.

The pipeline's own normal spending continued as usual (shadow-mode judging of new drafts):
about $0.13 today so far, inside the $2 cap. The twelve drafts I replaced will be re-judged by
that job (about 5 cents).

## Update after Teju's first answers (2026-11-29, afternoon)

Teju: slurs and adult content are fine when the streamer said or showed them on their own
stream. So `safety.hate_speech` and `safety.nsfw` are now `false` in
`channels/twitch_clips.yaml` (the code, tests and model stay; `true` switches a check back
on). All 53 waiting drafts were re-checked: **51 clear, 2 flagged, both for music only**
(134: about 6 s, 137: about 15 s). Drafts 145, 146, 150, 156, 176 and 182 are no longer
flagged. Numbers earlier in this report (8 flagged) describe the first run. The 1140
offline tests still pass. Database copy from before the re-check:
`cache/backups/shortsengine-before-safety-recheck-2026-11-29.db`.

## Questions for Teju

1. **Webcam box for draft 165 (Jason).** His webcam sits lower in that stream layout; the
   box would be about x 0.723, y 0.109, w 0.277, h 0.277. Approve it? Until then 165 keeps
   its old render. *Safest option taken: nothing changed.*
2. **NSFW false alarms.** ANSWERED 2026-11-29: Teju does not want this check ("adult
   content is fine": what a streamer shows on their own stream is fine to post).
   `safety.nsfw: false` in `channels/twitch_clips.yaml`. The code and model stay; set it
   to `true` to switch the check back on.
3. **The word "retard".** ANSWERED 2026-11-29: Teju does not want slurs flagged (what a
   streamer says on their own stream is fine). `safety.hate_speech: false`. Swear words
   are still bleeped as before (`config/profanity.yaml`, a separate feature).
4. **Casual n-word.** ANSWERED by the same decision: nothing is flagged for words.
5. **Instagram (news channel) needs reconnecting.** The Health page shows its last sync was
   rejected by the platform. It only affects the news channel. Reconnect it on the channel
   page when you next use that channel; until then a red banner line says so on every page.
6. **Old re-render backups.** `output/backups/` holds 366 MB of replaced renders (tonight's
   and earlier). The automatic cleanup does not touch that folder because those are old
   versions of your clips. Delete them by hand whenever you no longer want them.
7. **Reaching the dashboard from your phone.** The fast review page is built for a phone but
   the dashboard only answers on the Mac itself. The earlier recommendation still stands:
   Tailscale on the Mac and the phone (free, private, no public address). Want me to set
   that up next? *Safest option taken: nothing exposed.*
8. **Permission proof files.** The tracker shows that none of the 11 streamers has a proof
   file (a screenshot of the agreement) on record, only the note "owner confirmed consent in
   chat". If you have the DMs, save screenshots in `permissions/` (git-ignored) and put the
   path in `permission_proof`; it is the first thing a platform or streamer would ask for.
9. **Drafts 131 and 140 are the same moment** (64% of the words match). Approve one, reject
   the other with "Too similar to a recent clip".
10. **Live recording is off** (`live_recording.enabled: false`, your choice on 11-27), so the
    clip pool will run dry after the 53 waiting drafts. Turn it back on when you want new clips.
11. **Commits.** Nothing is committed (you did not ask). Suggested commits are listed at the
   end of this report.

## Suggested order to test the new features

1. **`pytest`** (one minute) — everything still passes.
2. **http://localhost:8000/health** — read the table top to bottom. Expect two alert lines: the news Instagram token, and clip supply. This page is the quickest way to see most of tonight's work at once.
3. **http://localhost:8000/review** — review five clips with the fast page (try the keys: `A`, `R`, a number, `B`). Tell me how many seconds per clip the header shows.
4. **Open draft 166** (http://localhost:8000/video/166) — Jason's real webcam is in the top panel now, not the game card; and **draft 171** — no more empty boxes in the captions. Then **draft 146** — the "Needs review" box shows the safety reason; under "Why this clip and quality checks" there is the "Safety checks" table. Then open **draft 156** and judge the NSFW false alarm for yourself (question 2).
5. **Open draft 131** — the "Same moment as another clip" box links to 140.
6. **`python -m src.clips.taste_test run --sample`** then **`python -m src.clips.taste_test run`** — the frozen taste test on made-up and on your real decisions.
7. **`python -m src.clips.permissions --channel twitch_clips`** — the permission tracker (do not run `revoke` unless you mean it).
8. **`python -m src.clips.post_text --channel twitch_clips --video 178`** — the post text as each platform receives it.
9. **Analytics page** (http://localhost:8000/analytics) — "Best posting times so far" at the bottom (not enough posts yet; that is the honest answer).
10. **`pytest -m golden`** only if you want to see it yourself (about 6 minutes plugged in with nothing else running).

## Suggested commits (nothing is committed yet)

In this order, each one passes the tests on its own if taken together with the ones before it:

1. `fix: let the encoder finish; player-time buttons use the saved footage's clock`
2. `clips: content safety filter (hate speech, personal info, music, NSFW) before the judge`
3. `clips: frozen taste test with a locked set and baseline`
4. `ops: retries with backoff, daily backups, cleanup, daily cap for every paid call, health page`
5. `dashboard: fast review page (swipe, one-tap reasons, keyboard)`
6. `analytics: account health monitor pauses posting on removed or restricted posts`
7. `clips: permission tracker, clip supply warning, same moment never uploaded twice`
8. `clips: post text checked against platform rules; posting-time suggestions`
9. `tests: no real keys or .env in tests; docs and README for the overnight work`

The files overlap in a few places (`scheduler.py`, `health.py`, `app.py`), so the simplest
honest option is ONE commit: `overnight: safety filter, reliability, fast review, monitors
(see docs/OVERNIGHT_REPORT.md)`. Say which you prefer.

## How each new feature works (for interviews)

**Content safety filter.**
1. After a clip is cut and before it is rendered, `safety.run_safety_checks` runs four independent checks and returns one record.
2. Words: the transcript is matched against a YAML word list with the same normalising code as the bleeper (stretched letters, number swaps, masked words).
3. Frames: one frame every 3 s goes through a text detector + recogniser (OCR) and a picture classifier, both small ONNX models run by OpenCV; regular expressions then look for emails, phone numbers and so on in the text.
4. Sound: the per-second "music" chance from the sound model is turned into ranges of 5+ seconds.
5. The record is stored on the clip; any `hit` or `uncertain` becomes a "Needs review" note and a failed autopilot hard rule, so the clip can only be approved by a person.

**Retries with backoff.**
1. Every job is a row in the `jobs` table; a retry is a NEW row with `attempt` 2 or 3 and `retry_of` pointing at the failed one, so history is never rewritten.
2. Only kinds on a fixed safe list are retried (free and harmless to repeat); posting and paid kinds are filtered out in code.
3. The wait before a retry doubles with every failure (exponential backoff) and is capped, so a broken dependency is not hammered.
4. The retry's submission ID is built from the failed job's ID and the attempt number, and the table has a UNIQUE rule on it, so the same retry cannot be queued twice even if two supervisors raced.
5. Scheduled jobs use the same maths differently: the supervisor counts the failures in a row and skips its poll until the backoff has passed.

**Backups and cleanup.**
1. Once a day the supervisor calls SQLite's online backup API, which copies a consistent database even while it is being written.
2. The copy is verified with `PRAGMA integrity_check`, written under a `.part` name and renamed, so a broken or half-written backup never looks real.
3. Old copies are thinned only after a good new one exists, and only files matching `shortsengine-YYYY-MM-DD.db` can be removed.
4. The cleanup compares the MP4s on disk with the paths stored in the database; a file is "untracked" only if no record points to it.
5. Untracked files older than 14 days are moved to the Trash; if the database knows none of the folder's videos, the cleanup refuses, because that means it is looking at the wrong database.

**Health page and spending cap.**
1. Each check is a small function returning name, status (ok / warn / bad), a measured value and what to do.
2. `collect()` runs them all, catching errors per check so one broken check cannot take the page down.
3. The banner reuses the same result (cached for a minute) and shows the non-ok checks on every page.
4. The spending cap sums today's rows in the cost ledger; the AI client asks "is the cap reached?" before every real call.
5. When it is, the client raises an error that callers already treat as "AI step failed", so the pipeline keeps doing its free local work.

**Fast review page.**
1. The server puts the whole waiting queue into the page as JSON (id, title, video link, warnings); the judge's score is left out on purpose.
2. A small script shows one clip, reusing a single `<video>` element so phones keep allowing sound after the first touch.
3. A decision is a background POST with the page's secret form token; the server answers with JSON instead of a redirect.
4. The server calls the same `save_review` function as the normal page, so the rules cannot drift apart between the two pages.
5. Swipes are plain touch events: the finger's sideways distance moves the card, and past 90 pixels it counts as approve (right) or "show reasons" (left).

**Account health monitor.**
1. The app already stores the platform's ID of every post it made (`platform_posts`), so it can ask the official API about exactly those posts in batches (50 per YouTube request).
2. Small pure functions turn the API's JSON into findings (removed, copyright, restricted); they are tested with hand-written copies of real answers, so no test touches the network.
3. Reach is compared at the same age: each post is measured by its first statistics reading 36 hours after posting, and the newest posts' median is compared with the earlier posts' median.
4. A finding inserts a row in `posting_pauses`; the upload gate checks that table first, so nothing can be posted for the channel in any way until the owner resumes.
5. A failed request is stored as an error, not as "removed": the monitor never pauses a channel on a guess.

**Permissions, supply and duplicates.**
1. Permission is data in the channel YAML, validated by a pydantic model; a `permission_revoked` flag forces `enabled` to false when the settings load, so one line protects every code path.
2. The YAML edit command works on the text, not on a parsed copy, so comments survive; it validates the result and keeps a backup before replacing the file.
3. Supply is simple arithmetic: approved clips ÷ posts per day = days of supply, compared with a limit.
4. Duplicates use three cheap signals: same source ID, time overlap inside one recording, and the share of three-word phrases two transcripts have in common.
5. The duplicate check sits in `claim_delivery`, the single function every upload must pass, so scheduled, automatic and manual posting are all covered.

**Post text check and posting times.**
1. The checker rebuilds the text exactly as each platform will receive it (YouTube gets a separate title and `#Shorts`), then applies limits read from a YAML file, so a rule change is a config edit, not a code change.
2. Results are split into errors (the platform would refuse or hide the post) and warnings; only errors block, and they block in the same upload gate as every other rule.
3. Posting times are converted to the channel's own time zone with Python's `zoneinfo`, then bucketed by weekday/weekend and 3-hour block.
4. Posts are compared by views at the same age and by the median, so old posts and one viral post do not distort a slot.
5. A minimum sample size per slot and overall is enforced in code, so the tool says "not enough data" instead of presenting noise as a recommendation.

**Frozen taste test.**
1. `freeze` writes the newest 30% of the owner's decisions to a JSON file that never changes by itself.
2. `run` gets the judge's probability for each of those clips (saved answers, or a fresh call that is never shown the frozen decisions as examples).
3. Agreement = share of clips where "probability ≥ 0.5" equals "owner approved"; precision = of the clips above autopilot's threshold, the share the owner approved.
4. The result is compared with the last saved one for the same set (matched by a fingerprint of the clip IDs and decisions).
5. A lower agreement returns exit code 1 and leaves the baseline untouched, so it works like a failing test in CI.
