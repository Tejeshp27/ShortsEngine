# Tools

## Which of the 20 tools to use

The picture lists far more than you need, and several do the same job. Checked on 22 December 2026.
"Tested" means it ran while making The Sleepy Moon. The rest is from each project's own page.

### Install these

| Tool | What it does | How you use it | Do you activate it? |
|---|---|---|---|
| **HyperFrames** (1) | Turns a web page with animation into an MP4. Free. Tested. | Ask Claude for a video | No. No account is needed for local renders |
| **FFmpeg** (6) | Cuts, joins and converts video and sound. Tested. | Other tools call it for you | No. You already need it for clips |
| **GSAP** (7) | Moves things smoothly on a timeline. Tested. | Comes with each project | No |

### Add later if you want 3D

| Tool | What it does | How you use it | Do you activate it? |
|---|---|---|---|
| **Blender** (2) | Full 3D studio. Free. Slow to learn and to render | Open the app | Open it once |
| **Blender MCP** (3) | Lets Claude build scenes in Blender. Now called `mcp-for-blender` | Keep Blender open and ask Claude | **Yes.** In Blender: Edit → Preferences → Add-ons → turn on "MCP for Blender" |
| **Three.js** (8) | Light 3D inside a web page. Works in HyperFrames | Comes with a project | No |

Claude can run code inside Blender through the add-on. Save your work first.

### Worth trying for one specific look

| Tool | Why wait |
|---|---|
| **Anidoodle** (19) | Claude skill with 32 hand-drawn styles. The best fit here for story shorts. I have not reviewed its code |
| **Remotion** (9) | Good, but does the same job as HyperFrames. Free for you alone. A company with more than 3 employees must pay |
| **Manim** (11) | Best for maths and diagrams. Only useful if you pick an education niche |
| **ComfyUI** (4) | Makes AI pictures and video on your Mac. Needs very large model files and a strong Mac. Check each model's licence |

### Skip these

| Tool | Reason |
|---|---|
| Motion Canvas (5) | Same job as HyperFrames. Its last package release was February 2025 |
| Motion Skills (10), Video Shotcraft (18) | More instructions for Claude. Shotcraft is made for product adverts |
| OpenMotion (20) | Rebuilds other people's videos. Its AI pictures and voices need paid keys |
| Anime.js (15), Lottie (16) | GSAP already covers this |
| MoviePy (17) | FFmpeg already covers this |
| OpenToonz (12), Synfig (14) | You draw by hand. Homebrew switched off both Mac installers in September 2026 because they fail Apple's security check |
| Krita (13) | Good painting app, but you draw by hand. Get it only if you want to |

## Install on your Mac

The essentials, available to every project:

```bash
bash tools/install_mac.sh
```

With Blender too:

```bash
bash tools/install_mac.sh --with-3d
```

See what you have:

```bash
bash tools/install_mac.sh --check
```

GSAP and Three.js are not installed for the whole Mac. Each project keeps its own copy, so an
update for one video cannot break another.

## Move an existing Mac copy to the new folders

Git moves the code but not your keys, database, videos or models. `move_mac_files.py` moves those,
corrects the file paths saved in the database and restarts the background services. It waits for
running work, and puts everything back if a move fails. Merge the new layout first, then run these
in the ShortsEngine folder.

```bash
git fetch origin && git show origin/main:tools/move_mac_files.py > /tmp/move_mac_files.py
```

Look at the plan. This changes nothing:

```bash
python3 /tmp/move_mac_files.py
```

Do it:

```bash
python3 /tmp/move_mac_files.py --apply
```

**Do not run `git pull` instead.** The background services would lose their code while running.
A copy of the database from before the change stays beside it as `shortsengine.db.before-move`.
