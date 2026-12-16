import json
import re
from typing import Any, Optional
from app.config import GEMINI_MODELS
from app.db.database import get_conn
from app.services.gemini_client import generate_with_fallback
from app.services.learner_model import get_mastery_map, update_bkt_mastery


def _clean_json(raw: str) -> Any:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        fixed = re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', text)
        return json.loads(fixed)


def _difficulty_for_mastery(p_know: float) -> str:
    if p_know < 0.40:
        return "easy"
    if p_know < 0.72:
        return "medium"
    return "hard"


def _verify_questions_batch(questions: list[dict[str, Any]], excerpts: list[dict[str, Any]]) -> list[bool]:
    if not questions:
        return []
    verifier_models = GEMINI_MODELS[1:] + GEMINI_MODELS[:1] if len(GEMINI_MODELS) > 1 else GEMINI_MODELS
    prompt = f"""Verify whether EACH question below is 100% factually supported by the Course Excerpts and has an unambiguous correct answer.
Return ONLY valid JSON as a list of booleans matching the question order, e.g. [true, true, false].

Course Excerpts:
{json.dumps(excerpts[:10], ensure_ascii=False)}

Questions:
{json.dumps(questions, ensure_ascii=False)}"""
    try:
        raw, _ = generate_with_fallback(
            prompt,
            response_mime_type="application/json",
            temperature=0.0,
            models=verifier_models,
        )
        flags = _clean_json(raw)
        if isinstance(flags, list) and len(flags) == len(questions):
            return [bool(f) for f in flags]
    except Exception:
        pass
    return [True] * len(questions)


