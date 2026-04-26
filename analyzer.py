"""
analyzer.py
===========
Privacy Policy Translator — LLM Analysis Pipeline

Public API surface:
    run_full_analysis(policy_text: str) -> dict

The __main__ block additionally imports extractor for CLI convenience.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import time

from dotenv import load_dotenv
import ollama
import requests

from prompts import (
    MAX_TOKENS,
    MODEL,
    TEMPERATURE,
    build_clause_extraction_message,
    build_risk_analysis_message,
    build_summary_message,
)

# ---------------------------------------------------------------------------
# Module setup
# ---------------------------------------------------------------------------

load_dotenv()

logger = logging.getLogger(__name__)

def classify_clause(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"[^a-z0-9\\s]", " ", t)
    t = " ".join(t.split())

    if not t:
        return "other"

    sharing_kw = (
        "share", "shared", "sharing", "disclose", "disclosure", "sell", "sold", "sale",
        "transfer", "third party", "third-party", "partners", "advertiser", "ad network",
        "analytics provider", "service provider",
    )
    retention_kw = (
        "retain", "retention", "store", "storage", "keep", "kept", "for as long as",
        "as long as", "delete", "deletion", "deleted", "erase", "erasure", "archive", "backup",
    )
    rights_kw = (
        "right to", "your rights", "access", "request access", "correct", "rectify",
        "portability", "data portability", "opt out", "opt-out", "object", "restrict",
        "unsubscribe", "consent", "withdraw consent", "appeal", "complaint", "do not sell",
    )
    security_kw = (
        "security", "secure", "safeguard", "encryption", "encrypt", "ssl", "tls",
        "access control", "authentication", "password", "incident", "breach", "vulnerability",
        "protect", "protection",
    )
    tracking_kw = (
        "track", "tracking", "cookie", "cookies", "pixel", "pixels", "beacon", "sdk",
        "device id", "advertising id", "idfa", "gaid", "ip address", "location", "gps",
        "precise location", "geolocation", "cross site", "cross-site", "cross app", "cross-app",
        "behavioral", "profiling",
    )
    collection_kw = (
        "collect", "collection", "gather", "obtain", "receive", "information you provide",
        "personal information", "personal data", "device information", "usage data", "log data",
        "contact", "contacts", "camera", "microphone", "biometric",
    )

    def _has_any(keywords: tuple[str, ...]) -> bool:
        return any(k in t for k in keywords)

    # Priority: sharing/retention/rights/security/tracking often more specific than generic collection.
    if _has_any(sharing_kw):
        return "data_sharing"
    if _has_any(retention_kw):
        return "data_retention"
    if _has_any(rights_kw):
        return "user_rights"
    if _has_any(security_kw):
        return "security"
    if _has_any(tracking_kw):
        return "tracking"
    if _has_any(collection_kw):
        return "data_collection"
    return "other"

MODEL_OPENROUTER: str = "meta-llama/llama-3.1-8b-instruct"
_OPENROUTER_KEY_INDEX: int = 0

# ---------------------------------------------------------------------------
# Fallback summary — returned when generate_summary cannot parse the model output
# ---------------------------------------------------------------------------

_SUMMARY_FALLBACK: dict = {
    "tldr": "Analysis could not be completed. Review the clauses tab for details.",
    "overall_verdict": "Unknown",
    "what_they_collect": [],
    "who_they_share_with": [],
    "retention": {
        "summary": "Unknown",
        "max_period": "Unknown",
        "after_deletion": "Unknown",
    },
    "your_rights": [],
    "unnecessary_permissions": [],
    "top_concerns": [],
    "one_good_thing": None,
    "compared_to_average": "Unknown",
}


# ---------------------------------------------------------------------------
# Ollama client initialisation
# ---------------------------------------------------------------------------

def init_client() -> bool:
    """Verify Ollama is running and the model is available. Returns True or raises."""
    try:
        models = ollama.list()
        model_names = [m.model for m in models.models]
        if not any(MODEL in name for name in model_names):
            raise EnvironmentError(
                f"Model '{MODEL}' not found in Ollama. Run: ollama pull {MODEL}"
            )
        logger.debug("init_client: Ollama model %s is available", MODEL)
        return True
    except Exception as exc:
        if "connection" in str(exc).lower() or "refused" in str(exc).lower():
            raise EnvironmentError(
                "Ollama is not running. Start it with: ollama serve"
            ) from exc
        raise


# ---------------------------------------------------------------------------
# Text chunking
# ---------------------------------------------------------------------------

def chunk_text(
    text: str,
    max_chars: int = 4_000,
    overlap: int = 200,
) -> list[str]:
    """
    Split *text* into overlapping chunks that respect paragraph boundaries.

    Chunks are split on double newlines so sentences are never cut mid-way.
    Each chunk is at most *max_chars* characters.  The last *overlap* characters
    of the previous chunk are prepended to the next to catch clauses that
    straddle a boundary.
    """
    if not text or not text.strip():
        logger.warning("chunk_text: received empty text")
        return []

    logger.info("chunk_text: chunking %d chars", len(text))
    paragraphs = re.split(r"\n\n+", text.strip())
    chunks: list[str] = []
    current_parts: list[str] = []
    current_len: int = 0
    tail: str = ""  # overlap from the previous chunk

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        addition = para + "\n\n"
        addition_len = len(addition)

        if current_len + addition_len > max_chars and current_parts:
            # Flush the current chunk
            chunk_text_str = tail + "".join(current_parts)
            chunks.append(chunk_text_str.strip())
            # Keep the last `overlap` chars as the tail for the next chunk
            tail = ("\n\n" + chunk_text_str[-overlap:]).lstrip() if len(chunk_text_str) > overlap else chunk_text_str
            current_parts = []
            current_len = 0

        # Handle a single paragraph that is longer than max_chars on its own
        if len(para) > max_chars:
            # Flush any pending paragraphs FIRST so nothing is lost
            if current_parts:
                chunk_text_str = tail + "".join(current_parts)
                chunks.append(chunk_text_str.strip())
                tail = ("\n\n" + chunk_text_str[-overlap:]).lstrip() if len(chunk_text_str) > overlap else chunk_text_str
                current_parts = []
                current_len = 0
            # Hard-split the oversized paragraph
            logger.warning(
                "chunk_text: oversized paragraph split at %d chars",
                max_chars,
            )
            for i in range(0, len(para), max_chars - overlap):
                segment = para[i : i + max_chars]
                chunks.append((tail + segment).strip())
                tail = ("\n\n" + segment[-overlap:]).lstrip() if len(segment) > overlap else segment
            tail = ("\n\n" + chunks[-1][-overlap:]).lstrip() if chunks and len(chunks[-1]) > overlap else (chunks[-1] if chunks else "")
            continue

        current_parts.append(addition)
        current_len += addition_len

    # Flush any remaining paragraphs
    if current_parts:
        chunk_text_str = tail + "".join(current_parts)
        chunks.append(chunk_text_str.strip())

    logger.info("chunk_text: created %d chunk(s) from %d chars", len(chunks), len(text))
    return chunks


# ---------------------------------------------------------------------------
# Ollama API wrapper
# ---------------------------------------------------------------------------

def call_openrouter_with_rotation(messages: list[dict]) -> str | None:
    global _OPENROUTER_KEY_INDEX

    raw_keys = os.getenv("OPENROUTER_API_KEYS", "")
    keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
    if not keys:
        logger.warning("OpenRouter failed: OPENROUTER_API_KEYS is not set")
        return None

    start = _OPENROUTER_KEY_INDEX % len(keys)
    url = "https://openrouter.ai/api/v1/chat/completions"
    payload = {
        "model": MODEL_OPENROUTER,
        "messages": messages,
        "max_tokens": 200,
        "temperature": 0.2,
    }

    for offset in range(len(keys)):
        idx = (start + offset) % len(keys)
        key_num = idx + 1
        api_key = keys[idx]
        logger.info("Using OpenRouter key %d", key_num)

        try:
            resp = requests.post(
                url,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=20,
            )

            if resp.status_code in (401, 429):
                logger.warning("Key %d failed, switching", key_num)
                _OPENROUTER_KEY_INDEX = (idx + 1) % len(keys)
                continue

            resp.raise_for_status()
            data = resp.json()
            content = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            content = content.strip() if isinstance(content, str) else ""
            if not content:
                logger.warning("Key %d failed, switching", key_num)
                _OPENROUTER_KEY_INDEX = (idx + 1) % len(keys)
                continue

            _OPENROUTER_KEY_INDEX = (idx + 1) % len(keys)
            logger.debug("call_openrouter_with_rotation: received %d chars", len(content))
            return content
        except requests.RequestException as exc:
            logger.warning("Key %d failed, switching", key_num)
            logger.debug("OpenRouter key %d error: %s", key_num, exc)
            _OPENROUTER_KEY_INDEX = (idx + 1) % len(keys)
            continue
        except Exception as exc:  # noqa: BLE001
            logger.warning("Key %d failed, switching", key_num)
            logger.debug("OpenRouter key %d error: %s", key_num, exc)
            _OPENROUTER_KEY_INDEX = (idx + 1) % len(keys)
            continue

    return None


def call_ollama(
    client: bool,
    messages: list[dict],
    attempt: int = 0,
) -> str | None:
    logger.debug("call_ollama: attempt=%d model=%s", attempt, MODEL)
    try:
        response = ollama.chat(
            model=MODEL,
            messages=messages,
            options={
                "temperature": 0.2,
                "num_predict": 400,
                "num_ctx": 4096,
                "repeat_penalty": 1.1,
            },
        )
        content = response.message.content.strip() if response.message.content else ""
        logger.debug("call_ollama: received %d chars", len(content))
        return content
    except Exception as exc:
        logger.error("call_ollama: error on attempt %d — %s", attempt, exc)
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
            return call_ollama(client, messages, attempt + 1)
        return None


def call_llm(
    client: bool,
    messages: list[dict],
    attempt: int = 0,
) -> str | None:
    if attempt == 0:
        content = call_openrouter_with_rotation(messages)
        if content:
            return content
        logger.info("All OpenRouter keys failed, using Ollama")

        if not client:
            try:
                client = init_client()
            except Exception as exc:  # noqa: BLE001
                logger.error("call_llm: Ollama fallback unavailable — %s", exc)
                return None

    return call_ollama(client, messages, attempt)


# ---------------------------------------------------------------------------
# JSON response parser
# ---------------------------------------------------------------------------

def parse_json_response(raw: str | None) -> list | dict | None:
    if not raw:
        logger.warning("parse_json_response: received empty response")
        return None

    text = raw.strip()
    text = re.sub(r"```json|```", "", text, flags=re.IGNORECASE).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    for pattern in (r"\[.*\]", r"\{.*\}"):
        match = re.search(pattern, text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass

    salvaged: list[dict] = []
    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(text):
        start = text.find("{", idx)
        if start == -1:
            break
        try:
            parsed, offset = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            idx = start + 1
            continue
        if isinstance(parsed, dict):
            salvaged.append(parsed)
        idx = start + max(offset, 1)

    if salvaged:
        logger.warning("parse_json_response: salvaged %d JSON object(s)", len(salvaged))
        return salvaged

    logger.warning(
        "parse_json_response: all strategies failed for response of %d chars",
        len(raw),
    )
    return None


# ---------------------------------------------------------------------------
# Pipeline step 1 — Clause extraction
# ---------------------------------------------------------------------------

def _normalize_clause_id(cid: str) -> str:
    """Normalize clause IDs for fuzzy matching e.g. 'c1' == 'c001'."""
    digits = "".join(filter(str.isdigit, cid))
    return f"c{int(digits):03d}" if digits else cid


def extract_clauses(client: bool, text: str) -> list[dict]:
    """Chunk text and extract privacy clauses in parallel via Ollama."""
    if not text or not text.strip():
        logger.warning("extract_clauses: received empty text")
        return []

    chunks = chunk_text(text, max_chars=1600, overlap=120)

    MAX_CHUNKS = 4
    if len(chunks) > MAX_CHUNKS:
        logger.warning("extract_clauses: truncating chunks %d → %d", len(chunks), MAX_CHUNKS)
        chunks = chunks[:MAX_CHUNKS]

    def process_chunk(args):
        idx, chunk = args
        logger.debug("processing chunk %d/%d (%d chars)", idx + 1, len(chunks), len(chunk))
        messages = build_clause_extraction_message(chunk)
        raw = call_llm(client, messages)
        parsed = parse_json_response(raw)

        if isinstance(parsed, dict):
            parsed = [parsed]
        if not isinstance(parsed, list):
            return []
        return [c for c in parsed if isinstance(c, dict)]

    all_clauses: list[dict] = []

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(process_chunk, list(enumerate(chunks))))

    for r in results:
        all_clauses.extend(r)
        if len(all_clauses) >= 25:
            logger.debug("extract_clauses: early stop at 25 clauses")
            break

    # Deduplicate by text content
    seen: set[str] = set()
    deduped: list[dict] = []
    for clause in all_clauses:
        txt = clause.get("text", "")
        key = " ".join(txt.lower().split())[:200]
        if key and key not in seen:
            seen.add(key)
            deduped.append(clause)

    # Reassign sequential IDs
    for i, clause in enumerate(deduped):
        clause["id"] = f"c{i+1:03d}"

    logger.debug("extract_clauses: final clause count = %d", len(deduped))
    return deduped


# ---------------------------------------------------------------------------
# Pipeline step 2 — Risk analysis
# ---------------------------------------------------------------------------

def analyze_clauses(client: bool, clauses: list[dict]) -> list[dict]:
    """Batch clauses into groups of 3 and run risk analysis on each batch."""
    if not clauses:
        logger.debug("analyze_clauses: empty input — returning empty list")
        return []

    def normalize_risk_item(item: dict, clause_id: str) -> dict:
        default = _default_risk_object(clause_id)
        normalized = dict(default)
        normalized.update(item)
        normalized["id"] = clause_id

        risk_level = str(normalized.get("risk_level") or default["risk_level"]).lower()
        if risk_level not in {"low", "medium", "high", "critical"}:
            risk_level = default["risk_level"]
        normalized["risk_level"] = risk_level

        try:
            risk_score = int(normalized.get("risk_score", default["risk_score"]))
        except (TypeError, ValueError):
            score_by_level = {"low": 15, "medium": 30, "high": 60, "critical": 85}
            risk_score = score_by_level[risk_level]
        normalized["risk_score"] = max(0, min(100, risk_score))

        if not normalized.get("plain_english"):
            normalized["plain_english"] = (
                f"The model flagged this clause as {risk_level} risk but did not provide a plain-language explanation."
            )

        if "why_scary" not in normalized:
            normalized["why_scary"] = None
        if "user_action" not in normalized:
            normalized["user_action"] = None
        if not isinstance(normalized.get("flags"), list):
            normalized["flags"] = []
        normalized["gdpr_relevant"] = bool(normalized.get("gdpr_relevant", False))
        normalized["ccpa_relevant"] = bool(normalized.get("ccpa_relevant", False))
        return normalized

    BATCH_SIZE = 3
    all_results: list[dict] = []
    batches = [clauses[i:i+BATCH_SIZE] for i in range(0, len(clauses), BATCH_SIZE)]

    logger.debug("analyze_clauses: %d clause(s) in %d batch(es)", len(clauses), len(batches))

    for batch_idx, batch in enumerate(batches):
        logger.debug("analyze_clauses: batch %d/%d (%d clauses)", batch_idx+1, len(batches), len(batch))
        messages = build_risk_analysis_message(json.dumps(batch, ensure_ascii=False))
        raw = call_llm(client, messages)
        logger.debug("analyze_clauses: raw batch %d output: %r", batch_idx+1, raw)
        parsed = parse_json_response(raw)

        if isinstance(parsed, dict):
            parsed = [parsed]

        if not isinstance(parsed, list):
            logger.warning("analyze_clauses: batch %d parse failed — inserting defaults", batch_idx+1)
            for clause in batch:
                all_results.append(_default_risk_object(clause["id"]))
            continue

        valid_positions = [
            (pos, item) for pos, item in enumerate(parsed)
            if isinstance(item, dict) and (item.get("risk_level") or item.get("plain_english"))
        ]
        valid_items = [item for _, item in valid_positions]

        parsed_map: dict[str, list[int]] = {}
        used_positions: set[int] = set()
        for pos, item in enumerate(valid_items):
            item_id = item.get("id")
            if item_id:
                parsed_map.setdefault(_normalize_clause_id(str(item_id)), []).append(pos)

        for clause_idx, clause in enumerate(batch):
            cid = _normalize_clause_id(clause["id"])
            match_pos = next((pos for pos in parsed_map.get(cid, []) if pos not in used_positions), None)

            if match_pos is None:
                match_pos = next(
                    (
                        pos for pos, (original_pos, _) in enumerate(valid_positions)
                        if original_pos == clause_idx and pos not in used_positions
                    ),
                    None,
                )

            if match_pos is not None:
                all_results.append(normalize_risk_item(valid_items[match_pos], clause["id"]))
                used_positions.add(match_pos)
            elif valid_items:
                nearest_pos = min(range(len(valid_items)), key=lambda pos: abs(pos - clause_idx))
                logger.warning(
                    "analyze_clauses: clause %s missing — reusing nearest valid result",
                    clause["id"],
                )
                all_results.append(normalize_risk_item(valid_items[nearest_pos], clause["id"]))
            else:
                logger.warning("analyze_clauses: clause %s missing — inserting default", clause["id"])
                all_results.append(_default_risk_object(clause["id"]))

    logger.debug("analyze_clauses: total risk objects = %d", len(all_results))
    return all_results


def _default_risk_object(clause_id: str) -> dict:
    """Return a safe placeholder risk object for *clause_id*."""
    return {
        "id": clause_id,
        "risk_level": "medium",
        "risk_score": 30,
        "plain_english": "Analysis unavailable for this clause.",
        "why_scary": None,
        "user_action": None,
        "flags": [],
        "gdpr_relevant": False,
        "ccpa_relevant": False,
    }


# ---------------------------------------------------------------------------
# Pipeline step 3 — Summary generation
# ---------------------------------------------------------------------------

def generate_summary(client: bool, analyzed_clauses: list[dict]) -> dict:
    """Generate a high-level policy summary. Caps input at 30 clauses."""
    if not analyzed_clauses:
        logger.warning("generate_summary: empty clause list — returning fallback")
        return dict(_SUMMARY_FALLBACK)

    capped = analyzed_clauses[:30]
    messages = build_summary_message(json.dumps(capped, ensure_ascii=False))
    raw = call_llm(client, messages)
    parsed = parse_json_response(raw)

    if not isinstance(parsed, dict):
        logger.warning("generate_summary: failed to parse — returning fallback")
        return dict(_SUMMARY_FALLBACK)

    logger.debug("generate_summary: summary generated successfully")
    return parsed


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run_full_analysis(policy_text: str) -> dict:
    """
    Run the complete privacy policy analysis pipeline on *policy_text*.

    Always returns a dict — never raises.

    Return shape::

        {
            "success": bool,
            "clauses":  list[dict],
            "analysis": list[dict],
            "summary":  dict,
            "metadata": {
                "clause_count": int,
                "critical_count": int,
                "high_count": int,
                "medium_count": int,
                "low_count": int,
                "flags_found": list[str],
                "processing_time_seconds": float,
            },
            "error": str | None,
        }
    """
    start = time.time()
    logger.info(
        "run_full_analysis: starting analysis for %d chars",
        len(policy_text or ""),
    )

    if not policy_text or not policy_text.strip():
        logger.warning("run_full_analysis: empty policy text")
        return {
            "success": False,
            "clauses": [],
            "analysis": [],
            "summary": {},
            "metadata": {},
            "error": "Policy text is empty. Please provide a valid privacy policy.",
        }

    try:
        has_openrouter_keys = any(
            k.strip() for k in (os.getenv("OPENROUTER_API_KEYS") or "").split(",")
        )
        client = True if has_openrouter_keys else init_client()

        # Step 1 — Extract clauses
        logger.debug("run_full_analysis: starting clause extraction")
        clauses = extract_clauses(client, policy_text)
        logger.debug(
            "run_full_analysis: extracted %d clauses from policy text (%d chars)",
            len(clauses),
            len(policy_text),
        )

        # Step 2 — Risk analysis
        logger.debug("run_full_analysis: starting risk analysis")
        analysis = analyze_clauses(client, clauses)

        for item, clause in zip(analysis, clauses):
            if not isinstance(item, dict) or not isinstance(clause, dict):
                continue
            item["category"] = classify_clause(clause.get("text", ""))

        # Step 3 — Summary
        logger.debug("run_full_analysis: starting summary generation")
        summary = generate_summary(client, analysis)

        # Build metadata
        risk_counts: dict[str, int] = {
            "critical": 0, "high": 0, "medium": 0, "low": 0
        }
        all_flags: set[str] = set()
        for item in analysis:
            rl = item.get("risk_level", "").lower()
            if rl in risk_counts:
                risk_counts[rl] += 1
            for flag in item.get("flags") or []:
                all_flags.add(flag)

        elapsed = round(time.time() - start, 2)
        logger.info(
            "run_full_analysis: complete in %.2fs — %d clauses", elapsed, len(clauses)
        )

        return {
            "success": True,
            "clauses": clauses,
            "analysis": analysis,
            "summary": summary,
            "metadata": {
                "clause_count": len(clauses),
                "critical_count": risk_counts["critical"],
                "high_count": risk_counts["high"],
                "medium_count": risk_counts["medium"],
                "low_count": risk_counts["low"],
                "flags_found": sorted(all_flags),
                "processing_time_seconds": elapsed,
            },
            "error": None,
        }

    except EnvironmentError as exc:
        # Raised by init_client — bubble up a clean message
        logger.error("run_full_analysis: configuration error — %s", exc)
        return {
            "success": False,
            "clauses": [],
            "analysis": [],
            "summary": {},
            "metadata": {},
            "error": str(exc),
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("run_full_analysis: unexpected error — %s", exc)
        return {
            "success": False,
            "clauses": [],
            "analysis": [],
            "summary": {},
            "metadata": {},
            "error": str(exc),
        }


# ---------------------------------------------------------------------------
# Standalone CLI — full pipeline test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from logging_config import setup_logging

    setup_logging()

    if len(sys.argv) < 2:
        print("Usage: python analyzer.py <url-or-policy-text>", file=sys.stderr)
        sys.exit(1)

    # Import extractor only here — CLI convenience, not part of the module API
    from extractor import get_policy_text  # noqa: PLC0415

    user_input = sys.argv[1]
    print(f"[1/2] Extracting policy text from: {user_input}")
    extraction = get_policy_text(user_input)

    if not extraction["success"]:
        print(f"\nExtraction failed: {extraction['error']}")
        sys.exit(1)

    print(
        f"      source={extraction['source']}  "
        f"chars={extraction['char_count']}  "
        f"words={extraction['word_count']}"
    )
    if extraction.get("warning"):
        print(f"      ⚠ warning: {extraction['warning']}")

    print("[2/2] Running LLM analysis pipeline...")
    result = run_full_analysis(extraction["text"])

    # Truncate clause texts for readable CLI output
    display = dict(result)
    if display.get("clauses"):
        display["clauses"] = [
            {**c, "text": c["text"][:120] + "…" if len(c.get("text", "")) > 120 else c.get("text", "")}
            for c in display["clauses"]
        ]

    print(json.dumps(display, indent=2, ensure_ascii=False))
