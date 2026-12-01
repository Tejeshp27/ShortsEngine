<!-- Operating guide for the local Twitch/Kick clipping pipeline, its API limits and reproducible tests. -->
# Twitch and Kick clipping automation

This extends the existing ShortsEngine app. It keeps the news channel, login,
encrypted publishing accounts and review queue. The clips workflow is:

```text
Official Twitch clips ──┐
Completed OBS/creator  ─┴─► fingerprint ► Whisper ► speech/audio/frame signals
recordings (both sites)                        │
                   ranked, diverse moments ◄───┘
                       │
             optional Claude assessment/metadata
                       │
            FFmpeg vertical edit + word captions
                       │
            full decode + format/duration check
                       │
          review ► persistent posting schedule
                       │
          YouTube upload / TikTok inbox or manual MP4 export
```

## How moments are chosen and edited (overhaul, 2026-11-20)

Later research that changed the rules (2026-11-21 to 11-23, ranking profile v3): the
TikTok watching study, [TIKTOK_CONTENT_RESEARCH.md](TIKTOK_CONTENT_RESEARCH.md)
(section 3a lists every change) and the plain-English [CLIP_PLAYBOOK.md](CLIP_PLAYBOOK.md).
The diagram below shows the 2026-11-20 design with v3's numbers where they changed.

Research behind every rule: [VIRAL_CONTENT_RESEARCH.md](VIRAL_CONTENT_RESEARCH.md)
(130 real Shorts measured with the YouTube API, 5 watched frame by frame,
~25 GitHub projects inspected). Switched on in `channels/twitch_clips.yaml`
(`ranking`, `framing`, `trimming`, `titles`, `qa`, `captions.style/other_voices`);
channels without those sections keep the older path.

```text
recorded hour ─► Whisper words + sound labels (laughter, scream, cheer, speech, music;
                 CED-tiny via sherpa-onnx, ~20 s per hour) + chat counts + motion
              ─► ranking.py: propose windows around possible payoffs, score 7 categories
                 locally (humor 25 · surprise 25 · hook 15 · clarity 15 · pacing 5 ·
                 conversation 10 · quality 5; config/clip_ranking/v3.yaml since 2026-11-23)
              ─► faces (expressions.py, FER+): 10 windows read once a second; peak surprise
                 and 2+ faces re-rank them, the best 6 go on (v3; laughing faces unscored)
              ─► editor.py: ONE Haiku call reads the 6 best windows (transcript + LAUGH/
                 SCREAM/CHAT and face marks), explains the joke, sets setup-start/payoff-end,
                 scores, rejects weak ones, writes title ideas  (~1–2 cents per hour).
                 It is also told the channel's `current_topics` (e.g. "GTA 6", until a set
                 date), so first reactions and hot takes about the week's big story are
                 kept instead of being dismissed as game dialogue (Haiku 4.5 was kept
                 after a Haiku/Sonnet/Opus test on 2026-11-25: no model was better)
              ─► decide: blend (85% model / 15% evidence), reject no-payoff / unclear /
                 no event / duplicate / below 62; at most N per recording — zero is allowed
              ─► titles.py: hook text, YouTube title, TikTok description, ≤4 hashtags;
                 banned clickbait phrases, ≤1 caps word, ≤1 emoji, names/numbers must be
                 in the clip, no repeated formula; fallback = a real quote from the clip
per clip      ─► trimming.py: start at the first line (skip a lone "okay"), cut dead air
                 (≤3 cuts), keep the pause before the payoff, end ~1 s after it (longer
                 while people laugh)
              ─► caption_check.py: drop Whisper stock phrases over silence, repetition
                 loops, unheard words; shorten stretched words; other voices kept only in
                 a back-and-forth with the streamer and not over game music
              ─► facecam.py: YuNet faces on 1 frame every 2 s → the steady small face is
                 the streamer's webcam (NPCs move/come and go) → webcam box = its border,
                 or head+shoulders over all frames, + padding (saved per streamer in
                 streamers/<name>.yaml) → each part labelled split / fit / full, smoothed
                 (no layout shorter than 4 s)
              ─► render: the WHOLE stream is always on screen, never cropped (split =
                 facecam enlarged on top + full gameplay 1080x608 below; fit/full = whole
                 picture on a blurred copy); hook + captions in the band between
              ─► layout_check.py: start/middle/end frames vs the source: whole picture
                 shown, shape kept, face fully in the facecam panel, text off the pictures;
                 contact sheet <video>.layout.png; any failure = "needs review"
              ─► qa.py: video/audio/caption/content checks → score; failing clips are
                 skipped, never regenerated in a loop
              ─► decisions.py: everything above saved per clip (database + <video>.decision.json)
                 and per recording (output/clip_decisions/twitch_clips.jsonl)
```

