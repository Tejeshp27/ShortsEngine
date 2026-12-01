# =============================================================
# src/clips/feedback.py — learn from how published clips performed
#
# Reads only data the project is authorised to collect: the `metrics`
# table filled by the existing official-API analytics collector (YouTube
# views/likes/comments today; TikTok only after its app gets the scopes).
# Private analytics (retention, watch time) are used only when present.
#
# What it does:
#   1. Joins each published clip's latest numbers with its decision record
#      (length, category, layout, caption style, title method, profile version).
#   2. Normalises views for age (views per day since posting) and for the
#      channel's size at the time (divided by the channel's median), so a new
#      clip is not compared unfairly with an old one.
#   3. Compares groups (e.g. clips under 20 s vs. 20–35 s vs. longer; split vs.
#      fit-blur) only when each group has enough clips (default 5).
#   4. Writes a SUGGESTED new ranking profile (config/clip_ranking/<next>-proposed.yaml)
#      with small, bounded weight changes. It is never activated automatically:
#      the owner points ranking.profile at it to try it, and back to roll back.
#
# One viral clip proves nothing; the minimum group size and the small step
# size keep a single outlier from steering the system.
# =============================================================

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

import yaml

from src.storage.database import get_connection

MIN_GROUP = 5          # clips needed in a group before it is compared
MAX_STEP = 0.15        # a weight changes by at most 15% per suggestion


def parse_time(text):
    """
    Read an ISO timestamp (with or without time zone) as a UTC datetime.

    Args:
        text (str): For example "2026-11-21T00:09:17+00:00".

    Returns:
        datetime or None.
    """
    try:
        value = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def published_clips(channel):
    """
    Collect every published clip with its latest numbers and decision record.

    Args:
        channel (str): The clips channel key.

    Returns:
        list[dict]: One record per video and platform: views, likes, comments,
                    age_days, views_per_day and the clip's decision details.
    """
    connection = get_connection()
    try:
        rows = connection.execute("""
            SELECT m.video_id, m.platform, m.views, m.likes, m.comments, m.shares, m.watch_time_sec,
                   m.collected_at, p.confirmed_at, c.decision_json, c.signals_json, c.metadata_json,
                   c.start_seconds, c.end_seconds, c.streamer
            FROM metrics m
            JOIN platform_posts p ON p.video_id = m.video_id AND p.platform = m.platform
            JOIN clips c ON c.video_id = m.video_id
            JOIN videos v ON v.id = m.video_id
            WHERE v.channel = ?
              AND m.id = (SELECT MAX(id) FROM metrics WHERE video_id = m.video_id AND platform = m.platform)
        """, (channel,)).fetchall()
    finally:
        connection.close()
    records = []
    for row in rows:
        posted = parse_time(row["confirmed_at"])
        measured = parse_time(row["collected_at"])
        age_days = 1.0
        age_hours = 0.0
        if posted and measured:
            age_hours = max(0.0, (measured - posted).total_seconds() / 3600)
            age_days = max(1.0, age_hours / 24)
        decision = json.loads(row["decision_json"] or "{}")
        metadata = json.loads(row["metadata_json"] or "{}")
        edit = decision.get("edit", {})
        seconds = edit.get("final_seconds") or (row["end_seconds"] or 0) - (row["start_seconds"] or 0)
        selection = decision.get("selection", {})
        records.append({
            "video_id": row["video_id"], "platform": row["platform"], "streamer": row["streamer"],
            "views": row["views"] or 0, "likes": row["likes"] or 0, "comments": row["comments"] or 0,
            "age_days": round(age_days, 2), "age_hours": round(age_hours, 1),
            "views_per_day": round((row["views"] or 0) / age_days, 2),
            "seconds": round(seconds, 1),
            "category": decision.get("selection", {}).get("category", "unknown"),
            "layout": decision.get("framing", {}).get("mode", "unknown"),
            "caption_style": decision.get("captions", {}).get("style", "unknown"),
            "title_method": metadata.get("method", "older pipeline"),
            "profile": selection.get("profile_version", "before v1"),
            "components": selection.get("components", {}),
            "shares": row["shares"],
            "score": selection.get("score"),
            "posted_hour_utc": posted.hour if posted else None,
            "hook_style": hook_style(metadata.get("packaging") or {}),
            "facecam_type": decision.get("framing", {}).get("facecam_type") or "unknown",
        })
    return records


