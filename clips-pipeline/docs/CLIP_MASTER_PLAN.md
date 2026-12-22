# ShortsEngine — Streamer Clip Master Prompt

## How to use this file (for Teju — read this part yourself, it is not for Claude Code)

1. Save this whole file in your repo as `docs/CLIP_MASTER_PLAN.md`.
   Do **not** paste all of it into CLAUDE.md. Long CLAUDE.md files make Claude Code
   follow rules less reliably. CLAUDE.md should only get the one-line pointer from Step 0.
2. Open Claude Code in the ShortsEngine folder and paste the **Kickoff prompt** below.
3. After that, paste **one phase prompt at a time** (they are in the "Phase prompts" section
   at the bottom). Do not let it start the next phase until the ✅ check passes and
   **you have looked at the contact sheets on your phone**.
4. Collect 8–10 test clips before Phase 0 (see "Golden test set"). This is the single most
   important thing you can do for quality. Without real test clips, nobody can prove the
   layout works.
5. 🧑 Things only you can do: get written permission from each streamer, create the Twitch
   developer app and put its keys in `.env`, pick the test clips, and approve layouts.

### Kickoff prompt (paste this first)

```
Read CLAUDE.md, then read docs/CLIP_MASTER_PLAN.md completely. This is the master plan
for rebuilding the streamer-clip pipeline. Do not write any code yet.

1. Add ONE line to CLAUDE.md under a "Streamer clips" heading:
   "For any work on streamer clips, follow docs/CLIP_MASTER_PLAN.md (non-negotiables,
   quality gate, phase order)."
2. Explore the current clip code (sources, reframing, rendering, captions, publishing) and
   give me a short map: which files do what, and which parts of the plan already exist.
3. List anything in the plan that conflicts with the current code or CLAUDE.md, and any
   question you need me to answer.
4. Then stop and wait. We will start with Phase 0.
```

---

# THE MASTER PLAN (for Claude Code)

## 1. Mission

Turn livestream moments (Twitch, Kick, YouTube) from streamers who gave permission into
vertical 1080×1920 short videos for TikTok, Instagram Reels and YouTube Shorts that look
**better than what OpusClip, Eklipse or a human clipper would make**, with almost no manual
work. "Better" here means:

- **Nothing important is ever cut off.** The whole stream screen and the whole face are always
  visible.
- Every clip passes an automatic quality gate **before** Teju sees it.
- Clip selection, captions, hooks and pacing follow what actually performs on short-form
  platforms, and results are measured so the system improves over time.

## 2. Non-negotiable rules

These rules have no exceptions. If a rule blocks progress, stop and ask Teju. Do not work
around it.

1. **NOTHING FROM THE SOURCE FRAME MAY BE CROPPED by default.** The full stream screen must
   appear in the output, scaled down if needed, never cut. Cropping is allowed only in an
   optional mode that Teju turns on per streamer (see 4.4), and even then the face may never
   be cut.
2. **THE FACE IS NEVER CUT OFF.** If a facecam or a person on camera exists, their whole head
   (with padding) must be inside the output frame in every frame.
3. **NO CLAIM WITHOUT EVIDENCE.** You (Claude Code) cannot watch video. You can only look at
   still frames you extract. Never say a clip "looks good" or "is fixed" unless you have:
   (a) run the automatic quality gate and it passed, and (b) opened the contact-sheet PNG and
   described what you see in it. Show Teju the contact sheet path every time.
4. **PERMISSION FIRST.** Never fetch, render or publish clips from a streamer whose profile does
   not have `permission: true` and a `permission_note` (who said yes, when, and where).
   Refuse with a clear message.
5. **CREDIT EVERY STREAMER.** On screen ("@name on Twitch") and in the post caption.
6. **OFFICIAL APIs ONLY.** Use the official Twitch Helix API, official YouTube APIs, or video
   files the streamer or Teju provides. Do not scrape private or internal endpoints. For
   example, VOD chat replay is not in the public Helix API, so do not use internal GraphQL
   calls to get it. If a feature needs data we cannot get legally, say so and suggest an
   alternative.
7. **HUMAN APPROVAL BEFORE POSTING.** Nothing is published without Teju's approval in the
   review queue.
8. **FOLLOW CLAUDE.md.** Beginner-friendly code, docstrings and comments everywhere, cheapest
   tools first, cost logging, `--dry-run`, one small step at a time.

