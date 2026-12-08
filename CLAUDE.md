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

### Earlier: overnight pass — safety filter, reliability, fast review, monitors (2026-11-29)

Owner (asleep): work through 9 tasks alone; report in `docs/OVERNIGHT_REPORT.md` (read it
first: per-task proof, questions for the owner, "how it works" notes). Nothing was committed.
- **Content safety filter** `src/clips/safety.py` (+ `screen_text.py` OCR via OpenCV/PP-OCRv3,
  `nsfw.py` open_nsfw ONNX, `local_models.py`, `config/safety.yaml`, YAML `safety:`): hate
  speech, personal info on screen, music (`music_action` review|mute|skip), NSFW frames. Runs
  in `production.run_safety_filter` before the render, rows in the quality gate (group
  "safety", no points, never rejects), autopilot hard rule 8 and `autopilot.safety_block`
  BEFORE the judge (a flagged clip is queued for the owner: never approved, never discarded,
  no judge call). "Not checked" counts as blocked. Backfill: `python -m src.clips.safety
  --channel X --waiting`. open_nsfw gives false alarms on skin tones/pink light (6 of 53).
  **Owner decision 2026-11-29: slurs and adult content are NOT to be flagged** ("if a streamer
  is saying it on stream then it will be ok"): `safety.hate_speech: false` and `safety.nsfw:
  false` in `channels/twitch_clips.yaml`. Personal info and music still run. Do not switch
  them back on or add similar checks without the owner asking. Bleeping is unchanged.
- **Frozen taste test** `src/clips/taste_test.py`, locked set + baseline in `tests/taste/`
  (37 real decisions, agreement 76%); exit code 1 when agreement drops.
- **Reliability:** `src/dashboard/retries.py` (retries with backoff; only free repeat-safe
  kinds; new `jobs` columns attempt/retry_of/retry_state), `src/storage/backups.py` (daily,
  keep 14, `cache/backups/daily/`), `src/clips/cleanup.py` (untracked old renders → Trash),
  `src/clips/maintenance.py` (run from `runtime.tick`), `llm.DailyCapReached` (the daily cap
  now pauses every paid call), `/health` page + banner (`src/dashboard/health.py`).
- **Fast review** `/review` (`review_routes.py`, `review.html`, `static/review.js|css`):
  swipe/tap/keys, same `save_review` as the clip page, judge score never sent.
- **Account health** `src/analytics/account_health.py`: daily official-API check (removed,
  copyright, restricted, reach drop) → `posting_pauses`; `scheduler.claim_delivery` refuses
  while paused; resume button on the Health page.
- **Permissions/supply/duplicates:** `permission_revoked*` YAML keys (revoked → `enabled`
  forced false in `load_clip_settings`), `src/clips/permissions.py` (tracker + comment-keeping
  YAML edit), `supply.py` (low-pool warning), `duplicates.py` (same moment never uploaded twice).
- **Post text:** `src/clips/post_text.py` + `config/platform_rules.yaml` (errors block the
  upload), `src/analytics/posting_times.py` (suggestions only; not enough posts yet).
- **Rules learned the hard way (keep):** (1) anything `runtime.tick` runs must take its folder
  from the caller (`root=`): tests run the supervisor in a temp folder, and the first version
  of the housekeeping reached the real project from a test. (2) `tests/conftest.py` removes
  real keys and disables `.env` loading for every test: a test that called a CLI `main()`
  loaded the real `.env` and later tests hit the free stock APIs for real. Never remove it.
- Fixes: encoder got 20 s to finish (now 900, `clip_render.wait_or_stop`); the clip page's
  player-time buttons used the recording's clock (`app.player_time_offset`).
- **Caption and layout fixes from the "known, not fixed" list below:** sound-label tails with
  a speaker dash ("mumbling)-", `transcribe.remove_sound_labels`), music notes drawn as empty
  boxes and half quote marks on word captions (`caption_check.tidy_word`,
  `SYMBOLS_NOT_DRAWN`), and draft 166's game-card art in the webcam panel: with several
  approved boxes the one with the strongest face evidence wins (frames seen × face area,
  `facecam.best_face_in_saved_boxes`), not the first box that has any face. It changed
  exactly one of the 12 live multi-box clips (166).
**1140 tests pass; golden 23/23 (re-run after the gate changed and again after the
webcam-box rule changed).** $0 spent on AI tonight. Drafts replaced by better renders: 134,
178, 179, 148, 172, 139, 147, 160, 166, 169, 170, 171 (old files in `output/backups/`).
Still open: 165 needs its own webcam box (owner), 150 strip beside the webcam, 173/174
couch at the end, 151 "herself" in the title.

### Earlier: clip review page rebuilt; edits now teach the pipeline (2026-11-28 evening)

Owner: review the 50 waiting drafts in the dashboard, learn from accepts, edits and rejects,
and make the page after clicking a drafted clip much easier to use.
- **Clip page** `src/dashboard/templates/clip_detail.html` (clips only; news videos keep
  `video_detail.html`; the shared posting panel is `post_panel.html`). Previous / Next and
  "Clip N of M" in the queue's order; the player stays in view, sized to the window; the
  decision comes first (note, Approve, reject reasons as a grid, Reject); then "Post title and
  caption" (title ideas as click-to-use chips) and "Change the video" (earlier/later buttons,
  "where the video is paused" buttons when no pauses were cut, new length); checks, layout
  sheet, notes and delete are folded. After a decision on a waiting clip the NEXT waiting clip
  opens (`app.decide`, `review_queue_position`). Helpers in `static/dashboard.js`. The judge's
  score is still never shown.
- **Bugs fixed (each with a regression test):** the re-cut form edited `hook_title`, but newer
  clips draw `metadata.hook_text`, so on-screen text edits changed nothing (`maker.on_screen_text`,
  `save_new_moment`); untouched text was shortened to 11 words / lost its quotes; the time boxes
  refused 0.01-second values (47 of 50 drafts could not be re-cut without retyping); a post-title
  edit left the caption's first line on the OLD title (`clip_routes` now updates `hook_title` for
  clips with `hook_text`).
- **Learning from edits:** `reviews.describe_edit` puts WHAT changed (old → new title, "start
  2.0 s later") in the editor's taste lines (`taste.review_verdicts`); the weekly job proposes
  rules from repeated post-title edits too (`weekly.text_rules`).
- **Layouts (owner approved both):** Jason has a third approved webcam box (top-right:
  x 0.691, y 0, w 0.309, h 0.308); DUB is `default_layout: fit` (IRL, no webcam; the wrong
  couch/guest box is gone). `facecam.choose_box`: a fixed-layout profile never saves a webcam
  guess; an extra approved box is used only when the WHOLE face fits (`whole_face_inside`;
  Jason's webcam sits lower in draft 165 and that box would cut his chin).
- **Known, not fixed:** draft 166 passed the gate with game-card art in the webcam panel (a
  drawn face matched Jason's box); draft 165 needs its own box (about x 0.723, y 0.109,
  w 0.277, h 0.277; not approved); captions show "♪" as empty boxes (171) and a sound label
  "mumbling)" (139); stray quote marks (160, 170); player-time buttons are hidden for clips
  with dead-air cuts (the cut ranges are not saved). On battery the Mac sleeps and jobs stall.
- **Same night, after the commit (golden set re-run: 23/23 pass):** (1) `clip_render` gave the
  encoder only 20 s to finish after the last frame; at background priority on a busy Mac that
  killed a finished render one second before its end (draft 169). Now `wait_or_stop` with
  `ENCODER_FINISH_SECONDS` 900 (the decoder keeps 20 s). (2) The clip page's "where the video is
  paused" buttons used the decision log's clock, which counts from the start of the whole
  RECORDING for clips never re-cut, while the form counts in the saved excerpt
  (`app.player_time_offset` now = `start_seconds` + quiet trimmed from the start).
  Drafts 134, 178, 179 were replaced by re-renders that pass the gate (old files in
  `output/backups/rerender-2026-11-28-evening/`); 180 was NOT replaced (the new render was
  worse) and 165 waits for the owner's box decision.
**1006 tests pass.** Commits dd022be and 3cf7543 are pushed; the two fixes above are not committed yet.

### Earlier: Phase 10 autopilot built, twitch_clips in shadow mode (2026-11-28)

Owner: "do all in the md file" (docs/AUTOPILOT_PLAN.md). All five steps built, each
committed; the STATUS section at the end of that file has the details and numbers.
- 10.1 `src/clips/reviews.py` (review_decisions/review_edits), reasons + stages in
  `config/review_reasons.yaml`, review page with reason checkboxes (a reject needs one),
  in-app edits recorded (approval after an edit = "approved with edits"), **Acceptance**
  page (`src/dashboard/acceptance_routes.py`). 122 old decisions imported ("unknown"):
  9/122 accepted without edits (7%); since 11-21: 8/18.
- 10.2 `src/clips/improve.py` (reasons report, replay). Replay: today's editor drops
  109/110 old rejections AND 8/8 approvals → it does not match the owner's taste.
  Cleaned-up clips keep small review files (transcript/QA/contact sheet ≤1568 px).
- 10.3 `src/clips/judge.py` (Haiku 4.5 `models.clip_judge`, contact sheet as an image via
  `llm.ask(images=...)`), `docs/TASTE_GUIDE.md` (owner edits it; read every call). Honest
  test on the newest 30%: agreement 76%, precision 50% at 0.7. ~0.4 cents per clip.
- 10.4 `src/clips/autopilot.py`: `autopilot.mode` shadow (YAML); "on" refused in code until
  the bar; veto window, spot checks, kill switch, status `discarded`, hard rules re-checked
  in `scheduler.claim_delivery`. Judge scores are hidden on the review page (no bias).
  The "credit in the overlay" hard rule blocks every approval while `credit.enabled: false`
  (owner decision needed before "on").
- 10.5 `src/clips/weekly.py` (job `autopilot_weekly`): weekly report + taste-guide proposal
  (Apply/Discard on the Acceptance page; nothing changes without the owner's click).
- Fixes the same night: long follow crops failed to render (FFmpeg formula nesting limit:
  now split in halves, `clip_layout.segments_expression`); supervisor backs off 30 min
  after the $2/day limit refuses an autopilot job; judging jobs reserve only for waiting clips.
- Golden set re-run: 19/23 at first (the camera-only webcam rule refused real webcams next to
  huge game faces and in gameplay→IRL clips); rule replaced by "a steady face in the middle
  of the picture is never a webcam" (`facecam.in_middle_of_picture`). **23/23 golden pass.**
- Fixes from re-rendering the 27 waiting drafts (each with a regression test, golden 23/23 after):
  (1) a lean inside the webcam counts in the stack crop's face area (`face_area(..., webcam_box)`;
  draft 144 cut StableRonaldo's chin: 22 cut frames → 3); (2) a streamer who moves too much to be
  "steady" is still found when a webcam-sized face is in the saved box in ≥30% of frames
  (`faces_inside_box`/`median_face`; draft 156 showed Jason's whole picture), and inside the box a
  face at the usual SIZE counts anywhere — but not while a camera-sized face is on screen
  (`has_camera_sized_face`: crowd faces in Jason's box turned an IRL part into split in the golden
  run); (3) stack: when the head reaches the top of a webcam at the stream's top edge, the facecam
  panel starts 78 rows lower (`clip_layout.lowered_stack_panel`, `FACE_SCREEN_MARGIN` 4% = the
  check's margin), so the face is not under the app's tabs (draft 156: 41 flagged frames → 21).
- Known: a frameless ("head") webcam guess can land on a person sitting still at the side of an IRL
  room (DUB, draft 178: a couch); such boxes are never approved automatically and the clip is
  flagged. Wrong automatic proposals removed: Lacy (toy; a photo in a watched video), Jason (other
  people's webcams), Kai (masked man in an IRL wide shot), DUB (couch).
**990 tests pass.**

### Earlier: recording off, quiet jobs, disk clean-up (2026-11-27 late night)

Owner: turn off recording (`live_recording.enabled: false`; tonight's 14 recorded
pieces still get processed) and the fan is loud. Every job now runs at background
priority (`config/dashboard.yaml jobs.quiet: true` → `worker.run_quietly`: nice 10 +
macOS `taskpolicy -b`, inherited by FFmpeg/Whisper, so work stays on the efficiency
cores; slower but quiet). Bug fixed: `retention.release_published_videos` looked for
status "rejected" but Reject stores "failed", so rejected clips were never cleaned
up; 110 released (excerpts 13→3.2 GB, videos 6.1→1.8 GB). Test renders removed
(golden MP4s regenerate with `pytest -m golden`). ~16 GB freed.
**Editor experiments that did NOT help (same night, measured on the held-out third):**
scout prompt with the editor's four "often missed" kinds (test 11/23 → 9/23 proven moments
found; reverted); more local moments next to the scout's (4/8/12 → test 9/10/11, train
31/32/31: noise, not worth the longer editor call); "rescue" scout picks the editor calls
routine (only 10 of 111 are proven, 9%, vs ~27% of kept clips; would double the review
pile); clip boundaries vs the TikTok posts' (median start +0.4 s, end +6 s, errors both
ways: no single trim rule fixes them). Current settings stay. The next real signal is the
owner's verdicts on the new drafts (`taste.py` feeds them to the editor).
`model_benchmark --stage scout --split test` and `--details` now record clip boundaries.

### Earlier: editor tuned for MORE clips (2026-11-27 night)

The owner wants more clips first and will teach taste by rejecting (the editor already
reads their latest verdicts and notes via `taste.py`). New TikTok collection in the
owner's Chrome (read-only, 16 searches, posts from Nov 18+ with auto-transcripts; one
browser download approved by the owner): `cache/tiktok_moment_watch_all.jsonl` (1,504
posts) → **68 TikTok-proven moments in 35 recordings** (was 35 in 21). Editor benchmark
(`model_benchmark --stage editor`, every third recording held back as test, plus the
owner's 110 rejected clips as the "should reject" side): the editor rejected hot takes,
story scenes the streamer reacts to, reactions to chat/videos about the week's story,
and banter as "routine". Fix: editor prompt says the owner wants more candidates (keep
borderline moments with a modest score) and lists those four kinds with their views;
profile `config/clip_ranking/v4.yaml` (minimum score 62→55, payoff floor 0.55→0.45);
`analysis.max_clips_per_recording` 3→5. Train: proven kept 9/31 → 21/31, clips 34→72.
**Held-out test: proven kept 5/9 → 7/9, clips 15 → 27**, one borderline moment the owner
had rejected came back (counted 3x: three re-cuts). Roll back: profile → v3, cap → 3.
**Approved webcam boxes are now protected (same night):** the live pipeline had
overwritten Jason's and Lacy's approved boxes (a friend's webcam in Jason's new
Valorant stream layout; the plush toy again). Now an approved box is never replaced
automatically: a clip whose webcam is elsewhere shows the whole picture, is flagged,
and the guess is saved as `proposed_facecam`. Streamers with several stream layouts
get extra approved boxes in `other_facecams` (`facecam.add_approved_box`); Jason has
his GTA box (right edge) and his Valorant box (top-left). The stack crop now stays
inside the webcam whenever the face still fits between the text. The 27 waiting
drafts (131-157) were re-rendered with the research layouts and approved boxes.

### Earlier: research layouts + model benchmark (2026-11-27 evening)

**Layouts:** a new study (docs/LAYOUT_RESEARCH.md; `src/clips/layout_research.py`)
of 10,263 saved YouTube Shorts found the most-viewed clips of all 10 streamers FILL
the screen (by eye, 172 top covers: 65% full-frame, 20% stacked split, 8% whole
picture on blur); inside the same channel, filled layouts beat a picture on fill
(stacked 10/12 channels, full-frame 10/16). Bigger faces alone: no signal (30/26).
**The owner chose the research layouts for all streamers** (AskUserQuestion
2026-11-27): every `streamers/<name>.yaml` has `gameplay_mode: stack` (facecam
fills the top 45%, gameplay cut to fill the bottom, caption on the seam, hook above
the face or under the captions) and `camera_only_style: face_crop` (a crop that
pans with ONE main person and cuts on focus changes; crowds and close-ups wider
than the slice keep the whole picture). Face + 15% padding never cut or covered;
golden cases `*_stack`, `*_face_crop`, `lacy_irl_one_person` pass the gate.
**Models:** the owner withdrew the "never Opus" rule and asked for the best model
everywhere. `python -m src.clips.model_benchmark` (TikTok-proven moments): scout —
Sonnet 5.5 low 21/35 (76% of views) beats Fable 5.2 (19, 45%/37%) and Opus 5.5
medium (17, 33%); editor (same shortlists) — Haiku 4.5 kept 7/22 proven moments vs
Fable 5.2 2, Opus 5.5 0, Sonnet 5.5 0. So scout Sonnet 5.5, editor Haiku 4.5
(`models.clip_editor`). Benchmarks cost ~$16. The Max plan covers Claude Code, not
the pipeline's API calls.
**939 tests pass** (+23 golden with `pytest -m golden`, all passing). Supervisor and
dashboard restarted so new clips use the research layouts.
**Webcam boxes approved (owner asked, 2026-11-27):** Claude checked every preview
first. Jason, Adin, Marlon approved as saved; StableRonaldo's and Lacy's auto-saved
boxes were WRONG (on a chat panel / on a plush toy behind Lacy in IRL footage), so
they and Kai were re-detected from gameplay footage, checked, then approved. Fix:
a steady face in the middle of the picture is never taken as a webcam
(`facecam.in_middle_of_picture`; replaced the first fix, "no box when a big camera face
is on screen in ≥50% of frames", which the golden set showed also refused real webcams
in gameplay→IRL clips and GTA's character creator, 2026-11-28). iShowSpeed, Adapt, DDG and DUB have
no footage yet, so no box to approve; their first gameplay clip will be flagged
"needs review" until the owner approves the detected box. **940 tests pass.**

### Earlier: clip master plan completed (2026-11-27)

The owner's `docs/CLIP_MASTER_PLAN.md` (phases 0-9) was completed in one pass; its
STATUS section at the end lists what each phase added, the deliberate deviations
(Pillow captions, 2.5 s dead air, no on-screen credit, Streamlink, permission in
the channel YAML) and the known limits. Key additions: `verify_plan` refuses any
cropping/stretching/face-cutting plan; tall sources shrink to leave room for text
and skip split when it would not enlarge the webcam (4:3, vertical); split keeps
the face + 15% and grows its text band to fit the text; the gameplay now ends at
row 1500 (`split_top_margin` 120, `split_bottom_limit` 1500) so in-game subtitles
stay above TikTok's caption; duplicate webcam blurred by default; facecam-only
payoff push-in (`effects.facecam_zoom: 1.12`); detection confidence (needs review
below 0.75), scene-cut snapping, companions kept, aspect-correct analysis frames,
border must be near the head (Kai's chat panel), saved box wins over a face in a
watched stream (Jason); profile fields `facecam_type`, `hide_facecam_in_gameplay`,
`gameplay_mode` (opt-in `focus`), `approved_at`; gate = 6-moment sheets with
safe-zone/text/face outlines, face check ~4×/s over the whole clip (cut only
counts on sides we cropped), safe-zone + credit checks, `<video>.qa.json`;
titles always shrink to fit the safe width; review page: layout picker + "Quality
gate and layout" section; publishing refuses clips that add nothing
(`decisions.clip_value_added`); `tag-report` (A/B proposals need 10+ posts per
group). **Golden set:** `tests/golden/expected.yaml` (14 real cases),
`python -m src.clips.golden sources|run|broken`, `pytest -m golden` (skipped by
default via `pytest.ini`). Run it after every change to detection, layout or rendering.

### Earlier: layout redesign — the stream is never cropped (2026-11-27)

**Owner rule: nothing from the original stream may ever be cut off.** Layouts are
`split` (webcam box enlarged on top, uncropped; the complete stream 1080 wide below,
16:9 → 1080x608; hook + captions in the band between), `fit` (camera only) and
`full` (gameplay, no webcam) = whole frame on a blurred copy; `face_crop` is opt-in
only. The old center-crop, fixed facecam crop, face/square crops and payoff zoom are
gone (zoom only works in face_crop; `effects.payoff_zoom: 1.0`). Modules:
`src/video/clip_layout.py` (maths + FFmpeg graph, multi-layout clips),
`src/clips/facecam.py` (YuNet every 2 s, webcam box, split/fit/full per part,
smoothing, profiles `streamers/<username>.yaml`), `src/clips/layout_check.py`
(required after every render: output vs source frames, contact sheet
`<video>.layout.png`, failures → "Needs review: …" warning), `src/clips/layout_preview.py`
(`layout-preview` / `layout-approve` CLI). `framing.py` now only holds the face tools.
Profiles for jasontheween and adinross exist with `approved: false` — only the owner
approves them. See docs/stream-clips.md "Layouts".

### Earlier: clip quality overhaul (2026-11-20)

The owner's "current to do" brief (13 phases: research → framing → selection →
trimming → captions → titles → streamer culture → QA → improvement loop) was
implemented, tested on real footage and the brief file deleted. Read
`docs/VIRAL_CONTENT_RESEARCH.md` (what was measured, sources, limits) and the
"How moments are chosen and edited" section of `docs/stream-clips.md` first.
New modules: `src/clips/{research,audio_events,ranking,editor,titles,trimming,
caption_check,framing,production,qa,decisions,feedback}.py`; profile
`config/clip_ranking/v1.yaml`; dependency `opencv-python-headless` (YuNet face
model auto-downloaded to `models/face/`, CED-tiny sound model to
`models/audio_tagging/`). The editor model costs ~1–2 cents per recorded hour
(it replaces the per-clip title calls). Publishing stays dry-run, owner approval
stays on. The dashboard navigation was regrouped (Clips / Results / Settings),
the clips page redesigned (status cards, why each clip was kept or skipped) and
video pages show a "Why this clip" panel. Stale files removed (see Current phase).

**Live recording resumed 2026-11-23** at the owner's request (`live_recording.enabled:
true`, now in 30-minute pieces). The supervisor was restarted (`launchctl kickstart -k
gui/$UID/com.shortsengine.clips`) so it runs the new ranking code. Set `enabled: false`
to stop; the supervisor stops running captures within ~20 s. (It was stopped 2026-11-21.)

Earlier history (rolling recorder built 2026-11-19, local pilot and acquisition
phase 2026-11-18) is in the Current phase entries below and in
`docs/live-recording.md` / `docs/local-recording-pilot.md`. The owner chose a
$25/month always-on budget for later; nothing is deployed yet (Linux/Docker next).
The owner set aside the official-API-only rule for Streamlink recording of
configured, approved public streams; keep all credential, cost and publishing
safeguards. Do not repeat requests for Jason's account. Accounts (2026-11-19):
YouTube NewsMadeSimple and TikTok newssimplified60 are connected to `twitch_clips`;
Instagram newsmadesimple60s stays with `news` (DB backup in `cache/backups/`).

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

Always choose the tool that is **most widely used in the industry** for that job. The
goal is a portfolio that shows the same stack a hiring manager at an AI company or top
tech company would expect to see. When a simpler but less standard tool would work,
use the standard one and note why.

- **Language:** Python 3.12+ (PyAV 19 needs it) — the dominant language for AI/ML and backend work.
- **LLM:** Anthropic API (Claude) via the official `anthropic` Python SDK. All LLM
  calls go through one small module (`llm.py`) so the provider can be swapped and
  costs can be tracked in one place.
- **Data validation:** `pydantic` — the standard for data models and config parsing
  in Python; used heavily in FastAPI and AI pipelines at real companies.
- **Web framework:** `FastAPI` — the fastest-growing Python API framework; async,
  OpenAPI docs generated automatically, used by companies like Netflix and Uber.
- **Database:** SQLite for local dev, PostgreSQL for production. Access via raw SQL
  (not an ORM) so the queries are readable and easy to explain.
- **Frontend:** server-rendered pages (FastAPI + Jinja2 templates, plain CSS and a little
  JavaScript in `src/dashboard/static/`). React + TypeScript was the original plan; the
  simpler option was chosen so every page stays easy to explain (revisit if wanted).
- **Video:** FFmpeg (industry standard for video processing) + `edge-tts` (free
  neural TTS; swap for ElevenLabs later if quality needs to improve).
- **Testing:** `pytest` — the standard Python test framework.
- **CI/CD (Phase 7):** GitHub Actions — the most common CI system; free for public
  repos and expected knowledge in most engineering interviews.
- **Containerisation (Phase 7):** Docker — standard for reproducible deployments;
  knowing Docker is expected at almost every SWE role.
- **News sources:** Public RSS feeds via `feedparser`.
- **Config:** YAML files, one per channel. Secrets in `.env` via `python-dotenv`.
- **Dependencies:** `requirements.txt`; use a virtual environment (`.venv`).

**Rule:** Before picking any library, check that it is the most-used option for that
job (by GitHub stars, PyPI downloads, or industry surveys such as the Stack Overflow
Developer Survey). If a less popular library is chosen for a good reason (e.g. cost,
licence), add a comment explaining the trade-off.

## Folder structure

```
shortsengine/
  CLAUDE.md
  README.md
  requirements.txt
  .env.example          # lists required keys, no real values
  channels/             # one YAML config per channel
  streamers/            # per-streamer layout profiles (webcam box, default layout, approved)
  config/               # shared settings, e.g. pricing.yaml (model prices)
  src/
    sources/            # fetching news / clips (rss.py, twitch.py later)
    generation/         # script writing (llm.py, prompts.py)
    video/              # voiceover, captions, rendering
      animation/        # animated video engine (storyboard, footage, scenes, renderer)
    publishing/         # TikTok / Instagram APIs
    clips/              # clips channel type (Twitch highlights): python -m src.clips
    storage/            # database models and queries
    analytics/          # statistics, feedback loop, account health
    dashboard/          # the private website (FastAPI + Jinja2), background jobs
    main.py             # command-line entry point (news channel)
  docs/                 # operating guides, plans (clip master plan, autopilot), research reports
  output/               # generated scripts / videos (git-ignored)
  cache/                # cached articles and LLM results (git-ignored)
  _to_delete/           # cleanup holding folder (git-ignored; safe to delete)
  tests/
```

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

**Clip master plan (2026-11-27, Claude Code):** see "Latest" above and the STATUS
section of `docs/CLIP_MASTER_PLAN.md`. Found on real footage by the golden scan and
fixed with regression tests: Kai Cenat's webcam box included the chat panel under
it; Jason watching another stream re-detected his webcam on the watched face;
vertical sources were squashed before face detection; a long word in the hook ran
into the side buttons; a tall "box" hook fell into TikTok's caption area; IRL faces
cut by the camera's own edge were blamed on the layout. Golden run: 14/14 cases get
their expected layouts and pass the gate; the broken render (hidden 30% crop +
captions on the face) fails with reasons. Nothing paid was called. Supervisor and
dashboard restarted to load the changes (live captures kept running). **928 tests
pass** (+15 golden tests with `pytest -m golden`).

**Layout redesign (2026-11-27, Claude Code):** the owner reported Jason's face cut off
at the side and the gameplay cropped and asked for a redesign under the rule above.
- *Causes found:* (1) Jason's fixed facecam box was measured on the 2026-11-18 pilot
  (x 0.777, y 0.56); his camera has since moved up the right edge, so `split` showed
  his chest and cut his face, and the gameplay panel was a centre slice of the stream.
  (2) His latest clip (video 128, IRL, fit-blur) was cut by the 1.1x payoff zoom: the
  last 1.5 s lost the man at the left edge and the viewer counter.
- *Built:* layouts split/fit/full/face_crop (`clip_layout.py`), webcam detection +
  per-part labels + smoothing + profiles (`facecam.py`), required after-render check
  with contact sheets (`layout_check.py`), `layout-preview`/`layout-approve` commands,
  video page shows the contact sheet and a "Needs review" notice, the sheet is deleted
  with its video. QA's old face/framing checks and the fit-blur repair loop were
  replaced by the layout check results (non-critical: review, not rejection).
  `qa.max_repairs` removed; streamer `facecam`/`layout` YAML keys removed (profiles
  replace them).
- *Real-footage test (no paid calls):* Jason gameplay (clip 8798) split, Jason's latest
  IRL clip (12784) fit, a gameplay-only CC BY-SA 4.0 video (0 A.D., Wikimedia Commons,
  scratch only, never published) full, Adin (bordered webcam) split, and a joined
  Jason→gameplay source that switches split→full at 12.0 s: all checks passed (picture
  match 0.95–1.00 vs 0.51–0.86 for a 5%-cropped copy). Samples: `output/layout_test/`.
  Video 128 was re-rendered in place with the new pipeline (old files in
  `output/backups/layout-redesign-2026-11-27/`); its status (failed) was not changed.
- Supervisor and dashboard restarted. **860 tests pass** (24 new in
  `tests/test_layout_system.py`, layout maths rewritten in `tests/test_clip_layout.py`).

**Editor fix + credits alert (2026-11-25 evening, Claude Code):** the owner asked to finish the model switch, then fix the editor and add an out-of-credits warning. (The owner's 11-25 "never use Opus" rule was withdrawn on 2026-11-27: use whichever model gives the best results, decided by benchmark.)
- *Editor model:* Haiku 4.5 stays (Sonnet/Opus test, numbers in the entry below).
- *Why the editor rejected proven moments:* nearly all TikTok-proven moments were about GTA 6, which had just come out. The editor called story-beat reactions "NPC dialogue" and hot takes "just commentary", and Haiku's knowledge predates the game.
- *Fix:* channel YAML `current_topics` (name, note, `until` date; skipped after that date) is sent as a "Right now" list in front of each editor call (`editor.current_topics_text`). The prompt now says first reactions to big story beats are story moments, a bold opinion counts as the event (surprise = how bold the take is), and a famous person showing up counts. Routine missions/driving with no reaction are still rejected.
- *Result (same 21 recordings, Haiku 4.5, ~$0.40):* proven moments kept 4/24 → 10/23; other moments kept 19/159 → 30/160; final clips 19 → 29, proven finals 4 → 8 (1% → 11% of proven views). Still rejected: the 1.2M "streamers ping Maya" moment, the 307K "crack Lucia video" and 247K Mattia reaction (both borderline).
- *Known, not changed:* the editor keeps explicit sex talk (Lacy, recording 20) before and after this change; owner to decide on a content rule.
- *Out of credits:* `llm.py` turns Anthropic's "credit balance is too low" error into `OutOfCreditsError` and writes `cache/alerts/out_of_credits.json`; every dashboard page shows a red banner while it exists; the next successful paid call removes it. (The owner has auto-refill on.)
- Supervisor and dashboard restarted to load the changes. **839 tests pass.**

**Scout + audience benchmark (2026-11-25, Claude Code):** the owner asked to keep researching online and improving the clipper (recording stays on).
- *New benchmark* `src/clips/moment_benchmark.py`: TikTok posts of moments from OUR recordings are matched to our Whisper transcripts. Matching uses shared 3-word phrases, ignoring phrases heard on 2+ streamers' streams (GTA dialogue). Then it checks whether the ranker's pool/shortlist contained them. Posts were collected read-only in the owner's Chrome (TikTok search, auto-transcripts), saved to git-ignored `cache/tiktok_moment_watch.jsonl`. Run: `python -m src.clips.moment_benchmark --tiktok cache/tiktok_moment_watch.jsonl`.
- *Finding:* local signals put only 6/24 TikTok-proven moments (23% of their views) in the shortlist; most sat 15th-40th of ~100 candidates. Many were hot takes about the week's story (Ron: GTA 6 "not better than GTA 5", 188K) or famous people (Maya Higa lurking, 1.2M). Twitch viewer clips favour in-game hype (screams predict a Twitch clip), so they only mark "something happened". A less saturated chat score did not help (rejected). Content-only local scoring is close to random on Twitch viewer clips.
- *New scout* `src/clips/scout.py`: the clip_pick model (Haiku) skims the whole chunk transcript once and nominates up to `ranking.scout_moments` (6) moments. `ranking.add_scout_candidates` adds them to the local top `local_moments_with_scout` (4), so the editor reads up to 10. Benchmark (prompt de-leaked): 65% of proven views reach the editor vs 23%. Cost ≈ +1.5 cents per 30-min chunk (scout ~0.6 c + longer editor call); `scout_moments: 0` turns it off. Job allowances now budget the editor and scout calls (`jobs.clip_ranking_steps`). Decision logs record `found_by`/`scout_why`.
- *Evidence kept:* `live_recorder.save_chunk_evidence` writes `cache/clips/evidence/recording_<id>.json` (clock log + viewer clips with views) for future benchmark runs, since raw video and clock logs are deleted.
- *Scout model:* the owner asked to use Sonnet/Opus if better. Benchmark on 35 proven moments (21 recordings, low effort): Sonnet 5.5 22/35 (79% of views), Haiku 4.5 11/35 (58%), Opus 5.5 19/35 (43%), Haiku 5.5 14/35 (31%). So `models.clip_scout: claude-sonnet-5-5` (`llm.clip_scout_effort: low`, `clip_scout_max_tokens: 4000`; ~1.3 cents per 30-min chunk). New prices in `config/pricing.yaml`. The editor stays on Haiku 4.5. Editor test (2026-11-25, same Sonnet-scout shortlists on 21 recordings, 183 moments): proven moments kept Haiku 4.5 4/24, Sonnet 5.5 (low) 3/23, Opus 5.5 (low) 4/20; final clips 19 / 2 / 6, proven finals 4 / 0 / 0; ~1.5 / 3 / 7 cents per call. No model is better; all reject most TikTok-proven moments, so the editor's criteria (prompt) are the bottleneck, not the model.
- Open idea: the editor rejected Kai's GTA 6 "Mattia betrayal" moment (247K + 48K on TikTok) as NPC dialogue; in a launch week a big story reaction may deserve an exception.
**832 tests pass** (7 new in `tests/test_scout_and_benchmark.py`, 1 in `test_live_recorder.py`).

**Clipper uses the watching lessons + recording back on (2026-11-23, Claude Code):** the owner ended the watching (about 13,900 TikTok clips; a YouTube Shorts watcher was built but stopped after 8 clean Shorts, rows kept in git-ignored `cache/youtube_*.jsonl`) and asked to apply what was learned. Changes:
- **Faces now help choose the shortlist.** Before, faces were only marks for the editor *after* the 6 moments were picked by sound/laughter scores, which did not predict views. Now `recordings.rank_moments` proposes `ranking.face_pool_size` (10) moments, reads faces once (`candidate_face_tracks`), re-ranks with `ranking.rerank_with_faces` and keeps the best 6; the same readings make the editor marks. `face_evidence` gives each window its peak surprise and its share of pictures with 2+ faces. Profile `face_weights` say how much they count (surprise 25% of the local surprise score, 2+ faces 15% of conversation). A laughing face is not scored.
- **Profile `config/clip_ranking/v3.yaml`** = v2 + `face_weights` + longer preferred lengths (reaction/gameplay 20-50 s; breakouts averaged ~40 s vs flops ~33 s). Roll back by pointing `ranking.profile` at v2.yaml.
- **Faster drafts:** `live_recording.chunk_minutes` 60 → 30 (the first post of a moment usually wins, 61 of 102 pairs).
- The editor prompt now says breakouts averaged ~40 s vs flops ~33 s.
- Out-of-sample result at the end of watching (91 accounts, 5,754 clips): length 62/29, peak surprise 58/33, biggest breakouts talk less 24/51 (flops higher), 2+ faces 44/31 (5x level); laughing faces and loud wordless seconds showed no signal.
- **Sound model vs views (116 accounts, `TIKTOK_CONTENT_RESEARCH.md` 2.4f):** heard laughter no signal (56/60), screams went with FLOPS (39/77), gasps with breakouts (74/42). v3 profile sound rules (`ranking.sound_rules`): `laughter_humor_share: 0.3` (was 0.65), `shock_sounds: [gasp]` (was scream/gasp/cheer), `reaction_beat_bonus: 0` (was 0.15; loud gaps still never count as dead air). Older profiles keep the old rules.
- **Titles** (`titles.title_score`): "in GTA" −10 (flop phrase, YouTube study); +8 when a title names another person from the editor's "who".
- **Packaging:** the `broad` hashtag option (#funny #fyp) is no longer tried (generic tags made no difference); `people` stays.
- Editor prompt carries the final numbers, the screaming finding and asks titles to name the other person or story. Research doc section 3a lists every change.
- Follow-ups after a real-footage check (Jason recording 2, no editor call): overlapping moments are now face-read once (`recordings.merge_ranges`; 80 s → 40 s on 4 min of footage), a moment with no visible face gets the pool's median face values (`ranking.typical_face_values`) so gameplay-only moments are not favoured, and a gasp heard (≥0.3) is now also a place to look for moments (`ranking.event_times`). README and `docs/stream-clips.md` point at profile v3.
**824 tests pass** (12 new in `tests/test_reaction_beats.py`).

**TikTok watching, round 3 (2026-11-21, Claude Code; ongoing until the owner says stop):** the owner asked Claude to keep watching streamer clips to learn what to clip (dying laughing, super shocked...). The watcher tab reads each clip's transcript and sound in memory. Our sound model (`audio_events`) tags each second, and faces are read twice a second with the new free FER+ model. Only numbers are kept: `cache/tiktok_watch_raw.jsonl`, `tiktok_faces.jsonl` and `tiktok_sound_tags.jsonl`, with gz copies in `docs/research/`. Rules are summarised in **`docs/CLIP_PLAYBOOK.md`**. Findings:
- On 1,209 fresh clips, "less talking" replicated (flops talked more in 20 of 24 accounts); "loud" gaps were weaker evidence than the first sample showed.
- A laughing face alone does not predict a hit. A real-life shock does (42% vs 10% of shocked moments); in-game hype was mostly in flops (33% vs 5%).
- CED-tiny misses most laughs under game sound.

Code changes:
- `ranking.py`: loud/laughing gaps are reaction beats, not dead air.
- `trimming.py`: keeps loud gaps (`production.volume_for`).
- `editor.py`: marks "(no words for N s, loud: a reaction)" and adds the TikTok lessons to its prompt.
- New `src/clips/expressions.py` (FER+, sha256-pinned, `models/expression/`); it is not yet used in scoring (face evidence alone was weak).

Later in the same round, 20 unseen clip accounts were listed by slowly scrolling their profiles (TikTok rate-limits profile lists: about 1 in 3 loads works, with ~40 s rests) and watched (1,334 clips).
- "Hits talk less" did NOT replicate there. Longer clips (15/5), a beat after the last word (14/6) and quiet pauses (13/7) did.
- Changes made: `trimming.max_dead_air_seconds` 1.4 → 2.5; `clips.moment_max_seconds` 60 → 90; longer preferred lengths in `config/clip_ranking/v2.yaml`; editor guidance 20-60 s (story up to 90).
- Analysis module: `src/clips/tiktok_watch_research.py`.
- On 31 unseen accounts the face signals held up: higher peak surprise in 21/10, more laughing-face moments in 20/11. On 60 unseen accounts (3,779 clips, 2026-11-22) surprise still held (40/20) but laughing-face counts became a tie (30/30), so the editor prompt now says a laughing face alone is not evidence. Music-only clips are 20% of 100x+ breakouts vs ~12% elsewhere (a long shot the transcript-based picker cannot find yet). A blind re-test on 45 fresh account pairs found that the type of moment alone does not separate an account's best clip from its worst. Hits were tied to people and stories viewers already follow, and their captions tagged more of the other people and topics (88/35 accounts). So the editor prompt now weighs who/what story first, and packaging has a new `people` hashtag option (the streamer, then other named people from the editor's "who"). **812 tests pass.** So `ranking.face_reactions: true` now has the editor see `(face: laughing hard)` / `(face: shocked)` marks. These come from `expressions.read_face_track` (full-HD frames once a second, ~6 s CPU per minute) via `recordings.candidate_face_marks`.

**810 tests pass.**

**TikTok research part 2: inside the videos (2026-11-21, Claude Code):** the owner asked what the best videos actually *contain* (not titles/captions), focused on streamer clips. Each account's own hits (2x+ usual), flops (≤0.6x) and typical videos were measured in the owner's Chrome. The data is TikTok auto-transcripts, file facts, 4 frames/s shrunk to numbers and the sound level every 0.1 s. Only numbers were kept, no video files. Claude also coded labels blind. Sample: 1,280 videos, 624 from 33 streamer-clip accounts. Report: **`docs/TIKTOK_CONTENT_RESEARCH.md`**. Script: `python -m src.clips.tiktok_content_research --labels docs/research/tiktok_visual_labels_2026-11-21.json` (`tests/test_tiktok_content_research.py`). Transcripts are in git-ignored `cache/tiktok_content_raw.jsonl`, with a copy in `cache/backups/`. Findings:
- Each account's hits and flops share the same format (layout, captions, banner, editing, cuts, loudness).
- Hits have more **loud wordless stretches** (laughing/screaming/noise): 0.64 vs 0.35 per 30 s, higher in 22 of 25 accounts. They also talk less (70% vs 82% of the clip).
- Talking openings are about 3x more common in flops.
- From the words alone hits and flops were hard to tell apart; they differed by being tied to the week's story.
- Posting the same moment first leaned towards winning: 61 of 102 pairs within 6 h.
- `ranking.py` pacing currently penalises all gaps >1.5 s as dead air, including the loud reaction gaps hits have more of. The proposals in section 3 are for the owner to decide; nothing in the pipeline was changed.

**TikTok research (2026-11-21 overnight, Claude Code):** the owner asked for research on what gets the most views, comments and shares on TikTok (all genres, not only streamers), using their logged-in personal account in Chrome. Read-only browsing; public numbers TikTok sends to the page were saved (no video files, no likes/follows). Data: `docs/research/tiktok_videos_2026-11-21.jsonl` (~21K videos: For You feed, 25 searches, 66 creator profiles). Script: `python -m src.clips.tiktok_research <jsonl>` (`src/clips/tiktok_research.py`, `tests/test_tiktok_research.py`), tables in `docs/research/tiktok_analysis.md`. Report: **`docs/TIKTOK_RESEARCH.md`**. Main findings:
- For streamer clips (34 accounts, each compared with itself within ±10 days), 10-30 s is the weakest length and 90-180 s the strongest (1.73x). Long breakouts are complete stories, short ones single instants.
- Shares, not comments, go with bigger reach.
- Caption style makes ~no difference; who and what is in the clip does.
- The owner's feed is 86% accounts under 100K followers.
Nothing in the pipeline was changed; the proposals in section 3 of the report are for the owner to decide. Live recording was stopped earlier the same night at the owner's request.

**Keep the Mac awake while working (2026-11-20 night, Claude Code):** the Mac sleeps after 1 minute idle, which stops recording. `src/clips/keep_awake.py` starts the built-in `caffeinate -i -s -w <pid>` for every live capture (`live_capture.record`) and every non-dry clip pipeline job (`automation.run_pipeline`). It ends with that process, and no system setting is changed. A closed lid still sleeps the Mac unless it is plugged in with an external display. After a reboot the launchd agents (RunAtLoad + KeepAlive) restart the supervisor and dashboard at login. **759 tests pass.**

**TikTok results feed the learning (2026-11-20 night, Claude Code):** the existing TikTok connection (newssimplified60, scope video.list already granted) can list the account's own posts. `src/clips/tiktok_posts.py` matches hand-posted TikToks to clips by caption (the pasted Final caption starts with the title) and timing, then saves them in `platform_posts`. Unclear or ambiguous posts are skipped, not guessed. The daily collector (`analytics/accounts.collect_account` → `link_hand_posted_tiktoks`) runs this before reading statistics, so TikTok views now count in `packaging`/`feedback`, compared with each platform's own median. First run: video 8 (Roblox, 2 views) and video 124 (roast) were linked. Two older posts with owner-written captions could not be matched. **758 tests pass.**

**Packaging experiments (2026-11-20 night, Claude Code):** the owner wants packaging to keep varying and learn from past posts until a successful combination is found.
- *Module:* `src/clips/packaging.py` is a Thompson-sampling bandit over six dimensions: title_emoji (none/one), title_case (natural/lowercase), hashtags (minimal/game/broad), caption_style (punch/clean), context_line (whole/opening) and description (summary/question). The editor model now also writes a viewer `question`.
- *Learning rule:* each option gets `explore_min_tries` (3) forced tries first. Only posts at least 48 h old count. A post counts as a success when its views/day are at or above the channel median on that platform, reusing `feedback.published_clips`. The title emoji and casing are read from the title as actually posted.
- *Records:* the choice and its reasons are saved in `decision_json.packaging` and `metadata.packaging`. `production.produce_clip` applies the caption style and context-line time per clip (`render_overrides`).
- *Report:* `feedback` prints per-option results, the chance each option is best, and a WINNER once it is at least 95% likely to be best.
- *Limit:* only YouTube statistics are available. TikTok needs the Display API `video.list` scope on the TikTok app. **756 tests pass.**

**Focus streamers (2026-11-20 night, Claude Code):** the owner wants only these recorded, always, whenever they are live: jasontheween, stableronaldo, lacy, adapt, kaicenat, ddg (Twitch), ishowspeed (YouTube), adinross (Kick), marlon, and DUB (`notquitelikedub`, confirmed by the owner). Silky is disabled. YouTube live is now supported: `platform: youtube`, Streamlink records `youtube.com/@handle/live`, the live check is `live_recorder.streamlink_is_live`, credit is `youtube.com/@handle`, and there is no clip discovery. Recorder settings: `max_concurrent: 10`, `max_hours_per_streamer_per_day: 24`, `automation.poll_seconds: 120`. The disk guards (start at 20 GB, stop at 10 GB free) still apply. `automation.max_uploads_per_day: 100` (owner posts ~5/day by hand; the YouTube quota still caps at ~6). **749 tests pass.**

**Owner feedback on drafts 121-123 (2026-11-20 night, Claude Code):**
- *Owner's verdicts:* "dig a hole" (11 s) was horrible and far too short. The roast was decent but started dry and missed the best part at the end. The balding clip was good but cut off mid-sentence.
- *Scores:* they did not match the owner's taste (the disliked clip scored 73, the liked ones 64-68).
- *Length:* `clips.moment_min_seconds` is now 18, and the v2 lengths are reaction/gameplay 18-35 and awkward 18-45.
- *Endings:* `ranking.apply_boundaries` extends a mid-sentence end to the end of that sentence (up to +8 s; `ends_cleanly` keeps clean ends).
- *Openings:* `skip_leading_fragment` stops a clip opening on the tail of an earlier sentence. `ends_sentence_word` ignores Whisper's "face.-" dashes.
- *Editor input:* the editor sees 15 s after each window, is told to end after the last funny line on a finished sentence, and gets a taste block (`src/clips/taste.py`). That block holds the rules and examples from `config/owner_taste.yaml` plus the latest approved/posted (liked) and rejected (disliked) clips with reviewer notes.
- *Threshold:* v2 `minimum_score` is now 62 (66 dropped a liked moment).
- *Drafts:* 122 was re-cut to 29.6-68.2 s (ends on "say it how you want"). New draft 124 (roast, recording 48) runs 73.9-116.0 s: it opens on "I hate fat people, bro" and keeps the ending.
- *Notes:* rejected videos count as dislikes in the taste block, so a short reject note helps. Cost was $0.015. **747 tests pass.**

**Dashboard redesign reverted (2026-11-20 night, Claude Code):** the owner preferred the old website. `src/dashboard/` is back to the committed version, with the redesign saved as `output/backups/dashboard-redesign-2026-11-20.patch`. The owner's plan: get the clip algorithm right first, then fix the dashboard. Any dashboard/review-queue redesign described in the entries below is NOT live. The 3 v2 samples are now real drafts in the review queue: videos 121-123 (recordings 46, 47, 48; cached AI answers, $0). **741 tests pass.**

**Second research round + stricter, punchier clips (2026-11-20 evening, Claude Code):** the owner said the clips were not funny and had rejected 105 of them. A within-channel study (`python -m src.clips.research --channels-from …`; 10,263 Shorts from 78 clip channels, `docs/research/youtube_channels_2026-11-20.json.gz`) found that a channel's best and worst quarters have the same lengths and title/caption style, so the moment is what matters. "in GTA" titles were 2.6x more common among flops, and generic hashtags 3-6x. 16 more videos were watched frame by frame (13 hits, 3 flops); see `docs/VIRAL_CONTENT_RESEARCH.md` section 9. Changes:
- The editor prompt carries this evidence and must name the unexpected `event`.
- Profile `config/clip_ranking/v2.yaml` is active (surprise 25, pacing 5, minimum 66, payoff floor 0.55, model share 0.85, `require_event`); roll back by pointing at v1.
- Caption style `punch` (1-2 capital words, no full stops, other speakers in `other_speaker_color`).
- The context line stays up the whole clip (`hook_title.seconds: 0`, `style: outline`), sitting just under the face seam; captions sit mid-gameplay.
- `captions.sound_labels` (*LAUGHING*/*SCREAMING* from the sound model when nobody talks).
- `effects.payoff_zoom: 1.1` (push-in on the reaction) and an optional `payoff_black_white`.
- Channel hashtags are now only #twitch/#kick (the platform is filtered).
- `remap_words` keeps speaker and bleep marks.
- The review queue was rebuilt as a grid of playable 9:16 clips with status tabs, counts, why each was chosen and inline Approve/Reject.
Real test (same 12 sources, $0.08): v2 kept 3 (StableRonaldo: "Lucia tells him to dig a hole" 10.6 s; hairline "growth spurt" 32.8 s; thirst-traps roast 37.1 s). It rejected every GTA-NPC/calm moment with reasons. Samples are in `output/overhaul_test/clips/`, earlier rounds in `round2_before/`. Known: NPC lines can still be captioned when the voice check is unsure. **741 tests pass.**

**Posting limit (2026-11-20, Claude Code):** posting video 118 said "already sent or not ready"; the real cause was `automation.max_uploads_per_day: 3` (3 sent that day). The owner asked for a higher limit: now 6 (YouTube's default 10,000-unit quota ≈ 6 uploads at 1,600 each). The skip message now states the real reason (`scheduler.delivery_block_reason`: daily limit, not approved, quality failed, already sent, job running). **736 tests pass.**

**Clip quality overhaul (2026-11-20, Claude Code):** the owner's 13-phase brief.
*Research:* `docs/VIRAL_CONTENT_RESEARCH.md` + `docs/research/youtube_shorts_2026-11-20.json`
(130 Shorts via YouTube Data API: median 27.5 s, 58% of titles start with the name,
73% have an emoji, 6% all-lowercase; 5 videos watched frame by frame: facecam on top,
1–3-word captions on the seam; ~25 GitHub repos inspected; TikTok/retention data not
accessible). *Code:* see the Latest section for modules. Ranking weights 25/20/15/15/
10/10/5 in `config/clip_ranking/v1.yaml` (A/B via `ranking.ab_profile`; feedback
suggests ±15% changes only after ≥20 published clips, never auto-applied). Editor model
= `models.clip_pick` (Haiku 4.5), one call per recording, transcript treated as data,
told not to guess pronouns; titles scored by rules (clickbait list, caps/emoji limits,
invented names/numbers, guessed pronouns, repeated formulas; quote fallback). Captions:
style `clean`, `other_voices: exchange`, Whisper hallucination/loop/unheard-word removal,
joining dashes stripped. Framing: YuNet steady-face detection → split (face top) /
face-crop / face-square / fit-blur with head-safety + text-on-face checks; Jason's moved
camera is now found automatically. QA (`src/clips/qa.py`) rejects (status `skipped`,
no retry loop) or flags; one fit-blur repair. Decision log: `clips.decision_json`,
`<video>.decision.json`, `output/clip_decisions/<channel>.jsonl`; CLI `decisions`,
`feedback`; dashboard "Why this clip" panel. `clips.moment_min_seconds` 20 → 10.
*Real-footage test* (DB copy; 12 sources: a 7.5-min StableRonaldo chunk + 11 saved
excerpts of Jason, Marlon, StableRonaldo, Lacy, Kai Cenat, Adin Ross): old pipeline
had made 14 clips from these (scores 82–97, 35–60 s, every title "Name CAPS-VERB…",
fit-blur for everyone but Jason). New: 6 clips kept (19–55 s, scores 64–74, QA 96–100),
6 sources skipped with written reasons (NPC dialogue, no payoff, garbled); 12 editor
calls cost $0.07; a second run kept 7 — model judgement varies run to run. Samples:
`output/overhaul_test/clips/` (git-ignored; each with `.decision.json`). Before/after
titles e.g. "StableRonaldo PRANKS with fake actors in trunk" → "StableRonaldo claims the
trunk screams are paid actors"; "Lacy gets weed that smells like RACCOONS" → "lacy tried
bringing weed that smells like raccoons". *Dashboard:* sidebar grouped (Clips / Results /
Settings) with review count, live/review status bar, one logout, clips page rebuilt
(status cards, kept/skipped reasoning, tools folded), /clips goes straight to the only
clips channel, news "+ New video" buttons removed from library/activity (still on the
news channel page), negative money shown as -$x. *Clean-up:* removed
TODAY_LAUNCH_CHECKLIST.md, docs/clips-handoff.md, docs/video-acquisition-plan.md;
moved `output/local_recording_probe/` + empty demo folders to
`~/.Trash/shortsengine-cleanup-20261120/` and test artefacts to
`~/.Trash/shortsengine-overhaul-test-20261120/`. Known: cv2 and PyAV both bundle
libavdevice (harmless objc warning; no camera capture is used). **736 tests pass**
(50 new in `tests/test_clip_overhaul.py`).

**Silent bleeps (2026-11-20, Claude Code):** owner wanted swear words removed without
added noise. `bleep.volume` may now be 0 (was ≥0.1): the word is faded out and muted
(8 ms fades) with no tone; `beep_levels_db` records None. Twitch YAML set to 0. Existing
drafts keep their old 0.4 beeps until re-rendered. TikTok "succeeded" deliveries (videos
8, 10) are inbox uploads that never appeared in the owner's app; Direct Post is not
available for this kind of private upload tool (see the 2026-11-17 notes). **686 tests pass.**

**Streamer-only captions (2026-11-19, Claude Code):** Whisper split "[MUSIC PLAYING]"
into two words and only the first was dropped, so "PLAYING]" reached captions (and
"Cheering)" a title); `transcribe.remove_sound_labels` now drops whole labels, including
in already-cached transcripts. New `src/clips/speaker_filter.py` (sherpa-onnx 2.0.2 +
WeSpeaker CAM++ English ONNX, 29 MB, sha256-pinned, auto-downloaded to `models/speaker/`):
~2 s speech pieces → voice fingerprints → main voice (robust re-averaging) checked against
a saved per-streamer profile (`cache/clips/voices/`); pieces below
`captions.voice_match_min` (0.6) are left out of captions only (audio and bleeps
unchanged); never hides more than half a clip's words. On the 6 live clips the voice
scores were mostly 0.75–0.99 (the streamers themselves); borderline pieces 0.56–0.65 are
uncertain without owner listening. Videos 9–14 re-rendered (gate passed, no warnings).
**685 tests pass.** Kai Cenat/StableRonaldo have no facecam box yet, so they use fit-blur.

**Owner review + names + news cleanup (2026-11-19, Claude Code):** `require_approval: true`
(owner approves every clip); the 6 auto-approved live clips (videos 9–14, never sent)
returned to drafted. Streamers have `display_name` (Kai Cenat, Adin Ross, StableRonaldo,
Adapt, Marlon, Lacy, Jason, Silky); the hook prompt names them and
`moments.title_with_name` guarantees it ("Streamer" → name, otherwise "Name: title").
Videos 9–14 retitled. All 7 news video records deleted via `delete_video_record` (25 cost
events kept, unlinked); news output/caches, synthetic demo outputs and 4 unused demo
recordings moved to `~/.Trash/shortsengine-cleanup-20261119-160638` (562 MB; recoverable).
DB backups in `cache/backups/`. Historical evidence paths below that point at those demo
folders now live in that Trash folder. The news channel YAML and accounts are kept.

**First real clip uploads (2026-11-19, Claude Code):** draft 8 posted with "Post now".
YouTube upload succeeded (private, as then configured; the connection only has
`youtube.upload` + `youtube.readonly`, so existing videos cannot be made public by the
app). Owner chose public uploads: `youtube.privacy: public`. TikTok inbox init failed with
HTTP 400 for the 44.8 MB file (one declared 32 MiB chunk); `chunk_plan` now sends files up
to 64 MiB as a single chunk (chunk_size = file size) and the error now includes TikTok's
code/message. Retry succeeded: draft in the TikTok inbox. **677 tests pass.**
TikTok inbox drafts never appeared in the owner's app (status SEND_TO_USER_INBOX twice;
sandbox app likely). The owner posted by hand in TikTok Studio; the post only appeared
once it had at most 5 hashtags. `maker.limit_hashtags` now caps every clip caption at 5
(typed hashtags first, then channel ones, no repeats). **678 tests pass.**

**Owner tweaks to clips (2026-11-19, Claude Code):** on-screen credit tag off
(`credit.enabled: false`; post captions still credit the streamer). Bleeps quieter
(`bleep.volume` 0.8 → 0.4, ≈6 dB) and placed precisely: new `src/clips/bleep_timing.py`
re-times each flagged swear word with one faster-whisper pass over the moment (whisper.cpp
times were 0.3–0.9 s off and up to 1 s long), falls back to a length limit
(`max_seconds_per_letter: 0.09`) and also bleeps swear words only faster-whisper heard;
`padding_seconds` 0.04 → 0.08. Draft 8 bleeps now 0.4–0.64 s on the right words; a
re-transcription of the output hears the surrounding words that were lost before.
Post caption: the video page's one "Edit YouTube title and post caption" form
(existing `/video/{id}/metadata`; its Description field is now labelled Caption, open by
default). Final caption = on-screen title, then that caption (automatic at first), then
credit + hashtags; swear words starred; preview shown as "Final caption". A briefly added
separate caption box/column was merged into this form the same day. **675 tests pass.**

**Facecam-on-top split + sharper webcam (2026-11-19, Claude Code):** owner asked to
re-render the Jason Roblox clip (draft 8) with the face on top and better quality.
New `layout.split_facecam_position: top|bottom` (YAML: top); split plans now list
panels top-to-bottom with a `role`; with the face on top the hook sits just under
the chin (seam + 40) and captions in the lower gameplay. All resizes use
`lanczos+accurate_rnd+full_chroma_int` (the blurred background keeps plain lanczos);
panels enlarged ≥2x get `hqdn3d=1.5:1.5:3:3` before and `unsharp=5:5:0.9` after.
CRF 18 → 16. Draft 8 re-rendered via `rerender_clip`: 22.42 s, 1080x1920 High 60 fps,
~15.8 Mbps, −13.9 LUFS, −1.5 dB peak; frames inspected. Previous MP4 kept in
`output/local_recording_probe/before_facecam_top_v7/`. Webcam detail is still limited
by the 386-pixel source camera; only AI upscaling (not added) could do more.
**672 tests pass.**

**Rolling live recorder (2026-11-19, Claude Code):** owner asked to record every
approved streamer, process each hour, keep the most engaging moments, delete the
raw footage and delete videos after publishing. Built: `src/clips/live_recorder.py`
(supervisor tick: one Twitch `/streams` call for all streamers every 60 s, Kick via
`streamlink --json`; starts captures most-viewers-first up to `max_concurrent`;
per-streamer daily hours; disk start/stop limits; refuses while `acquisition.only`
is true; finalizes chunks and imports them with `move=True`, `source_kind='live'`),
`src/clips/live_capture.py` (one process per stream, `start_new_session` so it
survives supervisor restarts: Streamlink → FFmpeg segment muxer into MPEG-TS
chunks + `segments.csv`, FFmpeg `-progress` clock log), `src/clips/live_chat.py`
(anonymous read-only Twitch IRC, message counts per second only), and
`src/clips/retention.py` (keyframe-aligned ±30 s excerpt per clip with copied
transcript cache, then delete chunk; delete MP4/excerpt 24 h after delivery to every
platform or rejection). Engagement fills the existing `audience` score (weight now
0.35): chat mapped clock→stream time through the FFmpeg clock log, minus a reaction
delay, plus viewer clips made live (`vod_offset` within 120 s of creation). Each chunk
carries the previous chunk's last 120 s; `overlaps_neighbouring_chunk` stops the same
moment being clipped twice. Tables `live_sessions`/`live_chunks`; columns
`recordings.source_kind/raw_deleted_at`, `clips.files_released_at`. Renderer fix:
decoder broken pipe after the encoder already finished is no longer a failure
(picture starting after sound). Bounded real test on a DB copy (2-min chunks): Kai
Cenat then StableRonaldo recorded at 1080p60, 6 chunks imported, restart adoption
worked, 7 clips rendered and gated with no warnings, all chunks deleted, excerpt
re-render worked. Details: `docs/live-recording.md`. **669 tests pass** (19 new).
**Switched on 2026-11-19 14:43 local** at the owner's request: `acquisition.only: false`,
`live_recording.enabled: true`; supervisor and dashboard restarted; Kai Cenat and
StableRonaldo began recording immediately. The restart also fixed a stale supervisor
that had been failing every clip cycle since the quality commit (`frame_rate: source`). Publishing stays dry-run; hook titles use the
existing metered Haiku call (~$0.001 per clip). Kick chat is not read.

**Clip quality pipeline + bleeping (2026-11-18, Claude Code):** owner-specified
upgrade of the existing renderer (no parallel pipeline). Layouts in
`src/video/clip_layout.py`: `fit-blur` (default; whole picture over blurred/darkened
copy), `split` (gameplay top 60%, facecam crop inside the configured box below;
per-streamer `layout:` override — Jason uses split) and `center-crop`. One decoder
filter graph (fps first, Lanczos everywhere, `unsharp=5:5:0.6` only on enlarged
panels) → Pillow text → one encode: libx264 slow/CRF18/High/yuv420p, source frame
rate (cap 60), AAC 192k 48 kHz, +faststart. Audio (`src/video/clip_audio.py`):
one cleanup pass (highpass 80, optional dialoguenhance, afftdn nr 10, compressor)
to float WAV; numpy bleeps; loudnorm pass 1 with iterative oversampled peak
limiting so pass 2 stays linear; pass 2 inside the final encode (-14 LUFS, TP
target −1.5 = −1 minus 0.5 dB AAC headroom). afftdn adds a 1200-sample delay and
dialoguenhance 1536; both are compensated (regression tests). RNNoise asset and
code removed. Bleeping: `src/clips/profanity.py` + editable `config/profanity.yaml`
(suffixes, inside-matches, allow list, stretched letters, look-alikes, censored
stars); spans padded 40 ms, too-short words widened to ~0.07 s/letter; 1 kHz beep
at the replaced speech's level ×0.8 with 8 ms cross-fades; captions and post text
masked; `<video>.transcript.json` and `.bleeps.json` written next to each output
(deleted with the video). Also: top-left credit tag for 4 s, clipper credit in post
captions, <720p source warning/reject, quiet start/end trimming, layout-aware safe
text positions, dashboard layout selector. faster-whisper engine added (PyAV 19
installed; audio passed as an array because faster-whisper 1.2.1's PyAV call is
incompatible), but `auto` prefers whisper.cpp: on a 45-second window of the real
clip faster-whisper returned 37 words and skipped most of the shouted rant, which
whisper.cpp kept. Draft 8
re-rendered via `rerender_clip`: 22.42 s (trimmed 1.63 s dead start, 8.2 s silent
tail), split, 1080x1920 H.264 High 60/1 fps yuv420p, AAC 48 kHz, faststart, −13.9 LUFS,
−1.5 dBTP, 7 bleeps covering all 8 swear words, technical gate passed, no warnings.
Previous draft MP4 preserved in `output/local_recording_probe/ready_to_post_voice_v5/`.
No paid calls, uploads or deployment. Known limit: whisper.cpp word times are
segment edges, so some beeps run ~1 s. See `docs/stream-clips.md`.

**Speech-first clip audio (2026-11-18, Codex; RNNoise and `noise_reduction` superseded
by the entry above):** owner requested voices above
gameplay. Added per-channel `audio.speech_enhancement`, `dialogue_boost` (0–3)
and `noise_reduction` (0–1); configured Twitch to true/2/0.8. Older channels
retain normalization-only sound. FFmpeg dialogue enhancement, speech EQ and
gentle compression feed a bundled original RNNoise model (303 KB, pinned hash,
original BSD license retained), with no new Python library, paid call or runtime
download. Model input is levelled consistently. Final measured fixed gain toward
-14 LUFS plus oversampled -1.5 dB peak limiting preserves the cleaned background;
the existing dynamic loudness pass had raised quiet gaps again after denoising.
Both filter delays are padded/trimmed; mono/stereo timing, partial blocks, silence,
invalid settings, fallback/cleanup and voice/background contrast have offline
regressions. Enhancement failure logs a warning and preserves normalized original
sound. Original source media stays unchanged; mixed-in game dialogue/other voices
cannot be controlled independently.

Draft 8 was updated by audio-only remux; its encoded 1080x1920/60 fps picture is
bit-identical (packet hash checked), same 32.24-second edit/captions/hook/facecam.
Final AAC measured -15.0 LUFS, -1.4 dB true peak; technical gate passed without
warnings. Transcript-window versus between-word RMS contrast improved from 1.81
to 5.19 dB (a window-based proxy, not isolated stem SNR). Private page returned
200, seeking 206, logged-out access 303. Services reloaded; acquisition-only and
publishing dry-run preserved. Latest export:
`output/local_recording_probe/ready_to_post_voice_v5/`; ignored evidence:
`output/local_recording_probe/audio/upgrade.json`, with previous MP4 retained.
Updated README and operating/pilot docs. **582 tests passed in 26.30 seconds**,
including 19 new audio regressions. Suggested commit:
`feat: prioritize speech in stream clip audio`.

**Source/export quality upgrade (2026-11-18, Codex):** owner reported softness.
Diagnosed the first pilot's 1280x720/60 fps, ~3.1 Mbps source and its 285x191 camera
crop being enlarged into a 1080x720 panel. Recovered the same moment from public
archive 2932190650 in native 1920x1080/60 fps (~7.0 Mbps). Bounded capture was
remuxed without video transcoding; matched to the old source with audio correlation
0.965 and checked matching frames. Imported as recording 2; recording 1 is retained.
Draft 8 remains the same edit/title/layout, now seeking 147.43–179.67 seconds into
the HQ window. Original caption words/timings were translated by the measured
133.994625-second offset, avoiding a context-dependent re-transcription change.
Added per-channel `encoding.frame_rate/crf/preset` (older defaults 30/20/fast),
configured Twitch to 60/17/medium; decoder, encoder and caption clock match.
Explicit Lanczos resizing for panels/foreground. First HQ render measured
1080x1920/60 fps, ~12.1 Mbps video; technical gate passed without warnings.
**563 tests pass**, including seven added encoding/scaling regressions.
No paid AI calls, publication or host provisioned. Native camera detail remains
limited; this is not AI upscaling. Updated README, operating/pilot docs and status.

**Facecam and hook presentation (2026-11-18, Codex):** owner requested visible
facecams on every source, no in-video Twitch URL, and more dramatic descriptive
hooks. Saved Jason's camera box measured from the 1280x720 original (995,403,
285x191 pixels). Every template now honors a configured camera in the top panel;
unknown camera coordinates retain the full source on blur rather than cropping
away possible embedded cameras. This is not automatic face detection/tracking.
`credit.enabled: false` hides the URL pill for the clips channel; captions/notes
retain creator attribution. `hook_title.seconds: 8`, `hook_title.use_llm: true`
and `metadata.style` configure grounded dramatic headlines. Hook-only model calls
reuse `clip_pick`, caching, token/call limits and the existing job spending
reservation; `analysis.use_llm` stays false and local scores are unchanged.
Re-rendered draft 8 with **ONE Roblox Question Set Jason OFF**, large facecam above
gameplay, hook below the camera and no URL overlay; inspected opening/later frames,
technical gate passed without warnings. No paid call for this re-render and no
publishing. New export: `output/local_recording_probe/ready_to_post_facecam_v2`.
**556 tests pass** (11 new regressions). README, pilot/operating docs and status
updated. Original recordings and prior local evidence preserved.

**Local real-footage pilot (2026-11-18, Codex):** the owner requested local testing
before a $25/month cloud pilot and allowed Streamlink public-stream recording.
Real Jason footage was captured, imported, selected, transcribed, captioned,
rendered and exported locally: recording 1, draft 8. Source playback/seeking and
duplicate import passed. Output 32.24 seconds, 1080x1920 H.264/AAC, technical checks
passed without warnings; sample frame inspected. No paid calls or publishing.
**545 tests pass** (24.33 seconds). Only documentation/status changed in this
pass; diagnostic media/reports are ignored local artifacts. The installed runtime
is still acquisition-only; no continuous capture or cloud deployment is claimed.
Next work/evidence: `docs/local-recording-pilot.md`.

**Metadata-only Twitch discovery (2026-11-18, Codex):** extended the existing
Twitch client with app-token refresh, bounded rate-limit retries, login resolution
and paginated Get Clips/Get Videos (archive) queries. `src/clips/discovery.py`
normalizes metadata into existing `clips` rows with source type/external ID,
creator/clipper credit, URL, dates, duration, views, thumbnail/game/VOD references,
and permission defaulting false. Additive migrations preserve old finder IDs and
enforce `(platform, external_id)` uniqueness. Repeat discovery updates metadata
without clearing attached media or permission. New lightweight `clip_discovery`
jobs reuse the existing queue/worker and supervisor scheduler every six hours
(configurable, following Start/Stop), with browser and CLI triggers. Background
inbox cycles no longer invoke the legacy clip downloader. Kick is an explicit
unsupported metadata stub. Browser uploads can select a discovery, reuse the
fingerprinted recording importer and mark that same entry acquired; linked
internal recordings are not shown as duplicate library cards. Acquisition-only
mode stays enabled. No video downloads, new dependency, paid call or publication.
Offline tests cover HTTP/auth/pagination/rate limits, identity, provenance,
attachment, scheduling and pagination/creator filtering in the source library.
The installed services were reloaded without reinstalling. Actual discovery job
`8e67dcd8a30644c59d968047639aee8a` succeeded: 5,286 new/535 updated metadata items,
no source errors, page-limit warnings for five creators plus the Kick stub notice.
Database afterward: 5,358 discoveries including 369 VODs, zero acquired files and
zero creator recordings. Metadata is not footage. Setup, manual landscape-download
flow and changed-file list: `docs/source-discovery.md`.
Full offline suite: **545 tests pass** (31 added; baseline 514).

**Full-repo review (2026-11-18, Claude Code):** audited security (login gate,
CSRF on every POST, path guards, allow-listed dynamic SQL, `.env` 0600,
dashboard bound to 127.0.0.1), Python 3.11 compatibility for CI/Docker, and
the Codex clips/runtime modules. Fixed one latent bug: `verify_deliveries`
re-polled every non-public upload every 5 minutes forever (private YouTube
validation uploads, TikTok inbox items, failed/deleted uploads), which would
exhaust YouTube's daily quota within weeks. Finished answers are now never
re-checked and person-dependent states (private/inbox) every 6 hours
(`is_due_for_check` in `publishing/verification.py`). Removed unused imports
and a stale variable. **514 tests pass.**

**Acquisition-first phase (2026-11-18, Codex, latest owner direction):** prioritize
getting Twitch/Kick originals into the site; editing comes next, posting afterward.
Plan (file removed 2026-11-20; completed by the live recorder). First step implemented: private raw-source
library at `/clips/twitch_clips/sources`, using existing discovery/recording tables
and cache; browser upload of authorized completed recordings, original playback
with range requests, existing fingerprint deduplication and permission checks.
`src/clips/acquisition.py` separates discovered links from real local bytes.
`acquisition.only: true` in the configured channel stops automatic cycles before
Whisper/analysis/rendering and skips scheduled posting. Source upload only imports
the original; it does not launch an editing job. Default browser limit is 2048 MB.
New routes/template/tests reuse current authentication/CSRF, FFprobe and importer.
**503 tests pass**; a real original synthetic video was uploaded, replayed byte
for byte with seeking and imported twice without duplication in an isolated test.
Actual acquisition-only worker job completed with 67 discovered entries, **0 stored
creator sources**, no renders/uploads. Download access for Jason remains absent;
Kick polling credentials are absent. Full-VOD/authorized feed adapters are later
steps, not claimed implemented. No new dependency or paid service. Updated README,
automation status and setup/launch notes. The owner has requested committing this
working step with the resume instructions above; see Git history for its commit.

**Independent automation pass (2026-11-18, Codex):** audited first; **476 baseline
tests passed**, real dashboard HTTP/privacy checks passed, and live official Twitch
monitoring worked with corrected credentials. Existing signal scoring, media,
Whisper, account, queue and publishing code was reused. Added independent
`src/clips/runtime.py` and Mac installer `src/clips/service.py`; installed
`com.shortsengine.clips` and `com.shortsengine.dashboard` user LaunchAgents.
The supervisor now runs without Terminal/Codex, maintains health and rotating JSON
logs, periodically recovers stale jobs, protects low disk and cleans only old
idle temporary fragments. Killed the installed supervisor deliberately; launchd
restarted it under a new PID with a fresh heartbeat. Login-at-start configuration
is installed; no full reboot was performed. Mac must be powered, awake, online
and logged in. Cloud Compose runtime/healthcheck prepared; Docker is absent so
container build/deployment is still unverified and no paid server was provisioned.
Added official YouTube/TikTok post-status polling in
`src/publishing/verification.py`, persisting confirmed public URLs separately from
accepted uploads/inbox notifications without resetting duplicate reservations.
Optional silence-edit failures preserve original media/timing. Dashboard access
logs omit OAuth callback query strings. The user explicitly requested autonomous
clips: `require_approval` is now false for clean technically passing clips; news
review stays mandatory. Scheduled clip publishing remains a dry run because
footage access/destination connections remain unresolved. The existing database
automation flag was already enabled and was preserved.
Live discovery found 32 public metadata candidates, including five Jason clips;
none are downloaded/rendered creator footage. Creator recordings, clip-channel
account connections and live upload tests are absent. TikTok public Direct Post
remains incompatible with this private utility's current use under official
guidelines; no bypass was added. First human step and exact limits are in
`HUMAN_SETUP_GUIDE.md`; `AUTOMATION_STATUS.md` records the audit and auto-updating
counts. The final full suite has **495 passing tests** (21.68 seconds). New coverage includes
runtime, safe cleanup, recovery, source/account readiness, upload-state contracts,
persistent verification and optional editing fallback. Existing original synthetic
Whisper/render evidence from today is retained; it does not count toward publication.

**Today launch readiness (2026-11-18, Codex):** verified the existing pipeline
before extending it; baseline **460 tests passed**. Added free `clips cut` for
exact 15–60 second authorized selections and `clips export` for checked MP4/text/
review-note bundles for official manual uploads. Reuses existing Whisper, renderer,
permissions and review; no new dependencies or paid services. Exports reject bad
media/audio warnings, revoked sources, duplicate bytes/overlapping moments and
active or uncertain/completed uploads to the requested destinations. A TikTok-only
export can finish the second destination after YouTube has received a clip.
Sixteen new regression cases; **476 tests pass**. Fresh real whisper.cpp transcribed
70 words from original synthetic media, rendered a checked 20-second 1080×1920
H.264/AAC draft and exported a manual bundle. Audio mean −18.0 dB, peak −1.5 dB;
sample-frame inspection passed. A separate automatic scoring/render/export check
also passed. Reports: `output/launch_2026_11_18/smoke/{report,automatic_report}.json`.
Whisper GPU initialization needed execution outside the assistant sandbox.
The owner selected JasonTheWeen; no matching recording was found in accessible
local/OneDrive folders, and iCloud remained blocked by macOS privacy controls after
an approved retry. The supplied Twitch credentials were saved with owner-only `.env`
permissions. An initial HTTP 403 was resolved by correcting the client ID: the
official token endpoint now returns HTTP 200 and Jason's official channel lookup
also succeeds. The `connect jasontheween` CLI was canceled when the owner clarified
they do not know Jason and cannot obtain broadcaster authorization. Investigate
Twitch's official viewer-created clip download/share UI, using the owner's account
and the channel's permitted settings. This differs from the restricted download
API. Actual Jason controls/reuse scope remain unverified; browser inventory reported
the access host unavailable. Unattended acquisition is not demonstrated. App login
alone does not authorize downloads. No credential/token values were logged in project docs.
Existing Google/TikTok app credentials and news-account connections were detected,
but clips has no connected destinations; the owner deferred account selection.
**Zero real creator clips and zero uploads/publications** so far; synthetic checks
do not count. Live clips OAuth/uploads remain unvalidated. See
the launch checklist (removed 2026-11-20; superseded by AUTOMATION_STATUS.md) for owner steps then.
Changed this pass: `src/clips/launch.py`, `src/clips/__main__.py`,
`tests/test_clip_launch.py`, `README.md`, `CLAUDE.md` and the (since removed) launch checklist.

**Clips completion checks (2026-11-17, Codex):** inbox scans now isolate corrupt
files and unreadable folders, report source-specific errors on the existing job
page, and count only newly imported recordings toward the per-cycle limit.
Unchanged-file checks include the channel/creator/platform so reassigned inboxes
cannot silently bypass attribution conflicts. The demo rejects empty macOS
speech before encoding and uses a finite test-video duration. Five regression
cases added; **460 tests pass**. A separate-worker dry run passed with an isolated
database. The real Whisper demo transcribed 70 words and produced a checked
21.43-second 1080×1920 H.264/AAC draft (79.7/100); sample-frame review passed.
Report: output/clips_finish_verification_2026_11_17/report.json. macOS speech
needed execution outside the sandbox; no paid calls or uploads were made.
README, operating guide and handoff updated. Live account uploads and Docker
remain unvalidated; the existing credential/hosting steps below still apply.

**Configured creator sources (2026-11-17, Codex):** added KaiCenat, StableRonaldo,
Adapt, Marlon, Lacy, JasonTheWeen and Silky on Twitch, plus AdinRoss on Kick, at
the user's request. Consent notes record the user's report in this conversation;
the original agreement dates/methods were not supplied. Each creator has a separate
completed-recording inbox under recordings/. No facecam coordinates were guessed.
Review, paused automation and publishing dry runs remain the configured defaults.
Twitch app secret and creator download logins were absent during the readiness
check; Kick app credentials were also absent. Creator-footage acquisition therefore
still needs official access or a supplied authorized recording. A source-config
test checks parsing, attribution and nonoverlapping inboxes. README updated.
Verified: **455 tests pass**. The configured channel's one-cycle run recorded
all eight sources as unknown due to the missing credentials, with no downloads
or creator videos produced. The separate synthetic-media demo completed with
real Whisper-derived word timings, a 79.7/100 candidate and a passing export gate;
report: output/creator_setup_demo_2026_11_17/report.json. Nothing was uploaded.

**Clips automation extension (2026-11-17, Codex):**
- Extended the existing app; news/Meta workflows remain available. New private
  `/clips` pages manage sources, permission notes, completed recordings, scoring,
  automation, retry resets and configurable review/publishing dry runs.
- New `src/clips/{schema,recordings,signals,monitor,automation,metadata,quality,editing,demo}.py`
  reuse the job worker, raw SQLite, existing renderer and publishing scheduler.
  New schema tables/columns are additive. Recording hashes, cached word timings,
  bounded retry/backoff, atomic draft links, per-video destinations and daily
  upload reservations support restart recovery and duplicate prevention.
- Existing `find/make/run` retain the older Claude picker. New `record/cycle/watch`
  use free local scoring by default, with optional metered Claude speech assessment
  and metadata. Review and scheduled dry runs default on. The user's broad request
  explicitly authorizes opt-in automatic approval for clips; news review stays mandatory.
- Official Kick channel polling added; media comes only from completed creator
  recordings. Twitch still downloads authorized official clips, not arbitrary VODs.
  True-silence trimming is optional. Templates use fixed crops/facecam rectangles
  or a full-frame blurred fill; no automated subject tracking or live chat collector.
  Optional supplied engagement counts are supported; scores are estimates.
- Public TikTok Direct Post remains unavailable: current guidelines restrict
  private upload utilities/cross-platform copying. Authorized inbox/manual export
  is the supported path. TikTok transfers now handle large files in chunks.
- Current YouTube docs changed: uploads are not categorically forced private for
  unverified projects, and the default upload quota is a separate 100/day bucket.
  Older notes below reflect previous assumptions. Actual returned privacy controls
  public-post recording. Clips YAML now requests private uploads for validation.
- Real local demo used macOS speech + whisper.cpp (70 words), rendered a checked
  1080×1920 H.264/AAC draft; no paid calls or publishing. See docs/stream-clips.md.
  Real OAuth/API posting still needs app/account validation. No deployment performed.
- No new Python dependency; existing tools suffice. Docker adds a pinned
  whisper.cpp CPU build and persistent models/recording mounts; container validation
  remains necessary on the target host. **454 tests pass** (425 existing + 29 new
  cases); actual background-worker dry run and real local media demo also passed.
  (The handoff file docs/clips-handoff.md was removed 2026-11-20; see Git history.)


**Phases 1–7 code complete. M-series visual upgrade (M.1–M.6) code complete.
A-series animated video engine (A.1–A.5) code complete — this is now the main way to render
news videos. L-series clips channel, the rolling live recorder, the clip master plan
(phases 0–9) and Phase 10 autopilot (shadow mode) are built; see the "Latest"/"Earlier"
entries at the top for the newest state.**

- Phase 1: scripts generate for ~$0.013 ✅
- Phase 2: `--render` produces a real 9:16 MP4 (Pillow + FFmpeg + macOS TTS) ✅
- Phase 3: `--review` queue and `--report` work ✅
- Phase 4: publishing code built; needs INSTAGRAM_ACCESS_TOKEN / TIKTOK_ACCESS_TOKEN in .env ✅
- Phase 5: FastAPI dashboard runs at http://localhost:8000 (`python -m src.dashboard.app`) ✅
- Phase 6: analytics collector + feedback loop built; needs posted videos for data ✅
- Phase 7: Dockerfile, GitHub Actions CI (.github/workflows/tests.yml), README, docs/ ✅
- M.1: analysis of legal footage sources and animation tools ✅
- M.2: Claude Haiku scene planner (`scene_planner.py`) — 5 scene types ✅
- M.3: Pexels Video B-roll integration (`stock_video.py`) — needs PEXELS_API_KEY ✅
- M.4: Pillow-based animated graphics (`animated_frames.py`) — no extra deps ✅
- M.5: Renderer updated to wire all M-series types + `--style` flag ✅
- M.6: Tests for scene planner, animated frames, stock video ✅
- A.1–A.5: Animated video engine (`src/video/animation/`, `--render --animated`) ✅
- C.0: Control center foundation — private login, templates, Docker fixes ✅
  C.0 login confirmed working by the user.
- C.1–C.5: Local control center implemented (see docs/control-center.md).
- C.6: Hosting still awaits the user’s choice; nothing deployed.

**Topic search (2026-11-11, Claude Code):** `src/sources/news_search.py`. A topic on
the New video page also searches recent web news when the channel YAML has a
`search:` section: GDELT (free, no key, 1 request / 5 s) plus NewsAPI `everything`
(only with NEWS_API_KEY; free plan is development-only). Results cached 15 min in
cache/search/. Google News rejected: its links can't be resolved to article text.
GDELT returned HTTP 429 for every request from the user's network during testing;
NewsAPI works. If GDELT stays blocked, consider dropping it.

**Control-center review fixes (2026-11-11, Claude Code):**
- Readability pass on all C-series modules (full docstrings, small single-purpose
  functions, constants instead of magic numbers). Behaviour unchanged except below.
- Only heavy jobs (generate, render) count toward `max_in_progress`; finding stories
  and collecting statistics run beside them (one of each per channel at a time).
- A rejected video can be approved again; approve/reject report when nothing changed.
- A public post can only be recorded for an approved (or already posted) video.
- Startup converts old local-time timestamps to UTC (`control_schema.py`), so
  sorting, the library and history charts compare like with like.
- `accounts.token_expires_at` records when a token expires; tokens pasted by hand
  show "expiry unknown" on the channel page.

**Review fixes (November 2026):**
- Scheduler stores one video per channel/time slot in `publishing_slots` and upload
  results/returned IDs per video/platform in `publishing_deliveries`. Named time zones
  use Python's built-in `zoneinfo`, including daylight saving and midnight windows.
- Failed uploads never mark a video posted. Successful destinations are skipped.
  Network failures and interrupted sends remain `uncertain` or `sending`: check the
  platform manually before retrying, since the platform may already have accepted it.
  After confirming no upload exists, delete only that video's platform delivery row
  in SQLite to permit retry. Never clear a succeeded delivery to retry another platform.
- TikTok success means delivery to its inbox, not a confirmed public post.
  Mixed-platform videos remain approved until all configured destinations succeed.
  Account-aware daily analytics now uses the control center’s encrypted connections
  and confirmed public post IDs.
- Dashboard and ranking feedback sum only the latest cumulative snapshot per platform.
- AI and configured voice estimates now write per-call cost_events and video totals,
  including failed renders. CSV remains an additional run log; old missing costs
  require manual reconciliation.

**Control-center update (November 2026):**
- Neutral light theme: warm off-white, charcoal text, muted olive; no neon UI.
- Overview/channel pages use latest cumulative metrics. Public post counts use
  explicit `platform_posts`, not TikTok inbox delivery IDs.
- Encrypted per-channel accounts, one-use OAuth state, TikTok refresh rotation,
  Instagram via Facebook Login, and once-a-day account/post snapshots. Live
  platform flows need approved apps and real credentials for validation.
- Money ledger combines new per-call costs, manual payouts/expenses and legacy
  video totals without double-counting. New voice costs use configured character
  estimates. Historical unrecorded costs can be entered manually.
- Browser jobs run in separate processes, with SQLite capacity/spending reservations,
  heartbeats, source checks, duplicate protection and free dry runs. Renders return
  to drafted. Only the "publish" job posts (Post now). Active renders cannot be approved.
- Video library has private playback, cached thumbnails/durations, search, filters
  and an explicit untracked-file state. Paths outside output/ are refused.
- New code lives in dashboard/{routes,data,settings,accounts,jobs,worker,media}.py,
  storage/{control_schema,finance}.py, analytics/accounts.py and sources/public_web.py.
- No new paid service. The only new dependency is PyCA cryptography for tokens.
- Daily spending caps apply to browser jobs; independent CLI runs still log costs
  but are not subject to that dashboard cap. Unknown request outcomes retain an
  uncertain estimate rather than being silently retried.

**Merged (2026-11-16):** PR #2 (A-series + C.0–C.5) merged into `main`; 289 tests
pass. The user checked the new dashboard pages.

**Meta publishing (2026-11-16, Claude Code, branch `feat/meta-publishing`):**
- Instagram Reels (`publishing/instagram.py`) and Facebook Page Reels
  (`publishing/facebook.py`) via Meta's resumable upload to rupload.facebook.com:
  the MP4 goes straight from this computer, so no public hosting is needed.
  Shared helpers and `NothingPublishedError` live in `publishing/meta_api.py`.
- Facebook has no account row: it uses the Instagram connection to find the linked
  Page and its token (fetched per post, not stored). No schema change.
- `scheduler.py` is the one posting path: `publish_video_now()` (dashboard "Post now"
  button → job kind `publish`, free) and `run_scheduler()` (channel `schedule:`
  block, checked every 5 min by a dashboard thread; `DASHBOARD_AUTO_PUBLISH`).
  Failures before the final publish step release the reservation (safe retry);
  later failures stay `uncertain`. Instagram Reel IDs go into `platform_posts`.
- INSTAGRAM_SCOPES gained `instagram_content_publish` and `pages_manage_posts`:
  existing Instagram connections must be reconnected once.
- Live Meta calls are untested until the user's first real post; 305 offline tests pass.

**YouTube Shorts (2026-11-16, Claude Code, same branch):**
- `publishing/youtube.py`: resumable `videos.insert` (details → `Location` → PUT file).
  Public only if YouTube says so (unaudited projects are forced private); only public
  uploads go into `platform_posts`. `NothingPublishedError` moved to `publishing/errors.py`.
- Google OAuth in `dashboard/accounts.py` (offline access, auto refresh like TikTok;
  no token pasting). `ACCOUNT_PLATFORMS` there is the one list of connectable platforms;
  templates read it (plus `scheduler.PLATFORM_NAMES`) as Jinja globals.
- `control_schema.allow_youtube_platform()` rebuilds old `accounts`/`platform_posts`
  tables to widen their CHECK rule (tested on a copy of the real DB: rows kept).
- YouTube statistics: views/likes/comments; shares saved as NULL (API has none).
- Plain httpx chosen over google-api-python-client for consistency (noted in code).
- 320 offline tests pass; live Google calls untested until the user connects.

**Video delete (2026-11-17, Claude Code):**
- "Delete this video" on a video's page removes the record, MP4, script and its
  `_storyboard/_sceneplan/_visuals.json` files (`queries.delete_video_record`,
  `media.delete_video_file/delete_script_files`). A file another record still uses is kept.
- Money is never lost: cost_events are unlinked (video_id NULL), jobs keep their
  history, and any older untracked total becomes a `money_entries` expense.
- Refused for posted videos, videos with any delivery/public post, or an active job.
- Untracked MP4s can be deleted from their own page. 7 tests in tests/test_video_delete.py.
- Connected accounts (news): YouTube, Instagram (+Facebook), TikTok (sandbox app).

**Q-series video quality upgrade (2026-11-17, Claude Code, branch `feat/meta-publishing`):**
Full write-up in docs/video-quality-upgrade.md. Summary:
- Q.2 Scripts: channel renamed "News Made Simple"; slogan + all style rules + seven
  spoken sections with `max_words` budgets live in `channels/news.yaml` (`style:`).
  `generation/reviewer.py`: Haiku scores hook/clarity/neutrality/accuracy (1-10) +
  code checks (banned opener, slogan, length per section); <7 → ONE Sonnet rewrite,
  logged in the script's `## Quality check` (never spoken). `generation/sections.py`
  decides spoken sections (everything except Notes/Sources/Quality check), so old
  scripts still work. max_calls_per_run 7; job allowance includes check + rewrite.
- Q.3 Voice: `video/pacing.py` reshapes pauses from word timings (detects the real
  end of each word from the audio); edge-tts now uses real WordBoundary timings;
  ElevenLabs tuning/output format from YAML; 4xx errors settle the estimate to $0.
  Voice chosen by the user 2026-11-17: ElevenLabs Matilda (XrExE9yKIg1WjnnlVkGX) on
  eleven_multilingual_v2 (samples in output/voice_samples/). Kokoro and Chatterbox
  need Python ≤3.13 (venv is 3.15). macOS voices: non-commercial only.
- Q.4 Visuals: `animation/photos.py` (Wikimedia, licence allow-list), `animation/shots.py`
  (cut every ≤2.8 s, pan/zoom), analogy template, photo name cards, ≤8-word beats,
  1-3-word keyword captions in the safe zone (`drawing.SAFE_*`), brand bug, end card,
  `video/sound_design.py` (Freesound CC0 / own tracks with credits.yaml, ducking,
  two-pass -14 LUFS). Stock clips now record source + licence. Credits file per video.
- Q.5 `animation/quality_gate.py` runs before drawing; errors stop the render.
- A number range ("thirty to fifty billion") can never become one big-number graphic.
- 366 offline tests pass (tests/test_quality_upgrade.py). Session spend ≈ $1.42
  (mostly ElevenLabs character estimates).

**L-series Twitch clips channel (2026-11-17, Claude Code, branch `feat/meta-publishing`):**
- New channel type `type: clips` (`channels/twitch_clips.yaml`, replaces twitch_example.yaml).
  Video is ONLY the real clip (user rule: never animations). Adds split layout (facecam top,
  gameplay bottom; centred crop without a facecam box), word-highlight captions, hook title
  (first 3 s), credit pill. No channel logo (TikTok bans app-added promotional watermarks).
- `src/clips/`: settings.py (pydantic; `find_approved_streamer` refuses unlisted streamers,
  rechecked at render), twitch_login.py (device-code login, scope `channel:manage:clips`,
  encrypted in `twitch_logins`), finder.py (Get Clips → Get Clips Download; `clips` table
  UNIQUE(source, source_clip_id) = duplicate check), transcribe.py (whisper.cpp CLI,
  `models/whisper/ggml-small.en.bin`), moments.py (Haiku picks 20-60 s + ≤8-word title; code
  clamps/snaps), maker.py (render → notes .md → drafted `videos` row). Render code:
  `video/clip_layout.py` (pure maths) + `video/clip_render.py` (FFmpeg decode → Pillow → FFmpeg
  encode; this Mac's FFmpeg 9 has no ass/subtitles/drawtext filters).
- Twitch downloads need the STREAMER's own token (or an editor's); a DM alone is not enough.
  Twitch has no past-chat API, so chat-spike detection only works live (L.7, not built).
- Other platforms: YouTube policies forbid downloading; Kick API has no clip/VOD endpoints →
  not fetched (see the user decision below).
- TikTok inbox upload sends only `source_info` now (it never accepted a caption). Video pages
  show a "Caption to paste in TikTok"; clip captions credit + link the streamer. Scheduler uses
  the clip caption for Instagram/Facebook/YouTube too.
- Dashboard: job kind `clip_render` (heavy, free) from the "Re-cut clip" form; clips channels
  may only run clip_render/publish/sync jobs and are hidden from /new.
- 2026-11-17 user decision: sources ONLY Twitch + Kick; post ONLY to TikTok + YouTube.
  Streamers have `platform: twitch|kick`. Kick (no clip API) = `upload FILE --streamer X
  --i-own-this` (approved list still enforced; credit kick.com/x). Generic `--credit` uploads
  removed. YouTube: Gaming category 20, description = clip caption + #Shorts.
- 425 offline tests pass (tests/test_clips.py: 59). Real e2e upload→make run cost $0.0008.

**Next human steps (checked 2026-12-01):**
- Review the waiting drafts (53 on 2026-12-01) with reasons: http://localhost:8000/review or
  the clip page. Autopilot needs about 100 reviewed clips with reasons before its numbers mean much.
- Decide the "credit in the overlay" hard rule (it blocks autopilot "on" while
  `credit.enabled: false`) and press Apply or Discard on the taste-guide proposal
  (Acceptance page).
- Draft 165 needs its own webcam box for Jason (not approved yet).
- Look through `_to_delete/` and delete it when nothing in it is wanted.
- Choose a hosting approach for C.6 before any deployment (nothing is deployed).
- News channel: listen to the CC0 music pick or add own licensed tracks to
  assets/music/news/ with a credits.yaml; give feedback on an animated render.

## Roadmap

Each phase ends with something that works on its own. Finish one before starting the next.

### Phase 0 — Project setup
- Folder structure, virtual environment, `requirements.txt`, `.gitignore`,
  `.env.example`, starter `README.md`, first git commit.
- **Done when:** the project runs a "hello world" command and no secrets are tracked by git.

### Phase 1 — News script generator (text only)
- Load the channel config, fetch stories from RSS, remove duplicates, rank them with
  the cheap model (or let me pick from a list), and write a neutral script with the
  writing model.
- Save each script to `output/<channel>/<date>-<slug>.md` with its sources.
- Includes caching, `--dry-run` and cost logging.
- **Done when:** one command produces a good, sourced script for under a few cents.

### Phase 2 — Video production
- Text-to-speech voiceover, burned-in word-by-word captions, simple visuals (headline
  text, maps, charts, backgrounds), and a 9:16 MP4 rendered with FFmpeg.
- **Done when:** one command turns an approved script into a ready-to-post video.
  (I post these by hand during this phase to test what gets views.)

### Phase 3 — Database and review queue
- SQLite tables for channels, videos (status: drafted → approved → posted → failed),
  and costs.
- A simple command-line or web review step where I approve, edit or reject scripts
  and videos.
- **Done when:** every video and its cost is tracked, and nothing moves forward
  without my approval.

### Phase 4 — Publishing
- Instagram Graph API publishing for Reels, and the TikTok Content Posting API
  (upload-to-drafts until the app passes TikTok's audit).
- Scheduled posting at set times per channel.
- **Done when:** approved videos post (or land in TikTok drafts) automatically.

### Phase 5 — Dashboard and connected accounts
- FastAPI web app: create and edit channels, connect TikTok/Instagram accounts with
  OAuth (tokens stored encrypted), use the review queue, and see stats per channel
  (videos made, posted, views, API spend, top performers).
- **Done when:** I can manage every channel from the browser.

### Phase 6 — Analytics loop and more channels
- Collect views, likes, shares and watch time daily; show trends; use the results to
  improve story selection and hooks.
- Add a second channel type (e.g. Twitch clips with streamer permission).
- **Done when:** there's a measurable improvement I can put on my resume.

### Phase 7 — Polish for the portfolio
- Deploy to a cheap cloud server, scheduled runs, tests, a clean README with an
  architecture diagram and screenshots, and a short demo video.

### M-series — Visual quality upgrade (runs alongside Phase 7+)

The M-series improves video quality without changing the core pipeline.

**M.1 — Legal footage analysis** ✅
- Identified three free sources: Pexels Video (commercial licence), Pixabay Video,
  and US government YouTube.
- Chose Pillow animations over Manim for data graphics (no system-library deps);
  Manim available as an upgrade when `brew install cairo pango`.

**M.2 — Scene plan JSON** ✅ (`src/video/scene_planner.py`)
- Claude Haiku reads the spoken script and assigns a scene type to each ~15-word
  segment: `footage`, `image`, `animated`, `chart`, or `text_card`.
- Saved as `<slug>_sceneplan.json` next to the script for review/editing.

**M.3 — Pexels Video B-roll** ✅ (`src/video/stock_video.py`)
- Searches Pexels Video API for a clip matching the segment description.
- Downloads and caches the clip; extracts one frame per caption group so the
  background "plays" through the clip while captions advance.
- Needs PEXELS_API_KEY in .env (free at pexels.com/api).

**M.4 — Pillow animated graphics** ✅ (`src/video/animated_frames.py`)
- Two animation types, both drawn with Pillow only (no extra dependencies):
  - Number callout: a large stat counts up frame by frame (e.g. "27,000 ft").
  - Comparison bars: two horizontal bars grow side by side.

**M.5 — Renderer update** ✅ (updated `src/video/render.py`, `src/main.py`)
- `render.py` handles all 5 scene types in `_build_visual_frames()`.
- Footage and animated frames skip Ken Burns (they already change per caption group).
- New `--style` flag: `auto` (Haiku decides), `footage` (prefer video), `animated`
  (prefer graphics for data segments).

**M.6 — Tests** ✅ (`tests/test_scene_planner.py`)
- 30 tests covering scene_planner, animated_frames, and stock_video.
- All run offline (dry_run + mocks) — no API calls needed.

### A-series — Animated video engine (`src/video/animation/`)

Run with `python -m src.main --channel news --render --animated`. Every frame is three
layers: stock footage playing full-screen, an animated graphic for the current sentence,
and word-by-word captions. There is never a blank or still screen.

**A.1 — Storyboard** ✅ (`storyboard.py`)
- Splits the script into beats (a sentence or part of one, max 12 words).
- One AI call (`models.storyboard`, ~3 cents) picks a footage topic and a graphic per beat.
- Saved as `<slug>_storyboard.json` next to the script: free to re-render, editable by hand.

**A.2 — Accuracy checks** ✅ (`storyboard.py`)
- On-screen words must come from the spoken sentence; numbers and names must be in the
  script; claims must keep "says" / "argues" / "expected". Failures become a plain
  headline of the spoken words. Every graphic is printed beside its spoken words for review.
- Haiku was tried first and rejected: it stated claims as facts and ignored the rules.

**A.3 — Footage** ✅ (`footage.py`, `stock_video.get_video_clip`)
- Clips come only from the channel's hand-checked `video.animation.footage_topics`
  (free-form Pixabay search returned unusable clips). Dark clips are skipped.
- Fallback order: chosen topic → general topics → previous clip → moving gradient.

**A.4 — Graphics and overlays** ✅ (`scenes.py`, `overlays.py`)
- Nine templates: headline, icon_label, person, big_number, versus, bullet_list,
  timeline, bar_chart, stamp. Icons are Noto Emoji; font is Montserrat (both open licence).
- Captions highlight the spoken word; progress bar; section label; wipe between sections.

**A.5 — Renderer and tests** ✅ (`renderer.py`, `tests/test_animation.py`)
- Draws ~30 frames per second with Pillow and pipes them to FFmpeg (no PNG files).
- 54 offline tests.

**Future ideas for the A-series**
- Sound effects on scene changes (whoosh / pop) and background music by default.
- More graphic templates (map, quote card) and more approved footage topics.

### C-series — Private control center (browser dashboard)

Goal: one private place in the browser to see and manage everything — every channel
and account, every video, followers, money made, money spent — and to make new videos
without the terminal. The responsive UI supports phones; reaching it from another
device still requires the C.6 hosting/network choice. The user authorized completing
C.1–C.5 together after confirming the C.0 login works.

**C.0 — Foundation and privacy** ✅ (`src/dashboard/`, `tests/test_dashboard_auth.py`)
- Every page is private by default: one check (`require_login` in `app.py`) runs before
  every request; only `/login` and `/static/` are public.
- Password hashed with bcrypt in the `users` table (`python -m src.dashboard.set_password`).
  Signed session cookie (`SESSION_SECRET` in `.env`). 5 wrong passwords lock an address
  out for 15 minutes (`config/dashboard.yaml`). Every form carries a secret token.
- Pages moved from inline HTML strings to Jinja2 templates (auto-escaped).
- Docker: `.dockerignore` keeps `.env`, the database and videos out of the image; the
  database lives in a mounted `data/` folder; port 8000 is bound to the server only.
- Replaces the old `DASHBOARD_PASSWORD` browser prompt, which was open when left blank.

**C.1 — Home page** ✅ (local implementation)
- Cross-channel totals, per-channel cards, recent content/activity, cumulative
  follower/view history. Unavailable metrics display a dash, not an invented zero.

**C.2 — Accounts and channels** ✅ (live credentials still required)
- Channel details, verified encrypted account connections, OAuth state validation,
  TikTok token refresh, Instagram Facebook Login, daily snapshots and best videos.
- Collector uses confirmed public post IDs. Tokens are no longer implicitly shared
  across channels. The dashboard collects missing daily snapshots while running;
  `python -m src.analytics.accounts` can also run from a server scheduler.

**C.3 — Money** ✅ (estimates, with historical gaps disclosed)
- Manual USD payouts/expenses, monthly/channel totals and a unified ledger.
- AI calls and ElevenLabs character estimates are tracked, including failures.
  Legacy video totals remain visible without counting the same event twice.

**C.4 — Video library** ✅
- Private MP4 playback and cached FFmpeg thumbnails/durations; title search,
  channel/status filters, script/source review and untracked-file flags.

**C.5 — Make videos from the browser** ✅ (article-based channels)
- Choose current sources, optionally rank them, filter by topic or paste a URL.
  Source text is required before paid writing. Script-only and animated outputs.
- Separate background processes, progress/error history, free dry runs, default
  $2/day reservation limit and one job in progress. Results remain drafted.
- Twitch example stays disabled until configured with permission; there is no
  browser Twitch clip editor. See docs/control-center.md for operating limits.

**C.6 — Hosting** (waiting for a decision — deploy nothing until chosen)
- Options compared: (a) Mac + Tailscale, (b) cloud server with public HTTPS + login,
  (c) cloud server reachable only through Tailscale. Recommended: (c).
- One animated render peaked at 1.1 GB of memory (measured on the Mac), so a 1 GB
  server is too small; 4 GB / 2 CPUs is comfortable.

### L-series — Twitch clips channel (`src/clips/`)

L.1 research/plan ✅ · L.2 config + permission check ✅ · L.3 find/download ✅ · L.4 Whisper +
moment pick ✅ · L.5 vertical render ✅ · L.6 review/re-cut/TikTok drafts/scheduler ✅ ·
L.7 live mode: built differently on 2026-11-19 as the rolling live recorder (Streamlink
recording in chunks + anonymous chat counts; `src/clips/live_recorder.py`) ·
L.8 tests + README ✅. Run with `python -m src.clips --channel twitch_clips run`.

**Decisions so far:** server-rendered pages (FastAPI + Jinja2) rather than React for
this dashboard, to keep it simple and explainable — these were Claude's recommended
defaults, accepted by "start" without separate discussion, so revisit if wanted.

**Future: Manim diagrams (M.4b)**
- Richer data-vis scenes (maps, timelines, motion diagrams) using Manim Community.
- Requires: `brew install cairo pango && pip install manim`.
- Stub is in place; activate by setting `scene_type = "manim"` in scene plan JSON.

## Commands

**First-time setup:**
```bash
python3 -m venv .venv          # create the virtual environment
source .venv/bin/activate      # activate it (Mac/Linux)
pip install -r requirements.txt
cp .env.example .env           # then open .env and add your API key
```

**Every session** — activate the virtual environment first:
```bash
source .venv/bin/activate
```

**Running the pipeline:**
```bash
python -m src.main --channel news --list         # list today's new stories (free)
python -m src.main --channel news --dry-run      # full pipeline, no paid API calls
python -m src.main --channel news                # AI picks a story and writes a script
python -m src.main --channel news --pick 3       # write about story #3 from --list
```

**Making a video:**
```bash
python -m src.main --channel news --review             # approve a drafted script
python -m src.main --channel news --render --animated  # fully animated video (~3 cents)
python -m src.main --channel news --render             # classic still-picture video (free)
```
To change a graphic, edit `output/<channel>/<script>_storyboard.json` and render again (free).

**Clips channel (stream highlights):** the supervisor does the work on its own (records
approved streamers while live, makes clips, puts drafts in the review queue).
```bash
python -m src.clips.runtime --health                           # is the supervisor alive?
launchctl kickstart -k gui/$UID/com.shortsengine.clips         # restart it (Mac login service)
python -m src.clips --channel twitch_clips decisions           # why moments were kept or skipped
python -m src.clips --channel twitch_clips layout-preview <streamer>   # picture of a webcam box
python -m src.clips --channel twitch_clips layout-approve <streamer>   # approve it
python -m src.clips --channel twitch_clips record f.mp4 --streamer <name> --platform kick --i-own-this
python -m src.clips --channel twitch_clips cycle --dry-run     # one pipeline cycle, nothing paid
```
Older manual path (official Twitch clip downloads): `connect <streamer>`, `run --dry-run`, `run`,
`upload f.mp4 --streamer <kick name> --i-own-this`.

**Dashboard:**
```bash
python -m src.dashboard.set_password   # first time (or to change the password)
python -m src.dashboard.app            # then open http://localhost:8000
```
Review clips at http://localhost:8000/review (fast, one at a time) or
http://localhost:8000/videos?status=drafted (the queue; each clip has its own page).
On this Mac the dashboard also runs as a login service (`com.shortsengine.dashboard`).

**Tests:**
```bash
pytest             # the fast offline tests (about a minute)
pytest -m golden   # the golden layout tests: 23 cases from real clips (about 6 minutes)
```
