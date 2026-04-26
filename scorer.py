"""
scorer.py
=========
Privacy Policy Translator — Policy Scoring Module

Transforms raw LLM analysis output into structured scoring data for the UI.

Public API surface:
    score_policy(analysis, clauses, summary) -> dict

No external dependencies — stdlib only.
"""

from __future__ import annotations

import logging
import re
from statistics import mean

# ---------------------------------------------------------------------------
# Module logger
# ---------------------------------------------------------------------------

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RISK_WEIGHTS: dict[str, int] = {
    "critical": 10,
    "high": 6,
    "medium": 3,
    "low": 1,
}

# (inclusive lower, inclusive upper) → higher score = worse
GRADE_THRESHOLDS: dict[str, tuple[int, int]] = {
    "A": (0,  20),
    "B": (21, 40),
    "C": (41, 60),
    "D": (61, 80),
    "F": (81, 100),
}

VERDICT_THRESHOLDS: dict[str, tuple[int, int]] = {
    "Privacy-Friendly": (0,  25),
    "Moderate Risk":    (26, 50),
    "High Risk":        (51, 75),
    "Danger Zone":      (76, 100),
}

# Pre-computed representative scores (higher = worse privacy)
BASELINE_SCORES: dict[str, int] = {
    "TikTok":     88,
    "Facebook":   85,
    "Instagram":  82,
    "Twitter/X":  74,
    "Google":     71,
    "WhatsApp":   69,
    "Apple":      45,
    "Signal":     18,
    "ProtonMail": 12,
    "DuckDuckGo":  9,
}

CATEGORY_WEIGHTS: dict[str, float] = {
    "data_collection": 1.2,
    "data_sharing":    1.5,
    "data_retention":  1.3,
    "tracking":        1.2,
    "user_rights":     0.7,
    "security":        0.9,
    "other":           1.0,
}

# Ordered worst-to-best for sorting mixed risk levels
_RISK_ORDER: dict[str, int] = {
    "critical": 4,
    "high":     3,
    "medium":   2,
    "low":      1,
}

# ---------------------------------------------------------------------------
# Individual scoring helpers
# ---------------------------------------------------------------------------

def _coerce_risk_score(value: object, default: int = 50) -> int:
    """Return a clamped 0-100 integer risk score from model output."""
    if isinstance(value, bool):
        logger.warning(
            "_coerce_risk_score: boolean value received, using default=%d",
            default,
        )
        return default
    if isinstance(value, (int, float)):
        score = int(value)
    elif isinstance(value, str):
        match = re.search(r"\d+(?:\.\d+)?", value)
        if not match:
            logger.warning(
                "_coerce_risk_score: invalid string value, using default=%d",
                default,
            )
            return default
        score = int(float(match.group(0)))
    else:
        logger.warning(
            "_coerce_risk_score: missing/invalid value type=%s, using default=%d",
            type(value).__name__,
            default,
        )
        return default
    clamped = max(0, min(100, score))
    if clamped != score:
        logger.warning("_coerce_risk_score: clamped score %d to %d", score, clamped)
    return clamped


def calculate_overall_score(analysis: list[dict]) -> int:
    """Return a 0–100 risk score (higher = worse) from the analysis list."""
    if not analysis:
        logger.warning("calculate_overall_score: empty analysis, using default score")
        return 50  # unknown — assume average

    scores = [_coerce_risk_score(item.get("risk_score", 50)) for item in analysis]
    overall = min(100, int(mean(scores)))
    logger.debug(
        "calculate_overall_score: calculated score=%d from %d item(s)",
        overall,
        len(scores),
    )
    return overall


