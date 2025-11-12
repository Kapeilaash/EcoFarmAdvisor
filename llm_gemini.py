"""Gemini LLM integration helpers for EcoFarm Advisor.

Provides two primary functions:
 - clean_input(question: str, user_input: str, choices: list[str] | None) -> str
     Uses Gemini to normalize a free-text answer to one canonical keyword
     acceptable by the rule engine. Falls back to heuristic/fuzzy matching
     when the API key or model call fails.
 - explain_diagnosis_narrative(payload: dict) -> str
     Takes the final structured diagnosis payload and returns a natural
     language explanation with recommendations, alternatives, and uncertainty.

Environment:
  Set GOOGLE_API_KEY with a valid Gemini key.
  pip install google-generativeai

Safe failure: if the key is missing or the API raises an error, functions
gracefully degrade to deterministic local logic.
"""
from __future__ import annotations

from typing import List, Optional, Dict, Any
import os
import re
import logging

_logger = logging.getLogger(__name__)

try:
    import google.generativeai as genai  # type: ignore
except Exception:  # pragma: no cover - dependency optional until installed
    genai = None  # fallback usage handled below

# Optionally load environment from a .env file if present
try:  # pragma: no cover - convenience only
    from dotenv import load_dotenv  # type: ignore
    load_dotenv()
except Exception:
    pass

API_KEY = os.getenv("GOOGLE_API_KEY")  # initial read; will re-check dynamically

# Use current Gemini model naming with full prefix required by latest SDKs
_MODEL_NAME = "models/gemini-2.5-flash"  # or "models/gemini-2.5-pro"
_model = None


def _get_model():
    """Configure and return a cached Gemini model instance or None on failure.

    Re-reads GOOGLE_API_KEY each call, sanitizing common issues (quotes/newlines).
    """
    global _model
    if _model is not None:
        return _model
    # Re-fetch environment each time (user may export after start)
    api_key = os.getenv("GOOGLE_API_KEY") or API_KEY
    if api_key:
        api_key = api_key.strip()
        # Strip surrounding quotes if present
        if (api_key.startswith('"') and api_key.endswith('"')) or (api_key.startswith("'") and api_key.endswith("'")):
            api_key = api_key[1:-1].strip()
    if not api_key:
        _logger.info("GOOGLE_API_KEY not set; using local fallback logic.")
        return None
    if not genai:
        _logger.info("google-generativeai not installed; install requirements to enable LLM features.")
        return None
    try:
        genai.configure(api_key=api_key)
        _model = genai.GenerativeModel(_MODEL_NAME)
        return _model
    except Exception as e:  # pragma: no cover
        _logger.warning("Gemini model init failed: %s", e)
        return None


_SKIP_WORDS = {"skip", "skp", "s", "na"}


def _local_normalize(user_input: str, choices: Optional[List[str]]) -> str:
    """Deterministic fallback normalizer without LLM call."""
    txt = user_input.strip().lower()
    if txt in _SKIP_WORDS:
        return "skip"
    # Common spelling corrections minimal set
    corrections = {
        "yellw": "yellow",
        "yeelow": "yellow",
        "brwn": "brown",
        "coconet": "coconut",
        "cocnut": "coconut",
        "veg": "vegetable",
    }
    txt = corrections.get(txt, txt)

    if choices:
        # exact
        if txt in choices:
            return txt
        # substring heuristic
        for c in choices:
            if c in txt or txt in c:
                return c
        # fuzzy single-edit distance
        for c in choices:
            if _levenshtein(txt, c) <= 2:
                return c
        # If nothing matched, return original (engine will apply its own fuzzy logic elsewhere)
    return txt


