# ShortsEngine — Phase 10: Autopilot (90% Acceptance Rate)

Goal: ShortsEngine makes clips that Teju accepts **90% of the time without edits**, so the
pipeline can run almost fully automatically.

How it gets there:
1. **Measure** why clips get rejected.
2. **Fix** the biggest causes.
3. **Learn Teju's taste** with an AI judge trained on his real decisions.
4. **Prove it** in shadow mode before it is allowed to approve anything.
5. **Run on autopilot** with safety limits, and keep learning every week.

How to use this file:
- Save it in the repo as `docs/AUTOPILOT_PLAN.md`.
- Paste **one prompt at a time** into Claude Code. Do the ✅ check before moving on.
- 🧑 marks steps **you** must do yourself.
- Don't skip the shadow-mode step. That's how you know the 90% is real and not a guess.

**Definition:** acceptance rate = clips approved **without edits** ÷ all clips reviewed.
"Approved with edits" doesn't count as accepted, but it's tracked because those edits teach
the system.

---

## 10.1 Measure where clips fail

```
Read CLAUDE.md, docs/CLIP_MASTER_PLAN.md and docs/AUTOPILOT_PLAN.md first. We're starting
Phase 10: "Autopilot". The goal is a pipeline whose clips I'd accept 90% of the time without
edits, so it can run with little or no review from me. Follow the coding style in CLAUDE.md
(beginner-friendly, comments and docstrings everywhere, free local tools first). Plan first
and wait for my OK before writing code.

Step 1 — measure before changing anything:
1. Update the review page so every decision is saved in a structured way:
   - Decision: approved / approved with edits / rejected.
   - Reject reasons (checkboxes, more than one allowed): boring or weak moment, needs too
     much context, bad start, bad ending, too long, too short, layout/face/crop problem,
     caption error, bad hook text, audio problem, too similar to a recent clip, other.
   - An optional short note.
   - For "approved with edits", save exactly what I changed (hook text, layout, trim
     points, captions).
2. If old review decisions exist in the database, import them, marking reasons as "unknown".
3. Add an "Acceptance" page to the dashboard showing: acceptance rate (approved without
   edits ÷ all reviewed), the rate per streamer and per layout, the rate over time, and a
   ranked chart of reject reasons. Map each reason to the pipeline stage that causes it
   (selection, editing, captions, layout, audio).
4. Add tests for the new database fields and the acceptance-rate math.
Show me the current numbers when done, and end with the report format from section 10 of
the master plan.
```

✅ The review page has reason checkboxes, and the Acceptance page shows real numbers.

🧑 **Review honestly with reasons for 1–2 weeks (at least 100 clips).** This data is what
everything after this step learns from. Tick every reason that applies, and add a short note
when a clip is close.

---

## 10.2 Fix the biggest causes

```
Step 2: open the Acceptance page data. Take the top 3 reject reasons and, for each one:
1. Show me 3 rejected clips that have that reason (contact sheets + transcript).
2. Explain which stage caused it and why.
3. Propose a fix: a better rule, a better scoring prompt, or a new automatic check in the
   quality gate.
Wait for my OK on each fix before building it.

After the fixes, re-run the pipeline on the old rejected clips and tell me how many the new
version would have caught (filtered out) or fixed. Run the golden set and the quality gate.
Never weaken an existing check to make something pass.
```

✅ You can see, with numbers, how many old rejections the fixes would have prevented.

🧑 Repeat 10.2 whenever a new reason climbs to the top of the chart.

---

## 10.3 Build the "Teju judge"

```
Step 3: build a final AI reviewer that predicts whether I'd approve a finished clip.
1. Read all my review notes and edits, then write docs/TASTE_GUIDE.md: a short,
   plain-English list of what I like and what I reject, with real examples. I will edit
   this file myself, and the judge must always use the latest version.
2. The judge uses the cheap model. It gets the transcript, the moment score and reason, the
   hook text, the QA results, the contact sheet image, TASTE_GUIDE.md, and about 10 real
   examples of my approvals and rejections. It returns JSON: approve probability (0–1),
   predicted reject reasons (from the same list as the review page), and a one-line
   explanation. Cache every result and log the cost. Tell me the expected cost per clip
   before using it. If reading the contact sheet image needs a more expensive model, give me
   the price and the cheaper option, and wait for my OK.
3. Test it honestly: hold back my most recent 30% of decisions, never show them to the judge
   as examples, and report how often it agrees with me. Most important number: of the clips
   it would auto-approve, what percent did I actually approve? Show this in a table at the
   thresholds 0.6, 0.7, 0.8 and 0.9, with how many clips pass each threshold.
4. Overproduce: render about 2x the clips each channel needs per day, and send only the
   judge's top picks forward. Explain how this changes the acceptance rate and the cost.
5. Add tests: the JSON is parsed safely, a bad or missing response sends the clip to my
   queue (never auto-approves it), and held-back test decisions never leak into the examples.
```

