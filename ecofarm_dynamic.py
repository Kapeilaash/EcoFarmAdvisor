"""
EcoFarm Advisor (Dynamic Dialogue)

Asks one question at a time and adapts the next question based on previous
answers. Stops when confidence is high enough or when questions are exhausted.

Run:
  python ecofarm_dynamic.py             # interactive
  python ecofarm_dynamic.py --auto paddy,yellow,none,yes   # scripted answers for smoke test
"""
import collections, collections.abc
if not hasattr(collections, "Mapping"):
    collections.Mapping = collections.abc.Mapping

from experta import KnowledgeEngine, Fact, Rule, Field, NOT, AS, TEST
import sys
from typing import List, Dict


# --- Optional auto-answer queue for testing ---
AUTO_QUEUE: List[str] | None = None


def _get_next_auto() -> str | None:
    global AUTO_QUEUE
    if AUTO_QUEUE and len(AUTO_QUEUE) > 0:
        return AUTO_QUEUE.pop(0)
    return None


def prompt_input(prompt: str, choices: List[str] | None = None) -> str:
    """Prompt user for input with optional choices; supports 'skip' and --auto queue."""
    while True:
        auto = _get_next_auto()
        if auto is not None:
            ans = str(auto).strip().lower()
            print(f"{prompt} {ans}")
        else:
            ans = input(prompt + " ").strip().lower()

        if ans == "":
            print("Please enter a value or type 'skip'.")
            if auto is not None:
                # auto provided empty -> treat as skip
                return "skip"
            continue
        if ans == "skip":
            return "skip"
        if choices and ans not in choices:
            print("Invalid choice. Options:", ", ".join(choices), "or 'skip'.")
            if auto is not None:
                # invalid auto -> treat as skip to continue
                return "skip"
            continue
        return ans


class Crop(Fact):
    pass


class Symptom(Fact):
    pass


class Question(Fact):
    pass


class Diagnosis(Fact):
    pass


# A Tick fact signals that we should re-evaluate confidence now
class Tick(Fact):
    pass


def combine_cfs(cfs: List[float]) -> float:
    prod = 1.0
    for c in cfs:
        try:
            c = float(c)
        except Exception:
            continue
        c = max(0.0, min(1.0, c))
        prod *= (1.0 - c)
    return 1.0 - prod


