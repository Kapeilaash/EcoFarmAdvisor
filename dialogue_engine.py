"""Dialogue engine wrapper for EcoFarm Advisor.
Implements a minimal adaptive session: one question at a time.

High-level idea:
 - start_session() returns first question (crop)
 - answer(session_id, value) records answer, computes diagnoses, decides next question or finishes
 - session state kept in in-memory dictionary (for demo; replace with Redis/db later)
"""

from typing import Dict, List, Optional, Tuple, Any
import uuid

import collections, collections.abc
if not hasattr(collections, "Mapping"):
    collections.Mapping = collections.abc.Mapping

from ecofarm_advisor import EcoFarmEngine, Symptom, Crop, combine_cfs
from llm_gemini import clean_input as llm_clean_input, explain_diagnosis_narrative

SessionState = Dict[str, Any]
_SESSIONS: Dict[str, SessionState] = {}

# Ordered question plan with simple dependency logic
QUESTION_FLOW = [
    {"key": "crop", "prompt": "What crop are you growing? (paddy/tea/coconut/vegetable)", "choices": ["paddy", "tea", "coconut", "vegetable"], "mandatory": True},
    {"key": "leaf_color", "prompt": "Leaf color? (green/yellow/other)", "choices": ["green", "yellow", "other"]},
    {"key": "leaf_spots", "prompt": "Any leaf spots? (none/brown_spots/black_spots/water_soaked)", "choices": ["none", "brown_spots", "black_spots", "water_soaked"]},
    {"key": "wilting", "prompt": "Are plants wilting? (yes/no)", "choices": ["yes", "no"]},
    {"key": "soil_moisture", "prompt": "Soil moisture? (dry/normal/wet)", "choices": ["dry", "normal", "wet"]},
    {"key": "visible_pests", "prompt": "Do you see visible pests? (yes/no)", "choices": ["yes", "no"]},
]

# Early termination if confidence reaches this threshold.
# If you want the chat to ask more questions, raise this (e.g., 0.85) or set MIN_QUESTIONS_BEFORE_FINISH higher.
TERMINATION_CONFIDENCE = 0.60

# Require a minimum number of questions to be answered/skipped before finishing (excluding 'crop').
# Set to 0 to disable the guard.
MIN_QUESTIONS_BEFORE_FINISH = 4

# Require these critical questions to be answered (or explicitly skipped) before early finish.
# This helps avoid finishing too early after only 1-2 strong signals.
REQUIRE_CRITICAL_BEFORE_FINISH = True
CRITICAL_KEYS = {"leaf_color", "wilting", "soil_moisture"}


def _compute(engine: EcoFarmEngine, answers: Dict[str, str]) -> Dict[str, float]:
    # Reset and declare facts
    engine.reset()
    crop = answers.get("crop")
    if crop:
        engine.declare(Crop(crop=crop))
    for k, v in answers.items():
        if k == "crop":
            continue
        engine.declare(Symptom(name=k, value=v))
    engine.run()

    diagnoses: Dict[str, List[float]] = {}
    for _, fact in engine.facts.items():
        if fact.__class__.__name__ == "Diagnosis":
            diagnoses.setdefault(fact['name'], []).append(fact['cf'])
    combined = {name: combine_cfs(cfs) for name, cfs in diagnoses.items()}
    return combined


def start_session() -> Dict[str, Any]:
    """Initialize a new dialogue session and return the first question."""
    sid = uuid.uuid4().hex
    _SESSIONS[sid] = {
        "answers": {},
        "engine": EcoFarmEngine(),
        "completed": False,
        "history": [],  # list of {question, answer}
        "asked": [],    # keys asked
        "skipped": [],  # keys skipped via 'skip'
        "answered": [], # keys answered (non-skip)
    }
    first_q = QUESTION_FLOW[0]
    return {"session_id": sid, "question": first_q}


def _next_question(state: SessionState) -> Optional[Dict[str, Any]]:
    answers = state["answers"]
    skipped = set(state.get("skipped", []))
    # If mandatory crop not answered yet, always return it regardless of skip attempts
    crop_question = QUESTION_FLOW[0]
    if "crop" not in answers:
        return crop_question
    # Linear progression with simple branching
    for q in QUESTION_FLOW[1:]:
        if q["key"] not in answers and q["key"] not in skipped:
            if q["key"] == "leaf_spots" and answers.get("leaf_color") not in {"yellow", "other"}:
                continue
            return q
    return None