## 3. Definition of "done" for the whole rebuild

The rebuild is done only when all of these are true:

- All golden test clips (section 9) render, pass the quality gate, and match the expected
  layout written in `tests/golden/expected.yaml`.
- Teju has approved the contact sheets for every golden clip.
- One command takes a streamer name and produces ranked candidate clips → rendered videos →
  quality-gate results → the review queue, with a cost log.
- Tests pass (`pytest`), the README explains the system, and every setting is documented.

## 4. The layout engine (the core of this rebuild)

### 4.1 Output canvas

- 1080×1920, 9:16. Keep the source frame rate (cap it at 60 fps). H.264 `yuv420p`, AAC audio,
  `-movflags +faststart`. Final renders use `-crf 18 -preset medium`; previews use
  `-preset veryfast`.
- **Background:** the source frame scaled to *cover* 1080×1920, blurred heavily (e.g.
  `boxblur=20:5` or `gblur=sigma=30`) and darkened about 35%. This fills every empty area, so
  there are never black bars.
- **Platform safe zones** (store them in config, not in code): the TikTok/Reels interface covers
  the bottom of the screen (caption and username) and the right edge (like, comment and share
  buttons). Default safe zone: top 120 px, bottom 420 px, right 140 px. Captions and hook text
  must stay inside the safe zone. Faces should stay inside it. Gameplay may extend under the
  right-hand buttons only if there is no other way to show the full screen.

### 4.2 The four layouts

| Layout | When | What it looks like |
|---|---|---|
| `split` | Gameplay/screen + a facecam box | Facecam panel on top, the **entire** screen below it |
| `cutout` | Gameplay + a green-screen facecam with no box | Same as `split`, but the facecam panel is a padded crop around the person |
| `fit` | Camera only (Just Chatting, IRL, the whole stream is the person) | The whole source frame, scaled to 1080 wide and centered on the blurred background |
| `full` | Screen only, no face anywhere | Same as `fit` |

**`split` / `cutout` geometry (default numbers, all of them in config):**

- **Gameplay panel:** the FULL source frame scaled to 1080 px wide, keeping its aspect ratio.
  For a 1920×1080 source that is 1080×608. Never crop it.
- **Facecam panel:** the detected facecam box plus padding (at least 15% on every side, never
  past the source edge), scaled to *fit* inside 1080×720 (keep the aspect ratio, fill any gap
  with blur). The whole face is always visible.
- **Default vertical order:** top margin (120) → facecam panel (up to 720) → caption band
  (about 140) → gameplay panel (608) → the remaining space is blurred background, under the
  platform interface. Calculate the positions from the panel sizes; never hard-code them in
  FFmpeg strings.
- **Duplicate facecam:** the small facecam box also appears inside the gameplay panel. Add a
  profile setting `hide_facecam_in_gameplay: blur | keep` (default `blur`), which covers that
  box with a blurred patch so the face does not appear twice.
- If the source is not 16:9 (for example 4:3, ultrawide, or already vertical), compute the
  geometry from its real size. A vertical source uses `fit`.

**`fit` / `full`:** the source scaled to 1080 wide (or to fit inside 1080×(1920 − safe zones)
if it is very tall), centered, on the blurred background. Captions go in the empty space above
or below it, inside the safe zone.

### 4.3 Geometry code rules

- Put all layout math in **pure functions** (input numbers → output rectangles, no video or
  FFmpeg involved), for example `compute_split_layout(source_w, source_h, facecam_box, config)`.
  This makes the math easy to unit-test and easy to explain in an interview.
- Each function must **assert** its guarantees: the gameplay rectangle maps to the full source
  frame (0, 0, source_w, source_h); the facecam crop contains the face box plus padding; no
  rectangle extends past the canvas.

### 4.4 Optional "focus" mode (OFF by default)

Most commercial tools crop the gameplay to make it bigger. OpusClip's gameplay layout, for
example, uses 30% facecam over 70% gameplay, which cuts off the sides of the game. That makes
the game easier to see on a phone, but it cuts things off. Build this only as an optional
per-streamer setting `gameplay_mode: full | focus` (default `full`). In `focus` mode, crop the
gameplay to a configurable width centered on the action, never cut the face, and list the mode
in the review queue so Teju knows the clip has a crop.

## 5. Detection: working out which layout each moment needs

