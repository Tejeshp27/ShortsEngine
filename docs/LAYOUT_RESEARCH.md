# Layout research: what the most-viewed streamer clips look like (2026-11-27)

The owner asked for a layout per streamer, based on the research, because
layout grabs attention. The earlier studies (TIKTOK_CONTENT_RESEARCH.md) only
compared each account's hits with its own flops, and every account uses one
house style, so they could not say which layout wins **across** channels.
This study does.

## Method

- **Sample:** the saved YouTube Shorts study (10,263 Shorts from 80 streamer
  clip channels, 2026-11-20). Shorts about each of our 10 streamers were found
  by name in title/tags/channel.
- **Frames:** each Short's cover image from the thumbnail address the official
  YouTube Data API returns (`maxresdefault`, the whole 9:16 frame). Only
  numbers and labels were kept; no video was downloaded.
- **By eye (most accurate):** Claude labelled each streamer's 18 most-viewed
  Shorts (at most 3 per channel; 172 readable covers, 34K–151M views).
  Labels: `docs/research/youtube_layout_labels_2026-11-27.json`.
- **Automatic (larger, rougher):** 1,383 Shorts (up to 200 per streamer, at most
  10 per channel) classified by `src/clips/layout_research.py` from straight
  full-width edges and detail (about 2 in 3 right on a by-eye check) plus the
  YuNet face size. Relative views = views ÷ the channel's median for Shorts
  posted within ±15 days, so channel size and age do not decide. Tables:
  `docs/research/youtube_layout_analysis.md`.

## Findings

**1. The most-viewed clips fill the screen.** Of the 172 top covers:

| Layout | Share | What it looks like |
|---|---|---|
| Full-frame | 65% | the picture fills the phone screen; one big face; 1–2 big words in the middle |
| Stacked split | 20% | face cut big on top (~40–50%), gameplay cut to fill the bottom, caption on the seam |
| Whole horizontal picture on blur/black (our old style) | 8% | |
| Meme/list edit | 8% | |

Every streamer shows the same pattern (full-frame 50–83% of their top 18,
stacked 6–33%, whole-picture-on-fill 0–17%). Gameplay clips with a webcam
are stacked; IRL/talking clips are full-frame.

**2. Inside the same channel, filled layouts beat a picture on fill** (the fair
comparison): stacked split beat "one picture on fill" in **10 of 12** channels
that used both, full-frame beat it in **10 of 16**.

**3. A bigger face alone is not the lever:** inside channels, Shorts with
bigger faces did better in 30 of 56 channels and worse in 26 — no clear
signal. Filling the screen is.

**Limits:** covers are one frame per Short; top clips come from big channels;
the automatic labels are rough. Findings 1 and 2 agree, which is why they are
trusted.

## What was built

- **`stack` layout** (`gameplay_mode: stack` in a streamer's profile): the
  webcam fills the top 45% (zoomed as top clips do, up to 6x), the gameplay is
  cut to fill the bottom 55% (the sides of the stream are cut), the caption
  sits on the seam and the hook above the face — or under the captions when
  the face sits high in the webcam. The face and its 15% padding are never
  cut or covered (golden cases `*_stack` pass the full gate).
- **Follow crop for IRL** (`camera_only_style: face_crop`): a full-screen crop
  that pans with the main person and cuts when the focus moves to someone
  else. It is used only when it is safe: in crowds (the biggest face changes
  every second) and close-ups wider than the slice, it shows the whole
  picture. On our saved IRL footage that is always the case, so it falls back.
- Both are **opt-in per streamer** (the owner's "nothing cut off" rule).

## Recommendation per streamer

| Streamer | Content | Recommended |
|---|---|---|
| Jason, Kai Cenat, Adin Ross, StableRonaldo, Lacy, Marlon | gameplay with webcam + IRL | `gameplay_mode: stack`, `camera_only_style: face_crop` |
| iShowSpeed, Adapt, DDG, DUB | mostly IRL | `camera_only_style: face_crop` (+ `stack` for their gaming streams) |

The same layout fits everyone: the per-part detection already picks stack
for gameplay with a webcam, the follow crop for a single person on camera,
and the whole picture when neither is safe.
