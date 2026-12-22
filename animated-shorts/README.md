# Animated shorts

Original stories drawn in code (HTML, SVG and GSAP) and turned into vertical MP4s by
[HyperFrames](https://github.com/heygen-com/hyperframes). Rendering is local and free.

## What the shorts are about

Owner's choice, 22 December 2026: **true, relatable experiences, told funny with a serious side.**
The Sleepy Moon came before this choice. It is a tool test, not an example of the style.

- Start from something that really happened, and say whose story it is in the script notes.
- Get a yes before using someone else's story. Change names and details that identify people.
- Do not present an invented story as true.

## Make the sample

You need Node 22.19 or newer, Python 3 and FFmpeg.

```bash
npm install
```

```bash
python3 scripts/render.py sleepy-moon
```

The video lands in `renders/sleepy-moon.mp4` after about a minute.

## How it works

1. `shorts/<name>/index.html` draws the characters and holds the captions.
2. `shorts/<name>/story.js` moves them on one timeline, in seconds.
3. `scripts/make_score.py` writes the music.
4. `scripts/render.py` renders the MP4, then checks its size, length and sound.

To make another short, copy the `sleepy-moon` folder, rename `sleepy-moon` inside both files and
change the drawing and the timeline. The music script only knows The Sleepy Moon for now.

## What is missing

- **No voice yet.** Most story shorts use a narrator. This needs a decision about which voice.
- **No audience yet.** One sample proves the tools work. It does not prove anybody wants to watch.
- **No posting.** Finished files are only saved here.

Run the tests with `python3 -m pytest`.