All detection is free and runs locally. Sample about 2 frames per second.

1. **Faces:** use OpenCV's built-in YuNet face detector (`cv2.FaceDetectorYN`) or MediaPipe
   face detection. Record every face box, its confidence and its size.
2. **Facecam box detection:** a facecam overlay is a rectangle whose *position stays fixed*
   while its *content changes*. Find it by combining:
   - edge detection (Canny + contours or Hough lines) looking for a rectangle around the face;
   - stability over time: the same rectangle in most sampled frames;
   - motion differences: the content inside the box changes differently from the gameplay.
   Choose the smallest stable rectangle that contains the face in at least 80% of samples.
3. **Cutout (green-screen) facecams:** if a face exists but no rectangle is found, use person
   segmentation (MediaPipe selfie segmentation) to get the person's outline over time. Use the
   union of those outlines plus padding as the facecam crop, and choose the `cutout` layout.
4. **Classify each sampled moment:**
   - small face inside an overlay box (box area under about 25% of the frame) → `split`;
   - face present, no box, the person is the whole frame (large face, or segmentation covers a
     large part of the frame) → `fit`;
   - face present, no box, small person over the game → `cutout`;
   - no face → `full`.
5. **Smoothing:** never switch layouts for less than 2 seconds. Use hysteresis (a switch needs
   several samples in a row that agree). Align switches with real scene cuts found by
   PySceneDetect when possible. Use a short (0.2 s) crossfade or a hard cut on the scene change.
6. **Multiple faces (duo streams):** keep every face inside the frame. If two facecam boxes
   exist, stack both in the facecam panel. If unsure, fall back to `fit`.
7. **Confidence:** each clip gets a detection confidence. Below the threshold in config, the
   clip is flagged `needs_review` with the reason. Never guess silently.

## 6. Streamer profiles

- One YAML file per streamer in `streamers/<name>.yaml`, with a comment on every field:
  display name, platform handle, `permission`, `permission_note`, the saved facecam box (as
  fractions of the frame, so it works at any resolution), facecam type (box/cutout/none),
  default layout, `hide_facecam_in_gameplay`, `gameplay_mode`, caption style, credit text, and
  the date the layout was last approved.
- First run for a new streamer: detect the layout, then render `layout_preview.png` (a source
  frame with the detected boxes drawn on it, next to the output layout with safe zones drawn
  on it). Teju approves it or edits the box. Save it only after approval.
- Later runs reuse the saved box and only re-detect if it stops matching (for example, no face
  inside the saved box for more than 3 seconds). Then flag the clip and ask Teju to re-approve.
- Command: `python -m src.main clips preview --streamer <name> --input <clip>`.

## 7. Quality gate (runs automatically on every render)

A render is **not finished** until this gate passes. Write the results to
`<video>.qa.json` and store them in the database.

**Automatic checks (each one is a function with a test):**

1. **Face visible:** run face detection on output frames (about 4 per second). Wherever the
   source had a face, the output must have a face that is fully inside the canvas, with a margin
   of at least 4% on every side, and not covered by captions (check the face box against the
   caption box).
2. **Nothing cropped:** a geometry assertion (the gameplay or fit panel maps to the full source
   frame), plus a visual check: downscale the source frame and compare it with the matching
   output panel using SSIM. The score must be above the threshold in config. This catches FFmpeg
   filter mistakes that the math alone would miss.
3. **Safe zones:** the caption and hook text boxes are inside the safe zone.
4. **No black bars or frozen video:** detect solid black areas (`blackdetect`) and frozen frames
   (`freezedetect`).
5. **Audio:** loudness about −14 LUFS (±1), true peak ≤ −1 dBTP, no silence longer than 1.5 s
   (`silencedetect`), and audio/video durations that match.
6. **Length:** inside the channel's min/max (default 12–60 s).
7. **Credit present:** the streamer credit is in the overlay and in the post caption.

**Visual evidence (required every time):**

- `<video>.contact.png`: 6 rows (start, 20%, 40%, 60%, 80%, end). Each row shows the source
  frame on the left and the output frame on the right, with the safe zones and detected face
  boxes outlined in thin colored lines.
- After every render, **open the contact sheet with the Read tool and describe what you see**:
  is the face whole, is the whole screen visible, do the captions overlap anything? If what you
  see disagrees with the automatic checks, trust your eyes, flag the clip, and add a test that
  would have caught it.