def _levenshtein(a: str, b: str) -> int:
    """Simple Levenshtein distance for small strings."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def clean_input(question: str, user_input: str, choices: Optional[List[str]] = None) -> str:
    """LLM-powered normalization returning a single keyword or 'skip'.

    The prompt forces the model to output ONLY one token from the choices
    (or a sensible canonical value) without punctuation. If choices provided,
    the result is validated; if invalid, fallback logic is used.
    """
    # Fast path for trivial skip or empty
    raw = user_input.strip()
    if raw.lower() in _SKIP_WORDS:
        return "skip"

    model = _get_model()
    if not model:
        return _local_normalize(raw, choices)

    # Construct strict instruction set
    choice_text = ", ".join(choices) if choices else "(no fixed list)"
    system_prompt = (
        "You are a normalization function for an agricultural diagnostic system. "
        "Return EXACTLY ONE lowercase keyword (no quotes, no punctuation). If User answer is unclear, choose the closest valid item. "
        "If the user indicates skip, output 'skip'."
    )
    user_block = (
        f"Question: {question}\n"
        f"User answer: {raw}\n"
        f"Valid choices (if applicable): {choice_text}\n"
        "Output only the normalized keyword."
    )
    try:
        resp = model.generate_content(system_prompt + "\n\n" + user_block)
        text = resp.text.strip().lower() if hasattr(resp, "text") else ""
        # sanitize
        text = re.sub(r"[^a-z0-9_]+", "", text)
        if not text:
            return _local_normalize(raw, choices)
        if choices and text not in choices and text != "skip":
            # attempt local fallback corrections
            return _local_normalize(text, choices)
        return text
    except Exception as e:  # pragma: no cover - network failure path
        _logger.warning("Gemini clean_input error: %s", e)
        return _local_normalize(raw, choices)


def explain_diagnosis_narrative(final_payload: Dict[str, Any]) -> str:
    """Generate a user-friendly narrative for the final diagnosis payload.

    final_payload fields expected (subset):
      top: { name, raw_cf, adjusted_cf }
      diagnoses: [{name, cf}, ...]
      recommendations: [str, ...]
      alternatives: [{name, cf}, ...]
      reasoning: [{rule, cf}|{rule, evidence}]

    Returns a multi-paragraph string. Fallback builds a deterministic narrative.
    """
    top = final_payload.get("top", {})
    top_name = top.get("name", "unknown_issue")
    raw_cf = top.get("raw_cf", 0.0)
    adj_cf = top.get("adjusted_cf", raw_cf)
    recommendations = final_payload.get("recommendations", [])
    alternatives = final_payload.get("alternatives", [])
    reasoning = final_payload.get("reasoning", [])

    model = _get_model()
    if not model:
        return _fallback_narrative(top_name, raw_cf, adj_cf, recommendations, alternatives, reasoning)

    # Build reasoning summary
    if reasoning:
        reason_lines = []
        for r in reasoning[:8]:
            if "cf" in r:
                reason_lines.append(f"{r['rule']} (+{int(r['cf']*100)}% cf)")
            elif "evidence" in r:
                reason_lines.append(f"{r['rule']} (evidence: {r['evidence']})")
        reasoning_text = "; ".join(reason_lines)
    else:
        reasoning_text = "Limited evidence; fallback rule triggered."

    alt_text = ", ".join(f"{a['name']} ({int(a['cf']*100)}%)" for a in alternatives[:4]) or "None"
    rec_text = " | ".join(recommendations[:4]) or "No specific recommendations."  # concise for prompt

    uncertainty_note = (
        "Confidence is moderate; consider gathering more observations." if adj_cf < 0.90 else "High confidence based on supplied symptoms."
    )

    prompt = f"""
You are an agricultural advisory assistant. Rewrite the following structured diagnosis into a clear, empathetic explanation for a farmer in Sri Lanka.

Primary diagnosis: {top_name}
Raw confidence: {raw_cf:.2f}
Adjusted confidence (uncertainty applied): {adj_cf:.2f}
Reasoning chain: {reasoning_text}
Alternatives: {alt_text}
Recommendations (raw list): {rec_text}
Uncertainty note: {uncertainty_note}

Instructions:
1. Begin with a single ✅ line stating diagnosis and adjusted confidence % (rounded 0-100).
2. Provide a short plain-language explanation of why this is likely.
3. List one MAIN actionable recommendation and one ECO-FRIENDLY alternative.
4. If alternatives exist, mention the top 1-2 briefly.
5. Include an uncertainty sentence if adjusted confidence < 0.85.
6. Keep total length under 220 words. No markdown tables. Avoid overly technical jargon.
7. Do not invent chemicals; prefer IPM and sustainable practices.
Output only the final text.
"""

    try:
        resp = model.generate_content(prompt)
        text = resp.text.strip() if hasattr(resp, "text") else ""
        if not text:
            return _fallback_narrative(top_name, raw_cf, adj_cf, recommendations, alternatives, reasoning)
        return text
    except Exception as e:  # pragma: no cover
        _logger.warning("Gemini explain error: %s", e)
        return _fallback_narrative(top_name, raw_cf, adj_cf, recommendations, alternatives, reasoning)


def _fallback_narrative(top_name: str, raw_cf: float, adj_cf: float, recommendations: List[str], alternatives: List[Dict[str, Any]], reasoning: List[Dict[str, Any]]) -> str:
    """Deterministic explanation used when LLM unavailable."""
    lines = []
    lines.append(f"Diagnosis: {top_name.replace('_',' ').title()} (confidence ~{int(adj_cf*100)}%)")
    if reasoning:
        sample = reasoning[:3]
        rs = []
        for r in sample:
            if "cf" in r:
                rs.append(f"{r['rule']} (+{int(r['cf']*100)}%)")
            elif "evidence" in r:
                rs.append(f"{r['rule']} ({r['evidence']})")
        lines.append("Evidence: " + "; ".join(rs))
    if alternatives:
        alt_names = ", ".join(a['name'].replace('_',' ') for a in alternatives[:2])
        lines.append(f"Other possibilities: {alt_names}.")
    if recommendations:
        lines.append("Main recommendation: " + recommendations[0])
        if len(recommendations) > 1:
            lines.append("Alternative: " + recommendations[1])
    if adj_cf < 0.85:
        lines.append("Confidence is moderate; consider answering skipped questions or consulting extension officers.")
    return "\n".join(lines)


def has_gemini() -> bool:
    """Return True if a Gemini model is available (valid key and SDK)."""
    return _get_model() is not None


__all__ = ["clean_input", "explain_diagnosis_narrative", "has_gemini"]

# SECURITY: Do NOT hardcode your API key here. Set via environment or .env file.
# Example (PowerShell session):  $env:GOOGLE_API_KEY = "YOUR_KEY"
# Example (.env line):           GOOGLE_API_KEY=YOUR_KEY
