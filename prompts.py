"""
prompts.py
==========
Privacy Policy Translator — Prompt Library

All LLM prompt strings and message-builder helpers.
No external imports.  No API calls.  Pure data + functions.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Model / generation constants
# ---------------------------------------------------------------------------

MODEL: str = "google/gemma-4-26b-a4b-it:free"
MAX_TOKENS: int = 2048
TEMPERATURE: float = 0.1

# ---------------------------------------------------------------------------
# Taxonomy constants
# ---------------------------------------------------------------------------

RISK_LEVELS: list[str] = ["low", "medium", "high", "critical"]

CATEGORIES: list[str] = [
    "data_collection",
    "data_sharing",
    "data_retention",
    "user_rights",
    "security",
    "tracking",
]

# ---------------------------------------------------------------------------
# Prompt 1 — Clause Extraction
# ---------------------------------------------------------------------------

CLAUSE_EXTRACTION_PROMPT: str = """Extract privacy policy clauses from the text below as JSON.

Return ONLY a JSON array. No explanation. No markdown. Start with [ and end with ].

Each item must have exactly these fields:
{
  "id": "c001",
  "text": "one sentence describing what data practice this clause covers",
  "category": "one of: data_collection | data_sharing | data_retention | user_rights | security | tracking",
  "subcategory": "short label e.g. location data",
  "actors": ["who is doing this e.g. the company, advertisers"]
}

Rules:
- Max 6 items per response
- Each text must be one sentence only
- Skip headings and navigation text
- Ensure coverage across these dimensions: collection, sharing, retention, rights, security, tracking
- Do not label everything as data_collection; use the most specific category that fits each clause
- If no clauses found return []
- IMPORTANT: Your entire response must be valid JSON only. Start with [ and end with ]. Nothing before or after."""

# ---------------------------------------------------------------------------
# Prompt 2 — Risk Analysis
# ---------------------------------------------------------------------------

RISK_ANALYSIS_PROMPT: str = """You are a privacy risk assessor. You will receive a JSON array of extracted privacy policy clauses. For each clause, return a risk analysis object matched by the clause's "id" field.

Return ONLY a JSON array. No explanation. No markdown. Start with [ and end with ].

Output schema for each object (include ONLY these fields):
{
  "id": "c001",
  "risk_level": "low | medium | high | critical",
  "risk_score": 0,
  "plain_english": "one sentence plain language translation of what this clause means for the user",
  "flags": ["array of applicable flags from the list below — can be empty"]
}

Available flags (only include flags that directly apply to the clause):
- sells_location
- indefinite_retention
- children_data
- third_party_sharing
- opt_out_only
- data_broker
- cross_app_tracking

Risk level rubric — apply these consistently:

CRITICAL — any of the following:
  • Sells or auctions personal data to third parties
  • Collects children's data without explicit, verifiable consent
  • Retains data indefinitely even after account deletion is requested
  • Shares data with law enforcement without requiring a warrant
  • Collects biometric data (face, fingerprint, voice print)

HIGH — any of the following:
  • Shares personal data with third parties for advertising purposes
  • Tracks precise location continuously or in background
  • Retains data for 5 or more years
  • Provides no opt-out mechanism for data collection
  • Builds cross-service or cross-device behavioral profiles

MEDIUM — any of the following:
  • Shares data with service providers or contractors (not for advertising)
  • Retains data between 1 and 5 years
  • Opt-out exists but is buried, difficult, or requires contacting support
  • Runs targeted advertising within the platform only (not sold to others)

LOW — all of the following must be true:
  • Data is anonymized or aggregated before any sharing
  • User controls are clearly provided and easy to use
  • Retention period is under 1 year
  • Data is used only for the core function the user signed up for

risk_score: integer 0–100. Map roughly: low → 0–25, medium → 26–50, high → 51–75, critical → 76–100. Calibrate within each band based on severity.

Return a JSON array with EXACTLY the same number of items as the input.
Each input clause MUST have one corresponding output.
Do NOT skip any clause. Do NOT merge clauses. Do NOT return fewer items.
If unsure, still return a best guess.

IMPORTANT: Your entire response must be valid JSON only. Start with [ and end with ]. Nothing before or after."""

# ---------------------------------------------------------------------------
# Prompt 3 — Summary Generation
# ---------------------------------------------------------------------------

SUMMARY_PROMPT: str = """You are a privacy advocate writing for a non-technical audience. You will receive a JSON array of analyzed privacy policy clauses (each with risk_level, plain_english, flags, etc.). Synthesize this into a single summary object.

