# Clips pipeline
The shared rules in `../CLAUDE.md` also apply. Run commands from this folder.

## Current phase
Pause new recordings and drafts at 40 waiting reviews per channel. Preserve
saved review edits and use approved examples for streamer-specific editing.
ShortsEngine is a streamer clips app. Keep streamer and known clipper credit in
the post text. The review page also provides a copyable comment. The on-screen
credit is optional. Keep live autopilot off until the safety work in
`docs/AUTOPILOT_PLAN.md` is complete and the owner approves enabling it.

The dashboard has two projects, Clips and Animated, each with its own menu colour.
Clips groups Studio, Insights and Manage. Preserve mobile navigation. The Animated
section only reads the files in `../animated-shorts`; never import its code.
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

The honest status and next steps are in [the automation plan](docs/AUTOMATION_PLAN.md).

See [owner decisions and permission dates](docs/DECISIONS.md). Preserve draft
reservations and review versions. Block delivery of unfinished re-cuts or failed
checks. Show warnings on the full clip page. Keep rejections separate from errors.