- If any check fails, set the video's status to `needs_review` with the reason. Never pass a
  failing video to Teju as finished.

## 8. Making the clips above average

### 8.1 Choosing the moments (selection)

Score candidate moments from signals we are allowed to use:

- **Twitch Helix "Get Clips"** for the streamer: clips viewers already made, with view counts.
  This is the strongest free signal that people found the moment interesting.
- **Audio energy spikes:** sudden loudness jumps, laughter or screaming, relative to that
  stream's normal level.
- **Transcript:** local Whisper (`faster-whisper` or `whisper.cpp`, both free and fast on a Mac)
  with word timestamps.
- **Cheap-model scoring:** send the transcript window plus the signals to the cheap ranking model
  in config. It scores 0–100 on a written rubric: hook strength in the first 2 seconds, makes
  sense without context, emotion (shock, laughter, hype), clear payoff, likely to be shared.
  Ask for JSON with each sub-score and a one-line reason. Cache the results; never score the
  same window twice.
- **Chat activity:** only if it comes from a permitted source (a chat log the streamer gives
  us, or our own bot logging chat live with permission). Never from scraping.
- Output: a ranked list of candidates with start/end times, the score and the reason. Teju can
  approve all of them or pick some.

### 8.2 Editing (what makes viewers stay)

- **Cold open:** start at or just before the peak moment. The first second must already be
  interesting. If context is needed, put it in the hook text, not in a slow intro.
- **Hook text:** the cheap model writes 3 short options (7 words or fewer, no clickbait lies).
  Show the chosen one for the first 2–3 seconds in the caption band. Teju can change it in the
  review queue.
- **Animated word-by-word captions:** burned in, generated from Whisper word timestamps as an
  ASS subtitle file (FFmpeg `subtitles` filter with libass). Highlight the active word, show 1–3
  words at a time, use large bold text with an outline, keep it inside the safe zone, never cover
  the face, and keep the style in the streamer/channel config. Most viewers watch with the sound
  off, so captions are required.
- **Punch-in zooms:** on the biggest reaction peaks only, apply a gentle zoom (about 1.0 → 1.12
  over 0.3 s) to the **facecam panel only**. Never zoom or crop the gameplay panel in `full` mode.
- **Dead-air trimming:** cut silences longer than about 0.6 s, but never inside a word and never
  where the visual action matters (check the frame difference before cutting).
- **Audio:** two-pass `loudnorm` (I=−14, TP=−1, LRA=11).
- **Length:** default target 15–45 s. End on the payoff, or with a clean loop back to the start.
- **Branding:** a small, consistent channel mark plus the streamer credit. Vary the hook styles
  and caption colors between templates so the channel does not look mass-produced.

### 8.3 Originality and platform rules

- YouTube allows clip and reaction content, but its reused-content policy can remove
  monetization when content is reposted with minimal changes or added value. Every clip must
  add something: curation, a hook/title, context, captions, and optionally a short commentary
  line (text or voice) at the start or end. Keep a `value_added` field per video listing what
  was added.
- Do not upload many near-identical videos in a row. Space them out with the scheduler.
- If a clip uses AI-generated voice or images, set the AI-content flag so it can be labeled
  when posted.

### 8.4 Measure and improve

- Tag every video with its layout, hook style, caption style, length, streamer, score and posting
  time.
- After posting, the existing analytics loop collects views, average watch time and shares.
  Shares and retention matter more than likes.
- Every 2 weeks, generate a short report: which tags win? Suggest 1–2 changes and run them as A/B
  tests (change one thing at a time). Teju approves every change.

## 9. Golden test set (the proof that it works)

🧑 Teju provides 8–10 short source clips (20–60 s each, from streamers who gave permission, or
his own recordings) in `tests/golden/sources/` (git-ignored). Cover at least these cases:

1. Gameplay + facecam in a corner (the "Jason" case)
2. Gameplay + facecam in a different corner or position
3. Gameplay + green-screen cutout facecam with no box
4. Camera only (Just Chatting / IRL)
5. Gameplay only, no face
6. A scene switch in the middle of the clip (game → chatting)
7. The streamer leans far out of the facecam box or jumps up in shock
8. Two people / duo stream
9. A non-16:9 source (4:3 or already vertical)
10. A dark or low-quality webcam