Commands:

```bash
python -m src.clips --channel twitch_clips decisions         # chosen and skipped moments, with reasons
python -m src.clips --channel twitch_clips feedback          # performance by length/layout/title style
python -m src.clips --channel twitch_clips feedback --write  # save a suggested v2 profile (never auto-active)
python -m src.clips.research --channel twitch_clips          # refresh the YouTube research data (free quota)
```

Improvement loop: `feedback` normalises views by age (per day) and by the channel's
median per platform, compares groups only with ≥5 clips, and suggests weight
changes of at most ±15% only after ≥20 published clips with decision records. Try a
suggestion with `ranking.ab_profile` (every other recording uses it), compare, then
switch `ranking.profile`; roll back by pointing it at the old file.

Measured on real footage (12 sources, 6 streamers; details in the 2026-11-20 entry of
CLAUDE.md): the old pipeline turned every source into 1–3 clips scored 82–97 and
mostly 50–60 s long (14 clips); the new one kept 6 moments from 12 sources (19–55 s;
a second run kept 7), skipped the rest with written reasons, found every webcam
automatically (including Jason's moved camera), and cost $0.07 for all 12 editor calls.
Samples: `output/overhaul_test/clips/`.

Known limits: the editor model's judgement varies between runs (two runs on the same
hour kept 0 and 2 moments); vocal/game audio is not separated (no GPU), so NPC lines
over no music can still be captioned in an exchange; moving IRL cameras fall back to
the whole picture; TikTok/retention analytics are not available to the feedback loop.

## Packaging experiments (titles, hashtags, caption looks)

`src/clips/packaging.py` gives every new clip a different combination of title emoji and casing, hashtags, caption style, context-line time and post-caption style. Each option is tried at least 3 times. After that, a standard bandit method (Thompson sampling) picks options in proportion to how likely they are to be best. A post counts as a success when its YouTube views per day are at or above the channel median; posts younger than 48 h are not judged. Weak options become rare but never disappear, so the system notices if tastes change. See the progress and any winner with `python -m src.clips --channel twitch_clips feedback`. Configure or narrow the options in the `packaging:` section of `channels/twitch_clips.yaml`.

## Run on your Mac

Use the existing environment if it is installed. For a fresh installation:

```bash
brew install python@3.11 ffmpeg whisper-cpp
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -m src.dashboard.set_password
python -m src.dashboard.app
```

Open `http://localhost:8000/clips/twitch_clips`. Set a password before exposing the
app to any network. The server binds to localhost by default. Existing `.env` files
must be kept; do not overwrite yours with the example.

No new Python package is required for clipping. It uses installed FFmpeg, Pillow,
NumPy, HTTPX, Pydantic, FastAPI, SQLite and PyYAML. whisper.cpp is used instead of
Python Whisper packages because it works with this Mac's Python 3.15 and Apple
Silicon without PyAV/ONNX Runtime wheels. CPU-only Linux also works. The optional
`faster-whisper` install in the existing environment has missing `av`/`onnxruntime`
dependencies; clipping does not import it. Prefer Python 3.11 for fresh installs.

The first transcription downloads the free model to `models/whisper/` (small.en is
roughly 466 MB). Select `transcription.whisper_model: base.en` for a smaller model.
Use `small`/`base` and change `language` for other languages. Transcripts are cached
by recording fingerprint, model and language. Paid APIs are off by default.

## Demo without API credentials

```bash
source .venv/bin/activate
python -m src.clips.demo
```

On macOS this generates original test-pattern video with the system `say` voice,
runs **real whisper.cpp**, scores moments, renders captions, verifies the export,
saves drafts in an isolated demo database and exercises the publishing dry-run
path. It never uploads. See `output/clips_demo/report.json` for actual MP4 paths.
Generated media lives under `output/` and is not committed. The attribution is a
synthetic test label, not a real streamer's channel.

For deterministic testing without a speech model, or on a host without `say`:

```bash
python -m src.clips.demo --fixture --output output/clips_demo_fixture
```

This version uses a tone and an explicitly labelled caption-timing fixture. It
does **not** demonstrate speech recognition. Neither demo uses the real account
database, starts automation or calls paid APIs. Run the normal dashboard workflow
below to see imported videos in your own review queue.

## Add creators and recordings

Use **Stream clips → Add an approved streamer**. Supply platform, username,
written-permission note/date, and optionally a completed-recording directory.
Settings are stored in `channels/twitch_clips.yaml`; the dashboard preserves
unrelated YAML text and comments. You can edit that file directly too:

