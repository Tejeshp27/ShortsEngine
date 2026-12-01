# =============================================================
# src/generation/ — writing with AI (the news channel).
#
# llm.py is the ONE place that calls the Claude API (cost tracking, caching
# and spending guards live there); ranking.py picks the story, writer.py and
# prompts.py write the script, reviewer.py checks it, sections.py knows
# which parts of a script are spoken.
# =============================================================
