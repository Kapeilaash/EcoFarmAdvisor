"""Engine core wrapper for EcoFarm Advisor.
Provides a clean function interface for backend/frontend usage.
"""
from typing import Dict, List, Tuple, Any

import collections, collections.abc
if not hasattr(collections, "Mapping"):
    collections.Mapping = collections.abc.Mapping

from ecofarm_advisor import EcoFarmEngine, Symptom, Crop
from ecofarm_advisor import render_diagnoses


def diagnose(crop: str, answers: Dict[str, str]) -> Dict[str, Any]:
    """Run the knowledge engine with provided crop and answers.

    Args:
        crop: crop name (e.g., 'paddy', 'tea', 'coconut', 'vegetable')
        answers: dict of symptom name -> value, only provide keys the user answered

    Returns:
        {
          "diagnoses": [{"name": str, "cf": float}],  # sorted desc
          "triggered_rules": [{"rule": str, "evidence": str}],
          "top": {"name": str, "cf": float} | None
        }
    """
    engine = EcoFarmEngine()
    engine.reset()
    engine.declare(Crop(crop=crop))

    # Declare provided facts only
    for key, val in answers.items():
        v = val
        if key == "leaf_color" and v not in ["normal", "green", "yellow"]:
            if "yellow" in v:
                v = "yellow"
        engine.declare(Symptom(name=key, value=v))

    engine.run()

    sorted_diags: List[Tuple[str, float]] = render_diagnoses(engine)
    top = {"name": sorted_diags[0][0], "cf": sorted_diags[0][1]} if sorted_diags else None
    result = {
        "diagnoses": [{"name": n, "cf": cf} for n, cf in sorted_diags],
        "triggered_rules": [{"rule": r, "evidence": e} for r, e in engine.triggered_rules],
        "top": top,
    }
    return result