```yaml
# Sources with permission to edit and publish their recordings.
streamers:
  # One authorized creator.
  - username: example_creator        # channel login, without the site URL
    platform: kick                  # twitch or kick
    permission_note: Written agreement received  # reference to your agreement
    permission_date: '2026-11-17'     # date permission was actually granted
    enabled: true                   # false blocks further processing/uploads
    recording_directory: /Users/you/Movies/creator-completed  # completed files only
```

Place only finished MP4/MOV/MKV/WebM files in the inbox. Use a separate OBS working
folder and move finalized recordings into it. Recently modified files, symlinks,
temporary extensions and files changing during import are skipped/refused. An
unchanged source path/size/mtime is not rehashed every poll. SHA-256 also catches
identical files with different names; the same footage cannot be assigned to a
different creator silently. Keep enough disk space for the original and cached copy.
Unreadable folders and unusable files are skipped independently and reported on
the cycle's job page. Other recordings continue, and duplicates do not consume
the per-cycle import limit. Reassigning an inbox to another creator reports
conflicts with footage already attributed to the original creator.

Alternatively use the dashboard import form or the terminal:

```bash
python -m src.clips --channel twitch_clips record /path/session.mp4 \
  --streamer example_creator --platform kick --i-own-this
python -m src.clips --channel twitch_clips cycle --dry-run
python -m src.clips --channel twitch_clips cycle
```

`record` and `cycle` use the same persistent job worker as the dashboard. The CLI
waits and prints the job result. `--dry-run` skips ingestion, external requests,
model downloads, rendering and publishing. The older `find`, `make`, `run`, `upload`
commands remain available; `make`/`run` use the older per-clip Claude picker and
can incur the configured existing API costs. Use `cycle` for the new free default.

For already-exported short Kick clips, `upload FILE --streamer NAME --i-own-this`
still works. Full recordings should use `record`, which produces multiple moments.

Optional engagement data can accompany an imported recording as
`session.engagement.json`. Provide aggregated real counts with timestamps relative
to the recording, for example `[{"time": 10, "count": 2}, {"time": 20, "count": 40}]`.
It is read once at import. Do not include chat message content or private identifiers.
There is no historical chat scraping or live EventSub/chat collector in this MVP.

## What the scores mean

The local scorer proposes context windows around speech cues, loudness peaks,
frame changes and supplied engagement spikes, plus regular coverage of the whole
recording. It scores the windows rather than accepting arbitrary time slices.

| Dimension | Local evidence |
|---|---|
| Entertainment | Configured excitement words and volume change |
| Hook | Speech cues in the opening six seconds |
| Audience | Relative engagement counts, only when supplied |
| Context/clarity | Speech coverage and sentence endings |
| Audio | Audibility and probable clipping |
| Visual | Differences between small grayscale frames sampled once per second |

`analysis.weights` controls the weighted average. Missing audience data is excluded
and the remaining weights are normalized. Scores and component evidence are saved
in SQLite and shown on the clips page. Scores estimate usefulness; they are **not
calibrated virality probabilities**. Loud game sound can be mistaken for excitement;
frame changes do not identify a win, emotion or specific game event.

Candidates include setup and reaction padding, snap away from words and prefer
sentence endings. They obey configurable duration/count limits and suppress
substantial overlap and very similar speech. Recent near-identical transcripts
from the same creator are also suppressed across recordings. Re-encoded silent
footage is not reliably deduplicated perceptually.

Set `analysis.use_llm: true` to add cached Claude speech assessment and metadata.
This uses the existing Anthropic integration, configured model/prices, output
token limit, daily spending cap and maximum calls per run. Only short selected
transcripts are sent. It updates entertainment, hook and clarity estimates and
generates a grounded title/description. The local alternative is free and derives
titles/descriptions from actual speech. Invalid model output falls back to local
metadata. Unknown paid-call outcomes retain a spending estimate; inspect before
retrying. No new paid provider was added.

For contextual headlines without changing local scores, use
`hook_title.use_llm: true` and leave `analysis.use_llm: false`. The configured
clips channel uses this mode with `metadata.style` requesting dramatic, specific
hooks grounded in the selected speech. Hook-only requests omit paid scoring
fields. These calls use the existing `models.clip_pick`, token/call limits,
caching and dashboard job budget reservation. The preview's manually reviewed
headline required no paid call. `hook_title.seconds: 8` keeps the opening hook
readable; its position comes from the layout (above the picture in fit/full, under the facecam in split).

## Editing, captions and review

### Layouts — the whole stream is never cropped (2026-11-27)

The owner's rule: **nothing from the original stream may ever be cut off.** The
older layouts (center-crop, a fixed facecam box, tall face crops and the payoff
push-in) could cut off the face or the gameplay: Jason moved his webcam up after
his box was measured, so the saved box showed his chest while his face was cut
at the side, and the gameplay was a centre slice; on his IRL clip of 2026-11-26
the 10% payoff zoom cut off the man at the left edge and the viewer counter. Both
are gone. Layouts (`src/video/clip_layout.py`, 1080x1920 output):