def calculate_category_scores(
    analysis: list[dict], clauses: list[dict]
) -> dict[str, float]:
    """Return a 0–10 risk score per category; 10 = most dangerous."""
    def _normalize_category(value: object) -> str:
        if not isinstance(value, str):
            return "data_collection"
        value = value.strip().lower()
        return value if value in CATEGORY_WEIGHTS else "data_collection"

    # Build lookup: clause id → category (fallback if analysis category missing)
    id_to_clause_category: dict[str, str] = {
        c["id"]: _normalize_category(c.get("category"))
        for c in clauses
        if "id" in c
    }

    # Group risk objects by category
    category_items: dict[str, list[dict]] = {cat: [] for cat in CATEGORY_WEIGHTS}

    for item in analysis:
        cid = item.get("id", "")
        cat = _normalize_category(item.get("category"))
        if cat == "data_collection":
            cat = id_to_clause_category.get(str(cid), "data_collection")
        category_items[_normalize_category(cat)].append(item)

    result: dict[str, float] = {}
    for cat in CATEGORY_WEIGHTS:
        items = category_items.get(cat, [])
        if not items:
            logger.debug(
                "calculate_category_scores: no items for category=%s, using 0.0",
                cat,
            )
            result[cat] = 0.0
            continue

        raw_scores = [_coerce_risk_score(item.get("risk_score", 50)) for item in items]
        raw_mean = mean(raw_scores)
        normalized = (raw_mean / 100.0) * 10.0
        weighted = normalized * CATEGORY_WEIGHTS.get(cat, 1.0)
        result[cat] = min(10.0, round(weighted, 1))

    return result


def get_grade(score: int) -> str:
    """Return letter grade A–F for the given 0–100 score (higher = worse)."""
    # Iterate worst-to-best so boundary scores get the worse grade
    for grade in ("F", "D", "C", "B", "A"):
        lo, hi = GRADE_THRESHOLDS[grade]
        if lo <= score <= hi:
            return grade
    return "F"


def get_verdict(score: int) -> str:
    """Return the plain-English verdict string for the given score."""
    for verdict, (lo, hi) in VERDICT_THRESHOLDS.items():
        if lo <= score <= hi:
            return verdict
    return "Danger Zone"


def get_grade_color(grade: str) -> str:
    """Return the hex UI colour for a letter grade."""
    colors: dict[str, str] = {
        "A": "#22c55e",
        "B": "#84cc16",
        "C": "#eab308",
        "D": "#f97316",
        "F": "#ef4444",
    }
    return colors.get(grade, "#ef4444")


def get_risk_color(risk_level: str) -> str:
    """Return the hex UI colour for a risk level string."""
    colors: dict[str, str] = {
        "critical": "#ef4444",
        "high":     "#f97316",
        "medium":   "#eab308",
        "low":      "#22c55e",
    }
    return colors.get(risk_level.lower(), "#eab308")


def get_percentile(score: int) -> dict:
    """
    Compare *score* against BASELINE_SCORES and return percentile context.

    Percentile = percentage of baseline apps that score lower (i.e. are better).
    """
    if not BASELINE_SCORES:
        logger.warning("get_percentile: no baseline scores, using fallback percentile")
        return {
            "percentile": 50,
            "apps_with_better_privacy": [],
            "apps_with_worse_privacy": [],
            "closest_app": None,
            "closest_score": None,
        }

    apps_with_better_privacy: list[str] = []  # lower score = safer than this policy
    apps_with_worse_privacy: list[str] = []   # higher score = riskier than this policy

    for app, app_score in BASELINE_SCORES.items():
        if app_score < score:
            apps_with_better_privacy.append(app)
        elif app_score > score:
            apps_with_worse_privacy.append(app)

    # Percentile: fraction of baselines that are better (lower score) than us
    percentile = round((len(apps_with_better_privacy) / len(BASELINE_SCORES)) * 100)

    # Closest baseline app
    closest_app = min(BASELINE_SCORES, key=lambda app: abs(BASELINE_SCORES[app] - score))
    closest_score = BASELINE_SCORES[closest_app]

    return {
        "percentile": percentile,
        "apps_with_better_privacy": apps_with_better_privacy,
        "apps_with_worse_privacy": apps_with_worse_privacy,
        "closest_app": closest_app,
        "closest_score": closest_score,
    }


