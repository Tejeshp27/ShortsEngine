# Clips automation: where it stands and what comes next

Written 22 December 2026 from the code, the tests and the project's own records. I could not see
the live database, the finished clips or the account statistics, because they are on your Mac.
**The scores are my judgement. The evidence beside them is measured.**

## The short version

**Overall: 45 out of 100.** The machine around the clips is strong. The part that decides whether
anyone watches is weak, and nothing has proved it works yet.

- It can record, cut, caption, check and queue clips with little help.
- It is not good at knowing what is funny. That is the main problem.
- There is almost no view data. Only 7 videos had been posted when the project was reset on 19 December.
- More code will not fix that. Posting and reviewing real clips will.

## Scores

| Part | Score | Working today | Evidence |
|---|---|---|---|
| Recording streams | 75 | Yes, while the Mac is awake | Twitch recording failed silently from 12 to 19 December. The login fix is in the code |
| Editing: layout, captions, sound | 80 | Yes | 1,021 tests pass. 23 of 23 layout cases passed on 19 December. They need footage on your Mac, so I could not repeat them |
| Quality and safety checks | 80 | Yes | Failed checks block posting |
| Finding the best moments | 35 | Partly | The first pass found 22 of 35 proven TikTok moments. The second pass kept 7 of the 22 it was shown |
| Matching your taste | 20 | No | You accepted 9 of 122 clips without edits. For newer clips it was 8 of 18 |
| AI judge that replaces you | 10 | No | It agreed with you 76% of the time. **Always answering "reject" would also score 76%** |
| Posting to YouTube | 80 | Yes, after you press Post | Uploads worked in November |
| Posting to TikTok | 40 | Partly | Sends to your inbox. In November two drafts never appeared in your app |
| Learning from views | 15 | Built, no data | It needs posts to learn from |
| Proven to get views | 5 | No | Too few posts to judge |

## What can be fully automatic

| Step | Can it be automatic? |
|---|---|
| Recording, cutting, captions, layout, sound | **Yes.** Nearly there. A sleeping Mac stops it, so it needs an always-on computer |
| Titles, hashtags, post text, statistics, backups | **Yes** |
| Posting to YouTube | **Yes**, once the judge is trustworthy |
| Rejecting clearly bad clips | **Probably.** Easier than picking winners |
| Picking clips you would approve | **Maybe.** Needs about 100 new reviews with reasons before we know |

## What will probably never be fully automatic

1. **Guaranteed views.** Nobody can promise this. We can only improve the odds.
2. **Public TikTok posts.** Until TikTok audits an app, its posts can only go to private accounts.
   TikTok also says these apps should not be for private use, and ours is a private tool. Expect to
   tap Post yourself.
3. **Permission from streamers.** Only you can get it, and it can be withdrawn.
4. **Knowing why something is funny this week.** Inside jokes and drama move faster than the AI.
5. **Copyright and account strikes.** Someone has to read them and answer.

A realistic target is **90% automatic: about 10 minutes of your time a day**, not zero.

## Risks bigger than the code

- **Permission proof.** On 22 December you confirmed that you have written permission from every
  streamer. The settings still say "date and method not supplied". Save a screenshot of each one in
  `permissions/` (git ignores it) and fill in the real dates, so you can answer a copyright claim.
- **Earning money on YouTube.** YouTube's reused content rule applies **even with permission**.
  Clips need a clear difference from the original, such as commentary or a story. Captions and a new
  layout may not be enough. Plan for this before counting on income.
- **Speed.** The first post of a moment beat later copies in 61 of 102 cases. Waiting a day for
  review costs views.

I could not open the official TikTok and YouTube pages from here. Those points come from search
results that quote them, so read the pages linked at the end before relying on them.

## The plan

### Stage 1: get real numbers (weeks 1 and 2)

Mostly your work. No new features.

- [ ] Save a screenshot of each written permission and fill in its real date.
- [ ] Check that the channel posts to the clips accounts, not the old news accounts.
- [ ] Send one test to TikTok and confirm that it reaches your inbox.
- [ ] Focus on 2 or 3 streamers, not 10. More data on fewer people teaches faster.
- [ ] Review every waiting clip and always tick a reason.
- [ ] Post 2 or 3 clips a day, soon after they happen.

**Done when:** 100 reviews with reasons, and 30 posts that are at least 48 hours old.

### Stage 2: fix what the numbers show (weeks 3 and 4)

- [ ] Take your top 3 reject reasons and fix one at a time.
- [ ] Rework how the second pass picks moments. It throws away about two thirds of the good ones.
- [ ] Give the AI more than words: who is on screen, and what the week's story is.
- [ ] Test 45 to 90 second clips against 18 to 45 second clips.
- [ ] Add a short text or voice intro that explains the moment, which also helps with YouTube's rule.

**Done when:** you accept at least half of the clips without edits.

### Stage 3: make autopilot safe (week 5)

- [ ] Save an approval and its cancel window together. Today they are saved separately, so a clip
  could be posted before the window exists.
- [ ] Make sure autopilot can never change a clip you rejected.
- [ ] Stop a failed check from being written while the scheduler holds the database.
- [ ] Build a new taste test from your new reviews. Compare it with always answering "reject".
- [ ] Turn on shadow mode, where the judge guesses but you still decide.

**Done when:** 14 days and 100 clips in shadow mode, and you agree with 90% of its approvals.

### Stage 4: switch it on for YouTube only (week 8 or later)

- [ ] Turn on autopilot for YouTube, with the 2-hour cancel window and 1 in 10 clips checked by you.
- [ ] Keep TikTok at one tap.
- [ ] Move recording to an always-on computer if the Mac's sleep still causes gaps.

## When to change direction

After 60 posts, look at views at 48 hours. If no clip reached 3 times your usual views, and you
still reject most clips, stop improving the software. Change the streamers or the format instead.

## Sources

- Moment finding, taste and the judge: [project history](archive/PROJECT_HISTORY.md), the
  [autopilot plan](AUTOPILOT_PLAN.md) and the comments in `channels/twitch_clips.yaml`
- Reset and outage: [restart plan](archive/RESTART_PLAN.md)
- Speed: [clip playbook](CLIP_PLAYBOOK.md)
- YouTube: [monetization policies](https://support.google.com/youtube/answer/1311392)
- TikTok: [Direct Post](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post) and
  [sharing guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines)
