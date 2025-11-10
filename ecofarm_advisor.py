"""
EcoFarm Advisor (Sri Lanka) — Experta-based CLI expert system

- Interactive Q&A with skip support
- Certainty Factors (CF) reasoning and aggregation
- Explanations: which rules fired and why
- Sri Lanka–tuned example rules (paddy/tea/coconut/vegetable)
- Non-interactive --demo mode for quick testing

Requirements:
  pip install -r requirements.txt

Run:
  python ecofarm_advisor.py           # interactive
  python ecofarm_advisor.py --demo    # non-interactive demo
"""
import collections, collections.abc  # Experta/py3.10+ compat: Mapping moved
if not hasattr(collections, "Mapping"):
    collections.Mapping = collections.abc.Mapping

from experta import KnowledgeEngine, Fact, Rule, Field
import sys
from typing import Dict, List, Tuple


# ---------- Fact definitions ----------
class Crop(Fact):
    """Crop type"""
    pass


class Symptom(Fact):
    """Generic symptom fact: name, value"""
    pass


class Diagnosis(Fact):
    """Diagnosis fact with certainty factor (cf)"""
    pass


# ---------- Utility functions ----------
def combine_cfs(cfs: List[float]) -> float:
    """Combine multiple independent CFs into a single CF.
    Uses: combined = 1 - product(1 - cf_i)
    """
    prod = 1.0
    for c in cfs:
        try:
            c = float(c)
        except Exception:
            continue
        c = max(0.0, min(1.0, c))
        prod *= (1.0 - c)
    return 1.0 - prod


def prompt_input(prompt: str, choices: List[str] | None = None, *, max_invalid_attempts: int | None = None) -> str:
    """Prompt for input with robust validation, skip synonyms, and fuzzy matching.

    - Accepts 'skip' synonyms: skip, skp, s, none, na
    - If choices are provided, uses fuzzy matching to correct small typos
    - If no choices, rejects gibberish (non-alpha or length<2)
    - Optionally auto-skip after 'max_invalid_attempts' invalid tries
    """
    from difflib import get_close_matches

    attempts = 0
    # Do not include 'none' as a skip word; some questions have 'none' as a valid choice
    skip_synonyms = {"skip", "skp", "s", "na"}

    while True:
        ans = input(prompt + " ").strip().lower()
        attempts += 1

        # Empty input
        if ans == "":
            print("❗Please enter a value or type 'skip'.")
            if max_invalid_attempts and attempts >= max_invalid_attempts:
                print("⚠️ Too many invalid responses. Skipping this question.\n")
                return "skip"
            continue

        # Skip handling
        if ans in skip_synonyms:
            print("⏭️ Skipping this question.\n")
            return "skip"

        # With choices: try exact, then fuzzy
        if choices:
            if ans in choices:
                return ans
            match = get_close_matches(ans, choices, n=1, cutoff=0.7)
            if match:
                corrected = match[0]
                if corrected != ans:
                    print(f"🤔 Did you mean '{corrected}'? I'll take that as your answer.\n")
                return corrected
            else:
                print(f"⚠️ Invalid answer '{ans}'. Please choose one of: {', '.join(choices)}, or type 'skip'.\n")
                if max_invalid_attempts and attempts >= max_invalid_attempts:
                    print("⚠️ Too many invalid responses. Skipping this question.\n")
                    return "skip"
                continue

        # No choices: basic sanity check
        if len(ans) < 2 or not ans.isalpha():
            print("⚠️ That doesn’t seem valid. Please type a meaningful word or 'skip'.\n")
            if max_invalid_attempts and attempts >= max_invalid_attempts:
                print("⚠️ Too many invalid responses. Skipping this question.\n")
                return "skip"
            continue

        return ans


