from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.services.tutor import ask_tutor

router = APIRouter(prefix="/api/tutor", tags=["Tutor"])


class TutorAskRequest(BaseModel):
    question: str
    student_id: str = "demo_student"
    topic_filter: Optional[str] = None
    allow_outside_knowledge: bool = False
    language: str = "en"


@router.post("/ask")
def tutor_ask(payload: TutorAskRequest):
    if not payload.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")
    try:
        return ask_tutor(
            question=payload.question,
            student_id=payload.student_id,
            topic_filter=payload.topic_filter,
            allow_outside_knowledge=payload.allow_outside_knowledge,
            language=payload.language,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