class EcoFarmDynamic(KnowledgeEngine):
    def __init__(self):
        super().__init__()
        self.triggered_rules: List[str] = []
        self.questions_asked: List[str] = []
        self.diagnoses: Dict[str, List[float]] = {}

    # Start by asking the first question (crop)
    @Rule()
    def start(self):
        self.declare(Question(name="crop"))

    # Ask crop
    @Rule(Question(name="crop"), salience=200)
    def ask_crop(self):
        ans = prompt_input(
            "Hi! I'm EcoFarm Advisor. What crop are you growing? (paddy/tea/coconut/vegetable)",
            choices=["paddy", "tea", "coconut", "vegetable"],
        )
        if ans == "skip":
            print("Skipping crop selection — cannot continue without crop. Exiting.")
            sys.exit(0)
        self.declare(Crop(crop=ans))
        self.questions_asked.append("crop")
        # Next universal question
        self.declare(Question(name="leaf_color"))
        self.declare(Tick())

    # Ask leaf color (universal)
    @Rule(Question(name="leaf_color"), salience=180)
    def ask_leaf_color(self):
        ans = prompt_input("What is the leaf color? (green/yellow/other)")
        if ans != "skip":
            # normalize some variants
            if "yellow" in ans:
                ans = "yellow"
            elif ans not in ["green", "yellow", "other"]:
                ans = "other"
            self.declare(Symptom(name="leaf_color", value=ans))
        else:
            print("Skipped leaf color.")
        self.questions_asked.append("leaf_color")
        # candidate follow-up
        self.declare(Question(name="leaf_spots"))
        self.declare(Tick())

    # Ask leaf spots if not already known
    @Rule(Question(name="leaf_spots"), salience=160)
    def ask_leaf_spots(self):
        ans = prompt_input(
            "Do you notice any leaf spots? (none/brown_spots/black_spots/water_soaked)",
            choices=["none", "brown_spots", "black_spots", "water_soaked"],
        )
        if ans != "skip":
            self.declare(Symptom(name="leaf_spots", value=ans))
        self.questions_asked.append("leaf_spots")
        # Next
        self.declare(Question(name="wilting"))
        self.declare(Tick())

    # Ask wilting if not provided
    @Rule(Question(name="wilting"), salience=140)
    def ask_wilting(self):
        ans = prompt_input("Are plants wilting? (yes/no)", choices=["yes", "no"]) 
        if ans != "skip":
            self.declare(Symptom(name="wilting", value=ans))
        self.questions_asked.append("wilting")
        # Next
        self.declare(Question(name="soil_moisture"))
        self.declare(Tick())

    # Ask soil moisture late if still uncertain
    @Rule(Question(name="soil_moisture"), salience=120)
    def ask_soil_moisture(self):
        ans = prompt_input("Soil moisture? (dry/normal/wet)", choices=["dry", "normal", "wet"]) 
        if ans != "skip":
            self.declare(Symptom(name="soil_moisture", value=ans))
        self.questions_asked.append("soil_moisture")
        self.declare(Tick())
        # As a safety net, attempt finalization now
        self._finalize_now()

    # --- Diagnosis rules (examples) ---
    @Rule(Crop(crop="paddy"), Symptom(name="leaf_color", value="yellow"))
    def paddy_yellow(self):
        self.triggered_rules.append("paddy_yellow")
        self.diagnoses.setdefault("nitrogen_deficiency", []).append(0.60)
        self.diagnoses.setdefault("paddy_water_stress", []).append(0.45)
        self.declare(Diagnosis(name="nitrogen_deficiency", cf=0.60))
        self.declare(Diagnosis(name="paddy_water_stress", cf=0.45))
        self.declare(Tick())

    @Rule(Crop(crop="paddy"), Symptom(name="leaf_spots", value="brown_spots"))
    def paddy_fungal(self):
        self.triggered_rules.append("paddy_fungal")
        self.diagnoses.setdefault("paddy_fungal_disease", []).append(0.75)
        self.declare(Diagnosis(name="paddy_fungal_disease", cf=0.75))
        self.declare(Tick())

    @Rule(Crop(crop="paddy"), Symptom(name="wilting", value="yes"))
    def paddy_wilt(self):
        self.triggered_rules.append("paddy_wilt")
        self.diagnoses.setdefault("drought_stress", []).append(0.70)
        self.diagnoses.setdefault("root_rot", []).append(0.60)
        self.declare(Diagnosis(name="drought_stress", cf=0.70))
        self.declare(Diagnosis(name="root_rot", cf=0.60))
        self.declare(Tick())

    @Rule(Symptom(name="soil_moisture", value="dry"), Crop(crop="paddy"))
    def paddy_dry(self):
        self.triggered_rules.append("paddy_dry")
        self.diagnoses.setdefault("drought_stress", []).append(0.80)
        self.declare(Diagnosis(name="drought_stress", cf=0.80))
        self.declare(Tick())

    @Rule(Symptom(name="soil_moisture", value="wet"), Crop(crop="paddy"))
    def paddy_wet(self):
        self.triggered_rules.append("paddy_wet")
        self.diagnoses.setdefault("root_rot", []).append(0.70)
        self.declare(Diagnosis(name="root_rot", cf=0.70))
        self.declare(Tick())

    @Rule(Crop(crop="tea"), Symptom(name="leaf_color", value="yellow"))
    def tea_yellow(self):
        self.triggered_rules.append("tea_yellow")
        self.diagnoses.setdefault("tea_nutrient_deficiency", []).append(0.65)
        self.declare(Diagnosis(name="tea_nutrient_deficiency", cf=0.65))
        self.declare(Tick())

    @Rule(Crop(crop="tea"), Symptom(name="leaf_spots", value="black_spots"))
    def tea_fungal(self):
        self.triggered_rules.append("tea_fungal")
        self.diagnoses.setdefault("tea_fungal_infection", []).append(0.80)
        self.declare(Diagnosis(name="tea_fungal_infection", cf=0.80))
        self.declare(Tick())

    @Rule(Crop(crop="coconut"), Symptom(name="wilting", value="yes"))
    def coconut_rot(self):
        self.triggered_rules.append("coconut_rot")
        self.diagnoses.setdefault("bud_rot", []).append(0.80)
        self.declare(Diagnosis(name="bud_rot", cf=0.80))
        self.declare(Tick())

    # --- Check confidence after state changes ---
    @Rule(AS.c << Crop(crop=Field(str)), AS.t << Tick(), salience=50)
    def maybe_finalize(self, c, t):
        # Retract the tick to avoid repeated firings for the same tick
        self.retract(t)
        if not self.diagnoses:
            return
        combined = {k: combine_cfs(v) for k, v in self.diagnoses.items()}
        name, cf = max(combined.items(), key=lambda x: x[1])
        # Stop if confident or already asked enough
        if cf >= 0.60 or len(self.questions_asked) >= 6:
            self.print_diagnosis(name, cf)
            sys.exit(0)
        else:
            print(f"Current confidence is {cf*100:.0f}%. Asking a follow-up...\n")
            # simple heuristic: if moisture not asked yet, ensure it's queued
            if "soil_moisture" not in self.questions_asked:
                self.declare(Question(name="soil_moisture"))
            # queue pest question late
            if "visible_pests" not in self.questions_asked:
                self.declare(Question(name="visible_pests"))

    @Rule(Question(name="visible_pests"), NOT(Symptom(name="visible_pests", value=Field(str))), salience=100)
    def ask_visible_pests(self):
        ans = prompt_input("Do you see visible pests? (yes/no)", choices=["yes", "no"]) 
        if ans != "skip":
            self.declare(Symptom(name="visible_pests", value=ans))
        self.questions_asked.append("visible_pests")
        self.declare(Tick())

    @Rule(Symptom(name="visible_pests", value="yes"))
    def generic_pest(self):
        self.triggered_rules.append("generic_pest")
        self.diagnoses.setdefault("pest_infestation", []).append(0.85)
        self.declare(Diagnosis(name="pest_infestation", cf=0.85))
        self.declare(Tick())

    # --- Output ---
    def print_diagnosis(self, name: str, cf: float):
        print("\n✅ EcoFarm Diagnosis Complete:")
        print(f"Likely problem: {name.replace('_', ' ').title()} (confidence {cf*100:.0f}%)\n")

        print("🔍 Explanation (rules fired):")
        for rule in self.triggered_rules:
            print(f" - {rule}")

        print("\n💡 Recommendations:")
        tn = name
        if tn == "nitrogen_deficiency":
            print("Apply recommended nitrogen (e.g., urea) in split doses; consider soil/leaf test.")
            print("Alternative: compost/green manure; foliar feed if available.")
        elif tn in ("paddy_fungal_disease",):
            print("Remove infected leaves; improve drainage; follow local guidance for fungicides.")
            print("Alternative: resistant varieties; crop rotation; spacing.")
        elif tn == "drought_stress":
            print("Irrigate as possible; mulch to conserve moisture; avoid midday transplanting.")
        elif tn == "root_rot":
            print("Improve drainage; avoid prolonged flooding; fungicide if advised.")
        elif tn == "tea_nutrient_deficiency":
            print("Apply balanced NPK+Mg as per leaf analysis or local recommendations.")
        elif tn == "tea_fungal_infection":
            print("Prune affected shoots; improve aeration; apply recommended fungicides.")
        elif tn == "bud_rot":
            print("Consult coconut extension urgently; sanitation and recommended treatments.")
        else:
            print("General: Check soil moisture, pests/diseases; consult extension if uncertain.")

        print("\nIf uncertain, contact your local Sri Lankan Agriculture Extension Officer.")

    def _finalize_now(self):
        if not self.diagnoses:
            return
        combined = {k: combine_cfs(v) for k, v in self.diagnoses.items()}
        if not combined:
            return
        name, cf = max(combined.items(), key=lambda x: x[1])
        self.print_diagnosis(name, cf)
        sys.exit(0)


if __name__ == "__main__":
    # Parse --auto answers if provided
    if "--auto" in sys.argv:
        idx = sys.argv.index("--auto")
        if idx + 1 < len(sys.argv):
            AUTO_QUEUE = [x.strip() for x in sys.argv[idx + 1].split(",")]
        else:
            AUTO_QUEUE = []

    engine = EcoFarmDynamic()
    engine.reset()
    try:
        engine.run()
    except KeyboardInterrupt:
        print("\nSession ended.")
        sys.exit(0)
