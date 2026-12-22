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

## Folders
- `research/` holds findings any project can use. `tools/` holds shared setup scripts.
- `clips-pipeline/` is the streamer clips app. It has its own private repo and rules, and git ignores it here.
- `animated-shorts/` is the animated video project. It has its own private repo and rules, and git ignores it here.
- `docs/` holds only the public web pages that platform logins depend on. Do not move them.
- Projects may read `research/`. They must not import code from each other.
