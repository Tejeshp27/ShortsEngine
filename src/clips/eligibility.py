"""Use the same saved checks for manual review, autopilot and delivery."""

import json
from collections import Counter


def review_checks(clip):
    """Return a failed, flagged or clean result and readable warnings for one saved clip."""
    clip = dict(clip)
    try:
        quality = json.loads(clip.get("quality_json") or "{}")
        decision = json.loads(clip.get("decision_json") or "{}")
        qa = quality.get("qa") or decision.get("qa") or {}
        framing = decision.get("framing") or {}
        warnings = list(quality.get("warnings") or [])
        for message in list(quality.get("needs_review") or []) + list(framing.get("needs_review") or []):
            if message not in warnings and "Needs review: " + message not in warnings:
                warnings.append(message)
        if qa.get("flagged") and not any("QA score" in warning for warning in warnings):
            warnings.append("The quality score needs a closer look.")
        failed = (quality.get("passed") is not True or qa.get("passed") is False
                  or framing.get("check_passed") is False or bool(quality.get("errors")))
    except (ValueError, TypeError, AttributeError):
        failed = True
        warnings = []
    if clip.get("render_unfinished"):
        failed = True
        warnings.insert(0, "The re-cut is unfinished. Render it again before posting.")
    elif failed:
        warnings.insert(0, "A required check failed or is missing. Re-cut or reject this clip.")
    messages = []
    for message, count in Counter(str(item).removeprefix("Needs review: ") for item in warnings).items():
        messages.append(f"{message} (×{count})" if count > 1 else message)
    state = "clean"
    if messages:
        state = "flagged"
    if failed:
        state = "failed"
    return {"state": state, "warnings": messages}
