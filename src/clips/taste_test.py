# =============================================================
# src/clips/taste_test.py — the frozen taste test
#
# The autopilot judge (judge.py) is only useful if it agrees with the
# owner. Every change to it (the taste guide, the prompt, the examples,
# the model) could quietly make it worse. This file is the alarm:
#
#   1. FREEZE a set of the owner's past review decisions once
#      (tests/taste/frozen_set.json). The set is locked: it does not
#      change when new reviews come in, so results stay comparable.
#   2. RUN the judge on exactly those clips and compare its answer with
#      what the owner really decided. Two numbers come out:
#        agreement  how often the judge's yes/no matches the owner's
#        precision  of the clips the judge would approve, how many the
#                   owner approved (the number autopilot depends on)
#      The pipeline's own scores (highlight score, QA score) are measured
#      on the same clips: do approved clips score higher than rejected ones?
#   3. COMPARE with the last saved result (tests/taste/last_result.json).
#      If agreement dropped, the command fails (exit code 1), exactly
#      like a failing test.
#
# The judge never sees a frozen decision as an example while it is being
# tested, so it cannot "remember the answer".
#
# Commands:
#   python -m src.clips.taste_test freeze            # lock the set (once)
#   python -m src.clips.taste_test run               # free: uses the judge's saved test answers
#   python -m src.clips.taste_test run --live        # asks the judge again (paid, ~0.5 cent per clip)
#   python -m src.clips.taste_test run --sample      # demo on made-up SAMPLE data (no database needed)
# =============================================================

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone

from src.clips import judge, reviews

TASTE_FOLDER = reviews.PROJECT_ROOT / "tests" / "taste"
FROZEN_FILE = TASTE_FOLDER / "frozen_set.json"
LAST_RESULT_FILE = TASTE_FOLDER / "last_result.json"
SAMPLE_FILE = TASTE_FOLDER / "sample_set.json"

# Below this many decisions the numbers jump around too much to trust.
MIN_USEFUL_DECISIONS = 30
# A rough upper price for one live judge call (with the contact sheet picture).
LIVE_COST_PER_CLIP = 0.005