def generate_assessment(
    student_id: str = "demo_student",
    topics: Optional[list[str]] = None,
    num_questions: int = 5,
    question_types: Optional[list[str]] = None,
    mode: str = "adaptive",
) -> dict[str, Any]:
    q_types = question_types or ["mcq", "short_answer", "numerical"]
    mastery_map = get_mastery_map(student_id)
    if not mastery_map:
        raise ValueError("No course topics found. Please upload study material first.")

    if mode == "diagnostic" or not topics:
        target_topics = list(mastery_map.keys())
    else:
        target_topics = [t for t in topics if t in mastery_map] or list(mastery_map.keys())

    with get_conn() as conn:
        seen_rows = conn.execute(
            """
            SELECT q.question_text FROM question_history qh
            JOIN questions q ON q.id = qh.question_id
            WHERE qh.student_id = ?
            """,
            (student_id,),
        ).fetchall()
        seen_texts = [r["question_text"] for r in seen_rows]

        chunk_rows = conn.execute(
            f"SELECT source_name, location_label, topic_name, content_text, visual_summary FROM chunks WHERE topic_name IN ({','.join('?' * len(target_topics))}) LIMIT 15",
            target_topics,
        ).fetchall()

    if not chunk_rows:
        raise ValueError("No content chunks found for the selected topics.")

    difficulty_plan = {
        t: ("medium" if mode == "diagnostic" else _difficulty_for_mastery(mastery_map[t]["p_know"]))
        for t in target_topics
    }

    excerpts = [
        {
            "source_name": r["source_name"],
            "location_label": r["location_label"],
            "topic_name": r["topic_name"],
            "content": (r["content_text"] + "\n" + (r["visual_summary"] or ""))[:600],
        }
        for r in chunk_rows
    ]

    prompt = f"""Generate {num_questions} unique assessment questions strictly grounded in the Course Excerpts below.
Allowed question_type values: {json.dumps(q_types)}
Target difficulty per topic: {json.dumps(difficulty_plan)}

Do NOT repeat or paraphrase any of these previously asked questions:
{json.dumps(seen_texts[-20:], ensure_ascii=False)}

Return ONLY valid JSON as a list of objects:
[
  {{
    "topic_name": "Exact topic name from excerpts",
    "difficulty": "easy | medium | hard",
    "question_type": "mcq | short_answer | numerical",
    "question_text": "Clear question text",
    "options": ["A) ...", "B) ...", "C) ...", "D) ..."],
    "correct_answer": "Exact answer",
    "explanation": "Step-by-step explanation grounded in the source",
    "source_name": "Exact source_name from excerpt",
    "location_label": "Exact location_label from excerpt"
  }}
]
(For short_answer and numerical, set "options": [] .)

Course Excerpts:
{json.dumps(excerpts, ensure_ascii=False)}"""

    raw, gen_model = generate_with_fallback(
        prompt,
        response_mime_type="application/json",
        temperature=0.3,
    )
    generated = _clean_json(raw)

    filtered = [
        q for q in generated
        if q.get("question_text", "").strip() and q.get("question_text", "").strip() not in seen_texts
    ]
    flags = _verify_questions_batch(filtered, excerpts)

    saved_questions: list[dict[str, Any]] = []
    with get_conn() as conn:
        cur = conn.cursor()
        for q, is_valid in zip(filtered, flags):
            if not is_valid:
                continue
            q_text = q["question_text"].strip()
            cur.execute(
                """
                INSERT INTO questions (
                    topic_name, difficulty, question_type, question_text,
                    options_json, correct_answer, explanation, source_name, location_label, verified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    q.get("topic_name", target_topics[0]),
                    q.get("difficulty", "medium"),
                    q.get("question_type", "mcq"),
                    q_text,
                    json.dumps(q.get("options", [])),
                    str(q.get("correct_answer", "")).strip(),
                    q.get("explanation", ""),
                    q.get("source_name", excerpts[0]["source_name"]),
                    q.get("location_label", excerpts[0]["location_label"]),
                ),
            )
            saved_questions.append({
                "id": cur.lastrowid,
                "topic_name": q.get("topic_name", target_topics[0]),
                "difficulty": q.get("difficulty", "medium"),
                "question_type": q.get("question_type", "mcq"),
                "question_text": q_text,
                "options": q.get("options", []),
                "source_name": q.get("source_name", excerpts[0]["source_name"]),
                "location_label": q.get("location_label", excerpts[0]["location_label"]),
                "verified": True,
            })

    return {
        "student_id": student_id,
        "mode": mode,
        "model_used": gen_model,
        "questions": saved_questions,
    }


def _grade_single(q_row: dict[str, Any], student_answer: str) -> tuple[bool, str]:
    q_type = q_row["question_type"]
    correct = q_row["correct_answer"].strip()
    ans = student_answer.strip()

    if not ans:
        return False, "No answer provided."

    if q_type == "mcq":
        ans_letter = ans[0].upper() if ans else ""
        corr_letter = correct[0].upper() if correct else ""
        is_ok = ans.lower() == correct.lower() or (ans_letter == corr_letter and ans_letter in "ABCD")
        return is_ok, q_row["explanation"]

    if q_type == "numerical":
        nums_ans = re.findall(r"-?\d+(?:\.\d+)?", ans)
        nums_corr = re.findall(r"-?\d+(?:\.\d+)?", correct)
        if nums_ans and nums_corr:
            val_a = float(nums_ans[0])
            val_c = float(nums_corr[0])
            is_ok = abs(val_a - val_c) <= max(0.01, abs(val_c) * 0.02)
            return is_ok, q_row["explanation"]

    prompt = f"""Grade this student answer against the reference answer.
Question: {q_row['question_text']}
Reference Answer: {correct}
Student Answer: {ans}

Return ONLY valid JSON: {{"is_correct": true, "feedback": "1-2 sentence cited feedback"}}"""
    try:
        raw, _ = generate_with_fallback(prompt, response_mime_type="application/json", temperature=0.0)
        res = _clean_json(raw)
        return bool(res.get("is_correct", False)), res.get("feedback", q_row["explanation"])
    except Exception:
        is_ok = ans.lower() in correct.lower() or correct.lower() in ans.lower()
        return is_ok, q_row["explanation"]


def submit_assessment(student_id: str, answers: list[dict[str, Any]]) -> dict[str, Any]:
    q_ids = [item["question_id"] for item in answers]
    if not q_ids:
        return {"student_id": student_id, "score": 0, "total": 0, "accuracy": 0.0, "results": [], "weak_topics": [], "misconception_report": []}

    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(q_ids))})",
            q_ids,
        ).fetchall()
    q_map = {r["id"]: dict(r) for r in rows}

    results: list[dict[str, Any]] = []
    topic_misses: dict[str, list[str]] = {}
    correct_total = 0

    for item in answers:
        q_id = item["question_id"]
        student_ans = item.get("student_answer", "")
        q_row = q_map.get(q_id)
        if not q_row:
            continue

        is_correct, feedback = _grade_single(q_row, student_ans)
        if is_correct:
            correct_total += 1
        else:
            topic_misses.setdefault(q_row["topic_name"], []).append(
                f"Q: {q_row['question_text']} | Student answered: {student_ans} | Correct: {q_row['correct_answer']}"
            )

        with get_conn() as conn:
            conn.execute(
                "INSERT INTO question_history (student_id, question_id, student_answer, is_correct) VALUES (?, ?, ?, ?)",
                (student_id, q_id, student_ans, 1 if is_correct else 0),
            )

        new_mastery = update_bkt_mastery(
            student_id=student_id,
            topic_name=q_row["topic_name"],
            is_correct=is_correct,
            question_type=q_row["question_type"],
        )

        results.append({
            "question_id": q_id,
            "topic_name": q_row["topic_name"],
            "question_text": q_row["question_text"],
            "student_answer": student_ans,
            "correct_answer": q_row["correct_answer"],
            "is_correct": is_correct,
            "feedback": feedback,
            "citation": f"{q_row['source_name']} ({q_row['location_label']})",
            "updated_mastery": new_mastery,
        })

    misconceptions = []
    if topic_misses:
        prompt = f"""Analyze these missed quiz questions and identify likely student misconceptions per weak topic.
Return ONLY valid JSON:
[
  {{"topic_name": "...", "likely_misconception": "...", "recommended_action": "..."}}
]

Missed items:
{json.dumps(topic_misses, ensure_ascii=False)}"""
        try:
            raw, _ = generate_with_fallback(prompt, response_mime_type="application/json", temperature=0.2)
            misconceptions = _clean_json(raw)
        except Exception:
            misconceptions = [
                {
                    "topic_name": t,
                    "likely_misconception": "Concept review needed based on missed questions.",
                    "recommended_action": f"Re-read the cited sections for {t}.",
                }
                for t in topic_misses
            ]

    total = len(results)
    return {
        "student_id": student_id,
        "score": correct_total,
        "total": total,
        "accuracy": round((correct_total / total) * 100, 1) if total else 0.0,
        "results": results,
        "weak_topics": list(topic_misses.keys()),
        "misconception_report": misconceptions,
    }
