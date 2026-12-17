from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from app.config import GEMINI_MODELS
from app.db.database import init_db
from app.services.gemini_client import generate_with_fallback
from app.api import assessment, auth, ingest, tutor

init_db()

app = FastAPI(
    title="v1.0 ? BKT + RAG - AI Study Companion API",
    version="0.4.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ingest.router)
app.include_router(tutor.router)
app.include_router(auth.router)
app.include_router(assessment.router)


@app.get("/health")
def health():
    return {"status": "ok", "fallback_models": GEMINI_MODELS}


@app.get("/api/test-gemini")
def test_gemini():
    try:
        text, model_used = generate_with_fallback(
            "Reply with exactly: Gemini connection ready!"
        )
        return {"reply": text, "model_used": model_used}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