def answer(session_id: str, value: str) -> Dict[str, Any]:
    if session_id not in _SESSIONS:
        return {"error": "Invalid session"}
    state = _SESSIONS[session_id]
    if state.get("completed"):
        return {"error": "Session already completed"}

    # Determine which question we are answering
    pending_q = _next_question(state)
    if not pending_q:
        # Already done? compute final
        combined = _compute(state["engine"], state["answers"])
        return _final_payload(state, combined)

    key = pending_q["key"]

    # Normalize skip synonyms and validate against choices using fuzzy matching
    choices = pending_q.get("choices")
    # Do NOT include 'none' here because some questions (like leaf_spots) legitimately use 'none' as an answer
    skip_synonyms = {"skip", "skp", "s", "na"}

    # Per-question invalid attempt counter
    attempts = state.setdefault("attempts", {})
    attempts[key] = attempts.get(key, 0)

    raw_value = value
    normalized = raw_value.strip().lower()
    if normalized in skip_synonyms:
        normalized = "skip"

    # LLM preprocessor: attempt to clean/normalize the user's answer first
    if normalized != "skip":
        try:
            normalized_llm = llm_clean_input(pending_q["prompt"], raw_value, choices)
            if normalized_llm:
                normalized = normalized_llm.strip().lower()
        except Exception:
            # Fail safely; keep previous normalized value
            pass

    if normalized != "skip" and choices:
        from difflib import get_close_matches
        if normalized not in choices:
            match = get_close_matches(normalized, choices, n=1, cutoff=0.7)
            if match:
                normalized = match[0]
            else:
                # Invalid; increment attempts and possibly auto-skip after 3 tries
                attempts[key] += 1
                if attempts[key] >= 3:
                    state.setdefault("skipped", []).append(key)
                    state.setdefault("asked", []).append(key)
                    state["history"].append({"question": pending_q, "answer": value, "note": "auto-skip-after-tries"})
                    # Continue to next question
                    next_q = _next_question(state)
                    return {
                        "session_id": session_id,
                        "question": next_q,
                        "completed": False,
                        "error": f"Too many invalid responses. Skipping '{key}'.",
                    }
                return {
                    "session_id": session_id,
                    "question": pending_q,
                    "completed": False,
                    "error": f"I didn’t understand '{value}'. Please type one of: {', '.join(choices)}, or 'skip'.",
                }

    if normalized == "skip":
        # If mandatory, do not allow skip – increment attempts and respond with error until attempts exhausted
        if pending_q.get("mandatory"):
            attempts[key] += 1
            state.setdefault("asked", []).append(key)
            state["history"].append({"question": pending_q, "answer": "skip"})
            if attempts[key] >= 3:
                state["completed"] = True
                return {
                    "session_id": session_id,
                    "completed": True,
                    "diagnoses": [],
                    "error": "Crop is required for diagnosis. Please restart and specify a crop.",
                    "advice": [
                        "Crop type is essential for accurate reasoning.",
                        "Restart and choose one of: paddy, tea, coconut, vegetable.",
                        "Contact local Agriculture Extension Officer for immediate help.",
                    ],
                }
            return {
                "session_id": session_id,
                "question": pending_q,
                "completed": False,
                "error": "Crop type is required. Please provide it (paddy/tea/coconut/vegetable).",
                "attempts": attempts[key],
            }
        # Non-mandatory skip
        state.setdefault("skipped", []).append(key)
        state.setdefault("asked", []).append(key)
        state["history"].append({"question": pending_q, "answer": "skip"})
    else:
        state.setdefault("answers", {})[key] = normalized
        state.setdefault("answered", []).append(key)
        state.setdefault("asked", []).append(key)
        state["history"].append({"question": pending_q, "answer": normalized})

    # Compute diagnoses so far if crop set
    combined: Dict[str, float] = {}
    # Only compute if crop is answered; if crop was skipped we still continue asking subsequent questions
    if "crop" in state["answers"]:
        combined = _compute(state["engine"], state["answers"])

    # Decide termination
    if combined:
        top_name, top_cf = max(combined.items(), key=lambda x: x[1])

        # Determine if minimum coverage is met
        answered = set(state.get("answered", []))
        skipped = set(state.get("skipped", []))
        # exclude crop from min-count calculation
        non_crop_answered_count = len([k for k in answered if k != "crop"]) + len([k for k in skipped if k != "crop"])

        critical_ok = True
        if REQUIRE_CRITICAL_BEFORE_FINISH:
            critical_ok = all((k in answered) or (k in skipped) for k in CRITICAL_KEYS)

        allow_early_finish = (
            top_cf >= TERMINATION_CONFIDENCE
            and non_crop_answered_count >= MIN_QUESTIONS_BEFORE_FINISH
            and critical_ok
        )

        if allow_early_finish or _next_question(state) is None:
            state["completed"] = True
            return _final_payload(state, combined)

    # Continue with next question
    next_q = _next_question(state)
    if not next_q:
        state["completed"] = True
        return _final_payload(state, combined)
    return {
        "session_id": session_id,
        "question": next_q,
        "partial_diagnoses": sorted([{"name": n, "cf": cf} for n, cf in combined.items()], key=lambda x: x['cf'], reverse=True),
        "completed": False,
    }