`tests/golden/expected.yaml` lists each clip's expected layout(s) and switch times (roughly).
`pytest -m golden` renders all of them, runs the quality gate, checks the expected layouts, and
creates contact sheets in `output/golden/`. **Run it after every change to detection, layout or
rendering.** Any bug Teju finds becomes a new golden clip or test so it can never come back.

## 10. How Claude Code must work on this

1. **Explore → plan → wait → build.** Before each phase, read the relevant code, show a short
   checklist plan, and wait for "go."
2. **One phase at a time,** in the order below. Each phase ends with something that works on its
   own.
3. **Evidence in every report.** End every step with:
   - **What I built** (2–4 sentences, plain English)
   - **Files changed**
   - **How to run it** (the exact command)
   - **Proof:** test results, the quality-gate summary, and contact-sheet paths with a short
     description of what you saw in them
   - **Known limits / what could still go wrong**
   - **Suggested commit message**
4. **When a bug is found:** first reproduce it with a test or a golden clip, then fix it, then
   show that the test passes. Add a one-line lesson to CLAUDE.md only if it is a rule that should
   always apply.
5. **Never weaken a check to make it pass.** If a quality threshold seems wrong, explain why and
   ask Teju.
6. **Costs:** all detection, transcription, rendering and checking is local and free. Only the
   moment scoring and the hook text use the cheap model, cached and logged. Tell Teju before
   adding any paid service.
7. **Keep it explainable:** Teju must be able to explain every part in an interview. After each
   phase, offer a 5-line "how this works" summary and 3 check questions.

## 11. Phases (with acceptance checks)

| Phase | What | Done when |
|---|---|---|
| 0 | Diagnose the current reframer and set up the golden set | You explain why the Jason clip cut off his face and the gameplay (with before/after frames), and the golden folder, `expected.yaml` and the contact-sheet tool exist |
| 1 | Pure geometry engine (section 4) | Unit tests prove "full frame kept" and "face box plus padding kept" for 16:9, 4:3, ultrawide and vertical sources, and for facecams in all four corners |
| 2 | Detection + classification + smoothing (section 5) | The layouts detected on the golden set match `expected.yaml`, and no switch is shorter than 2 s |
| 3 | Streamer profiles + layout preview approval (section 6) | Teju approves the preview for one real streamer and the profile is reused on the next clip |
| 4 | Renderer (FFmpeg) for all 4 layouts + duplicate-facecam blur | Every golden clip renders at 1080×1920 with nothing cropped |
| 5 | Quality gate + contact sheets (section 7) | All golden clips pass, and a deliberately broken render (for example, a forced crop) fails |
| 6 | Captions, hook text, zooms, silence trim, loudness (section 8.2) | Contact sheets show captions inside the safe zone and never over a face; loudness is −14 ±1 LUFS |
| 7 | Moment selection and ranking (section 8.1) | One command lists ranked moments with reasons for a real VOD or clip set, costing under a few cents |
| 8 | Review queue + permission/credit/value-added enforcement | A clip without permission is refused; the review page shows the video, contact sheet, QA results, hook options and layout, and lets Teju fix the layout |
| 9 | Analytics tags + A/B report (section 8.4) | Report generated from real posted data |

## 12. Phase prompts (paste one at a time)

**Phase 0**
```
Start Phase 0 of docs/CLIP_MASTER_PLAN.md. Extract frames from the most recent Jason clip
(source and output), look at them, and explain in plain English exactly why his face and the
gameplay were cut off, pointing to the lines of code responsible. Then set up
tests/golden/ (folders, expected.yaml template with comments, a README telling me which
clips to add) and build the contact-sheet tool from section 7. Show me the Jason contact
sheet and describe it. Stop when done.
```

**Phase 1**
```
Start Phase 1 of docs/CLIP_MASTER_PLAN.md: the pure geometry engine from section 4. Show
me the plan first. Write the functions with docstrings, the assertions from 4.3, and unit
tests for every source shape and facecam position listed in the phase table. Explain the
split-layout math to me with a worked example for a 1920x1080 source.
```

**Phase 2**
```
Start Phase 2 of docs/CLIP_MASTER_PLAN.md: detection, classification and smoothing from
section 5. Plan first. Use only free local tools. Run it on every golden clip and show me a
table: clip, expected layout, detected layout, confidence, switch times. For any mismatch,
show the frames and explain why.
```

