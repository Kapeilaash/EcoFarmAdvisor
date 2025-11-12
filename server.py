from typing import Dict, Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from engine_core import diagnose
from ecofarm_advisor import print_recommendations
from dialogue_engine import start_session, answer as dialogue_answer


class DiagnoseRequest(BaseModel):
    crop: str
    answers: Dict[str, str] = {}

    @field_validator("crop")
    @classmethod
    def validate_crop(cls, v: str) -> str:
        allowed = {"paddy", "tea", "coconut", "vegetable", "other"}
        v2 = v.strip().lower()
        if v2 not in allowed:
            raise ValueError(f"Invalid crop '{v}'. Allowed: {', '.join(sorted(allowed))}")
        return v2


class DiagnoseResponse(BaseModel):
    diagnoses: list
    triggered_rules: list
    top: Dict[str, Any] | None
    recommendations: list[str]


app = FastAPI(title="EcoFarm Advisor API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _health_llm_impl():
    # Returns whether Gemini is available (valid key and SDK)
    try:
        from llm_gemini import has_gemini  # local import to avoid import cycle at startup
        return {"gemini": bool(has_gemini())}
    except Exception:
        return {"gemini": False}


@app.get("/health/llm")
def health_llm():
    return _health_llm_impl()


@app.get("/api/health/llm")
def health_llm_api():
    return _health_llm_impl()


@app.post("/diagnose", response_model=DiagnoseResponse)
def api_diagnose(payload: DiagnoseRequest):
    try:
        result = diagnose(payload.crop, payload.answers)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Build recommendations from top diagnosis using existing helper
    rec_lines: list[str] = []
    if result.get("top"):
        # Capture print output of print_recommendations into lines
        import io, contextlib

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            print_recommendations(result["top"]["name"], result["top"]["cf"])
        # Clean and split lines, drop the leading header line
        text = buf.getvalue().strip()
        # remove the header line if present
        filtered = [line.strip(" -") for line in text.splitlines() if line.strip() and not line.startswith("Recommendations")]
        rec_lines = filtered

    return {
        "diagnoses": result["diagnoses"],
        "triggered_rules": result["triggered_rules"],
        "top": result["top"],
        "recommendations": rec_lines,
    }


@app.post("/dialogue/start")
def dialogue_start():
    return start_session()


class DialogueAnswer(BaseModel):
    session_id: str
    answer: str


@app.post("/dialogue/answer")
def dialogue_next(payload: DialogueAnswer):
    return dialogue_answer(payload.session_id, payload.answer.strip().lower())


# Serve static frontend (index.html at /)
app.mount("/", StaticFiles(directory="web", html=True), name="static")