Output schema:
{
  "tldr": "one punchy sentence under 25 words capturing the single worst thing about this policy",
  "overall_verdict": "Privacy-Friendly | Moderate Risk | High Risk | Danger Zone",
  "what_they_collect": ["list of data types collected, e.g. 'precise location', 'browsing history', 'purchase history'"],
  "who_they_share_with": ["list of third party types, e.g. 'advertising networks', 'data brokers', 'government agencies'"],
  "retention": {
    "summary": "plain english description of how long data is kept",
    "max_period": "the longest retention period mentioned, e.g. '10 years' or 'indefinite' or 'unknown'",
    "after_deletion": "what the policy says happens to data after the user deletes their account"
  },
  "your_rights": ["list of actual user rights stated in the policy, e.g. 'request deletion', 'opt out of sale', 'data portability'"],
  "unnecessary_permissions": ["data types collected that seem excessive relative to the app's core function"],
  "top_concerns": [
    {
      "title": "short descriptive title (5 words max)",
      "description": "one sentence explaining why this is a concern for the user",
      "severity": "high | critical"
    }
  ],
  "one_good_thing": "the single most user-friendly or protective clause, or null if there is nothing positive to say",
  "compared_to_average": "Better than average | Average | Worse than average | Much worse than average"
}

Verdict rubric:
- Privacy-Friendly: mostly low risk, strong user controls, transparent data use
- Moderate Risk: mix of low and medium risks, some concerns but nothing alarming
- High Risk: multiple high-risk clauses, significant data sharing or tracking
- Danger Zone: any critical-risk clause, especially selling data, children's data, or indefinite retention

Tone rules:
- Be direct and specific, not corporate or euphemistic.
- If the policy is bad, say so plainly in the tldr and top_concerns.
- top_concerns should only include high or critical severity items — do not pad with minor issues.
- If fewer than 3 top concerns exist at high/critical level, that is fine — do not invent concerns.

Return only valid JSON — a single top-level object matching the schema above.
No markdown. No explanation. No code fences. No trailing commas.

IMPORTANT: Your entire response must be valid JSON only. Start with { and end with }. Nothing before or after."""

# ---------------------------------------------------------------------------
# Message builder helpers
# ---------------------------------------------------------------------------

def build_clause_extraction_message(chunk: str) -> list[dict]:
    """Return a messages list for the clause extraction call."""
    return [
        {"role": "system", "content": CLAUSE_EXTRACTION_PROMPT},
        {
            "role": "user",
            "content": (
                "Extract all privacy clauses from the following policy text chunk "
                "and return a JSON array as instructed.\n\n"
                "--- POLICY TEXT CHUNK ---\n"
                f"{chunk}\n"
                "--- END OF CHUNK ---"
            ),
        },
    ]


def build_risk_analysis_message(clauses_json: str) -> list[dict]:
    """Return a messages list for the risk analysis call."""
    return [
        {"role": "system", "content": RISK_ANALYSIS_PROMPT},
        {
            "role": "user",
            "content": (
                "Analyze the risk level of each clause in the following JSON array "
                "and return a risk analysis object for every clause.\n\n"
                "--- CLAUSES JSON ---\n"
                f"{clauses_json}\n"
                "--- END OF CLAUSES ---"
            ),
        },
    ]


def build_summary_message(analyzed_clauses_json: str) -> list[dict]:
    """Return a messages list for the policy summary call."""
    return [
        {"role": "system", "content": SUMMARY_PROMPT},
        {
            "role": "user",
            "content": (
                "Generate a comprehensive summary of this privacy policy "
                "based on the following analyzed clauses.\n\n"
                "--- ANALYZED CLAUSES JSON ---\n"
                f"{analyzed_clauses_json}\n"
                "--- END OF ANALYZED CLAUSES ---"
            ),
        },
    ]


# ---------------------------------------------------------------------------
# Standalone CLI — print prompt stats
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    prompts = {
        "CLAUSE_EXTRACTION_PROMPT": CLAUSE_EXTRACTION_PROMPT,
        "RISK_ANALYSIS_PROMPT": RISK_ANALYSIS_PROMPT,
        "SUMMARY_PROMPT": SUMMARY_PROMPT,
    }
    for name, text in prompts.items():
        print(f"{name}: {len(text)} chars")