| Layout | What the viewer sees |
|---|---|
| `split` (gameplay + facecam) | The webcam box enlarged on top (never cropped, at most `max_facecam_zoom`, always holding the face plus 15% room), a band for the hook and captions (it grows to fit the text actually drawn), then the **complete** stream 1080 px wide with its shape kept (16:9 → 1080x608, 4:3 → 1080x810). The leftover space is a blurred, darkened copy of the stream. `hide_facecam_in_gameplay: true` (the default since 2026-11-27, as the master plan asks) covers the small webcam inside the gameplay with a blurred patch so the face is not shown twice; a profile can say `keep`. A source too tall for a facecam panel (phone streams) gets `fit` instead. |
| `split` + `gameplay_mode: focus` (opt-in per streamer) | Like split, but the gameplay shows only the centre `focus_width` (75%) of the frame, so the game is bigger. It cuts the sides, so only the owner turns it on in a profile; the review page says so. |
| `fit` (camera only: IRL, Just Chatting) | The whole frame 1080 px wide on the blurred copy; hook above it, captions below. A tall (phone) source is shown smaller so the text still fits outside it. |
| `full` (gameplay with no webcam) | Same picture as fit (only the name differs). |
| `face_crop` (opt-in only) | A tall crop that follows the face. It cuts off the sides, so it is used only with `layout.camera_only_style: face_crop` (or `mode: face_crop`). The whole-picture payoff zoom only works here. |

