# Overnight log (started 2026-11-28 ~22:50 CST)

If you (Claude) restart or the context was compacted: read this file first, then
`docs/OVERNIGHT_REPORT.md`, then continue at "NOW". The owner (Teju) is asleep: never stop to
ask; write questions in the report and take the safest option.

Rules for the night: no weakened tests/checks/thresholds; never delete videos, source clips,
the database or golden clips; back up the DB before a migration and test it on a copy;
no paid calls unless unavoidable (log them); nothing is committed or pushed (owner has not
asked) — everything stays in the working tree; no publishing; no settings that change what
gets posted.

Background jobs started before the night: scratch re-renders (task bl1r1fzgz; results in the
session scratchpad `render/results.json`; swap finished improved ones with `render/swap.py`
only when the new render is better); `caffeinate -i -s -t 50400` keeps the Mac awake.

## NOW
EVERYTHING IS DONE: tasks 1-9 plus the "next most useful improvement" (caption glitches and
draft 166's webcam box). 1140 tests pass, golden 23/23 (third run), taste test at baseline,
services running. The report is complete. If restarted: there is nothing left to do except
answer the owner in the morning. Do not start new work without them.

## DONE
- Task 1 health check; scratch re-renders swapped (134, 178, 179, 148, 172).
- Task 2 safety filter (safety.py, screen_text.py, nsfw.py, config/safety.yaml, 37 tests);
  backfill of 53 drafts done: 45 clear, 8 flagged.
- Task 3 frozen taste test (taste_test.py, tests/taste/*, 10 tests); real baseline 76%.
- Task 4 reliability (retries.py, health.py + /health, backups.py, cleanup.py,
  maintenance.py, DailyCapReached, 32 tests). DB migrated (jobs.attempt/retry_of/retry_state)
  after backup + copy test. Services restarted on the new code. 1084 tests pass.
  NEAR MISS fixed: housekeeping is confined to the supervisor's root; cleanup has a
  wrong-database safety stop. Lesson: any new code that touches disk from runtime.tick must
  take its folder from the caller, because tests run tick in a temp folder.

## NEXT
next most useful improvement (report says which).
At the very end: golden set again (the quality gate changed), CLAUDE.md, README, report
summary + test order.

## Notes for later tasks
- Orphan `.audio_events.json` files stay in `cache/clips/excerpts` after the excerpt is
  deleted (retention.release_published_videos): fix in task 4 cleanup.
- Nothing is committed (owner did not ask). Suggest commits in the report.

## 2026-11-29 afternoon (owner awake)

- Owner: slurs and adult content are fine. `safety.hate_speech: false`, `safety.nsfw: false`;
  53 drafts re-checked (51 clear, 2 music). Everything committed and pushed at the owner's request.