def hook_style(packaging):
    """
    Name a clip's title/hook packaging, e.g. "lowercase, one emoji".

    Args:
        packaging (dict): The clip's packaging choices (packaging.py), may be empty.

    Returns:
        str: A short label, or "fixed" for clips made before the experiments.
    """
    choices = packaging.get("choices") or packaging
    if not choices.get("title_case") and not choices.get("title_emoji"):
        return "fixed"
    emoji = "one emoji" if choices.get("title_emoji") == "one" else "no emoji"
    return f"{choices.get('title_case', 'natural')}, {emoji}"


def add_relative_views(records):
    """
    Add "relative_views": views per day divided by the median for that platform.

    Comparing to the channel's own median accounts for channel size and
    each platform's different reach.

    Args:
        records (list[dict]): From published_clips().

    Returns:
        list[dict]: The same records with "relative_views".
    """
    by_platform = {}
    for record in records:
        by_platform.setdefault(record["platform"], []).append(record["views_per_day"])
    for record in records:
        median = statistics.median(by_platform[record["platform"]]) or 1.0
        record["relative_views"] = round(record["views_per_day"] / max(median, 1.0), 3)
    return records


def length_bucket(seconds):
    """
    Put a clip length into a simple bucket.

    Args:
        seconds (float): Clip length.

    Returns:
        str: "under 20 s", "20-35 s" or "over 35 s".
    """
    if seconds < 20:
        return "under 20 s"
    if seconds <= 35:
        return "20-35 s"
    return "over 35 s"


def compare_groups(records, key_function, minimum=MIN_GROUP):
    """
    Compare the median relative views of groups of clips.

    Args:
        records (list[dict]): Records with "relative_views".
        key_function (callable): Gives each record's group name.
        minimum (int): Groups smaller than this are reported but not judged.

    Returns:
        list[dict]: {"group", "clips", "median_relative_views", "enough_data"} per group.
    """
    groups = {}
    for record in records:
        groups.setdefault(key_function(record), []).append(record["relative_views"])
    result = []
    for name, values in sorted(groups.items()):
        result.append({"group": name, "clips": len(values),
                       "median_relative_views": round(statistics.median(values), 3),
                       "enough_data": len(values) >= minimum})
    return result


def by_length(record):
    """Group key: length bucket."""
    return length_bucket(record["seconds"])


def by_layout(record):
    """Group key: layout."""
    return record["layout"]


def by_category(record):
    """Group key: moment type."""
    return record["category"]


def by_caption_style(record):
    """Group key: caption style."""
    return record["caption_style"]


def by_title_method(record):
    """Group key: how the title was made."""
    return record["title_method"]


def by_profile(record):
    """Group key: ranking profile version."""
    return record["profile"]


def by_streamer(record):
    """Group key: streamer."""
    return record["streamer"]


def by_hook_style(record):
    """Group key: title/hook packaging."""
    return record["hook_style"]


def by_posting_time(record):
    """Group key: time of day the clip went public (UTC, in 6-hour blocks)."""
    hour = record.get("posted_hour_utc")
    if hour is None:
        return "unknown"
    start = hour // 6 * 6
    return f"{start:02d}-{start + 6:02d} UTC"


def by_score(record):
    """Group key: the ranking score the clip had when it was chosen."""
    score = record.get("score")
    if score is None:
        return "no score (older pipeline)"
    if score < 65:
        return "under 65"
    if score < 75:
        return "65-75"
    return "75 and up"


def by_facecam_type(record):
    """Group key: webcam type (box / cutout / none)."""
    return record["facecam_type"]


# Every tag the report compares (name shown → group key function).
TAGS = [("length", by_length), ("layout", by_layout), ("streamer", by_streamer), ("moment type", by_category),
        ("caption style", by_caption_style), ("hook style", by_hook_style), ("title method", by_title_method),
        ("score", by_score), ("posting time", by_posting_time), ("webcam type", by_facecam_type),
        ("ranking profile", by_profile)]
# An A/B test is proposed only when a group beats another by at least this much,
# and only between groups with at least AB_MIN_POSTS posts each (two groups of
# 5 near-zero-view posts are noise, not a lesson).
AB_MIN_RATIO = 1.5
AB_MIN_POSTS = MIN_GROUP * 2


