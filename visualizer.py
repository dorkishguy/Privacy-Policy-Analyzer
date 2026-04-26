"""
visualizer.py
=============
Privacy Policy Translator — Plotly Visualisation Layer

Receives a scoring dict from scorer.py and returns Plotly Figure objects
ready to be rendered by app.py via st.plotly_chart().

No Streamlit imports. No API calls. Pure Plotly + Pandas.

Public API surface:
    get_all_figures(scores, analysis, clauses) -> dict[str, go.Figure]
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import plotly.graph_objects as go

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Colour constants
# ---------------------------------------------------------------------------

RISK_COLORS: dict[str, str] = {
    "critical": "#ef4444",
    "high":     "#f97316",
    "medium":   "#eab308",
    "low":      "#22c55e",
}

GAUGE_STEPS: list[dict] = [
    {"range": [0,   25],  "color": "#22c55e"},
    {"range": [25,  50],  "color": "#eab308"},
    {"range": [50,  75],  "color": "#f97316"},
    {"range": [75, 100],  "color": "#ef4444"},
]

TRANSPARENT_BG: dict = dict(
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
)

# Mirror of scorer.BASELINE_SCORES — kept here for self-containment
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

RADAR_CATEGORIES: list[str] = [
    "data_collection",
    "data_sharing",
    "data_retention",
    "tracking",
    "security",
    "user_rights",
    "other",
]

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _empty_figure(message: str = "No data available") -> go.Figure:
    """Return a blank Figure with a centred annotation."""
    fig = go.Figure()
    fig.add_annotation(
        text=message,
        xref="paper", yref="paper",
        x=0.5, y=0.5,
        showarrow=False,
        font=dict(size=14, color="#94a3b8"),
        align="center",
    )
    fig.update_layout(**TRANSPARENT_BG)
    return fig


def _apply_dark_axis(fig: go.Figure) -> None:
    """Apply consistent muted axis styling suitable for dark backgrounds."""
    fig.update_layout(
        font=dict(color="#e2e8f0"),
        xaxis=dict(
            gridcolor="rgba(255,255,255,0.08)",
            tickfont=dict(color="#94a3b8"),
            title_font=dict(color="#94a3b8"),
        ),
        yaxis=dict(
            gridcolor="rgba(255,255,255,0.08)",
            tickfont=dict(color="#94a3b8"),
            title_font=dict(color="#94a3b8"),
        ),
    )


# ---------------------------------------------------------------------------
# Chart 1 — Risk gauge
# ---------------------------------------------------------------------------

def build_risk_gauge(scores: dict) -> go.Figure:
    """Render an indicator gauge showing the overall privacy risk score."""
    if not scores:
        return _empty_figure("Score data unavailable")

    overall    = scores.get("overall_score", 50)
    grade      = scores.get("grade", "?")
    verdict    = scores.get("verdict", "Unknown")
    color      = scores.get("grade_color", "#94a3b8")

    fig = go.Figure(
        go.Indicator(
            mode="gauge+number+delta",
            value=overall,
            delta={
                "reference": 50,
                "increasing": {"color": "#ef4444"},
                "decreasing": {"color": "#22c55e"},
                "font": {"size": 16},
            },
            title={
                "text": f"{grade} — {verdict}",
                "font": {"size": 20, "color": "#e2e8f0"},
            },
            number={
                "font": {"size": 48, "color": color},
                "suffix": "",
            },
            gauge={
                "axis": {
                    "range": [0, 100],
                    "tickwidth": 1,
                    "tickcolor": "#475569",
                    "dtick": 25,
                    "tickfont": {"color": "#94a3b8"},
                },
                "bar": {"color": color, "thickness": 0.3},
                "bgcolor": "rgba(0,0,0,0)",
                "borderwidth": 0,
                "steps": GAUGE_STEPS,
                "threshold": {
                    "line": {"color": "white", "width": 3},
                    "thickness": 0.75,
                    "value": 50,
                },
            },
        )
    )

    fig.update_layout(
        **TRANSPARENT_BG,
        height=300,
        margin=dict(t=20, b=20, l=30, r=30),
        font=dict(color="#e2e8f0"),
    )
    return fig


# ---------------------------------------------------------------------------
# Chart 2 — Category radar
# ---------------------------------------------------------------------------

def build_category_radar(scores: dict) -> go.Figure:
    """Render a spider/radar chart of risk scores across the six key categories."""
    if not scores:
        return _empty_figure("Category data unavailable")

    cat_scores: dict[str, float] = scores.get("category_scores", {})
    if not cat_scores:
        return _empty_figure("No category scores available")

    values  = [cat_scores.get(c, 0.0) for c in RADAR_CATEGORIES]
    labels  = [c.replace("_", " ").title() for c in RADAR_CATEGORIES]

    fig = go.Figure(
        go.Scatterpolar(
            r=values,
            theta=labels,
            fill="toself",
            fillcolor="rgba(239,68,68,0.15)",
            line=dict(color="#ef4444", width=2),
            marker=dict(color="#ef4444", size=6),
            hovertemplate="<b>%{theta}</b><br>Score: %{r:.1f}/10<extra></extra>",
        )
    )

    fig.update_layout(
        **TRANSPARENT_BG,
        height=350,
        margin=dict(t=60, b=40, l=40, r=40),
        showlegend=False,
        title=dict(
            text="Risk by Category",
            font=dict(size=16, color="#e2e8f0"),
            x=0.5,
        ),
        polar=dict(
            bgcolor="rgba(0,0,0,0)",
            angularaxis=dict(
                tickfont=dict(size=11, color="#94a3b8"),
                gridcolor="rgba(255,255,255,0.08)",
                linecolor="rgba(255,255,255,0.15)",
            ),
            radialaxis=dict(
                range=[0, 10],
                tickfont=dict(size=9, color="#64748b"),
                gridcolor="rgba(255,255,255,0.08)",
                linecolor="rgba(255,255,255,0.1)",
                angle=90,
                tickangle=90,
            ),
        ),
    )
    return fig


# ---------------------------------------------------------------------------
# Chart 3 — Clause risk breakdown (stacked horizontal bar)
# ---------------------------------------------------------------------------

def build_clause_breakdown(scores: dict) -> go.Figure:
    """Render a stacked horizontal bar showing clause counts per risk level."""
    if not scores:
        return _empty_figure("Breakdown data unavailable")

    counts: dict[str, int] = scores.get("counts", {})
    levels = [("critical", "Critical"), ("high", "High"), ("medium", "Medium"), ("low", "Low")]

    fig = go.Figure()

    for key, label in levels:
        val = counts.get(key, 0)
        fig.add_trace(
            go.Bar(
                name=label,
                x=[val],
                y=["Clauses"],
                orientation="h",
                marker_color=RISK_COLORS[key],
                text=[str(val)] if val > 0 else [""],
                textposition="inside",
                insidetextanchor="middle",
                textfont=dict(color="white", size=13, family="monospace"),
                hovertemplate=f"<b>{label}</b>: {val} clause(s)<extra></extra>",
            )
        )

    fig.update_layout(
        **TRANSPARENT_BG,
        barmode="stack",
        height=150,
        margin=dict(t=50, b=40, l=10, r=10),
        showlegend=True,
        legend=dict(
            orientation="h",
            x=0.5, xanchor="center",
            y=-0.6,
            font=dict(color="#94a3b8", size=11),
            bgcolor="rgba(0,0,0,0)",
        ),
        title=dict(
            text="Clause Risk Distribution",
            font=dict(size=16, color="#e2e8f0"),
            x=0.5,
        ),
        xaxis=dict(
            title="Number of Clauses",
            title_font=dict(color="#94a3b8"),
            tickfont=dict(color="#94a3b8"),
            gridcolor="rgba(255,255,255,0.08)",
        ),
        yaxis=dict(visible=False),
        font=dict(color="#e2e8f0"),
    )
    return fig


# ---------------------------------------------------------------------------
# Chart 4 — Risk heatmap (category × severity)
# ---------------------------------------------------------------------------

def build_risk_heatmap(analysis: list[dict], clauses: list[dict]) -> go.Figure:
    """Render a heatmap matrix of clause counts by category and risk level."""
    if not analysis or not clauses:
        return _empty_figure("No data available")

    # Build a merged dataframe
    clause_map: dict[str, str] = {
        c["id"]: c.get("category", "unknown")
        for c in clauses
        if "id" in c
    }
    rows = []
    for item in analysis:
        cid = item.get("id", "")
        cat = clause_map.get(cid)
        if not cat:
            continue
        rl  = item.get("risk_level", "medium").lower()
        if rl not in ("low", "medium", "high", "critical"):
            rl = "medium"
        rows.append({"category": cat, "risk_level": rl})

    if not rows:
        return _empty_figure("No data available")

    df = pd.DataFrame(rows)
    pivot = pd.crosstab(df["category"], df["risk_level"])

    # Ensure all 4 columns are present and in the correct order
    for col in ["low", "medium", "high", "critical"]:
        if col not in pivot.columns:
            pivot[col] = 0
    pivot = pivot[["low", "medium", "high", "critical"]]

    z_values = pivot.values.tolist()
    # Text overlay
    text_values = [[str(v) if v > 0 else "" for v in row] for row in z_values]

    fig = go.Figure(
        go.Heatmap(
            z=z_values,
            x=["Low", "Medium", "High", "Critical"],
            y=[cat.replace("_", " ").title() for cat in pivot.index.tolist()],
            text=text_values,
            texttemplate="%{text}",
            textfont=dict(size=14, color="white"),
            colorscale=[
                [0.00, "#22c55e"],
                [0.33, "#eab308"],
                [0.66, "#f97316"],
                [1.00, "#ef4444"],
            ],
            showscale=True,
            colorbar=dict(
                tickfont=dict(color="#94a3b8"),
                outlinecolor="rgba(0,0,0,0)",
            ),
            hovertemplate=(
                "<b>%{y}</b><br>"
                "Risk Level: %{x}<br>"
                "Count: %{z}<extra></extra>"
            ),
        )
    )

    fig.update_layout(
        **TRANSPARENT_BG,
        height=400,
        margin=dict(t=60, b=60, l=60, r=60),
        title=dict(
            text="Risk Heatmap — Category × Severity",
            font=dict(size=16, color="#e2e8f0"),
            x=0.5,
        ),
        xaxis=dict(
            title="Risk Level",
            title_font=dict(color="#94a3b8"),
            tickfont=dict(color="#94a3b8"),
            side="bottom",
        ),
        yaxis=dict(
            title="Category",
            title_font=dict(color="#94a3b8"),
            tickfont=dict(color="#94a3b8"),
        ),
        font=dict(color="#e2e8f0"),
    )
    return fig


# ---------------------------------------------------------------------------
# Chart 5 — Flag frequency bar
# ---------------------------------------------------------------------------

def build_flag_bar(scores: dict) -> go.Figure:
    """Render a horizontal bar chart of the top 8 most frequent risk flags."""
    if not scores:
        return _empty_figure("Flag data unavailable")

    flag_summary  = scores.get("flag_summary", {})
    flag_counts   = flag_summary.get("flag_counts", {})
    critical_flags: list[str] = flag_summary.get("critical_flags", [])

    if not flag_counts:
        return _empty_figure("No risk flags detected — good sign!")

    # Sort descending, take top 8
    sorted_flags = sorted(flag_counts.items(), key=lambda x: x[1], reverse=True)[:8]
    names  = [f.replace("_", " ").replace("-", " ").title() for f, _ in sorted_flags]
    values = [v for _, v in sorted_flags]
    raw_names = [f for f, _ in sorted_flags]
    colors = [
        RISK_COLORS["critical"] if raw in critical_flags else RISK_COLORS["high"]
        for raw in raw_names
    ]

    fig = go.Figure(
        go.Bar(
            x=values,
            y=names,
            orientation="h",
            marker_color=colors,
            text=[str(v) for v in values],
            textposition="inside",
            insidetextanchor="middle",
            textfont=dict(color="white", size=13),
            hovertemplate="<b>%{y}</b><br>Occurrences: %{x}<extra></extra>",
        )
    )

    fig.update_layout(
        **TRANSPARENT_BG,
        height=300,
        margin=dict(t=50, b=40, l=160, r=20),
        title=dict(
            text="Most Common Risk Flags",
            font=dict(size=16, color="#e2e8f0"),
            x=0.5,
        ),
        xaxis=dict(
            title="Occurrences",
            title_font=dict(color="#94a3b8"),
            tickfont=dict(color="#94a3b8"),
            gridcolor="rgba(255,255,255,0.08)",
        ),
        yaxis=dict(
            tickfont=dict(color="#94a3b8"),
            autorange="reversed",  # largest at top
        ),
        font=dict(color="#e2e8f0"),
    )
    return fig


# ---------------------------------------------------------------------------
# Chart 6 — Percentile comparison bar
# ---------------------------------------------------------------------------

def build_percentile_bar(scores: dict) -> go.Figure:
    """Render a horizontal bar comparing this policy against baseline apps."""
    if not scores:
        return _empty_figure("Percentile data unavailable")

    overall    = scores.get("overall_score", 50)
    grade_color = scores.get("grade_color", "#94a3b8")

    # Combine baselines + current policy
    all_apps: dict[str, int] = dict(BASELINE_SCORES)
    all_apps["This App"] = overall

    # Sort ascending (best/lowest score first)
    sorted_apps = sorted(all_apps.items(), key=lambda x: x[1])
    names  = [name for name, _ in sorted_apps]
    values = [val  for _, val  in sorted_apps]
    colors = [
        grade_color if name == "This App" else "#475569"
        for name in names
    ]
    fig = go.Figure(
        go.Bar(
            x=values,
            y=names,
            orientation="h",
            marker_color=colors,
            text=[str(v) for v in values],
            textposition="auto",
            textfont=dict(size=12),
            hovertemplate="<b>%{y}</b><br>Risk Score: %{x}<extra></extra>",
        )
    )

    # Vertical annotation line at the current score
    fig.add_vline(
        x=overall,
        line_dash="dash",
        line_color=grade_color,
        line_width=2,
        annotation_text=f"This App ({overall})",
        annotation_position="top right",
        annotation_font=dict(color=grade_color, size=12),
    )

    fig.update_layout(
        **TRANSPARENT_BG,
        height=400,
        margin=dict(t=60, b=50, l=110, r=60),
        title=dict(
            text="How This Policy Compares",
            font=dict(size=16, color="#e2e8f0"),
            x=0.5,
        ),
        xaxis=dict(
            range=[0, 100],
            title="Risk Score (lower is better)",
            title_font=dict(color="#94a3b8"),
            tickfont=dict(color="#94a3b8"),
            gridcolor="rgba(255,255,255,0.08)",
        ),
        yaxis=dict(
            tickfont=dict(color="#94a3b8"),
        ),
        font=dict(color="#e2e8f0"),
    )
    return fig


# ---------------------------------------------------------------------------
# Public convenience wrapper
# ---------------------------------------------------------------------------

def get_all_figures(
    scores: dict,
    analysis: list[dict],
    clauses: list[dict],
) -> dict[str, go.Figure]:
    """
    Build all six visualisation figures and return them keyed by name.

    Each individual chart is wrapped in try/except so one failure never
    prevents the others from rendering.
    """
    builders: dict[str, Any] = {
        "gauge":      lambda: build_risk_gauge(scores),
        "radar":      lambda: build_category_radar(scores),
        "breakdown":  lambda: build_clause_breakdown(scores),
        "heatmap":    lambda: build_risk_heatmap(analysis, clauses),
        "flags":      lambda: build_flag_bar(scores),
        "percentile": lambda: build_percentile_bar(scores),
    }

    figures: dict[str, go.Figure] = {}
    for name, builder in builders.items():
        try:
            figures[name] = builder()
        except Exception as exc:  # noqa: BLE001
            logger.exception("get_all_figures: failed to build '%s' — %s", name, exc)
            figures[name] = _empty_figure(f"Chart '{name}' could not be rendered.")

    return figures


# ---------------------------------------------------------------------------
# Standalone CLI — visual smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import random
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
    random.seed(7)

    CATEGORIES_ALL = [
        "data_collection", "data_sharing", "data_retention",
        "advertising", "tracking", "third_party",
        "children", "user_rights", "security", "legal_basis",
    ]
    RISK_LEVELS_ALL = ["low", "medium", "high", "critical"]
    ALL_FLAGS = [
        "sells_location", "indefinite_retention", "children_data",
        "third_party_sharing", "opt_out_only", "data_broker", "cross_app_tracking",
    ]

    # --- Mock clauses (20) ---
    mock_clauses: list[dict] = []
    mock_analysis: list[dict] = []
    flag_counts: dict[str, int] = {}
    risk_tally: dict[str, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}

    for i in range(1, 21):
        cid = f"c{i:03d}"
        cat = random.choice(CATEGORIES_ALL)
        rl  = random.choices(RISK_LEVELS_ALL, weights=[3, 4, 5, 3])[0]
        rs  = {"low": random.randint(1, 3), "medium": random.randint(3, 6),
               "high": random.randint(5, 8), "critical": random.randint(7, 10)}[rl]
        flags = random.sample(ALL_FLAGS, k=random.randint(0, 3))
        for f in flags:
            flag_counts[f] = flag_counts.get(f, 0) + 1
        risk_tally[rl] += 1

        mock_clauses.append({
            "id": cid,
            "text": f"We {random.choice(['collect','share','retain','sell'])} your data for {cat.replace('_',' ')} purposes.",
            "category": cat,
            "subcategory": cat,
            "actors": ["the company"],
        })
        mock_analysis.append({
            "id": cid,
            "risk_level": rl,
            "risk_score": rs,
            "plain_english": f"This clause carries {rl} risk regarding {cat}.",
            "why_scary": f"Could expose your {cat} data." if rl in ("high","critical") else None,
            "user_action": "Review your privacy settings." if rl != "low" else None,
            "flags": flags,
            "gdpr_relevant": random.choice([True, False]),
            "ccpa_relevant": random.choice([True, False]),
        })

    critical_flag_set = {
        f for item in mock_analysis
        if item["risk_level"] == "critical"
        for f in item["flags"]
    }

    # --- Mock scores dict ---
    mock_scores: dict = {
        "overall_score": 67,
        "grade": "D",
        "grade_color": "#f97316",
        "verdict": "High Risk",
        "category_scores": {
            "data_collection": 6.0,
            "data_sharing":    9.0,
            "data_retention":  7.8,
            "advertising":     8.4,
            "tracking":        7.2,
            "third_party":     8.5,
            "children":        0.0,
            "user_rights":     2.1,
            "security":        4.3,
            "legal_basis":     3.0,
        },
        "percentile": {
            "percentile": 65,
            "apps_with_better_privacy": ["Signal", "ProtonMail", "DuckDuckGo", "Apple"],
            "apps_with_worse_privacy": ["TikTok", "Facebook", "Instagram"],
            "closest_app": "Google",
            "closest_score": 71,
        },
        "counts": {
            "total":    20,
            "critical": risk_tally["critical"],
            "high":     risk_tally["high"],
            "medium":   risk_tally["medium"],
            "low":      risk_tally["low"],
        },
        "flag_summary": {
            "all_flags":      sorted(flag_counts.keys()),
            "flag_counts":    flag_counts,
            "most_common":    max(flag_counts, key=flag_counts.get) if flag_counts else None,
            "critical_flags": sorted(critical_flag_set),
        },
        "gdpr_relevant_count": 11,
        "ccpa_relevant_count":  8,
    }

    figs = get_all_figures(mock_scores, mock_analysis, mock_clauses)

    for name, fig in figs.items():
        try:
            fig.show()
            print(f"✓ {name}")
        except Exception as exc:
            print(f"✗ {name}: {exc}")
