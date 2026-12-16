from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db.database import get_conn
from app.services.assessment import generate_assessment, submit_assessment
from app.services.learner_model import ensure_student, get_student_dashboard

router = APIRouter(tags=["Assessment & Learner Model"])


class GenerateQuizRequest(BaseModel):
    student_id: str
    topics: Optional[list[str]] = None
    num_questions: int = 5
    question_types: Optional[list[str]] = None
    mode: str = "adaptive"


class AnswerItem(BaseModel):
    question_id: int
    student_answer: str


class SubmitQuizRequest(BaseModel):
    student_id: str
    answers: list[AnswerItem]


class CreateStudentRequest(BaseModel):
    student_id: str
    name: Optional[str] = None


@router.get("/api/learner/students")
def list_students():
    with get_conn() as conn:
        rows = conn.execute("SELECT id, name, created_at FROM students ORDER BY created_at ASC").fetchall()
    return {"students": [dict(r) for r in rows]}


@router.post("/api/learner/students")
def create_student(payload: CreateStudentRequest):
    sid = payload.student_id.strip()
    if not sid:
        raise HTTPException(status_code=400, detail="student_id is required")
    ensure_student(sid, payload.name or sid)
    return {"id": sid, "name": payload.name or sid}


@router.post("/api/assessment/generate")
def api_generate_quiz(payload: GenerateQuizRequest):
    try:
        return generate_assessment(
            student_id=payload.student_id,
            topics=payload.topics,
            num_questions=payload.num_questions,
            question_types=payload.question_types,
            mode=payload.mode,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/api/assessment/submit")
def api_submit_quiz(payload: SubmitQuizRequest):
    try:
        return submit_assessment(
            student_id=payload.student_id,
            answers=[a.model_dump() for a in payload.answers],
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/api/learner/dashboard/{student_id}")
def api_learner_dashboard(student_id: str):
    try:
        return get_student_dashboard(student_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