`layout.mode: auto` (this channel) lets `src/clips/facecam.py` choose per part of
each clip: one frame every 2 s (`framing.sample_every_seconds`, read with the
video's own shape kept) is checked with the free YuNet face detector. The
streamer's webcam is the small face that stays put; its box is the webcam's
border when one is found close to the head (Adin's pink frame; a line more than
1.2 head heights above or below is another panel, e.g. the chat box under Kai
Cenat's webcam), or the head and shoulders across all frames (Jason's camera,
which has no frame — the "cutout" type), plus `facecam_padding`. Someone sitting
next to the streamer in the same webcam is kept in the box too. Each frame is
labelled split (the webcam face is in the box, or the box still looks like the
webcam), fit (a big face: camera-only) or full (no webcam). A one-frame miss is
ignored, no layout lasts less than `min_segment_seconds`, and a switch moves onto a
real scene cut within 2 s when there is one. The share of frames that agree with
the chosen layout is the **confidence**; below `framing.min_confidence` (0.75) the
clip is marked needs review instead of being guessed.

**Research layouts (opt-in per streamer; all streamers since 2026-11-27).**
docs/LAYOUT_RESEARCH.md found that the most-viewed clips fill the screen. A
profile's `gameplay_mode: stack` gives gameplay parts the facecam filling the top
45% (the webcam enlarged up to `stack_max_zoom`, 6x) and the gameplay cut to fill
the bottom 55%, the caption on the seam and the hook above the face (or under the
captions when the face sits high). `camera_only_style: face_crop` gives camera-only
parts a full-screen crop that pans with one main person (faces checked every 0.5 s)
and cuts when the focus moves to someone else; a crowd (focus changing within 2.5 s)
or a close-up wider than the slice keeps the whole picture. Both keep the face plus
15% padding uncut and uncovered (the gate checks the followed face by geometry).

**Facecam push-in** (`effects.facecam_zoom: 1.12`): after the payoff, only the
facecam panel zooms in over 0.3 s (centred on the face; the zoom is made smaller
whenever it would cut the face). The gameplay is never zoomed.

**Per-streamer profiles** (`streamers/<username>.yaml`, a comment on every
setting): the webcam box, `facecam_type` (box / cutout / none),
`hide_facecam_in_gameplay` (default / blur / keep), `gameplay_mode` (full /
focus), `default_layout` (`split` = detect per clip; `fit`, `full` or `face_crop` =
always that), `approved` and `approved_at`. The first detection writes the profile
with `approved: false`; later clips reuse the saved box whenever any steady webcam
face is inside it (a face in another stream the streamer is watching does not
replace it) and only detect again when none is (the old box is kept as
`previous_facecam`; the owner's choices are kept). A clip with no steady webcam
face (IRL) simply gets fit. Until a box is approved, every clip using it is marked
**needs review**. Permission stays in the channel YAML (`permission_note`,
`permission_date`, one place); the preview prints it.

```bash
python -m src.clips --channel twitch_clips layout-preview jasontheween      # detects if needed; writes output/layout_previews/jasontheween.png
python -m src.clips --channel twitch_clips layout-preview jasontheween --video FILE --at 30 --redetect
python -m src.clips --channel twitch_clips layout-approve jasontheween      # after checking the red box
```

To adjust a box by hand, edit `facecam` x/y/width/height in the profile and run
`layout-preview` again (without `--redetect`). A single clip's layout can also be
changed on its video page ("Change the moment or hook title" → Layout), which
re-renders it for free.

**Required check after every render** (`src/clips/layout_check.py`):
- `whole_picture`: at 6 moments (start, 20%, 40%, 60%, 80%, end) the stream
  picture on screen matches the complete source frame better than a 5%-cropped
  copy (correlation ≥ 0.8; real renders score 0.95–1.00 vs 0.5–0.86 cropped).
- `shape_kept`: aspect ratio within 1%.
- `face_timeline`: about 4 times a second across the whole clip, wherever the
  source shows a face, the finished video shows it whole — not touching a side of
  the facecam panel that we cropped (a face cut by the camera's own edge is not
  ours), 4% from the screen edges, and not under the text. A face the detector
  misses in up to 10% of frames is tolerated (motion blur); a cut face never is.
- `text_clear` / `text_in_safe_zone`: hook and captions cover neither picture and
  stay inside the safe zone (`layout.safe_top/bottom/left/right`: 120/420/40/140
  px, the apps' tabs, caption and buttons).
- The layout maths itself refuses any plan that would crop, stretch or cut the
  face (`clip_layout.verify_plan`), so a bug fails loudly instead of rendering.

The contact sheet `<video>.layout.png` (source | output at the 6 moments, with
the safe zone in yellow, text in blue, faces in green and the webcam box in red)
and `<video>.qa.json` (every QA check, the layout report, what the clip adds to
the stream and the credit) are saved next to the video; both are deleted with it.
Any failure adds "Needs review: …" to the clip's quality report (which also
blocks automatic approval) instead of passing it.

**Golden test set** (`tests/golden/`, docs/CLIP_MASTER_PLAN.md section 9): 14
short real clips with known correct layouts (Jason's frameless corner webcam,
Adin's and Kai's bordered ones, a dark scene, huge game faces, IRL, Jason
watching another stream, Lacy's webcam moving at a scene switch, a hard cut from
gameplay to IRL, 4:3, vertical, a dark low-quality copy, a hidden webcam). Run
after every change to detection, layout or rendering:

```bash
python -m src.clips.golden sources      # once: cut the sources from saved footage (git-ignored)
pytest -m golden                        # or: python -m src.clips.golden run [names]
```

Contact sheets and `report.md` go to `output/golden/`.

All picture work happens in the one decoder filter graph: Lanczos resizing
everywhere, and a sharpen only on a panel that is enlarged (the facecam). A clip
that switches layout draws each layout and shows each one only during its own
time ranges (`overlay=…:enable='between(t,a,b)'`). Python draws text on the raw
frames and the encoder compresses once.

### Text and credit

- Captions: large Montserrat Black with an outline, the spoken word highlighted,
  always between x=90 and x=930 (clear of the like/comment/share buttons) and between
  y=300 and y=1440 (clear of the top tabs and the bottom ~20% caption/username area).
  `captions.center_y: null` lets the layout choose; a number forces a height.
- Credit tag: `credit.enabled`, `credit.seconds` (default 4; 0 = whole video) and
  `credit.font_size`. It sits top-left. Post captions always credit the streamer
  (`🎥 Clip: twitch.tv/name`) and add `✂️ Clipped by <name>` when Twitch reports who
  made the clip.
- Dead air: `editing.trim_quiet_start` starts 0.25 s before the first word;
  `editing.trim_quiet_end` ends 0.8 s after the last word when more than 2.5 s of
  speech-free tail follows. Both are on by default and keep clips ≥ 5 s.

### Profanity bleeping (`bleep:`)

`enabled` turns it on per channel. Words come from `config/profanity.yaml`: `words`
(whole words plus the listed `suffixes`), `match_inside` (roots caught inside longer
words, e.g. "motherfucker") and `allow` (never bleeped). Matching ignores case and
punctuation, and catches stretched letters ("fuuuck"), look-alike symbols ("sh1t",
"a$$") and censored transcripts ("f**k"). Each word's time span gets
`padding_seconds` (0.04) on both sides; a word Whisper reports as implausibly short
is widened around its middle to about 0.07 s per letter (at least `min_seconds`), so
it cannot slip out around the beep. Overlapping spans merge. The voice is cross-faded
out over 8 ms and a `tone_hz` (1 kHz) sine plays at the replaced speech's level ×
`volume`. Captions show `f******` (`mask_captions`), and post titles/descriptions are
always masked with the same list. Each render writes `<video>.transcript.json` and
`<video>.bleeps.json` (what was said, how it was shown, the muted ranges and beep levels).

Whisper's word times are close, not exact; whisper.cpp times in particular are
segment edges. Long beeps (up to about 1 s for one shouted word) are the price of
never letting the word through; review the bleep log and watch the clip.

### Transcription engine

`transcription.engine: auto` uses whisper.cpp when installed, else faster-whisper.
On the real pilot clip, faster-whisper `small.en` returned 37 words for a shouted
45-second window and skipped most of the rant, while whisper.cpp kept it, so
whisper.cpp is preferred. faster-whisper can be selected explicitly; it needs
`pip install faster-whisper av`, and audio is passed to it as an array because
faster-whisper 1.2.1's file reader is incompatible with PyAV 19.

### Export quality (`encoding:` and `source:`)

`frame_rate: source` keeps the stream's own rate, rounded and capped at
`max_frame_rate` (60); a fixed number also works. Defaults: `crf: 18`,
`preset: slow`, `profile: high`, yuv420p, AAC 192k at 48 kHz, `+faststart`. The
decoder filter, encoder and caption clock use the same frame rate. `source.min_height`
(720) flags lower-resolution sources in the quality report; `reject_below_min: true`
refuses them. Always start from the highest-resolution copy available: enlarging a
low-resolution file does not make it HD, and the report records `"upscaled": true`
whenever any panel is enlarged.

### Speech and game audio

```yaml
audio:
  speech_enhancement: true  # optional FFmpeg dialoguenhance: lifts centred voices
  dialogue_boost: 2.0       # 0-3
  highpass_hz: 80           # remove rumble (0 = off)
  noise_reduction_db: 10    # light afftdn noise reduction (0 = off)
  compressor: true          # gentle 3:1 above -18 dB
  target_lufs: -14          # TikTok/YouTube loudness target
  true_peak_db: -1.0        # nothing above -1 dBTP
```

Steps (`src/video/clip_audio.py`): one FFmpeg run cuts and cleans the moment into a
32-bit float WAV (no clipping between steps); bleeps are applied with numpy; loudnorm
pass 1 measures it. If the peaks would exceed the target once the clip is made loud
enough, only those peaks are limited (4× oversampled, re-measured, up to four passes),
so pass 2 can stay in loudnorm's *linear* mode (one even gain, no pumping of
background noise). Pass 2 runs inside the final encode, so the sound is compressed
to AAC once; its peak target keeps 0.5 dB of headroom for AAC overshoot. Both
`dialoguenhance` (1536 samples) and `afftdn` (1200 samples at 48 kHz) delay the
sound; both delays are padded and trimmed so lips and captions stay in sync and the
last words are not cut. If this FFmpeg lacks a cleanup filter, the plain sound is
used (still bleeped and levelled) with a warning in the report.

A broadcast already mixes microphone, game and other voices; this cleans and lifts
speech but cannot separate them. The earlier bundled RNNoise model was removed in
favour of the lighter `afftdn` (stronger RNNoise suppression also removed game sound).
References: [loudnorm](https://ffmpeg.org/ffmpeg-filters.html#loudnorm),
[afftdn](https://ffmpeg.org/ffmpeg-filters.html#afftdn),
[dialoguenhance](https://ffmpeg.org/ffmpeg-filters.html#dialoguenhance).

### Source detail and optional silence edits

Capture the highest available original before enlarging facecam crops. The first
720p pilot's camera was only 285×191 pixels; encoding a large portrait cannot
recreate detail missing from that crop. Prefer native 1080p60 when available and
report unavailable quality explicitly in the future recorder. This does not
imply the continuous recorder is already installed.

Optional `editing.remove_long_silence` removes the middle of true audio-silent gaps
longer than `minimum_silence_seconds`, retaining padding and remapping captions.
It is off by default so game reactions are preserved. Spoken filler is kept;
removing it automatically can change meaning. Original timestamps stay in notes.

The quality gate checks H.264, AAC, resolution, duration and full-file decoding.
It warns on long black sections and very quiet sound. It does not verify every
word or decide whether content is appropriate to publish. Open each draft, preview
on a phone, edit publishing text/destinations, re-cut if needed, then approve.
Metadata edits and re-cuts return the video to review.

## Continuous operation and publishing

**Start automation** on the clips page, or:

```bash
python -m src.clips --channel twitch_clips watch
```

While the dashboard is open, its background checker enqueues due cycles. There
is one heavy worker by default, with heartbeats, a time limit and persistent
recording/render retry counts and exponential backoff. A failed source does not
stop other creators. Stop pauses future cycles and scheduled clip uploads; active workers finish safely.
Restarting recovers saved recordings, picked intervals and captions. Interrupted
jobs retain their history and the next cycle resumes saved clip stages, subject
to retry limits. Completed draft/link writes are atomic to avoid orphan duplicates.

The clips settings form controls interval, threshold, maximum clips, daily upload
limit, layout, posting times, review and publishing dry runs. Timezone and
destination accounts remain per channel. The Start/Stop choice is persisted in
SQLite and overrides the YAML's initial `automation.enabled` value.

Connect the **clips channel's own** YouTube/TikTok accounts under Channels.
After validating drafts, start automation and set `automation.publish_dry_run: false` to enable
scheduled uploads of approved clips. Set `require_approval: false` only if you
explicitly want technically checked clips automatically approved. That option
applies only to clips with passing quality checks and no quality warnings; it does
not change mandatory review for the news channel.
Use `youtube.privacy: private` initially and explicitly choose public when ready.
Set posting times to an empty list to disable scheduled uploads. **Post now** is
an explicit publishing action and has its own dry-run checkbox.

Daily reservations count distinct video upload attempts in the channel timezone;
TikTok and YouTube share one reservation for the same clip. Failed/uncertain
attempts conservatively consume that day's reservation. Successful and uncertain
deliveries are never automatically resent. Safe initialization failures can retry
on the next scheduled check. YouTube IDs link to their upload URLs in video details.
TikTok inbox IDs are not public video URLs.

Disable a source with **Disable and unqueue**. It removes unsent drafts from the
approved queue. Permissions are checked again before rendering and upload claims,
including after removing a creator from YAML. A platform request already in flight
cannot be recalled. Delete unused local videos with the existing delete control;
publishing history is retained. Changing source permissions never deletes evidence
of a prior upload.

## Official API requirements (checked November 17, 2026)

**Twitch:** create a developer app and set `TWITCH_CLIENT_ID`/
`TWITCH_CLIENT_SECRET`. Public clip/live metadata uses an app token. Run
`python -m src.clips --channel twitch_clips connect NAME` for the creator's
`channel:manage:clips` authorization. Download links require broadcaster/editor
authorization; written repurposing permission alone does not grant API access.
VOD metadata is not unrestricted VOD download access. This integration fetches
existing clips; owner-provided recordings cover complete broadcasts.
[Twitch clips API](https://dev.twitch.tv/docs/api/reference/clips/),
[live-status API](https://dev.twitch.tv/docs/api/reference/streams/).

**Kick:** optional `KICK_CLIENT_ID`/`KICK_CLIENT_SECRET` enable app-token channel
status polling. No OAuth user login is needed for this public app-token query.
The published API index has no clip/VOD download endpoint, so we use supplied
recordings and never private playback endpoints or stream keys.
[Kick channels](https://docs.kick.com/apis/channels),
[API index](https://docs.kick.com/llms.txt).

**YouTube:** enable YouTube Data API v3, create a Web OAuth client and set
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `YOUTUBE_REDIRECT_URI` (default local
callback: `http://localhost:8000/oauth/youtube/callback`). Connect with Google from
the channel page. Refresh credentials are encrypted. The implementation reads the
returned privacy status rather than assuming public visibility. Current docs list
100 default upload calls/day in a separate bucket; inspect your own Cloud quotas.
The current reference says unverified API projects are not categorically limited
to private uploads; this supersedes the older assumption in this repo's history.
[Upload reference](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert),
[quota guide](https://developers.google.com/youtube/data/guides/quota_and_compliance_audits).

**TikTok:** approved Login Kit/Content Posting access and the `video.upload` scope
are needed for inbox delivery. Configure `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`
and `TIKTOK_REDIRECT_URI`, then connect the account. Uploads support sequential
chunks and refresh-token rotation. Draft captions are pasted in the TikTok app.
Direct Post is deliberately unavailable here: current guidelines restrict private
account-management utilities and cross-platform copying, and require creator
controls/consent. Inbox/manual export is the supported alternative; it still
requires the app/account to be authorized. Attribution and captions do not by
themselves prove compliance or eligibility for monetization.
[Posting guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines),
[media transfer](https://developers.tiktok.com/docs/en/content-posting-api-media-transfer-guide).

No DRM/authentication bypass, scraping, browser-upload automation or yt-dlp source
fallback is used. App approval and content rights remain separate requirements.

## Tests and troubleshooting

Verified locally on November 17, 2026: **460 tests passed**, the separate worker
completed a CLI dry run, and the real Whisper demo produced a technically checked
captioned clip. Latest report: `output/clips_finish_verification_2026_11_17/report.json`.
Live account OAuth/posting and the Docker build were not tested.
The 2026-11-17 handoff file was removed on 2026-11-20; its content is in Git history and in this guide.

```bash
python -m pytest tests/test_clip_automation.py tests/test_clips.py -q
python -m pytest -q
python -m src.publishing.scheduler --dry-run
```

- **Source unknown:** inspect the displayed credential/API error. Supplied local
  recordings still work. Offline is shown only after a successful API response.
- **No candidates:** check transcript quality, lower the minimum score, adjust
  excitement terms/weights, or enable optional speech assessment. Scores are local
  heuristics and will miss some good moments.
- **Whisper missing/model error:** run `whisper-cli --help`; confirm disk space,
  model name and network access for the first model download.
- **Demo speech is empty:** macOS speech may report success inside a sandbox
  without writing audio samples. The demo now stops before encoding and bounds
  its generated video length. Run with macOS speech access, or use `--fixture`
  for the explicitly synthetic timing demonstration.
- **No render:** inspect the clip's error and job page; failed FFmpeg logs stay
  next to its temporary output. Fix missing fonts/codec tools before retrying.
- **Retries exhausted:** fix the cause and use the retry controls on the clips
  page. Inspect any uncertain paid calls/uploads before resetting work.
- **Nothing posts:** approval, rendered file, enabled creator/channel, current
  OAuth, destination choices, posting time, dry-run state and daily cap must all
  permit it. TikTok inbox delivery still requires posting in its app.
- **Unknown upload outcome:** inspect YouTube/TikTok first. Do not clear succeeded
  deliveries. The existing scheduler guide explains manual reconciliation.

For Linux, install FFmpeg and build/install `whisper-cli` following
[whisper.cpp](https://github.com/ggml-org/whisper.cpp). The Dockerfile builds that
binary for CPU use; volumes keep models, cached recordings, output and SQLite
persistent. The Docker/hosting path needs a real container validation on the target
server. Nothing is deployed by this change. Allow several GB RAM and sufficient
disk; video processing is much heavier than an idle web dashboard.

## Bleep timing and post captions (2026-11-19)

- Bleeps are re-timed per swear word with faster-whisper (`bleep.precise_timing`), so
  they cover the word and not the words after it; unmatched words are limited to
  `max_seconds_per_letter`. Beep volume is set by `bleep.volume` (0.4 on this channel).
- The on-screen credit tag is off on this channel (`credit.enabled: false`); every post
  caption still credits the streamer.
- The video page's **Edit YouTube title and post caption** form has one **Caption** box
  (automatic text at first). The final caption is the on-screen title, then that caption,
  then the streamer credit and hashtags; it is the YouTube description and the text to
  paste in TikTok. The YouTube title field names the YouTube video only. Saving returns
  the video to review.
- Captions never carry more than 5 hashtags (TikTok hides posts with more): hashtags typed
  in the caption come first, repeats are dropped, and the channel's hashtags fill what is left.

## Streamer-only captions (2026-11-19)

`captions.streamer_voice_only: true` keeps game characters, other players and music out of
the burned-in captions. Speech is cut into ~2 s pieces; a free local voice model
(sherpa-onnx, WeSpeaker CAM++) compares each piece with the streamer's voice (the clip's
main voice, checked against a profile saved per streamer in `cache/clips/voices/`).
Pieces less similar than `captions.voice_match_min` are left out. The audio is unchanged
and every voice's swearing is still bleeped. If the filter would hide more than half the
words, it keeps them all and says so in the quality report (`voice_check`). Whisper sound
labels such as "[MUSIC PLAYING]" are always removed.

## Safety, permissions and operations (2026-11-29)

- **Content safety filter.** Every finished clip is checked for slurs, personal information
  readable on screen, music and adult pictures (`safety:` in the channel YAML,
  `config/safety.yaml`). A hit keeps the clip in the review queue with the reason; it is
  never approved automatically. Each check has its own switch; on `twitch_clips` the slur
  (`hate_speech`) and adult-picture (`nsfw`) checks are OFF by the owner's choice
  (2026-11-29: what a streamer says or shows on their own stream is fine), so only
  personal information and music flag a clip. Check drafts by hand:
  `python -m src.clips.safety --channel twitch_clips --waiting`.
- **Permission taken back.** `python -m src.clips.permissions --channel twitch_clips revoke
  NAME --note "how you were told"` marks the streamer revoked in the YAML: nothing new of
  theirs is fetched, rendered or posted. `restore NAME` undoes it. Update the permissions
  table in CLAUDE.md in the same change.
- **Same moment twice.** A clip is not uploaded to a platform that already has the same
  moment (same recording and overlapping time, or mostly the same words). The clip page
  says which other video it matches.
- **Post text.** Title, caption, credit and hashtags are checked against
  `config/platform_rules.yaml` before upload; the clip page shows the result.
- **Fast review.** `/review` shows one clip at a time (swipe, tap or keys).
- **Health.** `/health` shows the supervisor, disk, jobs, spending, backups, tokens, posting
  pauses, clip supply and permissions. Settings: `config/runtime.yaml`.

