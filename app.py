import streamlit as st
import pandas as pd
import json
from pathlib import Path
import time
from logging_config import setup_logging

setup_logging()

from extractor import get_policy_text
from analyzer import run_full_analysis
from scorer import score_policy
from visualizer import get_all_figures

try:
    from streamlit.runtime.scriptrunner import RerunException as _RerunException
except ImportError:
    from streamlit.script_runner import RerunException as _RerunException

def load_demo_file(name: str) -> dict:
    base = Path(__file__).resolve().parent / "demos"
    path = base / f"{name}.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


DEMOS = {
    "TikTok": load_demo_file("tiktok"),
    "Google": load_demo_file("google"),
    "WhatsApp": load_demo_file("whatsapp"),
    "Signal": load_demo_file("signal"),
    "Facebook": load_demo_file("facebook"),
    "Instagram": load_demo_file("instagram"),
}

# ── PAGE CONFIG (must be first Streamlit call) ─────────────────────────────────
st.set_page_config(
    page_title="Privacy Policy Translator",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── CSS ────────────────────────────────────────────────────────────────────────
st.markdown("""
<style>
/* Risk badges */
.badge-critical,.badge-high,.badge-medium,.badge-low {
    display:inline-block;padding:2px 10px;border-radius:999px;
    font-size:0.72rem;font-weight:700;color:#fff;letter-spacing:.03em;
    text-transform:uppercase;
}
.badge-critical{background:#ef4444;}
.badge-high{background:#f97316;}
.badge-medium{background:#eab308;color:#1a1a1a;}
.badge-low{background:#22c55e;}

/* Cards */
.red-card {
    border-left:4px solid #ef4444;
    background:rgba(239,68,68,0.07);
    padding:14px 16px;border-radius:8px;margin-bottom:10px;
}
.green-card {
    border-left:4px solid #22c55e;
    background:rgba(34,197,94,0.07);
    padding:14px 16px;border-radius:8px;margin-bottom:10px;
}
.metric-card {
    text-align:center;padding:18px 12px;border-radius:10px;
    border:1px solid rgba(255,255,255,0.1);
    background:rgba(255,255,255,0.03);
}
.metric-card .metric-value{font-size:2.2rem;font-weight:800;line-height:1.1;}
.metric-card .metric-label{font-size:0.8rem;color:#94a3b8;margin-top:4px;}

/* Subtle section divider */
hr.section-div{border:none;border-top:1px solid rgba(255,255,255,0.08);margin:12px 0;}
</style>
""", unsafe_allow_html=True)

_RISK_BADGE = {
    "critical": "badge-critical",
    "high":     "badge-high",
    "medium":   "badge-medium",
    "low":      "badge-low",
}

# ── SESSION STATE ──────────────────────────────────────────────────────────────
_defaults = {
    "result": None, "scores": None,
    "extraction": None, "last_input": "", "quick_input": "", "error": None,
}
for _k, _v in _defaults.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v

# ── SIDEBAR ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("## 🔍 Privacy Policy Translator")
    st.markdown("<span style='color:#94a3b8;font-size:0.85rem'>The 47-page doc nobody reads. We read it.</span>", unsafe_allow_html=True)
    st.markdown("<hr class='section-div'>", unsafe_allow_html=True)

    # Input
    user_input = st.text_area(
        "Enter a URL or paste the privacy policy text directly",
        height=120,
        placeholder="https://example.com  —or—  paste policy text here...",
        key="input_area",
    )
    analyze_clicked = st.button("🔍 Analyze", type="primary", use_container_width=True)

    # Instant demos
    st.caption("Instant demos:")
    _ex_col1, _ex_col2 = st.columns(2)
    def _load_demo(label: str) -> None:
        demo = DEMOS[label]
        st.session_state["result"] = demo["result"]
        st.session_state["extraction"] = demo["extraction"]
        st.session_state["scores"] = score_policy(
            demo["result"]["analysis"],
            demo["result"]["clauses"],
            demo["result"].get("summary", {}),
        )
        st.session_state["last_input"] = demo["extraction"].get("url", label)
        st.session_state["error"] = None

    for _i, _label in enumerate(list(DEMOS.keys())):
        _col = _ex_col1 if _i % 2 == 0 else _ex_col2
        with _col:
            if st.button(_label, use_container_width=True, key=f"demo_{_label}"):
                _load_demo(_label)
                st.rerun()

    st.markdown("<hr class='section-div'>", unsafe_allow_html=True)

    # Settings
    with st.expander("⚙️ Settings"):
        show_raw_clauses = st.toggle("Show raw clause JSON", value=False, key="show_raw")
        risk_threshold   = st.selectbox(
            "Minimum risk level to display",
            ["Show all", "Medium+", "High+", "Critical only"],
            key="risk_thresh",
        )
        max_clauses_display = st.slider(
            "Max clauses to display", min_value=10, max_value=100,
            value=50, step=5, key="max_clauses",
        )

    # How it works
    with st.expander("ℹ️ How It Works"):
        st.markdown("""
1. **Extract** — We fetch the privacy policy from the URL (or use your pasted text)
2. **Analyze** — AI analyzes the policy using an optimized LLM pipeline
3. **Score** — Each clause is graded on a 0–100 risk scale
4. **Visualize** — Results are displayed as an interactive dashboard
        """)

# ── ANALYSIS PIPELINE ─────────────────────────────────────────────────────────
# Resolve input: quick_input overrides text_area
_quick = st.session_state.get("quick_input", "").strip()
st.session_state["quick_input"] = ""
_active_input = _quick or user_input.strip()

if analyze_clicked or _quick:
    if not _active_input:
        st.sidebar.error("Please enter a URL or paste policy text.")
    elif (
        _active_input == st.session_state.get("last_input")
        and st.session_state.get("result") is not None
    ):
        pass  # Same input, results cached — skip re-analysis
    else:
        _progress = st.sidebar.progress(0, text="Starting...")
        try:
            # Step 1 — Extract
            _progress.progress(10, text="🔍 Extracting policy...")
            _extraction = get_policy_text(_active_input)
            if not _extraction["success"]:
                st.session_state["error"] = _extraction["error"]
                _progress.empty()
                st.rerun()

            # Step 2 — Analyze
            _progress.progress(35, text="🤖 Analyzing clauses...")
            with st.spinner("Analyzing policy..."):
                _result = run_full_analysis(_extraction["text"])
            if not _result["success"]:
                st.session_state["error"] = _result["error"]
                _progress.empty()
                st.rerun()

            # Step 3 — Score
            _progress.progress(75, text="📊 Scoring risk levels...")
            _scores = score_policy(_result["analysis"], _result["clauses"], _result["summary"])

            _progress.progress(100, text="✅ Done!")
            time.sleep(0.3)
            _progress.empty()

            # Persist
            st.session_state["extraction"] = _extraction
            st.session_state["result"]     = _result
            st.session_state["scores"]     = _scores
            st.session_state["last_input"] = _active_input
            st.session_state["error"]      = None
            st.rerun()

        except _RerunException:
            raise
        except Exception as _exc:
            _progress.empty()
            st.session_state["error"] = f"Unexpected error: {_exc}"
            st.rerun()


# ── ERROR DISPLAY ──────────────────────────────────────────────────────────────
if st.session_state.get("error"):
    st.error(f"⚠️ {st.session_state['error']}")
    st.info("💡 Tip: If the URL failed, try pasting the policy text directly into the input box.")
    st.session_state["error"] = None
    st.stop()

# ── LANDING HERO (no results yet) ─────────────────────────────────────────────
if st.session_state.get("result") is None:
    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown(
        "<h1 style='text-align:center;font-size:2.8rem;'>🔍 Privacy Policy Translator</h1>",
        unsafe_allow_html=True,
    )
    st.markdown(
        "<p style='text-align:center;color:#94a3b8;font-size:1.15rem;'>"
        "The 47-page doc nobody reads. We read it, grade it, and tell you what to worry about."
        "</p>",
        unsafe_allow_html=True,
    )
    st.markdown("<br>", unsafe_allow_html=True)
    _c1, _c2, _c3 = st.columns(3)
    with _c1:
        st.markdown("""<div class='metric-card'>
            <div style='font-size:2rem;'>📄</div>
            <div style='font-weight:700;margin-top:8px;'>Extract</div>
            <div style='color:#94a3b8;font-size:0.85rem;margin-top:4px;'>Paste a URL or the full policy text — we handle both</div>
        </div>""", unsafe_allow_html=True)
    with _c2:
        st.markdown("""<div class='metric-card'>
            <div style='font-size:2rem;'>🤖</div>
            <div style='font-weight:700;margin-top:8px;'>Analyze</div>
            <div style='color:#94a3b8;font-size:0.85rem;margin-top:4px;'>AI analyzes clauses and flags risky data practices</div>
        </div>""", unsafe_allow_html=True)
    with _c3:
        st.markdown("""<div class='metric-card'>
            <div style='font-size:2rem;'>📊</div>
            <div style='font-weight:700;margin-top:8px;'>Understand</div>
            <div style='color:#94a3b8;font-size:0.85rem;margin-top:4px;'>Get a grade, risk dashboard, and plain-English clause breakdown</div>
        </div>""", unsafe_allow_html=True)
    st.markdown("<br>", unsafe_allow_html=True)
    st.info("👈 Enter a URL or paste a privacy policy in the sidebar to get started — or load an instant demo.")
    st.stop()

# ── RESULTS AREA ───────────────────────────────────────────────────────────────
_extraction = st.session_state.get("extraction") or {}
result = st.session_state.get("result")
scores = st.session_state.get("scores")

if not result or not scores:
    st.warning("No analysis available")
    st.stop()

analysis = result.get("analysis", [])
clauses = result.get("clauses", [])
figs = get_all_figures(scores, analysis, clauses)

_result = result
_scores = scores
_analysis = analysis
_clauses = clauses
_figures = figs

# Source info bar
st.caption(
    f"📄 Source: {_extraction.get('url') or 'Pasted text'}"
    f" · {_extraction.get('word_count', 0):,} words"
    f" · Found via **{_extraction.get('source', 'unknown')}**"
    + (f" · ⚠️ {_extraction['warning']}" if _extraction.get("warning") else "")
)

tab1, tab2, tab3 = st.tabs(["📊 Dashboard", "🔍 Clause Explorer", "📋 Summary"])

# ═══════════════════════════════════════════════════════════════════════════════
# TAB 1 — DASHBOARD
# ═══════════════════════════════════════════════════════════════════════════════
with tab1:
    # Row 1 — gauge + 3 metric cards
    _g, _m1, _m2, _m3 = st.columns([1.5, 1, 1, 1])
    with _g:
        st.plotly_chart(
            _figures["gauge"],
            use_container_width=True,
            config={"staticPlot": True, "displayModeBar": False},
        )
    with _m1:
        _grade = _scores["grade"]
        _gc    = _scores["grade_color"]
        st.markdown(f"""<div class='metric-card'>
            <div class='metric-value' style='color:{_gc};'>{_grade}</div>
            <div class='metric-label'>Privacy Grade</div>
        </div>""", unsafe_allow_html=True)
    with _m2:
        _red_count = _scores["counts"]["critical"] + _scores["counts"]["high"]
        st.markdown(f"""<div class='metric-card'>
            <div class='metric-value' style='color:#ef4444;'>{_red_count}</div>
            <div class='metric-label'>Red Flags</div>
        </div>""", unsafe_allow_html=True)
    with _m3:
        _total = _scores["counts"]["total"]
        st.markdown(f"""<div class='metric-card'>
            <div class='metric-value'>{_total}</div>
            <div class='metric-label'>Clauses Analyzed</div>
        </div>""", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    # Row 2 — radar + breakdown/flags
    _r1, _r2 = st.columns(2)
    with _r1:
        st.plotly_chart(
            _figures["radar"],
            use_container_width=True,
            config={"staticPlot": True, "displayModeBar": False},
        )
    with _r2:
        st.plotly_chart(
            _figures["breakdown"],
            use_container_width=True,
            config={"staticPlot": True, "displayModeBar": False},
        )
        st.plotly_chart(
            _figures["flags"],
            use_container_width=True,
            config={"staticPlot": True, "displayModeBar": False},
        )

    # Row 3 — Top concerns
    st.markdown("---")
    st.subheader("🚨 Top Concerns")
    for _rf in _scores.get("red_flags", [])[:3]:
        _rl   = _rf.get("risk_level","medium")
        _cat  = _rf.get("category","").replace("_"," ").title()
        _badge = _RISK_BADGE.get(_rl,"badge-medium")
        st.markdown(f"""<div class='red-card'>
            <span class='{_badge}'>{_rl.upper()}</span>&nbsp;
            <span class='badge-medium' style='background:rgba(255,255,255,0.1);color:#e2e8f0;'>{_cat}</span>
            <p style='margin:8px 0 0;font-weight:600;'>{_rf.get('plain_english','')}</p>
        </div>""", unsafe_allow_html=True)
        if _rf.get("why_scary"):
            st.warning(_rf["why_scary"])
        if _rf.get("user_action"):
            st.info(f"💡 {_rf['user_action']}")
        with st.expander("See original clause text"):
            st.write(_rf.get("text",""))

    # Row 4 — percentile + heatmap
    st.markdown("---")
    _p1, _p2 = st.columns(2)
    with _p1:
        st.plotly_chart(
            _figures["percentile"],
            use_container_width=True,
            config={"staticPlot": True, "displayModeBar": False},
        )
    with _p2:
        st.plotly_chart(
            _figures["heatmap"],
            use_container_width=True,
            config={"staticPlot": True, "displayModeBar": False},
        )

    # Green flags
    if _scores.get("green_flags"):
        st.markdown("---")
        st.subheader("✅ What They Got Right")
        for _gf in _scores["green_flags"]:
            st.markdown(f"""<div class='green-card'>
                <span class='badge-low'>LOW RISK</span>&nbsp;
                <span style='font-size:0.8rem;color:#94a3b8;'>{_gf.get('category','').replace('_',' ').title()}</span>
                <p style='margin:8px 0 0;'>{_gf.get('plain_english','')}</p>
            </div>""", unsafe_allow_html=True)

# ═══════════════════════════════════════════════════════════════════════════════
# TAB 2 — CLAUSE EXPLORER
# ═══════════════════════════════════════════════════════════════════════════════
with tab2:
    # Build merged DataFrame
    _analysis_map = {item["id"]: item for item in _analysis if "id" in item}
    _rows = []
    for _cl in _clauses:
        if not _cl.get("id"):
            continue
        _an = _analysis_map.get(_cl["id"], {})
        _rows.append({
            "id":           _cl.get("id",""),
            "category":     _cl.get("category","").replace("_"," ").title(),
            "risk_level":   _an.get("risk_level",""),
            "plain_english":_an.get("plain_english",""),
            "why_scary":    _an.get("why_scary","") or "",
            "flags":        ", ".join(_an.get("flags") or []),
            "text":         _cl.get("text",""),
        })
    _df_full = pd.DataFrame(_rows)

    if _df_full.empty:
        st.info("No clauses to display.")
        st.stop()
    else:
        # Filters
        _f1, _f2, _f3 = st.columns(3)
        with _f1:
            _all_levels = ["critical","high","medium","low"]
            _sel_levels = st.multiselect("Risk levels", _all_levels, default=_all_levels, key="ce_levels")
        with _f2:
            _all_cats = sorted(_df_full["category"].unique().tolist())
            _sel_cats = st.multiselect("Categories", _all_cats, default=_all_cats, key="ce_cats")
        with _f3:
            st.markdown("<div style='padding-top:28px;color:#94a3b8;font-size:0.85rem;'>Sidebar → Settings to adjust max rows & threshold</div>", unsafe_allow_html=True)

        # Apply risk_threshold from sidebar
        _thresh_map = {"Show all":[],"Medium+":["medium","high","critical"],"High+":["high","critical"],"Critical only":["critical"]}
        _thresh_levels = _thresh_map.get(risk_threshold, [])
        _effective_levels = _thresh_levels if _thresh_levels else _sel_levels

        _df_filtered = _df_full[
            (_df_full["risk_level"].isin(_effective_levels)) &
            (_df_full["category"].isin(_sel_cats))
        ].head(max_clauses_display)

        def _highlight_risk(row):
            _bg = {
                "critical": "background-color:rgba(239,68,68,0.15)",
                "high":     "background-color:rgba(249,115,22,0.15)",
                "medium":   "background-color:rgba(234,179,8,0.15)",
                "low":      "background-color:rgba(34,197,94,0.1)",
            }
            return [_bg.get(row["risk_level"], "")] * len(row)

        _display_cols = ["category","risk_level","plain_english","why_scary","flags"]
        if _df_filtered.empty:
            st.info("No clauses match the current filters.")
        else:
            _styled = (
                _df_filtered[_display_cols]
                .style.apply(_highlight_risk, axis=1)
            )
            st.dataframe(_styled, use_container_width=True, height=400)
            st.markdown(f"Showing **{len(_df_filtered)}** of **{len(_df_full)}** clauses")

        # Download
        _csv = _df_full.to_csv(index=False).encode("utf-8")
        st.download_button(
            "⬇️ Download full clause analysis as CSV",
            data=_csv, file_name="privacy_policy_analysis.csv",
            mime="text/csv", use_container_width=True,
        )

        # Raw JSON preview
        if show_raw_clauses:
            st.markdown("**Raw clause JSON (first 5):**")
            st.json(_clauses[:5])

# ═══════════════════════════════════════════════════════════════════════════════
# TAB 3 — SUMMARY
# ═══════════════════════════════════════════════════════════════════════════════
with tab3:
    result = st.session_state.get("result")

    if not result or not result.get("summary"):
        st.error("Summary unavailable")
        st.stop()

    summary = result["summary"]
    _summary = summary

    # TL;DR
    st.markdown(f"### 💬 {_summary.get('tldr','No summary available.')}")
    st.markdown("---")

    # What they collect / who they share with
    _sc1, _sc2 = st.columns(2)
    with _sc1:
        st.markdown("**📦 What They Collect**")
        for _item in _summary.get("what_they_collect", []):
            st.markdown(f"- {_item}")
    with _sc2:
        st.markdown("**🤝 Who They Share With**")
        for _item in _summary.get("who_they_share_with", []):
            st.markdown(f"- {_item}")

    st.markdown("---")

    # Retention
    _ret = _summary.get("retention", {})
    if _ret:
        st.info(
            f"🕐 **Data Retention**\n\n"
            f"{_ret.get('summary','Unknown')}\n\n"
            f"**Max period:** {_ret.get('max_period','Unknown')}  \n"
            f"**After deletion:** {_ret.get('after_deletion','Unknown')}"
        )

    # Your rights
    _rights = _summary.get("your_rights", [])
    if _rights:
        st.success("✅ **Your Rights**\n\n" + "\n".join(f"- {r}" for r in _rights))

    # Unnecessary permissions
    _unnecessary = _summary.get("unnecessary_permissions", [])
    if _unnecessary:
        st.warning("⚠️ **Unnecessary Permissions**\n\n" + "\n".join(f"- {u}" for u in _unnecessary))

    st.markdown("---")

    # Top concerns
    _concerns = _summary.get("top_concerns", [])
    if _concerns:
        st.markdown("**🚩 Top Concerns**")
        for _concern in _concerns:
            _sev   = _concern.get("severity","high")
            _badge = _RISK_BADGE.get(_sev,"badge-high")
            with st.expander(f"{_concern.get('title','')}"):
                st.markdown(f"<span class='{_badge}'>{_sev.upper()}</span>", unsafe_allow_html=True)
                st.write(_concern.get("description",""))

    # One good thing
    _good = _summary.get("one_good_thing")
    if _good:
        st.markdown("---")
        st.markdown(f"**✨ One Positive**")
        st.markdown(f"> {_good}")

    st.markdown("---")

    # GDPR / CCPA metric cards
    _gc1, _gc2 = st.columns(2)
    with _gc1:
        st.markdown(f"""<div class='metric-card'>
            <div class='metric-value' style='color:#60a5fa;'>{_scores.get('gdpr_relevant_count',0)}</div>
            <div class='metric-label'>GDPR-Relevant Clauses</div>
        </div>""", unsafe_allow_html=True)
    with _gc2:
        st.markdown(f"""<div class='metric-card'>
            <div class='metric-value' style='color:#a78bfa;'>{_scores.get('ccpa_relevant_count',0)}</div>
            <div class='metric-label'>CCPA-Relevant Clauses</div>
        </div>""", unsafe_allow_html=True)

    # Share section
    st.markdown("---")
    st.markdown("**📤 Share Your Results**")
    _share_text = f"""Privacy Policy Analysis
App: {_extraction.get('url') or 'Unknown'}
Score: {_scores.get('overall_score')}/100 ({_scores.get('grade')}) — {_scores.get('verdict')}
TL;DR: {_summary.get('tldr','')}
Analyzed with Privacy Policy Translator"""
    st.code(_share_text)
    st.caption("Copy the above to share your results")
