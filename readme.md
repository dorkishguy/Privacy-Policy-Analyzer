# Privacy Policy Analyzer (`readme.md`)

Turn unreadable privacy policies into a plain‑English risk dashboard.

This app extracts a privacy policy (from a URL or pasted text), detects concrete “clauses” (what the policy *does*), analyzes each clause with an LLM, scores risk deterministically, and renders an interactive Streamlit dashboard with charts, red flags, and a summary.

## Project overview

### What it does
- **Reads** long privacy policies so humans don’t have to.
- **Breaks** the policy into actionable clauses (collection, sharing, retention, rights, security, tracking).
- **Explains** each clause in plain English and identifies risk level + flags.
- **Scores** the policy (0–100) and produces category breakdowns.
- **Visualizes** everything in a dashboard.

### The problem it solves
Privacy policies are:
- long, legalistic, and hard to compare
- full of “we may…” language that hides real risk
- not structured for users to act on

This analyzer converts policy text into a consistent, reviewable structure and a clear risk verdict.

### Target users
- **Consumers** deciding whether to install or keep an app/service
- **Product teams** sanity-checking their own policy language
- **Security/privacy reviewers** triaging risk quickly
- **Founders/investors** who need a fast read on compliance posture and data practices

## Features (detailed)

### 1) Privacy policy extraction (URL or pasted text)
**What you get:** a normalized policy text blob + metadata (source, counts, warnings).  
**How it works internally:** `extractor.get_policy_text(...)` detects URL vs direct text, fetches/cleans, and returns a structured dict.  
**Why it matters:** everything downstream depends on having a clean policy text input; this stage isolates “web mess” from the LLM stages.

### 2) Clause detection (LLM-based extraction)
**What you get:** a list of concise, one-sentence clauses with stable IDs (`c001`, `c002`, …).  
**How it works internally:**
- The policy is chunked with overlap (`analyzer.chunk_text`) to preserve context.
- Each chunk is sent to the clause extraction prompt (`prompts.CLAUSE_EXTRACTION_PROMPT`).
- Outputs are parsed robustly and deduplicated; IDs are reassigned sequentially.
**Why it matters:** clause extraction creates a *structured checklist* of what the policy actually says.

### 3) Risk scoring per clause (LLM-based analysis)
**What you get:** for every clause:
- `risk_level` (low/medium/high/critical)
- `risk_score` (0–100)
- `plain_english` explanation
- `flags` (e.g., `third_party_sharing`, `indefinite_retention`)
**How it works internally:**
- Clauses are batched in groups of 3 (`BATCH_SIZE = 3`) to reduce drift and keep responses short.
- The model output is normalized and repaired to ensure one output per input clause even if the model fails to align IDs.
**Why it matters:** users don’t need “policy summaries”; they need *clause-level* impacts and risk signals.

### 4) Category analysis (deterministic post-processing)
**What you get:** categories that drive chart segments and distributions:
- `data_collection`, `data_sharing`, `data_retention`, `user_rights`, `security`, `tracking`, `other`
**How it works internally:**
- After risk analysis, categories are assigned in code via keyword classification (`analyzer.classify_clause`).
- The LLM is intentionally *not* forced to output categories to preserve explanation quality and keep the prompt simple.
**Why it matters:** category dashboards must be stable and debuggable; deterministic classification prevents “everything becomes data_collection” failure modes.

### 5) Deterministic policy scoring (no LLM)
**What you get:** a stable scoring object used by charts and UI:
- overall score, grade, verdict
- counts by risk level
- category scores (0–10, weighted)
- red/green flags
- percentile context vs baselines
**How it works internally:** `scorer.score_policy(...)` aggregates the clause analysis and computes consistent metrics from numeric outputs.  
**Why it matters:** the UI should not fluctuate unpredictably; scoring is reproducible and testable.

### 6) Interactive dashboard (Streamlit + Plotly)
**What you get:**
- gauge (overall risk)
- category radar chart
- risk breakdown chart
- flags charts
- percentile context + heatmap
- clause explorer table + download CSV
**How it works internally:** `visualizer.get_all_figures(scores, analysis, clauses)` builds Plotly figures from the current state; `app.py` renders them with static Plotly config to avoid interaction drift.  
**Why it matters:** makes the analysis legible, comparable, and quick to present.

