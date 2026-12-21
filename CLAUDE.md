ShortsEngine
Write code I can read, maintain, and explain in an interview.
Keep the code simple
- Choose the simplest correct solution. Use descriptive names and give each function one job.
- Prefer plain for loops and if statements. Break complicated expressions into named steps.
- Keep channel-specific settings in configuration files. Keep secrets in .env and never commit or log them.
Explain what the code does
- Start each module and class with a short description of its purpose.
- Give every function and method a plain-English docstring. Explain what it does and what it returns. Mention inputs, units, or side effects when they matter.
- Use comments to explain non-obvious decisions. Update them when the code changes.
One sentence is enough for a simple method.
"""Save the draft as an MP4 and return its file path."""
Make and verify changes
- Read the relevant code and tests first. Keep changes focused on the request.
- Add or update tests for changed behavior. Use temporary folders and fake credentials so tests leave real data and accounts untouched.
- Run the relevant tests. For clip detection, layout, or rendering changes, also run pytest -m golden.
- Summarize the changes, files edited, and test results in plain English. Include how to run the code and flag any checks you skipped.
Protect the project
- Use only approved sources. Credit the streamer and any known clipper. Never publish without my approval.
- Respect the configured spending limit. Dry runs must make no paid calls.
- Keep this file for lasting rules. Put setup instructions in the README and session history elsewhere.

## Current phase
Pause new recordings and drafts at 40 waiting reviews per channel. Preserve
saved review edits and use approved examples for streamer-specific editing.
ShortsEngine is a streamer clips app. Keep streamer and known clipper credit in
the post text. The review page also provides a copyable comment. The on-screen
credit is optional. Keep live autopilot off until the safety work in
`docs/AUTOPILOT_PLAN.md` is complete and the owner approves enabling it.

The dashboard groups Studio, Insights and Manage. Preserve mobile navigation.
Review clips (/review) is the owner's main review flow: it opens the full clip
page and moves to the next waiting clip after each Post or Reject. The review
queue list is for browsing the queue. Keep Twitch listing discovery
off. The December restart tool is for that snapshot only. Never run it as
recurring maintenance.

Draft review offers Reject or Post. A confirmed manual Post authorizes the
saved clip only. Record acceptance after all chosen destinations succeed.
Keep the no-edit rate separate for autopilot evaluation. Never infer public
visibility from a successful TikTok inbox delivery.

Auto-picked clips include five seconds of available footage before and after
the suggested moment so the owner can trim in review.

The owner must always be able to re-cut a clip, even while other renders run:
manual re-cuts are never refused for capacity. Automatic clip analysis waits
for a free heavy-job slot. Keep per-video duplicate render protection in place.

See [owner decisions and permission dates](docs/DECISIONS.md). Preserve draft
reservations and review versions. Block delivery of unfinished re-cuts or failed
checks. Show warnings on the full clip page. Keep rejections separate from errors.