✅ The table shows the judge's precision at each threshold on decisions it has never seen.

🧑 Read `docs/TASTE_GUIDE.md` and fix anything that doesn't sound like you.

---

## 10.4 Shadow mode, then autopilot

```
Step 4: add a per-channel setting `autopilot: off | shadow | on` (default: off).

shadow:
- The judge decides on every clip, but I still review everything.
- The Acceptance page shows the judge's decision next to mine, and the agreement rate.

on (only allowed after shadow mode meets the bar below; the code must check this itself):
- High confidence → auto-approved and scheduled.
- Medium → sent to my review queue.
- Low → discarded, with the reason logged (I can browse discarded clips).
- Veto window: auto-approved clips wait at least 2 hours before posting. I get a daily
  digest on the dashboard (and as a notification if one is already set up) and can cancel
  any of them.
- Spot checks: a random 10% of auto-approved clips still go to my queue, so accuracy keeps
  being measured.
- Kill switch: if my acceptance rate on the spot checks drops below 85% over the last 30
  spot checks, autopilot switches itself back to shadow and tells me why.

Bar for turning "on":
- At least 2 weeks and 100 clips in shadow mode.
- At least 90% of the clips the judge would have auto-approved were approved by me.
- Zero hard-rule failures.

Hard rules autopilot can NEVER skip:
- Streamer permission on file.
- Streamer link and any known clipper in the post caption. The overlay is optional.
- A filled-in value_added field.
- The full quality gate passing.
- The AI-content label when AI voice or images were used.
- Each platform's API rules (TikTok stays upload-to-drafts until the app passes its audit).
- Spacing between similar clips (no near-identical uploads in a row).

Add tests for the thresholds, the "on" bar check, the veto window, the spot-check sampling,
the kill switch and every hard rule. Include a test proving that autopilot refuses to post a
clip with no permission.
```

✅ Shadow mode runs, and the dashboard shows judge vs. you.

🧑 Leave it in shadow mode until the dashboard says the bar is met. Then switch **one**
channel to `on` and watch it for a week.

---

## 10.5 Keep it learning

```
Step 5: add a weekly automatic job that:
1. Adds new review decisions to the judge's example set, keeping a balanced mix of
   approvals and rejections and always including the newest edge cases.
2. Proposes updates to docs/TASTE_GUIDE.md based on my new notes and edits. Show me the
   changes; nothing changes without my OK.
3. Re-runs the held-back test and suggests a new threshold if precision moved. I approve any
   threshold change.
4. Learns from my edits: if I keep changing hook text or trim points the same way, propose a
   rule that does it automatically.
5. Uses real performance data from the analytics loop: flag clips I approved that flopped
   (low watch time and shares) and clips that did well, so the moment scoring can improve.
   Acceptance is my taste; performance is the audience's. Show both and don't mix them up.
6. Writes a short weekly report: acceptance rate, judge precision, spot-check results, cost
   per accepted clip, top reject reasons, and 1–2 suggested changes as A/B tests (one change
   at a time).
Add tests and suggest a commit.
```

✅ The weekly report shows the acceptance rate trending toward 90%, and cost per accepted
clip is tracked.

---

## When autopilot gets something wrong (use any time)

```
Autopilot approved this clip and I would have rejected it: [clip ID + reason]. Don't guess.
Explain why the judge approved it (show its JSON and the examples it used), check whether a
quality-gate check or a TASTE_GUIDE rule would have caught it, propose the fix, and add the
clip to the judge's examples and as a test case so the same mistake can't come back.
```

---

## STATUS (Claude Code, 2026-11-28)

The owner asked to do every step in this file. All five steps are built, tested
(982 offline tests pass) and committed; `twitch_clips` runs in **shadow mode**.
Steps marked 🧑 above still need the owner's reviews before the numbers mean much.

**10.1 Measure — done.** Tables `review_decisions` / `review_edits`
(`src/clips/reviews.py`), reasons and stages in `config/review_reasons.yaml`,
review page with three buttons + reason checkboxes + "changed outside the app"
boxes + note (a rejection needs at least one reason), edits from Re-cut and the
title/caption form recorded with before/after (an approval after an edit counts
as "approved with edits"), the **Acceptance** page (rate, per streamer/layout/week,
ranked reasons and stages, period filter defaulting to `autopilot.measure_since`).
122 old decisions imported with reason "unknown". Numbers at the start:
all time 9 of 122 accepted without edits (7%); since 2026-11-21, 8 of 18 (44%).