def now_text():
    """Return the current UTC time as text, to the second."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def set_fingerprint(decisions):
    """
    Give a frozen set a short fingerprint, so two results are only compared
    when they were measured on exactly the same clips and decisions.

    Args:
        decisions (list[dict]): Entries with "video_id" and "decision".

    Returns:
        str: 12 hexadecimal characters.
    """
    parts = []
    for decision in decisions:
        parts.append(f"{decision['video_id']}:{decision['decision']}")
    return hashlib.sha256("|".join(sorted(parts)).encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Freezing the set
# ---------------------------------------------------------------------------

def build_frozen_set(channel, share):
    """
    Choose the decisions to lock: the owner's newest ones.

    The newest decisions are used because they describe the owner's taste
    today and the current pipeline's clips. The older ones stay available
    as examples for the judge.

    Args:
        channel (str): The clips channel.
        share (float): Share of all decisions to lock, e.g. 0.3.

    Returns:
        dict: The frozen set, ready to save.
    """
    decisions = reviews.latest_decisions(channel)
    _, newest = judge.split_decisions(decisions, share)
    entries = []
    for decision in newest:
        entries.append({"video_id": decision["video_id"], "decision": decision["decision"],
                        "reasons": decision["reasons"], "title": decision.get("title", ""),
                        "streamer": decision.get("streamer", ""), "decided_at": decision["decided_at"]})
    return {"sample": False, "channel": channel, "frozen_at": now_text(), "share": share,
            "note": "Locked set of the owner's review decisions for the frozen taste test. Do not edit by hand; "
                    "use `python -m src.clips.taste_test freeze --force` to replace it (that also resets the baseline).",
            "fingerprint": set_fingerprint(entries), "decisions": entries}


def load_set(path):
    """
    Read a frozen (or sample) set from disk.

    Args:
        path (Path or str): The JSON file.

    Returns:
        dict or None: The set, or None when the file does not exist.
    """
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def save_json(path, data):
    """
    Write a dictionary to a JSON file (the folder is made when missing).

    Args:
        path (Path or str): Where to write.
        data (dict): What to write.
    """
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=1, ensure_ascii=False)
        file.write("\n")


# ---------------------------------------------------------------------------
# Getting the judge's answer for each frozen clip
# ---------------------------------------------------------------------------

def saved_answers(frozen):
    """
    Read the judge's newest saved TEST answer for each frozen clip (free).

    Only answers made in "test" mode count: in that mode the judge was not
    shown the frozen decisions as examples.

    Args:
        frozen (dict): The frozen set.

    Returns:
        dict: {video_id: probability or None}. None = no saved answer.
    """
    answers = {}
    for entry in frozen["decisions"]:
        saved = judge.latest_judgement(entry["video_id"], mode="test")
        answers[entry["video_id"]] = saved["probability"] if saved else None
    return answers


def live_answers(frozen, config, llm):
    """
    Ask the judge again about every frozen clip (paid; cached answers are free).

    Args:
        frozen (dict): The frozen set.
        config (dict): The channel YAML.
        llm (LLMClient): The metered AI client.

    Returns:
        tuple: ({video_id: probability or None}, complete) where complete is
               False when the spending guard stopped the run early.
    """
    from src.generation.llm import CallLimitReached

    frozen_ids = set()
    for entry in frozen["decisions"]:
        frozen_ids.add(entry["video_id"])
    # The judge may learn from every decision EXCEPT the frozen ones.
    pool = []
    for decision in reviews.latest_decisions(frozen.get("channel")):
        if decision["video_id"] not in frozen_ids:
            pool.append(decision)
    answers = {}
    for entry in frozen["decisions"]:
        try:
            result = judge.judge_video(entry["video_id"], config, llm, pool, mode="test")
        except CallLimitReached:
            return answers, False
        except ValueError:
            answers[entry["video_id"]] = None   # the video's record is gone
            continue
        answers[entry["video_id"]] = result["probability"]
    return answers, True


def sample_answers(frozen):
    """
    Read the made-up judge answers stored inside a SAMPLE set.

    Args:
        frozen (dict): A sample set (each entry has "sample_probability").

    Returns:
        dict: {video_id: probability or None}.
    """
    answers = {}
    for entry in frozen["decisions"]:
        answers[entry["video_id"]] = entry.get("sample_probability")
    return answers


# ---------------------------------------------------------------------------
# The pipeline's own scores on the same clips
# ---------------------------------------------------------------------------

def pipeline_scores(frozen):
    """
    Read each frozen clip's highlight score and QA score from the database.

    Args:
        frozen (dict): The frozen set.

    Returns:
        dict: {video_id: {"highlight": number or None, "qa": number or None}}.
              A sample set carries its scores inside each entry instead.
    """
    from src.storage.database import get_connection

    scores = {}
    if frozen.get("sample"):
        for entry in frozen["decisions"]:
            scores[entry["video_id"]] = {"highlight": entry.get("sample_highlight"), "qa": entry.get("sample_qa")}
        return scores
    connection = get_connection()
    try:
        for entry in frozen["decisions"]:
            row = connection.execute("SELECT highlight_score, decision_json FROM clips WHERE video_id=?",
                                     (entry["video_id"],)).fetchone()
            highlight = None
            qa = None
            if row is not None:
                highlight = row["highlight_score"]
                qa = (json.loads(row["decision_json"] or "{}").get("qa") or {}).get("score")
            scores[entry["video_id"]] = {"highlight": highlight, "qa": qa}
    finally:
        connection.close()
    return scores


def ranking_agreement(scored):
    """
    Measure whether a score puts the owner's approved clips above the rejected ones.

    Every approved clip is compared with every rejected clip. The answer is
    the share of those pairs where the approved clip has the higher score
    (a tie counts as half). 100% = the score sorts them perfectly, 50% = no
    better than a coin flip. No threshold has to be chosen for this.

    Args:
        scored (list[tuple]): (score or None, owner_approved bool).

    Returns:
        dict: {"pairs", "share" (None when there are no pairs), "approved_mean", "rejected_mean"}.

    Example:
        ranking_agreement([(80, True), (60, False), (70, False)])["share"]  # → 1.0
    """
    approved = []
    rejected = []
    for score, owner_approved in scored:
        if score is None:
            continue
        if owner_approved:
            approved.append(float(score))
        else:
            rejected.append(float(score))
    pairs = len(approved) * len(rejected)
    wins = 0.0
    for good in approved:
        for bad in rejected:
            if good > bad:
                wins += 1
            elif good == bad:
                wins += 0.5
    return {"pairs": pairs, "share": wins / pairs if pairs else None,
            "approved_mean": round(sum(approved) / len(approved), 1) if approved else None,
            "rejected_mean": round(sum(rejected) / len(rejected), 1) if rejected else None}


# ---------------------------------------------------------------------------
# Scoring a run and comparing it with the last one
# ---------------------------------------------------------------------------

def score_run(frozen, answers, scores, approve_threshold, source):
    """
    Turn the judge's answers into the test's result.

    Args:
        frozen (dict): The frozen set.
        answers (dict): {video_id: probability or None}.
        scores (dict): From pipeline_scores().
        approve_threshold (float): Autopilot's approve threshold (autopilot.approve_threshold).
        source (str): "saved", "live" or "sample".

    Returns:
        dict: The result (see the keys below); nothing is saved here.
    """
    pairs = []
    highlight = []
    qa = []
    unanswered = []
    owner_yes = 0
    for entry in frozen["decisions"]:
        # "Approved with edits" is not an acceptance (docs/AUTOPILOT_PLAN.md): only a plain approval counts.
        approved = entry["decision"] == "approved"
        owner_yes += int(approved)
        probability = answers.get(entry["video_id"])
        if probability is None:
            unanswered.append(entry["video_id"])
        pairs.append((probability, approved))
        clip_scores = scores.get(entry["video_id"]) or {}
        highlight.append((clip_scores.get("highlight"), approved))
        qa.append((clip_scores.get("qa"), approved))
    table = judge.precision_table(pairs)
    passing = 0
    good = 0
    for probability, approved in pairs:
        if probability is not None and probability >= approve_threshold:
            passing += 1
            good += int(approved)
    return {"ran_at": now_text(), "source": source, "sample": bool(frozen.get("sample")),
            "fingerprint": frozen.get("fingerprint") or set_fingerprint(frozen["decisions"]),
            "decisions": len(frozen["decisions"]), "owner_approved": owner_yes,
            "judged": len(pairs) - len(unanswered), "unanswered": unanswered,
            "agreement": judge.agreement(pairs),
            "approve_threshold": approve_threshold,
            "precision": good / passing if passing else None, "would_approve": passing,
            "table": table,
            "scoring": {"highlight_score": ranking_agreement(highlight), "qa_score": ranking_agreement(qa)}}


def compare_with_last(result, last, tolerance=0.0):
    """
    Decide whether this run passes: agreement must not be lower than last time.

    Args:
        result (dict): From score_run().
        last (dict or None): The last saved result (None = this is the first run).
        tolerance (float): How far agreement may fall and still pass (0 = not at all).

    Returns:
        tuple: (passed, message). A run with no usable judge answers never passes.
    """
    if result["agreement"] is None:
        return False, "The judge gave no usable answer for any frozen clip, so there is nothing to compare."
    if last is None or last.get("fingerprint") != result["fingerprint"]:
        return True, "First result for this frozen set: saved as the baseline."
    if result["judged"] < last.get("judged", 0):
        return False, (f"Only {result['judged']} clips have a judge answer; the last run had {last['judged']}. "
                       "Results on fewer clips cannot be compared.")
    previous = last.get("agreement")
    if previous is not None and result["agreement"] < previous - tolerance:
        return False, (f"Agreement DROPPED: {result['agreement']:.0%} now, {previous:.0%} in the last saved "
                       f"result ({last.get('ran_at', '?')}).")
    if previous is None:
        return True, "The last saved result had no agreement number; this run replaces it."
    return True, f"Agreement {result['agreement']:.0%} (last saved result: {previous:.0%})."


def percent(value):
    """Show a share as a percentage, or a dash when there is none."""
    return "—" if value is None else f"{value:.0%}"


def report_text(result, message):
    """
    Write a result as a short plain-text report.

    Args:
        result (dict): From score_run().
        message (str): The comparison's message.

    Returns:
        str: The report.
    """
    lines = []
    if result["sample"]:
        lines.append("*** SAMPLE DATA: made-up decisions and judge answers, only to show how the test works. ***")
    lines.append(f"Frozen set: {result['decisions']} decisions (owner approved {result['owner_approved']} "
                 f"without edits); judge answers from: {result['source']}.")
    if result["decisions"] < MIN_USEFUL_DECISIONS:
        lines.append(f"Note: fewer than {MIN_USEFUL_DECISIONS} decisions, so one clip moves the numbers a lot.")
    if result["unanswered"]:
        lines.append(f"No judge answer for {len(result['unanswered'])} clip(s): {result['unanswered'][:10]}")
    lines.append(f"Agreement (judge yes/no at 0.5 vs owner): {percent(result['agreement'])}")
    lines.append(f"Precision at autopilot's threshold {result['approve_threshold']}: {percent(result['precision'])} "
                 f"({result['would_approve']} clip(s) would be auto-approved)")
    lines.append("")
    lines.append("| Threshold | Clips passing | Owner approved | Precision |")
    lines.append("|---|---|---|---|")
    for row in result["table"]:
        lines.append(f"| {row['threshold']} | {row['passing']} | {row['owner_approved']} | {percent(row['precision'])} |")
    lines.append("")
    lines.append("The pipeline's own scores on the same clips (share of approved/rejected pairs where the approved "
                 "clip scored higher; 50% = coin flip):")
    for name, label in (("highlight_score", "Highlight score"), ("qa_score", "QA score")):
        row = result["scoring"][name]
        lines.append(f"  {label}: {percent(row['share'])} over {row['pairs']} pairs "
                     f"(approved average {row['approved_mean']}, rejected average {row['rejected_mean']})")
    lines.append("")
    lines.append(message)
    return "\n".join(lines)


def run_test(frozen, config, source, llm=None, last_path=LAST_RESULT_FILE, save=True, tolerance=0.0):
    """
    Run the frozen taste test once.

    Args:
        frozen (dict): The frozen (or sample) set.
        config (dict): The channel YAML (for autopilot.approve_threshold and the live judge).
        source (str): "saved", "live" or "sample".
        llm (LLMClient or None): Needed for "live".
        last_path (Path or str): Where the last result is kept.
        save (bool): Save this result as the new "last result" when it passes.
        tolerance (float): Allowed fall in agreement.

    Returns:
        tuple: (exit code, report text, result). Exit codes: 0 = passed,
               1 = agreement dropped, 2 = the test could not be completed.
    """
    threshold = float((config.get("autopilot") or {}).get("approve_threshold", 0.8))
    if source == "sample":
        answers = sample_answers(frozen)
    elif source == "live":
        answers, complete = live_answers(frozen, config, llm)
        if not complete:
            return 2, ("The spending guard stopped the run before every frozen clip was judged. Nothing was "
                       "compared or saved; run it again (answers so far are cached and free)."), None
    else:
        answers = saved_answers(frozen)
    result = score_run(frozen, answers, pipeline_scores(frozen), threshold, source)
    last = load_set(last_path)
    passed, message = compare_with_last(result, last, tolerance)
    if passed and save:
        save_json(last_path, result)
    code = 0 if passed else 1
    if result["agreement"] is None:
        code = 2
    return code, report_text(result, message), result


def main(arguments=None):
    """
    Command line for the frozen taste test.

    Args:
        arguments (list[str] or None): For tests; None reads the real command line.

    Returns:
        int: 0 = passed, 1 = agreement dropped, 2 = could not run.
    """
    parser = argparse.ArgumentParser(description="Frozen taste test: does the judge still agree with the owner?")
    parser.add_argument("command", choices=["freeze", "run"])
    parser.add_argument("--channel", default="twitch_clips")
    parser.add_argument("--share", type=float, default=0.3, help="freeze: share of the newest decisions to lock")
    parser.add_argument("--force", action="store_true", help="freeze: replace an existing frozen set")
    parser.add_argument("--live", action="store_true", help="run: ask the judge again (paid)")
    parser.add_argument("--sample", action="store_true", help="run: use the made-up SAMPLE set")
    parser.add_argument("--no-save", action="store_true", help="run: do not save this result as the new baseline")
    parser.add_argument("--tolerance", type=float, default=0.0, help="run: allowed fall in agreement (0-1)")
    options = parser.parse_args(arguments)

    if options.command == "run" and options.sample:
        frozen = load_set(SAMPLE_FILE)
        if frozen is None:
            print(f"Sample set not found: {SAMPLE_FILE}")
            return 2
        # A sample run never touches the real baseline.
        code, text, _ = run_test(frozen, {}, "sample", save=False)
        print(text)
        return code

    from dotenv import load_dotenv

    from src.dashboard.settings import channel_config
    from src.storage.database import create_tables

    load_dotenv()
    create_tables()
    config = channel_config(options.channel)
    if options.command == "freeze":
        if FROZEN_FILE.exists() and not options.force:
            print(f"A frozen set already exists ({FROZEN_FILE}). It is locked on purpose; "
                  "use --force to replace it (the saved baseline is then reset).")
            return 2
        frozen = build_frozen_set(options.channel, options.share)
        if not frozen["decisions"]:
            print("There are no review decisions to freeze yet. Review some clips first, "
                  "or try the test on sample data: python -m src.clips.taste_test run --sample")
            return 2
        save_json(FROZEN_FILE, frozen)
        if LAST_RESULT_FILE.exists():
            os.replace(LAST_RESULT_FILE, str(LAST_RESULT_FILE) + ".old")
        print(f"Locked {len(frozen['decisions'])} decisions in {FROZEN_FILE}.")
        if len(frozen["decisions"]) < MIN_USEFUL_DECISIONS:
            print(f"Note: fewer than {MIN_USEFUL_DECISIONS} decisions; the numbers will be rough until there are more.")
        return 0

    frozen = load_set(FROZEN_FILE)
    if frozen is None:
        print("No frozen set yet. Lock one first: python -m src.clips.taste_test freeze")
        return 2
    llm = None
    if options.live:
        from src.generation.llm import LLMClient
        from src.storage.finance import CostTracker
        count = len(frozen["decisions"])
        print(f"Asking the judge about {count} clips: at most about ${count * LIVE_COST_PER_CLIP:.2f} "
              "(answers already cached are free).")
        llm = LLMClient(cost_tracker=CostTracker(options.channel), max_calls=count + 5)
    code, text, _ = run_test(frozen, config, "live" if options.live else "saved", llm,
                             save=not options.no_save, tolerance=options.tolerance)
    print(text)
    if llm is not None:
        llm.write_cost_log(options.channel, "frozen taste test")
        print(f"Cost of this run: ${llm.total_cost:.4f}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