def ab_proposals(comparisons, limit=2):
    """
    Propose at most `limit` A/B tests, each changing ONE thing.

    A tag qualifies when at least two of its groups have AB_MIN_POSTS posts
    and the best one's median relative views is at least AB_MIN_RATIO times
    the worst's. The proposal is to test the best group against the most
    common one.

    Args:
        comparisons (dict): Tag name → compare_groups() rows.
        limit (int): Most proposals returned.

    Returns:
        list[dict]: {"tag", "test", "best", "worst", "ratio"}; the biggest differences first.
    """
    proposals = []
    for tag, rows in comparisons.items():
        judged = []
        for row in rows:
            if row["clips"] >= AB_MIN_POSTS:
                judged.append(row)
        if len(judged) < 2:
            continue
        best = judged[0]
        worst = judged[0]
        common = judged[0]
        for row in judged:
            if row["median_relative_views"] > best["median_relative_views"]:
                best = row
            if row["median_relative_views"] < worst["median_relative_views"]:
                worst = row
            if row["clips"] > common["clips"]:
                common = row
        ratio = best["median_relative_views"] / max(worst["median_relative_views"], 0.01)
        if ratio < AB_MIN_RATIO:
            continue
        control = common["group"] if common["group"] != best["group"] else worst["group"]
        proposals.append({"tag": tag, "best": best["group"], "worst": worst["group"], "ratio": round(ratio, 2),
                          "test": f"A/B test {tag}: '{best['group']}' vs '{control}' on alternating clips, "
                                  f"everything else unchanged"})
    proposals.sort(key=proposal_ratio, reverse=True)
    return proposals[:limit]


def proposal_ratio(proposal):
    """Sort key: how much better the best group did."""
    return proposal["ratio"]


def tag_report_text(channel, records, comparisons, proposals):
    """
    Write the every-two-weeks tag report as Markdown.

    Args:
        channel (str): The clips channel.
        records (list[dict]): Published clip records.
        comparisons (dict): Tag name → compare_groups() rows.
        proposals (list[dict]): From ab_proposals().

    Returns:
        str: The report text.
    """
    today = datetime.now(timezone.utc).date().isoformat()
    videos = set()
    for record in records:
        videos.add(record["video_id"])
    lines = [f"# Clip tag report — {channel} — {today}", "",
             f"{len(videos)} published clips, {len(records)} platform posts with statistics. "
             "Relative views = views per day ÷ the channel's median on that platform (1.0 = typical). "
             f"Groups with fewer than {MIN_GROUP} posts are shown but not judged.", ""]
    for tag, rows in comparisons.items():
        lines.append(f"## {tag}")
        lines.append("| Group | Posts | Median relative views | Judged |")
        lines.append("|---|---|---|---|")
        for row in rows:
            judged = "yes" if row["enough_data"] else "too few"
            lines.append(f"| {row['group']} | {row['clips']} | {row['median_relative_views']} | {judged} |")
        lines.append("")
    lines.append("## Proposed A/B tests (one change at a time; nothing changes until you approve)")
    if not proposals:
        lines.append(f"None yet: no tag has two groups with {AB_MIN_POSTS}+ posts that differ by "
                     f"{AB_MIN_RATIO}x or more. Keep posting; run this again in two weeks.")
    for proposal in proposals:
        lines.append(f"- {proposal['test']} (best group did {proposal['ratio']}x the weakest).")
    lines += ["", "Shares and watch time matter more than likes; they are used when the platforms report them. "
              "Correlation is not causation — that is why every change is tested before it is kept."]
    return "\n".join(lines) + "\n"


def write_tag_report(channel, folder=Path("output") / "reports"):
    """
    Build the tag report from real posted data and save it as Markdown.

    Args:
        channel (str): The clips channel.
        folder (Path): Where to save it.

    Returns:
        dict: {"path", "proposals", "published"}.
    """
    records = add_relative_views(published_clips(channel))
    comparisons = {}
    for tag, key_function in TAGS:
        comparisons[tag] = compare_groups(records, key_function)
    proposals = ab_proposals(comparisons)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"clip_tags_{channel}_{datetime.now(timezone.utc).date().isoformat()}.md"
    path.write_text(tag_report_text(channel, records, comparisons, proposals), encoding="utf-8")
    return {"path": str(path), "proposals": proposals, "published": len(records)}


