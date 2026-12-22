# Plan review log: docs/RESTART_PLAN.md

Append-only record of the Council review of the restart plan.

- Date: 2026-12-19
- Host and planner: Claude Code (Claude Fable 5.2)
- Reviewer: Codex CLI 0.179.0, model requested: gpt-6.3-astra (Codex does not report which model ran)
- Builder (after "go"): Claude. Inspector (after the build): Codex, model requested gpt-6.3-astra
- Scope: review of the plan text and an audit of the repository at tag before-restart-2026-12-19. Read-only; nothing is built in this phase.
- Round cap: 3

## Round 1: REVISE (29 findings: 15 high, 13 medium, 1 low)

- Result folder: ~/.council/runs/claudex-8t4gd34o
- Plan reviewed: sha256 b1e9554c…5361
- Reviewer's summary: material reset, approval, spending and regression risks; most urgent were workers surviving the service stop, four imported recordings with no original left, foreign keys, and overlapping workers. F1 conflicted with the golden tests.

### Planner's response
Checked against the files and the database. Every claim tested held. Verdict accepted: the plan is revised.

- Accepted as proposed: R01, R02 (quarantine, D13), R03, R04, R07 (F3), R08, R10, R13, R14, R15, R16, R17, R18, R19 (raw files under docs/research stay: the owner's brief keeps docs), R20, R21, R22, R23, R24, R25, R27, R28, R29.
- R05 accepted, smaller: worker identity is process ID plus start time, checked before a late job is declared dead. No new ownership system.
- R06 accepted: same-day cost_events rows are kept until the next UTC day; the reset refuses to run with an active pause or unfinished delivery. clip_publish_limits (latest row 2026-11-25) goes with its videos.
- R12 accepted, smaller: ask for the platform only when a name is ambiguous. No name is listed twice today.
- R09 deferred: only reachable with autopilot "on". This job sets it to "off". Recorded as a blocker before "on".
- R11 partly: a failed re-cut makes the clip unapprovable (F4b). Full staged revisions are deferred.
- R26 partly: the transactional review write is deferred; separating rejected from failed stays decision D12, whose work must include the taste and benchmark readers.

Please check that the revised Part B is safe to execute, and whether any deferral is unsafe for this job.

## Round 2: REVISE (21 findings)

- Result folder: ~/.council/runs/claudex-kwg2a3x9
- Plan reviewed: sha256 0ce53026…d931
- Reviewer summary: Part B was not yet safe: undo after the database commit, unfinished recordings, TikTok inbox uploads, spending carry-over and other writers. Deferring R09 is fine while autopilot is off.

### Planner response
The high-severity claims were checked against code and database; those tested held. Verdict accepted: the plan is revised.

- Accepted: R30 (undo and a separate purge), R31 (project-wide process check, exclusive database lock, inventory comparison; no lock added to every command, the owner is asked not to run any), R32 (F4c), R33 (existing ignored `_to_delete/`, plus .dockerignore), R34 (list saved, D4), R35 (F4d), R36 (the keep-the-posts branch is removed), R37 (one carried-over cost row, spent_today must match), R38 (re-cuts no longer retried automatically), R39 (mark set before the change), R40 (failed or missing evidence cannot be approved, file revision checked, decision saved in one step), R41 (tracked job), R42, R43, R44, R45, R46, R47, R48, R49, R50.
- Still deferred: R09 until autopilot may be switched on; full staged re-cut revisions (R11).

This is the last round. Please separate anything that still blocks a safe start from what can be settled during the build.

## Round 3: REVISE (13 findings: 7 high, 4 medium, 2 low). Round cap reached, NOT approved.

- Result folder: ~/.council/runs/claudex-bkimrzhe
- Plan reviewed: sha256 4b35e792…7a32
- Reviewer summary: "Part A can start in isolation after owner authorization. Hold the live reset and irreversible purge until R51-R55 are addressed. R56-R63 can be settled during their respective build steps."

### Planner response

- R51-R63 all written into the plan after this round. The reviewer has not seen that version.
- R51 is answered by pausing the clips service first, at a moment when nothing is recording, instead of loading F4c into a running service.
- Added gate: the reviewer inspects the finished reset tool before it is run on real data.
- Still deferred, with the reviewer's agreement: R09 while autopilot is off, and full staged re-cut revisions.