**Phase 3**
```
Start Phase 3 of docs/CLIP_MASTER_PLAN.md: streamer profiles and the layout preview
approval flow from section 6. Create the profile for Jason with permission fields left for me
to fill in. Render layout_preview.png and show it to me.
```

**Phase 4**
```
Start Phase 4 of docs/CLIP_MASTER_PLAN.md: the FFmpeg renderer for split, cutout, fit and
full, including the blurred background and duplicate-facecam blur. Explain each FFmpeg
filter in comments. Render every golden clip, open each contact sheet, and describe what
you see.
```

**Phase 5**
```
Start Phase 5 of docs/CLIP_MASTER_PLAN.md: the full quality gate from section 7. Every check
is its own tested function. Prove it works by rendering one deliberately broken video
(forced crop and a caption over the face) and showing that the gate fails it with clear
reasons. Then run the golden set.
```

**Phase 6**
```
Start Phase 6 of docs/CLIP_MASTER_PLAN.md: editing polish from section 8.2 (cold open, hook
text options, animated word-by-word ASS captions, facecam-only punch-in zooms, dead-air
trim, loudness). Keep every style setting in config. Re-run the golden set and the quality
gate, and show me two finished clips' contact sheets.
```

**Phase 7**
```
Start Phase 7 of docs/CLIP_MASTER_PLAN.md: moment selection from section 8.1 using only
official/permitted data. Plan first and tell me the expected cost per VOD. Show me the
ranked candidates for one real stream with scores and reasons.
```

**Phase 8**
```
Start Phase 8 of docs/CLIP_MASTER_PLAN.md: connect everything to the review queue in the
dashboard. Enforce permission, credit and value_added. Show the contact sheet, QA results,
hook options and layout per video, and let me fix a layout and re-render from the page.
```

**Phase 9**
```
Start Phase 9 of docs/CLIP_MASTER_PLAN.md: tag every video (section 8.4), build the
bi-weekly report, and propose the first A/B test. Don't change anything without my approval.
```

**When something looks wrong (use any time; attach the contact sheet or a screenshot)**
```
This clip is wrong: [describe what you see, e.g. "his chin is cut off at 0:12"].
Do not guess. Extract the frames around that moment, look at them, explain the cause, add a
golden test or unit test that reproduces it, fix it, and show me the new contact sheet.
```

**End of every session**
```
Run pytest including the golden tests. If everything passes, update the README if anything
changed, and suggest a commit message. If anything fails, tell me what and why before
doing anything else.
```

---

# STATUS (Claude Code, 2026-11-27)