def count_flags(analysis: list[dict]) -> dict:
    """Aggregate and summarise all flags across all analysis objects."""
    flag_counts: dict[str, int] = {}
    critical_flags: set[str] = set()

    for item in analysis:
        flags = item.get("flags") or []
        is_critical = item.get("risk_level", "").lower() == "critical"
        for flag in flags:
            if not isinstance(flag, str):
                continue
            flag_counts[flag] = flag_counts.get(flag, 0) + 1
            if is_critical:
                critical_flags.add(flag)

    most_common: str | None = None
    if flag_counts:
        most_common = max(flag_counts, key=lambda f: flag_counts[f])

    return {
        "all_flags":      sorted(flag_counts.keys()),
        "flag_counts":    flag_counts,
        "most_common":    most_common,
        "critical_flags": sorted(critical_flags),
    }


# ---------------------------------------------------------------------------
# Red / green flag helpers
# ---------------------------------------------------------------------------

def _merge_clause_analysis(
    analysis_item: dict, clauses_by_id: dict[str, dict]
) -> dict:
    """Merge an analysis object with its matching clause dict."""
    cid = analysis_item.get("id", "")
    clause = clauses_by_id.get(cid, {})
    cat = analysis_item.get("category") or clause.get("category") or "data_collection"
    cat = cat if isinstance(cat, str) else "data_collection"
    cat = cat.strip().lower()
    if cat not in CATEGORY_WEIGHTS:
        cat = "data_collection"
    return {
        "id":          cid,
        "text":        clause.get("text", ""),
        "category":    cat,
        "risk_level":  analysis_item.get("risk_level", "medium"),
        "risk_score":  _coerce_risk_score(analysis_item.get("risk_score", 50)),
        "plain_english": analysis_item.get("plain_english", ""),
        "why_scary":   analysis_item.get("why_scary"),
        "user_action": analysis_item.get("user_action"),
        "flags":       analysis_item.get("flags") or [],
    }


def get_red_flags(
    analysis: list[dict], clauses: list[dict]
) -> list[dict]:
    """Return the top 5 most dangerous clauses sorted by score then risk level."""
    clauses_by_id: dict[str, dict] = {c["id"]: c for c in clauses if "id" in c}

    merged = [_merge_clause_analysis(item, clauses_by_id) for item in analysis]

    # Sort: risk_score descending, then risk_level severity descending
    merged.sort(
        key=lambda x: (
            _coerce_risk_score(x.get("risk_score", 0), default=0),
            _RISK_ORDER.get(x.get("risk_level", "low"), 0),
        ),
        reverse=True,
    )

    return merged[:5]


def get_green_flags(
    analysis: list[dict], clauses: list[dict]
) -> list[dict]:
    """Return up to 3 low-risk user_rights clauses as positive indicators."""
    clauses_by_id: dict[str, dict] = {c["id"]: c for c in clauses if "id" in c}

    positives: list[dict] = []
    for item in analysis:
        if item.get("risk_level", "").lower() != "low":
            continue
        merged = _merge_clause_analysis(item, clauses_by_id)
        if merged.get("category") != "user_rights":
            continue
        positives.append(merged)

    return positives[:3]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def score_policy(
    analysis: list[dict],
    clauses: list[dict],
    summary: dict,
) -> dict:
    """
    Compute the complete scoring object from raw analysis output.

    Always returns a dict — never raises.
    """
    logger.info(
        "score_policy: starting scoring analysis=%d clauses=%d",
        len(analysis or []),
        len(clauses or []),
    )
    try:
        return _score_policy_inner(analysis, clauses, summary)
    except Exception as exc:  # noqa: BLE001
        logger.exception("score_policy: unexpected error — %s", exc)
        return _safe_default()