**10.2 Fix the biggest causes — tooling done; the fixes wait for real reasons.**
No reasons are recorded yet (all "unknown"), so there is no top 3. Built:
`python -m src.clips.improve reasons` (top reasons, 3 example clips each with
contact sheet + transcript, the stage and where a fix goes) and `replay` (today's
editor and thresholds on the exact moments the owner decided; owner verdicts
hidden from it). Replay result on 118 old decisions: it would filter out 109 of
110 rejected clips **and all 8 approved ones**, so the editor's idea of "routine"
does not separate the owner's taste; that is the case for the judge, not a fix.
Also: the editor's taste list now includes ticked reasons and edits; cleaned-up
clips keep their small review files (transcript, QA, contact sheet shrunk to
1568 px) because the judge and the reasons report learn from them.

**10.3 The judge — done.** `src/clips/judge.py` (Haiku 4.5, `models.clip_judge`),
first draft of `docs/TASTE_GUIDE.md` (🧑 edit it), contact sheet sent as a picture.
Cost: ~0.3 cents per clip without a picture, ~0.4-0.5 with one. Honest test
(newest 30% = 37 decisions, 9 approved, never used as examples): agreement 76%.

| Threshold | Clips passing | Owner approved | Precision |
|---|---|---|---|
| 0.6 | 16 | 8 | 50% |
| 0.7 | 16 | 8 | 50% |
| 0.8 | 1 | 1 | 100% |
| 0.9 | 0 | 0 | — |

Far from 90%, on a small set of mostly old-pipeline clips with no recorded reasons
or contact sheets. *Overproduce (deviation):* the pipeline already makes far more
than 2x the clips needed (up to 5 per 30-minute piece), so no render cap was added;
instead autopilot approves at most `clips_needed_per_day` (5) a day, all from the
judge's confident picks, and the rest go to the owner's queue or are discarded.
Acceptance of what goes forward then equals the judge's precision at the threshold;
the extra cost is the judge (~0.5 cents per clip made).

**10.4 Shadow mode, then autopilot — done; shadow is on.** `src/clips/autopilot.py`,
job kind `autopilot` (queued by the supervisor; a clip is judged again after an edit
or a new render). "On" is refused in code until the bar is met; veto window,
digest with Cancel, 10% repeatable spot checks, kill switch (< 85% of the last 30
spot checks) with a banner on every page, status `discarded` (the owner can still
approve). Hard rules are checked before an approval and again before posting.
The judge's score is NOT shown on the review page, so it cannot sway the owner's
decision during shadow mode. First shadow run: 31 drafts judged for $0.125
(12 would be discarded at 0.08-0.25, 19 queued at 0.72-0.82).
The owner keeps the overlay off. The clip page provides the same credit as a
copyable comment. TikTok inbox drafts require pasting the caption in the app.

**Before enabling autopilot**, save approval and the veto window together, protect
owner rejections from automatic changes, and avoid writing a failed check while
the scheduler holds the database lock.

**10.5 Keep it learning — done.** `src/clips/weekly.py`, job kind
`autopilot_weekly` (once per week): acceptance vs last week, judge precision on
the held-back set with a threshold suggestion, spot checks, AI cost per accepted
clip, top reasons with 1-2 single-change A/B tests, rules proposed from repeated
edits, the audience's hits and flops kept apart from acceptance, and a proposed
taste-guide update with Apply / Discard on the Acceptance page. The first report
(`output/autopilot/weekly_2026-11-16.md`) was deferred once by the $2/day spending
limit, then written on 2026-11-28; its proposal `docs/TASTE_GUIDE.proposed.md`
waits for the owner's Apply or Discard.

**Golden layout set (2026-11-28).** After this phase's layout fixes the golden set
first gave 19 of 23: the "no webcam from camera-only footage" rule (2026-11-27) also
refused real webcams in StableRonaldo's GTA character creator (huge game faces) and in
Jason's gameplay→IRL switch. Replaced by "a steady face in the middle of the picture is
never a webcam" (measured: real webcams sit at the edges, Lacy's toy in the middle).
Now **23 of 23 pass** (`pytest -m golden`). Re-rendering the waiting drafts then found
three more layout faults (a lean cut StableRonaldo's chin; Jason moved too much to be
found in his approved box; Jason's head rose to the top of the screen in the stack
layout); all fixed with regression tests, golden still 23 of 23, 990 offline tests pass
(details in CLAUDE.md "Latest").

**Additions (2026-11-29).** Hard rule 8: the content safety filter (`src/clips/safety.py`)
checked the clip and found nothing; a flagged or unchecked clip goes to the owner's queue
before the judge is asked (never approved, never discarded). Posting is also refused while
the account health monitor has paused the channel, when the same moment is already on the
platform, or when the post text breaks a platform rule (all in `scheduler.claim_delivery`).
The **frozen taste test** (`python -m src.clips.taste_test run`) scores the judge on a locked
set of 37 decisions and fails when agreement drops below the saved baseline (76%). The fast
review page (`/review`) never receives the judge's score.

**Known limits.** The test sets are tiny and the old decisions have no reasons;
the judge's precision will only become trustworthy after the owner reviews ~100
clips with reasons. The $2/day limit in `config/dashboard.yaml` covers the
pipeline, the judge and the weekly job together.