### 7) Instant demo mode (precomputed JSON)
**What you get:** one-click demos that always work without keys or model access.  
**How it works internally:**
- demo files live under `demos/*.json`
- each demo includes `extraction` + `result` (with clauses/analysis/summary)
- the UI loads `result` and recomputes `scores` locally
**Why it matters:** reliable presentations, testing, and onboarding—without depending on live LLM calls.

### 8) Multi-model support with fallback (OpenRouter primary, Ollama fallback)
**What you get:** resilience across environments:
- OpenRouter for hosted models and key rotation
- Ollama for local/offline fallback
**How it works internally:**
- `analyzer.call_llm` tries OpenRouter first (`OPENROUTER_API_KEYS`), rotating across keys
- on failure, it falls back to `ollama.chat(...)` with retries
**Why it matters:** keeps the system usable when rate-limited, offline, or during provider incidents.

### 9) Robust structured output (malformed JSON handling)
**What you get:** fewer hard failures even when models output imperfect JSON.  
**How it works internally:** `analyzer.parse_json_response` attempts:
- parse full response
- extract and parse the first valid `{...}` or `[...]`
- salvage multiple JSON objects using `json.JSONDecoder().raw_decode`
**Why it matters:** LLMs are probabilistic; production UI should degrade gracefully.

## Architecture overview (non-dev friendly)

1) You paste a policy (or a URL).  
2) The system finds the important privacy statements (“clauses”).  
3) An AI model rates each clause for risk and explains it in plain English.  
4) The app computes a final score and draws charts.  
5) You review red flags, category breakdown, and a summary.

## Setup

### Prerequisites
- Python 3.10+ (recommended)
- `pip`

### Install dependencies
```bash
pip install -r requirements.txt
```

### Environment variables (`.env`)
Create a `.env` file (do not commit it) with:

```bash
# Comma-separated keys are supported for rotation
OPENROUTER_API_KEYS=key_1,key_2
```

If `OPENROUTER_API_KEYS` is not set or fails, the app falls back to Ollama.

### Optional: Ollama setup (fallback / offline mode)
1) Install Ollama
2) Start the server:
```bash
ollama serve
```
3) Pull the configured local model (see `prompts.py` `MODEL`):
```bash
ollama pull <MODEL_NAME>
```

## Run the app
```bash
streamlit run app.py
```

## Usage guide

### Live analysis
1) Open the app in your browser.
2) In the sidebar, paste a privacy policy URL *or* the policy text.
3) Click **Analyze**.
4) Review:
   - **Dashboard**: overall score + category radar + breakdown
   - **Clause Explorer**: browse/filter clauses and download CSV
   - **Summary**: quick read + retention + rights + top concerns

### Interpreting results
- **Overall score (0–100):** higher is worse.
- **Grade (A–F):** derived from score thresholds.
- **Red flags:** the most dangerous clauses (high/critical) plus flagged practices.
- **Category radar:** which privacy dimensions are driving risk (sharing, tracking, retention, etc.).

### Demo mode
1) In the sidebar, click an **Instant demo** (e.g., TikTok, Google).
2) The UI loads a precomputed analysis and recomputes scoring and charts locally.
3) Use demos for:
   - presentations
   - UI testing
   - development without keys

## Demo mode: how it differs from live analysis

Demo mode uses `demos/*.json`:
- **No extraction** from the web
- **No LLM calls**
- Always deterministic and fast

Live mode:
- fetches/extracts policy text
- runs the full LLM pipeline
- may be affected by rate limits and model variance

## Limitations (honest)

- **Model inaccuracies:** LLMs can misunderstand legal language or miss nuance.
- **Policy structure variability:** messy pages, layered “privacy notices,” or dynamic content can reduce extraction quality.
- **Rate limits / provider failures:** OpenRouter may return 429; the app rotates keys but can still fail and fall back.
- **Partial parsing:** robust parsing salvages a lot, but some responses may still fail to parse cleanly.
- **Heuristic classification:** category assignment uses keywords; it’s intentionally simple and may misclassify edge cases.

## Future improvements

- Better clause categorization (hybrid: rules + lightweight classifier)
- Export formats (PDF report, shareable link, JSON export)
- “Compare policies” view (side-by-side category deltas)
- More detailed security posture extraction (encryption, retention, breach handling)
- Continuous monitoring for policy changes (diff + alerting)