def _score_policy_inner(
    analysis: list[dict],
    clauses: list[dict],
    summary: dict,
) -> dict:
    """Internal implementation — may raise; wrapped by score_policy."""
    analysis = analysis or []
    clauses  = clauses  or []
    summary  = summary  or {}

    # Validation: ensure every analysis item has a usable category
    validated_analysis: list[dict] = []
    for item in analysis:
        if not isinstance(item, dict):
            continue
        if not item.get("category"):
            item = dict(item)
            item["category"] = "data_collection"
        validated_analysis.append(item)
    analysis = validated_analysis

    overall_score   = calculate_overall_score(analysis)
    grade           = get_grade(overall_score)
    verdict         = get_verdict(overall_score)
    grade_color     = get_grade_color(grade)
    category_scores = calculate_category_scores(analysis, clauses)
    percentile      = get_percentile(overall_score)
    red_flags       = get_red_flags(analysis, clauses)
    green_flags     = get_green_flags(analysis, clauses)
    flag_summary    = count_flags(analysis)

    # Risk level counts
    counts: dict[str, int] = {"total": len(analysis), "critical": 0, "high": 0, "medium": 0, "low": 0}
    gdpr_count = 0
    ccpa_count = 0
    for item in analysis:
        rl = item.get("risk_level", "").lower()
        if rl in counts:
            counts[rl] += 1
        if item.get("gdpr_relevant"):
            gdpr_count += 1
        if item.get("ccpa_relevant"):
            ccpa_count += 1

    logger.info(
        "score_policy: score=%d grade=%s verdict=%s clauses=%d",
        overall_score, grade, verdict, len(analysis),
    )

    return {
        "overall_score":       overall_score,
        "grade":               grade,
        "grade_color":         grade_color,
        "verdict":             verdict,
        "category_scores":     category_scores,
        "percentile":          percentile,
        "red_flags":           red_flags,
        "green_flags":         green_flags,
        "flag_summary":        flag_summary,
        "counts":              counts,
        "gdpr_relevant_count": gdpr_count,
        "ccpa_relevant_count": ccpa_count,
    }


def _safe_default() -> dict:
    """Return a safe fallback scoring dict when score_policy fails."""
    logger.warning("score_policy: returning safe default scoring result")
    return {
        "overall_score":       50,
        "grade":               "C",
        "grade_color":         "#eab308",
        "verdict":             "Moderate Risk",
        "category_scores":     {cat: 0.0 for cat in CATEGORY_WEIGHTS},
        "percentile":          {"percentile": 50, "apps_with_better_privacy": [], "apps_with_worse_privacy": [], "closest_app": None, "closest_score": None},
        "red_flags":           [],
        "green_flags":         [],
        "flag_summary":        {"all_flags": [], "flag_counts": {}, "most_common": None, "critical_flags": []},
        "counts":              {"total": 0, "critical": 0, "high": 0, "medium": 0, "low": 0},
        "gdpr_relevant_count": 0,
        "ccpa_relevant_count": 0,
    }


# ---------------------------------------------------------------------------
# Standalone CLI — mock data smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import json
    import random
    from logging_config import setup_logging

    setup_logging()
    random.seed(42)

    RISK_LEVELS   = ["low", "medium", "high", "critical"]
    CATEGORIES    = list(CATEGORY_WEIGHTS.keys())
    ALL_FLAGS     = [
        "sells_location", "indefinite_retention", "children_data",
        "third_party_sharing", "opt_out_only", "data_broker", "cross_app_tracking",
    ]

    # Generate 20 mock clauses
    mock_clauses: list[dict] = []
    mock_analysis: list[dict] = []

    for i in range(1, 21):
        cid  = f"c{i:03d}"
        rl   = random.choice(RISK_LEVELS)
        cat  = random.choice(CATEGORIES)
        rs   = random.randint(0, 100)
        flags = random.sample(ALL_FLAGS, k=random.randint(0, 3))

        mock_clauses.append({
            "id":          cid,
            "text":        f"Mock clause {i}: We {random.choice(['collect','share','retain','sell'])} your data for {cat} purposes.",
            "category":    cat,
            "subcategory": f"mock_{cat}",
            "actors":      ["the company"],
        })
        mock_analysis.append({
            "id":           cid,
            "risk_level":   rl,
            "risk_score":   rs,
            "plain_english": f"This clause has {rl} risk regarding {cat}.",
            "why_scary":    f"Could affect your {cat} privacy." if rl in ("high", "critical") else None,
            "user_action":  "Review your settings." if rl != "low" else None,
            "flags":        flags,
            "gdpr_relevant": random.choice([True, False]),
            "ccpa_relevant": random.choice([True, False]),
        })

    mock_summary: dict = {
        "tldr": "This is a mock policy for testing purposes.",
        "overall_verdict": "Moderate Risk",
    }

    result = score_policy(mock_analysis, mock_clauses, mock_summary)
    print(json.dumps(result, indent=2, ensure_ascii=False))
