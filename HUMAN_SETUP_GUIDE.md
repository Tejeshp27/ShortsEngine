<!-- HUMAN_SETUP_GUIDE.md: the steps only the owner can do (accounts, decisions, reviews).
     The assistant does the code, configuration and terminal work. Rewritten 2026-12-07;
     the older step-by-step history of this guide is in git and docs/PROJECT_HISTORY.md. -->
# Your steps (owner only)

Everything below needs you: a sign-in, a decision, or your taste. The code is built and the
background services run on their own (the clips supervisor and the dashboard restart
themselves). Do the steps in this order; each one says how to check it worked.

Open the dashboard on this Mac at http://localhost:8000 and sign in with your dashboard login.

## 1. Connect the clips channel's own YouTube and TikTok accounts ("Clip Central")

- **What:** the clips channel (`twitch_clips`) still posts to the news brand's accounts
  (YouTube NewsMadeSimple, TikTok newssimplified60). Make the Clip Central accounts on
  YouTube and TikTok first (in the apps), then connect them here.
- **Where:** http://localhost:8000/channels/twitch_clips: under each platform open
  **Disconnect account** for the old one, then **Connect an account** → **Connect with
  Google** / **Connect with TikTok** and sign in as Clip Central on the platform's own page.
  Note: "Disconnect and remove history" deletes that account's stats history here. Never
  paste a password or token into chat.
- **Check:** the channel page shows the new account names, and http://localhost:8000/health
  shows "twitch_clips / youtube: renews itself" and the same for TikTok.

## 2. Turn live recording back on (when you want new clips)

- **Why:** recording has been off since 2026-12-01, so no new clips are made. The 53 drafts
  waiting now are the whole pool.
- **How:** in `channels/twitch_clips.yaml` set `live_recording:` → `enabled: true` (or ask
  Claude to do it). No restart: the supervisor reads it every minute.
- **Check:** `python -m src.clips.runtime --health` no longer says "live recording is
  switched off".

## 3. Review the waiting drafts, with reasons

- **Where:** http://localhost:8000/review (fast page, about 10 seconds a clip; keys `A`
  approve, `R` reject, a number ticks a reason, `B` back) or http://localhost:8000/videos?status=drafted.
- **Why it matters:** every reject reason and every title or timing edit teaches the pipeline
  and the judge your taste. Autopilot cannot reach the 90% bar without them.
- **Check:** http://localhost:8000/acceptance shows your new decisions.

## 4. Five decisions only you can make

Reply to Claude with your answer to each (a word is enough).

1. **Draft 165's webcam box (Jason).** His webcam sits lower in that stream layout. Proposed
   box: x 0.723, y 0.109, w 0.277, h 0.277. Look at it with
   `python -m src.clips --channel twitch_clips layout-preview jasontheween`, then say yes or no.
2. **Drafts 131 and 140 are the same moment.** Open http://localhost:8000/video/131 and
   http://localhost:8000/video/140, approve the better one and reject the other with
   "Too similar to a recent clip".
3. **The credit-overlay hard rule.** Autopilot refuses every approval while the streamer's
   name is not drawn on the video (`credit.enabled: false`). Choose: (a) switch the on-video
   credit on, or (b) keep it off and drop the rule (the caption credit
   `🎥 Clip: twitch.tv/name` stays either way).
4. **The taste-guide proposal.** Read `docs/TASTE_GUIDE.proposed.md` beside
   `docs/TASTE_GUIDE.md` (what the judge is told about your taste). Say "use it", or edit it first.
5. **Permission screenshots.** None of the 11 streamers has a proof file on record. Save a
   screenshot of each agreement in `permissions/` (git-ignored) and tell Claude the file
   names; it fills in `permission_proof`. Check with
   `python -m src.clips.permissions --channel twitch_clips`.

## 5. Platform approvals

- **TikTok app audit.** Until TikTok approves the app, clips land in the TikTok inbox and you
  press Post in the TikTok app. Apply in the TikTok developer portal (your app → Direct Post →
  request audit). Claude can draft the answers to their questions.
- **Instagram for clips.** Instagram newsmadesimple60s stays with the news channel. For clips,
  make a Clip Central Instagram professional account, give it a role on the Meta app, and
  connect it at http://localhost:8000/channels/twitch_clips.
- **News Instagram needs reconnecting.** Its last sync was rejected (red line on every page).
  Reconnect it at http://localhost:8000/channels/news when you next use that channel.

## 6. Hosting choice (later)

Nothing is deployed; the Mac runs everything. You set aside up to $25 a month for an
always-on machine. Choose when you are ready: keep the Mac on, a small cloud server, or
Tailscale so your phone can reach the Mac's review page (free, nothing public). One render
used 1.1 GB of memory, so a server needs at least 2 GB.

## What Claude will not do without your yes

Publish, upload or schedule anything, or take publishing off dry run; change recording,
autopilot, approval, safety or posting limits; connect, disconnect or move accounts; delete
recordings, drafts, backups or `_to_delete/`; add a paid service or raise the $2/day cap.