# ---------- Expert engine ----------
class EcoFarmEngine(KnowledgeEngine):
    def __init__(self):
        super().__init__()
        # store fired rules for explanation: List[(rule_name, evidence_string)]
        self.triggered_rules: List[Tuple[str, str]] = []
        # Additionally store contributions as (rule_name, cf)
        self.rule_contributions: List[Tuple[str, float]] = []
        # diag_name -> list of tuples (cf, rule_name, evidence)
        self.collected_diagnoses: Dict[str, List[Tuple[float, str | None, str | None]]] = {}
        # Uncertainty bookkeeping (populated by caller/CLI)
        self.asked: List[str] = []          # keys we asked the user
        self.skipped: List[str] = []        # keys user skipped
        # Mark some questions as critical for confidence adjustments
        self.critical_questions: Dict[str, bool] = {
            # broadly critical across crops
            "leaf_color": True,
            "wilting": True,
            "soil_moisture": True,
            # conditional/important cues
            "leaf_spots": True,
            "visible_pests": True,
            # coconut specifics
            "top_bunches_dead": True,
            "trunk_damage": True,
            # others are non-critical by default
        }

    # helper to record a diagnosis
    def record_diagnosis(self, name: str, cf: float, rule_name: str | None, evidence: str | None):
        if name not in self.collected_diagnoses:
            self.collected_diagnoses[name] = []
        self.collected_diagnoses[name].append((cf, rule_name, evidence))

    # ---------- Core Paddy Rules ----------
    # Yellow leaves: nitrogen deficiency or water/oxygen stress
    @Rule(Crop(crop="paddy"), Symptom(name="leaf_color", value="yellow"))
    def paddy_yellow_leaves(self):
        self.declare(Diagnosis(name="nitrogen_deficiency", cf=0.60))
        self.rule_contributions.append(("paddy_yellow_leaves", 0.60))
        self.declare(Diagnosis(name="paddy_water_stress", cf=0.45))
        self.rule_contributions.append(("paddy_yellow_leaves", 0.45))
        self.triggered_rules.append(("paddy_yellow_leaves", "leaf_color:yellow"))

    # Brown spots -> fungal disease (blast/leaf spot)
    @Rule(Crop(crop="paddy"), Symptom(name="leaf_spots", value="brown_spots"))
    def paddy_leaf_spots(self):
        self.declare(Diagnosis(name="paddy_fungal_disease", cf=0.75))
        self.rule_contributions.append(("paddy_leaf_spots", 0.75))
        self.triggered_rules.append(("paddy_leaf_spots", "leaf_spots:brown_spots"))

    # Wilting -> drought stress or root rot
    @Rule(Crop(crop="paddy"), Symptom(name="wilting", value="yes"))
    def paddy_wilt(self):
        self.declare(Diagnosis(name="drought_stress", cf=0.70))
        self.rule_contributions.append(("paddy_wilt", 0.70))
        self.declare(Diagnosis(name="root_rot", cf=0.60))
        self.rule_contributions.append(("paddy_wilt", 0.60))
        self.triggered_rules.append(("paddy_wilt", "wilting:yes"))

    # Soil moisture context increases likelihoods
    @Rule(Symptom(name="soil_moisture", value="dry"), Crop(crop="paddy"))
    def paddy_dry_soil(self):
        self.declare(Diagnosis(name="drought_stress", cf=0.80))
        self.rule_contributions.append(("paddy_dry_soil", 0.80))
        self.triggered_rules.append(("paddy_dry_soil", "soil_moisture:dry"))

    @Rule(Symptom(name="soil_moisture", value="wet"), Crop(crop="paddy"))
    def paddy_wet_soil(self):
        self.declare(Diagnosis(name="root_rot", cf=0.70))
        self.rule_contributions.append(("paddy_wet_soil", 0.70))
        self.triggered_rules.append(("paddy_wet_soil", "soil_moisture:wet"))

    # Brown planthopper (BPH): pests visible + wilting + yellowing supports BPH
    @Rule(
        Crop(crop="paddy"),
        Symptom(name="visible_pests", value="yes"),
        Symptom(name="wilting", value="yes"),
    )
    def paddy_bph_signal(self):
        # Without a specific "hopper burn" indicator, use this as moderate evidence
        self.declare(Diagnosis(name="brown_planthopper_infestation", cf=0.65))
        self.rule_contributions.append(("paddy_bph_signal", 0.65))
        self.triggered_rules.append(("paddy_bph_signal", "visible_pests:yes + wilting:yes"))

    @Rule(Crop(crop="paddy"), Symptom(name="leaf_spots", value="water_soaked"))
    def paddy_bacterial_leaf_blight(self):
        self.declare(Diagnosis(name="bacterial_leaf_blight", cf=0.70))
        self.rule_contributions.append(("paddy_bacterial_leaf_blight", 0.70))
        self.triggered_rules.append(("paddy_bacterial_leaf_blight", "leaf_spots:water_soaked"))

    # Sheath blight boosted by wet conditions
    @Rule(Crop(crop="paddy"), Symptom(name="leaf_spots", value="brown_spots"), Symptom(name="soil_moisture", value="wet"))
    def paddy_sheath_blight(self):
        self.declare(Diagnosis(name="sheath_blight", cf=0.80))
        self.rule_contributions.append(("paddy_sheath_blight", 0.80))
        self.triggered_rules.append(("paddy_sheath_blight", "brown_spots + wet soil"))

    # ---------- Tea Rules ----------
    @Rule(Crop(crop="tea"), Symptom(name="leaf_yellowing", value="young_leaves"))
    def tea_yellowing(self):
        self.declare(Diagnosis(name="tea_nutrient_deficiency", cf=0.65))
        self.rule_contributions.append(("tea_yellowing", 0.65))
        self.triggered_rules.append(("tea_yellowing", "leaf_yellowing:young_leaves"))

    @Rule(Crop(crop="tea"), Symptom(name="leaf_spots", value="black_spots"))
    def tea_leaf_spots(self):
        self.declare(Diagnosis(name="tea_fungal_infection", cf=0.80))
        self.rule_contributions.append(("tea_leaf_spots", 0.80))
        self.triggered_rules.append(("tea_leaf_spots", "leaf_spots:black_spots"))

    @Rule(Crop(crop="tea"), Symptom(name="leaf_spots", value="circular_blight"))
    def tea_blister_blight(self):
        self.declare(Diagnosis(name="blister_blight", cf=0.75))
        self.rule_contributions.append(("tea_blister_blight", 0.75))
        self.triggered_rules.append(("tea_blister_blight", "leaf_spots:circular_blight"))

    # ---------- Coconut Rules ----------
    @Rule(Crop(crop="coconut"), Symptom(name="top_bunches_dead", value="yes"))
    def coconut_top_dead(self):
        self.declare(Diagnosis(name="bud_rot", cf=0.80))
        self.rule_contributions.append(("coconut_top_dead", 0.80))
        self.triggered_rules.append(("coconut_top_dead", "top_bunches_dead:yes"))

    @Rule(Crop(crop="coconut"), Symptom(name="trunk_damage", value="holes_or_ooze"))
    def coconut_red_palm_weevil(self):
        self.declare(Diagnosis(name="red_palm_weevil", cf=0.80))
        self.rule_contributions.append(("coconut_red_palm_weevil", 0.80))
        self.triggered_rules.append(("coconut_red_palm_weevil", "trunk: holes/ooze"))

    # ---------- Vegetable Rules ----------
    @Rule(Crop(crop="vegetable"), Symptom(name="stunted_growth", value="yes"))
    def veg_stunted(self):
        self.declare(Diagnosis(name="nutrient_deficiency_general", cf=0.60))
        self.rule_contributions.append(("veg_stunted", 0.60))
        self.triggered_rules.append(("veg_stunted", "stunted_growth:yes"))

    @Rule(Crop(crop="vegetable"), Symptom(name="leaf_curl", value="yes"))
    def veg_leaf_curl(self):
        self.declare(Diagnosis(name="leaf_curl_virus_complex", cf=0.75))
        self.rule_contributions.append(("veg_leaf_curl", 0.75))
        self.triggered_rules.append(("veg_leaf_curl", "leaf_curl:yes"))

    # ---------- Enhanced Vegetable Rules ----------
    @Rule(Crop(crop="vegetable"), Symptom(name="leaf_color", value="yellow"))
    def vegetable_yellow_leaves(self):
        self.declare(Diagnosis(name="nutrient_deficiency_general", cf=0.65))
        self.rule_contributions.append(("vegetable_yellow_leaves", 0.65))
        self.triggered_rules.append(("vegetable_yellow_leaves", "leaf_color:yellow"))

    # Bacterial wilt indicators (water-soaked lesions + wilting)
    @Rule(Crop(crop="vegetable"),
          Symptom(name="leaf_spots", value="water_soaked"),
          Symptom(name="wilting", value="yes"))
    def vegetable_bacterial_wilt(self):
        self.declare(Diagnosis(name="bacterial_wilt", cf=0.80))
        self.rule_contributions.append(("vegetable_bacterial_wilt", 0.80))
        self.triggered_rules.append(("vegetable_bacterial_wilt", "water_soaked + wilting"))

    # Root rot under wet soil and wilting
    @Rule(Crop(crop="vegetable"),
          Symptom(name="wilting", value="yes"),
          Symptom(name="soil_moisture", value="wet"))
    def vegetable_root_rot(self):
        self.declare(Diagnosis(name="root_rot", cf=0.75))
        self.rule_contributions.append(("vegetable_root_rot", 0.75))
        self.triggered_rules.append(("vegetable_root_rot", "wilting + wet soil"))

    # Strong bacterial wilt evidence when wet soil also present
    @Rule(Crop(crop="vegetable"),
          Symptom(name="leaf_spots", value="water_soaked"),
          Symptom(name="wilting", value="yes"),
          Symptom(name="soil_moisture", value="wet"))
    def vegetable_bacterial_wilt_strong(self):
        self.declare(Diagnosis(name="bacterial_wilt", cf=0.90))
        self.rule_contributions.append(("vegetable_bacterial_wilt_strong", 0.90))
        self.triggered_rules.append(("vegetable_bacterial_wilt_strong", "water_soaked + wilting + wet soil"))

    # Generic pest rule (all crops)
    @Rule(Symptom(name="visible_pests", value="yes"))
    def pests_visible(self):
        self.declare(Diagnosis(name="pest_infestation", cf=0.85))
        self.rule_contributions.append(("pests_visible", 0.85))
        self.triggered_rules.append(("pests_visible", "visible_pests:yes"))

    # Fallback / safety rule
    @Rule(Crop(crop=Field(str)), salience=-10)
    def fallback(self):
        self.declare(Diagnosis(name="unknown_issue", cf=0.20))
        self.rule_contributions.append(("fallback", 0.20))
        self.triggered_rules.append(("fallback", "no strong evidence"))

    # ---------- When a Diagnosis is declared, record it ----------
    @Rule(Diagnosis(name=Field(str), cf=Field(float)))
    def record(self, name, cf):
        # Experta doesn't inject rule name here, so store as anonymous.
        self.record_diagnosis(name, cf, rule_name="(anonymous)", evidence=None)