def _final_payload(state: SessionState, combined: Dict[str, float]) -> Dict[str, Any]:
    """Produce enriched final payload including reasoning, uncertainty and recommendations."""
    if not combined:
        return {
            "session_id": state.get("session_id"),
            "completed": True,
            "diagnoses": [],
            "message": "No diagnosis could be made with provided answers.",
            "answers": state["answers"],
        }

    sorted_diags = sorted(combined.items(), key=lambda x: x[1], reverse=True)
    top_name, raw_cf = sorted_diags[0]

    engine: EcoFarmEngine = state["engine"]
    # Gather rule contributions (already stored during engine.run())
    reasoning = [
        {"rule": rn, "cf": cf}
        for rn, cf in getattr(engine, "rule_contributions", [])
    ]
    if not reasoning and getattr(engine, "triggered_rules", None):
        reasoning = [
            {"rule": rn, "evidence": ev}
            for rn, ev in engine.triggered_rules
        ]

    # Uncertainty adjustments based on critical questions
    critical = engine.critical_questions
    asked = set(state.get("asked", []))
    skipped = set(state.get("skipped", []))
    answered = set(state.get("answered", []))
    missing_critical = sum(
        1 for k, iscrit in critical.items()
        if iscrit and k in asked and k not in skipped and k not in answered
    )
    skipped_critical = sum(1 for k in skipped if critical.get(k, False))
    adjusted_cf = raw_cf
    for _ in range(missing_critical):
        adjusted_cf *= 0.80
    for _ in range(skipped_critical):
        adjusted_cf *= 0.75

    # Recommendations (capture output of existing helper)
    from ecofarm_advisor import print_recommendations
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        print_recommendations(top_name, raw_cf)
    rec_text = buf.getvalue().strip().splitlines()
    # Filter header and blank lines
    recommendations = [l.strip() for l in rec_text if l.strip() and not l.startswith("Recommendations")]

    payload = {
        "session_id": state.get("session_id"),
        "completed": True,
        "diagnoses": [{"name": n, "cf": cf} for n, cf in sorted_diags],
        "top": {
            "name": top_name,
            "raw_cf": raw_cf,
            "adjusted_cf": adjusted_cf,
            "missing_critical": missing_critical,
            "skipped_critical": skipped_critical,
        },
        "answers": state["answers"],
        "reasoning": reasoning,
        "recommendations": recommendations,
        "alternatives": [
            {"name": n, "cf": cf}
            for n, cf in sorted_diags[1:5]
        ],
    }

    # LLM postprocessor: generate a human-friendly narrative
    try:
        payload["narrative"] = explain_diagnosis_narrative(payload)
    except Exception:
        # If LLM fails, narrative is omitted; client can still use structured fields
        pass

    return payload
