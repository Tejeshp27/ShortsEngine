# AGENTS.md — instructions for Codex

**Read `CLAUDE.md` first and follow it exactly.** It covers coding rules. For clips work also read `clips-pipeline/CLAUDE.md`.
See [owner decisions](clips-pipeline/docs/DECISIONS.md) for permissions and limits, [the clips README](clips-pipeline/README.md)
for operations and [the autopilot plan](clips-pipeline/docs/AUTOPILOT_PLAN.md) for remaining safety work.

## Who does what

- **Claude Code is the main assistant** on ShortsEngine. Codex is used now and then
  for smaller tasks.
- Do not copy `CLAUDE.md` into this file. If a rule needs to change, change it in
  `CLAUDE.md`.

## Before you finish a task

1. Follow the "How to write code" rules in `CLAUDE.md`: beginner-friendly code, a
   header comment on every file, and a full plain-English docstring (inputs, what it
   returns, an example where useful) on every function.
2. Add or update tests, and run `pytest`.
3. Update `README.md` and the "Current phase" section of `clips-pipeline/CLAUDE.md` if behaviour or
   architecture changed.
4. In your summary, list the files you changed so Claude Code can review them in its
   next session.