# ---------- Output helpers ----------
def render_diagnoses(engine: EcoFarmEngine) -> List[Tuple[str, float]]:
    # Collect Diagnosis facts that were declared
    diagnoses: Dict[str, List[float]] = {}

    # From engine facts
    for _, fact in engine.facts.items():
        if isinstance(fact, Diagnosis):
            diagnoses.setdefault(fact["name"], []).append(fact["cf"])

    # From recorded_diagnoses
    for dname, lst in engine.collected_diagnoses.items():
        for cf, _rule, _evidence in lst:
            diagnoses.setdefault(dname, []).append(cf)

    # Combine CFs
    combined: Dict[str, float] = {name: combine_cfs(vals) for name, vals in diagnoses.items()}

    # Sort high to low
    sorted_diags = sorted(combined.items(), key=lambda x: x[1], reverse=True)
    return sorted_diags


def print_recommendations(top_name: str, top_cf: float):
    print("\nRecommendations and alternatives:")
    tn = top_name
    if tn == "nitrogen_deficiency":
        print(" - Main: Apply nitrogen fertilizer (e.g., urea) at the locally recommended split doses for paddy.")
        print(" - Low-cost: Compost/green manure; foliar feeding if available. Consider a soil test.")
    elif tn == "paddy_fungal_disease" or tn == "sheath_blight":
        print(" - Main: Remove infected leaves/tillers; improve drainage; apply a recommended fungicide per extension guidance.")
        print(" - Alternative: Cultural controls (resistant varieties, proper spacing, crop rotation).")
    elif tn == "bacterial_leaf_blight":
        print(" - Main: Sanitation (remove infected leaves), avoid wounding; consult extension for bactericide options and varietal resistance.")
        print(" - Alternative: Improve field drainage and reduce nitrogen excess that favors disease.")
    elif tn == "drought_stress":
        print(" - Main: Irrigate where possible; mulch to conserve moisture; schedule water at critical growth stages.")
        print(" - Alternative: Temporary shading for seedlings; reduce other stresses.")
    elif tn == "root_rot":
        print(" - MAIN: Improve soil drainage immediately; reduce watering frequency.")
        print(" - Remove affected plants; apply recommended fungicide to soil if advised by your extension officer.")
        print(" - Use raised beds and ensure proper field drainage channels to prevent recurrence.")
    elif tn == "brown_planthopper_infestation":
        print(" - Main: Identify BPH; follow IPM: avoid unnecessary broad-spectrum sprays, use recommended selective insecticides if thresholds exceeded.")
        print(" - Alternative: Manage nitrogen to avoid lush growth; maintain field bunds; encourage natural enemies.")
    elif tn == "tea_fungal_infection" or tn == "blister_blight":
        print(" - Main: Prune affected shoots, improve aeration; apply recommended fungicides per Tea Board guidance.")
        print(" - Alternative: Sanitation and canopy management to reduce humidity.")
    elif tn == "tea_nutrient_deficiency":
        print(" - Main: Apply balanced NPK and Mg as per leaf analysis or local recommendations.")
        print(" - Alternative: Mulch and organic manures to improve soil fertility.")
    elif tn == "red_palm_weevil":
        print(" - Main: Immediately consult coconut extension; use pheromone traps and recommended trunk treatments.")
        print(" - Alternative: Field sanitation; destroy severely infested palms under guidance.")
    elif tn == "nutrient_deficiency_general":
        print(" - Main: Apply balanced fertilizer based on crop and soil test; ensure adequate micronutrients if needed.")
        print(" - Alternative: Organic amendments/compost; check pH and correct with lime if acidic.")
    elif tn == "leaf_curl_virus_complex":
        print(" - Main: Manage vector (whiteflies) using IPM: yellow sticky traps, reflective mulches, selective insecticides if needed.")
        print(" - Alternative: Remove infected plants early; use tolerant varieties; practice crop rotation.")
    elif tn == "bacterial_wilt":
        print(" - CRITICAL: Remove and destroy infected plants immediately; do NOT compost.")
        print(" - Improve drainage with raised beds; rotate 3–4 years with non-solanaceous crops.")
        print(" - Disinfect tools; avoid overwatering; use resistant/tolerant varieties if available.")
    elif tn == "pest_infestation":
        print(" - Main: Identify pest species; apply IPM measures (handpicking, neem-based products, biocontrols).")
        print(" - Alternative: Encourage natural predators; maintain field hygiene.")
    elif tn == "unknown_issue":
        print(" - Observational: Check recent inputs (fertilizer, irrigation), weather, and consult local extension.")
    else:
        print(" - General: Check soil moisture, observe pests/diseases, consider soil/leaf tests, consult local extension.")

    if top_cf < 0.5:
        print("\nConfidence is relatively low. To increase confidence:")
        print(" - Measure soil moisture and nutrient status (simple kits or lab).")
        print(" - Inspect for pests thoroughly (leaf undersides, stems, base).")
        print(" - Re-run consultation and answer any skipped questions.")