def suggest_weights(records, profile, minimum=MIN_GROUP * 4):
    """
    Suggest small weight changes from how each category score relates to performance.

    For each category, clips are split at the median category score; if the
    higher-scoring half clearly performed better (or worse), the weight is
    nudged up (or down) by at most MAX_STEP. Needs `minimum` clips with
    decision records; otherwise suggests nothing.

    Args:
        records (list[dict]): Records with "relative_views" and "components".
        profile (dict): The current ranking profile.
        minimum (int): Clips needed before any suggestion.

    Returns:
        tuple: (new weights dict or None, list of plain-English reasons).
    """
    usable = []
    for record in records:
        if record["components"]:
            usable.append(record)
    if len(usable) < minimum:
        return None, [f"Only {len(usable)} published clips have decision records; need {minimum} "
                      "before suggesting weight changes (one viral clip proves nothing)."]
    weights = dict(profile["weights"])
    reasons = []
    for category, weight in profile["weights"].items():
        scores = []
        for record in usable:
            value = record["components"].get(category)
            if value is not None:
                scores.append(value)
        if len(scores) < minimum:
            continue
        middle = statistics.median(scores)
        high = []
        low = []
        for record in usable:
            value = record["components"].get(category)
            if value is None:
                continue
            if value > middle:
                high.append(record["relative_views"])
            else:
                low.append(record["relative_views"])
        if len(high) < MIN_GROUP or len(low) < MIN_GROUP:
            continue
        ratio = statistics.median(high) / max(0.01, statistics.median(low))
        if ratio > 1.25:
            weights[category] = round(weight * (1 + MAX_STEP), 2)
            reasons.append(f"{category}: higher-scoring clips got {ratio:.2f}x the views -> weight +15%")
        elif ratio < 0.8:
            weights[category] = round(weight * (1 - MAX_STEP), 2)
            reasons.append(f"{category}: higher-scoring clips got {ratio:.2f}x the views -> weight -15%")
    if not reasons:
        reasons.append("No category showed a clear difference; keep the current weights.")
        return None, reasons
    return weights, reasons


def next_version_name(profile):
    """
    The next profile version name, e.g. "v1" -> "v2".

    Args:
        profile (dict): The current profile.

    Returns:
        str: The next name.
    """
    current = str(profile.get("version", "v1")).lstrip("v")
    try:
        return f"v{int(current) + 1}"
    except ValueError:
        return "v2"


def write_proposal(profile, weights, reasons):
    """
    Save a suggested profile next to the current one (never activated automatically).

    Args:
        profile (dict): The current profile.
        weights (dict): Suggested weights.
        reasons (list[str]): Why.

    Returns:
        str: The new file's path.
    """
    version = next_version_name(profile)
    folder = Path(profile.get("path", "config/clip_ranking/v1.yaml")).parent
    path = folder / f"{version}-proposed.yaml"
    data = {}
    for key, value in profile.items():
        if key != "path":
            data[key] = value
    data["version"] = version
    data["created"] = datetime.now(timezone.utc).date().isoformat()
    data["based_on"] = profile.get("version")
    data["note"] = "SUGGESTED by src/clips/feedback.py; try it on part of the output before switching. " + " ".join(reasons)
    data["weights"] = weights
    header = ("# Suggested ranking profile (not active). To try it, set ranking.profile to this file;\n"
              "# to roll back, point ranking.profile at the previous version again.\n")
    path.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return str(path)


def feedback_report(channel, profile, write=False):
    """
    Build the full feedback report for a channel.

    Args:
        channel (str): The clips channel key.
        profile (dict): The current ranking profile.
        write (bool): True saves a proposed profile file when there is a suggestion.

    Returns:
        dict: {"published", "comparisons", "suggestion", "reasons", "proposal_path", "limits"}.
    """
    records = add_relative_views(published_clips(channel))
    comparisons = {"length": compare_groups(records, by_length), "layout": compare_groups(records, by_layout),
                   "category": compare_groups(records, by_category),
                   "caption_style": compare_groups(records, by_caption_style),
                   "title_method": compare_groups(records, by_title_method),
                   "profile": compare_groups(records, by_profile)}
    weights, reasons = suggest_weights(records, profile)
    path = None
    if weights is not None and write:
        path = write_proposal(profile, weights, reasons)
    return {"published": len(records), "comparisons": comparisons, "suggestion": weights, "reasons": reasons,
            "proposal_path": path,
            "limits": ["Only metrics from authorised official APIs are used (YouTube now; TikTok when its app "
                       "has analytics scopes).", "Views are normalised by age (per day) and by the channel's "
                       "median per platform.", "Groups with fewer than 5 clips are shown but not judged.",
                       "Correlation, not causation: confirm with an A/B test (two profiles on alternating "
                       "recordings) before switching."]}
