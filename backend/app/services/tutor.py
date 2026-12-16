import json
import re
from typing import Any, Optional
from app.db.database import get_conn
from app.services.gemini_client import generate_with_fallback
from app.services.vector_store import search_chunks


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


def _timestamp_to_seconds(ts: Optional[str]) -> int:
    if not ts:
        return 0
    parts = ts.strip().split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except ValueError:
        pass
    return 0


def _build_open_url(chunk: dict[str, Any]) -> str:
    base = f"/api/ingest/files/{chunk['source_name']}"
    if chunk["source_type"] == "pdf" and chunk.get("page_number"):
        return f"{base}#page={chunk['page_number']}"
    if chunk["source_type"] == "video" and chunk.get("timestamp_start"):
        secs = _timestamp_to_seconds(chunk["timestamp_start"])
        return f"{base}#t={secs}"
    return base


def _get_student_mastery(student_id: str, topic_names: list[str]) -> dict[str, float]:
    if not topic_names:
        return {}
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT topic_name, p_know FROM mastery WHERE student_id = ?",
            (student_id,),
        ).fetchall()
    mastery_map = {r["topic_name"]: round(r["p_know"], 2) for r in rows}
    return {t: mastery_map.get(t, 0.25) for t in topic_names}


def _generate_outside_answer(question: str, language: str) -> tuple[str, str]:
    lang_note = (
        "Explain in clear Hinglish (English technical terms with simple Hindi explanation)."
        if language == "hi-en"
        else "Explain clearly and concisely in English using Markdown bullet points."
    )
    return generate_with_fallback(
        f"{lang_note}\nProvide a helpful general-knowledge answer (explicitly outside the uploaded course material) to: {question}"
    )


def ask_tutor(
    question: str,
    student_id: str = "demo_student",
    topic_filter: Optional[str] = None,
    allow_outside_knowledge: bool = False,
    language: str = "en",
) -> dict[str, Any]:
    chunks = search_chunks(question, top_k=4, topic_filter=topic_filter)

    if not chunks or chunks[0]["score"] < 0.40:
        outside_note = ""
        model_used = "none"
        if allow_outside_knowledge:
            outside_note, model_used = _generate_outside_answer(question, language)
        return {
            "covered": False,
            "answer": "This question is not covered in your uploaded course materials. Please upload relevant lectures, slides, or textbook chapters, or enable 'Allow Outside Knowledge' for a general explanation.",
            "outside_knowledge": outside_note,
            "citations": [],
            "mastery_context": {},
            "model_used": model_used,
        }

    matched_topics = list({c["topic_name"] for c in chunks if c.get("topic_name")})
    mastery_context = _get_student_mastery(student_id, matched_topics)

    excerpts_block = []
    for idx, c in enumerate(chunks, start=1):
        visual = f"\nVisual/Diagram Info: {c['visual_summary'][:300]}" if c.get("visual_summary") else ""
        excerpts_block.append(
            f"[{idx}] Source: {c['source_name']} ({c['location_label']}) | Topic: {c['topic_name']}\n"
            f"Content: {c['content_text'][:900]}{visual}"
        )

    lang_note = (
        "Explain in clear Hinglish (English technical terms with simple Hindi explanation)."
        if language == "hi-en"
        else "Explain in clear, structured English using Markdown headings or bullet points where helpful."
    )

    system_prompt = f"""You are a strictly source-grounded AI Study Companion.
Rules:
1. Answer ONLY using the numbered Course Excerpts provided below.
2. Cite excerpts inline using [1], [2], etc. whenever you state a fact from them.
3. If the excerpts do NOT contain enough information to answer the question, set "covered": false and state clearly what is missing. Never invent facts or pretend outside knowledge came from the course.
4. Adapt explanation depth to student mastery (0.0 = beginner, 1.0 = mastered): {json.dumps(mastery_context)}.
5. {lang_note}

Return ONLY valid JSON:
{{
  "covered": true,
  "answer": "Your cited Markdown explanation with [1], [2]...",
  "used_indices": [1, 2],
  "follow_up_tip": "1 short study tip"
}}"""

    user_prompt = f"""Student Question: {question}

Course Excerpts:
{chr(10).join(excerpts_block)}"""

    raw, model_used = generate_with_fallback(
        user_prompt,
        system_instruction=system_prompt,
        response_mime_type="application/json",
        temperature=0.15,
    )
    parsed = _clean_json(raw)
    covered = bool(parsed.get("covered", True))

    used_indices = parsed.get("used_indices") or list(range(1, len(chunks) + 1))
    citations = []
    for idx in used_indices:
        if 1 <= idx <= len(chunks):
            c = chunks[idx - 1]
            citations.append({
                "index": idx,
                "source_name": c["source_name"],
                "source_type": c["source_type"],
                "location_label": c["location_label"],
                "page_number": c["page_number"],
                "slide_number": c["slide_number"],
                "timestamp_start": c["timestamp_start"],
                "timestamp_end": c["timestamp_end"],
                "topic_name": c["topic_name"],
                "excerpt": c["content_text"][:260],
                "visual_summary": c["visual_summary"][:200] if c.get("visual_summary") else "",
                "open_url": _build_open_url(c),
                "score": c["score"],
            })

    outside_note = ""
    if not covered and allow_outside_knowledge:
        outside_note, model_used = _generate_outside_answer(question, language)

    return {
        "covered": covered,
        "answer": parsed.get("answer", ""),
        "follow_up_tip": parsed.get("follow_up_tip", ""),
        "outside_knowledge": outside_note,
        "citations": citations if covered else [],
        "mastery_context": mastery_context,
        "model_used": model_used,
    }