def print_diagnosis_full(
    engine: EcoFarmEngine,
    sorted_diags: List[Tuple[str, float]],
    asked_keys: List[str] | None,
    skipped_keys: List[str] | None,
    answered_keys: List[str] | None,
):
    # Primary diagnosis
    top_name, raw_cf = sorted_diags[0]

    asked_keys = asked_keys or []
    skipped_keys = skipped_keys or []
    answered_keys = answered_keys or []

    # Uncertainty adjustments
    critical = engine.critical_questions
    # missing = asked but neither answered nor skipped
    missing_critical = sum(
        1 for k, v in critical.items()
        if v and (not asked_keys or k in asked_keys) and (k not in set(answered_keys)) and (k not in set(skipped_keys))
    )
    skipped_critical = sum(1 for k in skipped_keys if critical.get(k, False))

    adjusted_cf = raw_cf
    for _ in range(missing_critical):
        adjusted_cf *= 0.80  # -20% each
    for _ in range(skipped_critical):
        adjusted_cf *= 0.75  # -25% each

    print()
    print("✅ EcoFarm Advisor Result")
    print("--------------------------")
    print(f"🩺 Primary Diagnosis: {top_name.replace('_',' ').title()}")
    print(f"   → Raw Confidence: {raw_cf*100:.0f}%")
    print(f"   → Adjusted for uncertainty (missing/skipped answers): {adjusted_cf*100:.0f}%\n")

    # Alternatives
    if len(sorted_diags) > 1:
        print("🔄 Alternative Possibilities:")
        for name, cf in sorted_diags[1:5]:
            print(f" - {name.replace('_',' ').title()} ({cf*100:.0f}% confidence)")
        print()

    # Reasoning
    print("🧠 Reasoning Path:")
    if engine.rule_contributions:
        for rn, cf in engine.rule_contributions:
            print(f" - Rule '{rn}' contributed {cf*100:.0f}% certainty.")
    elif engine.triggered_rules:
        for rn, ev in engine.triggered_rules:
            print(f" - Rule '{rn}' matched (evidence: {ev}).")
    else:
        print(" - Diagnosis based on default or single observed symptom.")

    # Uncertainty explanation
    if missing_critical or skipped_critical:
        print(f"\n⚠️ Uncertainty Adjustments:")
        if missing_critical:
            print(f" - {missing_critical} critical question(s) unanswered → confidence reduced by 20% each.")
        if skipped_critical:
            print(f" - {skipped_critical} critical question(s) skipped → confidence reduced by 25% each.")
    else:
        print("\n✅ All key questions answered. Confidence not reduced.")

    # Recommendations
    print("\n🌿 Recommendations & Alternatives:")
    print_recommendations(top_name, raw_cf)

    # Confidence summary
    if adjusted_cf < 0.60:
        print("\n⚠️ Overall confidence is low. Collect more observations or consult your local Agriculture Extension Officer.")
    else:
        print("\n📌 Confidence sufficient for initial field treatment. Monitor results and consult professionals if symptoms persist.")

    print("\n🌾 Thank you for using EcoFarm Advisor!")