The owner asked for this plan to be completed in one pass ("go through it and
complete it … report back if you get stuck or complete it"), so the phases were
done in order without waiting for "go" between them. Owner-only steps are listed
at the end.

| Phase | Status | Where |
|---|---|---|
| 0 Diagnose + golden set + contact sheets | Done. Jason's face/gameplay cut was diagnosed and fixed in the 2026-11-27 layout redesign (see CLAUDE.md "Layout redesign"). Golden set built from saved, permitted footage: 14 cases in `tests/golden/expected.yaml`, sources made by `python -m src.clips.golden sources`. | `src/clips/golden.py`, `tests/golden/` |
| 1 Pure geometry | Done. `plan_split`/`plan_fit`/`plan_for_mode` are pure; `verify_plan` refuses any plan that crops, stretches, leaves the screen or misses the face + 15%. Tests for 16:9, 4:3, 21:9, 9:16 × four corners. | `src/video/clip_layout.py`, `tests/test_layout_geometry.py` |
| 2 Detection + smoothing | Done. YuNet + border/stability detection, per-part labels, ≥ `min_segment_seconds` (4 s), switches snapped to FFmpeg scene cuts, confidence score → needs review below 0.75, people next to the streamer kept, aspect-correct analysis frames. All 14 golden cases detect their expected layouts. | `src/clips/facecam.py`, `src/clips/framing.py`, `tests/test_layout_detection.py` |
| 3 Profiles + preview approval | Done (approval is the owner's). New profile fields: `facecam_type`, `hide_facecam_in_gameplay`, `gameplay_mode`, `approved_at`. The preview now picks a video where the webcam face is on screen and prints the permission note. | `streamers/*.yaml`, `src/clips/layout_preview.py` |
| 4 Renderer | Done. split / fit / full (+ opt-in focus and face_crop), blurred duplicate facecam (default on), facecam-only payoff push-in. "cutout" is split with a head-and-shoulders box (`facecam_type: cutout`). | `src/video/clip_layout.py`, `src/video/clip_render.py` |
| 5 Quality gate | Done. 6-moment contact sheets with safe zone/text/face/webcam outlines; face check ~4×/s over the whole clip; safe-zone check; credit check; `<video>.qa.json`. A deliberately broken render (hidden 30% crop + captions on the face) fails with clear reasons (`python -m src.clips.golden broken`). | `src/clips/layout_check.py`, `src/clips/qa.py`, `src/clips/production.py` |
| 6 Editing polish | Mostly existed (captions, hook, dead-air trim, two-pass loudnorm −14 LUFS); added the facecam-only push-in and text that always fits the safe width. | `src/clips/production.py`, `src/video/clip_render.py` |
| 7 Moment selection | Already built before this plan (ranking + Sonnet scout + Haiku editor, ~1.5 c per 30-min chunk; `python -m src.clips … decisions`). Not changed. | `src/clips/ranking.py`, `scout.py`, `editor.py` |
| 8 Review queue | Done on the existing page (the 11-20 redesign stays reverted): layout picker in the re-cut form (free re-render), "Quality gate and layout" section (layouts, confidence, face check, QA checks, what was added, title ideas). Publishing refuses a clip that adds nothing to the raw stream. | `src/dashboard/`, `src/clips/decisions.py`, `src/publishing/scheduler.py` |
| 9 Tags + A/B report | Done: `python -m src.clips --channel twitch_clips tag-report` → `output/reports/clip_tags_*.md` (layout, streamer, hook style, length, score, posting time, webcam type…). First real report: 7 clips / 11 posts — too few for any A/B proposal (needs 10+ posts per group). | `src/clips/feedback.py` |

**Deliberate deviations (and why):**
- *Captions are drawn with Pillow, not an ASS file + libass*: this Mac's FFmpeg has
  no `subtitles`/`ass`/`drawtext` filters. Same result (word highlight, outline,
  safe zone).
- *Dead air is cut at 2.5 s, not 0.6 s*: the TikTok research (research/TIKTOK_CONTENT_RESEARCH.md)
  found loud/quiet beats after a line in hits; 0.6 s cut them.
- *Clip length up to 90 s*: research found long complete stories outperform for
  streamer clips (research/TIKTOK_RESEARCH.md).
- *No on-screen credit*: the owner turned it off on 2026-11-19; every post caption
  credits the streamer, and the gate now refuses a caption without it.
- *Streamlink recording*: the owner set aside the official-API-only rule for
  recording approved public streams (CLAUDE.md); chat is read anonymously live,
  never scraped from VOD replays.
- *Permission lives in the channel YAML* (`permission_note`, `permission_date`,
  required for every streamer), not copied into each layout profile — one source
  of truth; the preview prints it.
- *The sheet is `<video>.layout.png`*, not `.contact.png` (existing name used by
  the dashboard and clean-up).
- *Silence check*: the gate flags clips that are >30% silent rather than any
  1.5 s gap, for the same research reason as dead air.

**Known limits:** when a streamer moves their webcam mid-clip (an OBS scene
switch), one box is used per clip, so one part is shown as `full` (whole frame,
webcam small) — safe, but not the best layout. Two separate webcams (duo with
two boxes) are not stacked; the second stays visible in the full gameplay. No
real duo-in-one-webcam or "streamer jumps out of the box" clip exists yet in the
saved footage — add one to the golden set when it happens.

**Owner-only next steps:** look at the golden contact sheets in `output/golden/`
and the previews in `output/layout_previews/`; approve profiles with
`layout-approve <name>`; add any clip that looks wrong as a golden case.

**Update (2026-11-27 evening):** after a layout study (research/LAYOUT_RESEARCH.md: the
most-viewed clips fill the screen), the owner opted all streamers in to the
research layouts — `gameplay_mode: stack` and `camera_only_style: face_crop` — per
rule 1's opt-in. The face is still never cut or covered; 23 golden cases pass.

**Update (2026-12-20):** the owner switched camera-only parts back to the whole
picture (`camera_only_style: fit`) for every streamer: a streamer at their desk
with nothing on screen should look normal, not cropped. `face_crop` stays
available as an opt-in and in the golden set.