# ---------- Application wrappers ----------
def run_engine_with_answers(
    crop: str,
    answers: Dict[str, str],
    skipped_keys: List[str] | None = None,
    *,
    asked_keys: List[str] | None = None,
    answered_keys: List[str] | None = None,
):
    engine = EcoFarmEngine()
    engine.reset()
    engine.declare(Crop(crop=crop))

    for key, val in answers.items():
        # normalize yellow variants
        v = val
        if key == "leaf_color" and v not in ["normal", "green", "yellow"]:
            if "yellow" in v:
                v = "yellow"
        engine.declare(Symptom(name=key, value=v))

    print("\nAnalyzing... please wait.\n")
    engine.run()

    sorted_diags = render_diagnoses(engine)
    if not sorted_diags:
        print("No diagnosis could be made. Try answering more questions or contact local agri extension.")
        return

    # Save uncertainty context into engine
    engine.asked = asked_keys or []
    engine.skipped = skipped_keys or []

    # Prefer explicit answered_keys from caller; else derive from answers
    derived_answered = list(answers.keys())
    answered_keys = answered_keys or derived_answered

    print_diagnosis_full(engine, sorted_diags, asked_keys, skipped_keys, answered_keys)


def run_ecofarm_cli():
    print("Welcome to EcoFarm Advisor (Sri Lanka). I will try to help with crop problems.")
    print("Type answers exactly as suggested. You can type 'skip' to skip any question.\n")

    # Enforce crop selection (mandatory); allow limited retries and exit gracefully if skipped
    crop_attempts = 0
    crop: str | None = None
    allowed_crops = ["paddy", "tea", "coconut", "vegetable", "other"]

    while crop is None and crop_attempts < 3:
        crop = prompt_input(
            "What crop? (paddy/tea/coconut/vegetable/other)",
            choices=allowed_crops,
            max_invalid_attempts=1,
        )
        crop_attempts += 1

        if crop == "skip":
            print("❌ Crop type is essential for diagnosis. Please specify your crop.")
            crop = None
        elif crop and crop not in allowed_crops:
            print(f"❌ '{crop}' is not a supported crop type. Please choose from the list.")
            crop = None

    # If still no crop after attempts, exit gracefully
    if crop is None or crop == "skip":
        print("\n" + "=" * 50)
        print("❌ UNABLE TO PROVIDE DIAGNOSIS")
        print("=" * 50)
        print("Crop type is essential for accurate diagnosis.")
        print("Please restart and specify your crop (paddy, tea, coconut, or vegetable).")
        print("\nFor immediate assistance, contact:")
        print("• Sri Lanka Department of Agriculture: 0112 065 065")
        print("• Your local Agriculture Extension Officer")
        print("=" * 50)
        return

    # Common and a few crop-specific prompts; user can skip any
    questions: List[Tuple[str, str, List[str] | None]] = [
        ("leaf_color", "Leaf color (normal/green/yellow):", ["normal", "green", "yellow"]),
        (
            "leaf_spots",
            "Any leaf spots? (none/brown_spots/black_spots/water_soaked/circular_blight):",
            ["none", "brown_spots", "black_spots", "water_soaked", "circular_blight"],
        ),
        ("wilting", "Are plants wilting? (yes/no):", ["yes", "no"]),
        ("soil_moisture", "Soil moisture (dry/normal/wet):", ["dry", "normal", "wet"]),
        ("visible_pests", "Do you see visible pests on plants? (yes/no):", ["yes", "no"]),
        ("stunted_growth", "Is growth stunted? (yes/no):", ["yes", "no"]),
        ("leaf_curl", "Leaf curl/twisting present? (yes/no):", ["yes", "no"]),
        # Coconut-specific clue, harmless to skip for other crops
        (
            "top_bunches_dead",
            "Coconut: are topmost bunches/leaves dead? (yes/no):",
            ["yes", "no"],
        ),
        (
            "trunk_damage",
            "Coconut: trunk holes or oozing sap? (none/holes_or_ooze):",
            ["none", "holes_or_ooze"],
        ),
    ]

    answers: Dict[str, str] = {}
    skipped: List[str] = []
    asked_keys: List[str] = [q[0] for q in questions]
    answered_keys: List[str] = []
    for key, prompt, choices in questions:
        ans = prompt_input(prompt, choices=choices)
        if ans == "skip":
            print(f"Skipped {key}.")
            skipped.append(key)
            continue
        if key == "leaf_color" and ans not in ["normal", "green", "yellow"]:
            if "yellow" in ans:
                ans = "yellow"
        # map "none" to explicit neutral facts only when helpful; otherwise, omit
        if key in {"leaf_spots", "trunk_damage"} and ans == "none":
            # do not declare a negative fact; we keep it out
            answered_keys.append(key)
        else:
            answers[key] = ans
            answered_keys.append(key)

    run_engine_with_answers(
        crop,
        answers,
        skipped_keys=skipped,
        asked_keys=asked_keys,
        answered_keys=answered_keys,
    )


def run_demo():
    print("Running demo scenario (Paddy: yellow leaves, dry soil, wilting, no pests)...")
    demo_answers = {
        "leaf_color": "yellow",
        "soil_moisture": "dry",
        "wilting": "yes",
        "visible_pests": "no",
        "leaf_spots": "none",
        "stunted_growth": "no",
        "leaf_curl": "no",
    }
    demo_asked = [
        "leaf_color",
        "leaf_spots",
        "wilting",
        "soil_moisture",
        "visible_pests",
        "stunted_growth",
        "leaf_curl",
        "top_bunches_dead",
        "trunk_damage",
    ]
    demo_answered = [
        "leaf_color",
        "soil_moisture",
        "wilting",
        "visible_pests",
        "leaf_spots",  # answered as 'none'
        "stunted_growth",
        "leaf_curl",
    ]
    run_engine_with_answers(
        "paddy",
        demo_answers,
        skipped_keys=["top_bunches_dead", "trunk_damage"],
        asked_keys=demo_asked,
        answered_keys=demo_answered,
    )


if __name__ == "__main__":
    try:
        if "--demo" in sys.argv:
            run_demo()
        else:
            run_ecofarm_cli()
    except KeyboardInterrupt:
        print("\nSession ended. Goodbye.")
        sys.exit(0)
