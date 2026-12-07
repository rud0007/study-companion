import json
from typing import Any
from app.db.database import get_conn

DEFAULT_P_KNOW = 0.25
P_TRANSIT = 0.15
P_SLIP = 0.10


def ensure_student(student_id: str, name: str = "Student") -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO students (id, name) VALUES (?, ?)",
            (student_id, name),
        )


def get_mastery_map(student_id: str) -> dict[str, dict[str, Any]]:
    ensure_student(student_id)
    with get_conn() as conn:
        topics = conn.execute("SELECT name, prerequisites_json FROM topics").fetchall()
        rows = conn.execute(
            "SELECT topic_name, p_know, attempts, correct_count, last_updated FROM mastery WHERE student_id = ?",
            (student_id,),
        ).fetchall()

    existing = {r["topic_name"]: dict(r) for r in rows}
    result: dict[str, dict[str, Any]] = {}
    for t in topics:
        tname = t["name"]
        if tname in existing:
            info = existing[tname]
            info["prerequisites"] = json.loads(t["prerequisites_json"] or "[]")
            result[tname] = info
        else:
            result[tname] = {
                "topic_name": tname,
                "p_know": DEFAULT_P_KNOW,
                "attempts": 0,
                "correct_count": 0,
                "last_updated": None,
                "prerequisites": json.loads(t["prerequisites_json"] or "[]"),
            }
    return result


def update_bkt_mastery(
    student_id: str,
    topic_name: str,
    is_correct: bool,
    question_type: str = "mcq",
) -> float:
    ensure_student(student_id)
    p_guess = 0.25 if question_type == "mcq" else 0.05

    with get_conn() as conn:
        row = conn.execute(
            "SELECT p_know, attempts, correct_count FROM mastery WHERE student_id = ? AND topic_name = ?",
            (student_id, topic_name),
        ).fetchone()

        p_know = row["p_know"] if row else DEFAULT_P_KNOW
        attempts = row["attempts"] if row else 0
        correct_count = row["correct_count"] if row else 0

        if is_correct:
            num = p_know * (1.0 - P_SLIP)
            den = num + (1.0 - p_know) * p_guess
        else:
            num = p_know * P_SLIP
            den = num + (1.0 - p_know) * (1.0 - p_guess)

        p_obs = num / den if den > 0 else p_know
        p_next = p_obs + (1.0 - p_obs) * P_TRANSIT
        p_next = round(max(0.05, min(0.99, p_next)), 4)

        conn.execute(
            """
            INSERT INTO mastery (student_id, topic_name, p_know, attempts, correct_count, last_updated)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(student_id, topic_name) DO UPDATE SET
                p_know=excluded.p_know,
                attempts=excluded.attempts,
                correct_count=excluded.correct_count,
                last_updated=CURRENT_TIMESTAMP
            """,
            (
                student_id,
                topic_name,
                p_next,
                attempts + 1,
                correct_count + (1 if is_correct else 0),
            ),
        )
    return p_next


def get_student_dashboard(student_id: str) -> dict[str, Any]:
    mastery_map = get_mastery_map(student_id)
    topics_list = list(mastery_map.values())

    is_new_student = all(t["attempts"] == 0 for t in topics_list)
    weak_topics = [t["topic_name"] for t in topics_list if t["p_know"] < 0.50]
    mastered_topics = [t["topic_name"] for t in topics_list if t["p_know"] >= 0.75]

    recommended_next = None
    for t in sorted(topics_list, key=lambda x: x["p_know"]):
        if t["p_know"] < 0.75:
            prereqs = t.get("prerequisites", [])
            prereqs_met = all(
                mastery_map.get(p, {}).get("p_know", 0.25) >= 0.50
                for p in prereqs
                if p in mastery_map
            )
            if prereqs_met or not prereqs:
                recommended_next = t["topic_name"]
                break
    if not recommended_next and topics_list:
        recommended_next = min(topics_list, key=lambda x: x["p_know"])["topic_name"]

    avg_mastery = (
        round(sum(t["p_know"] for t in topics_list) / len(topics_list), 3)
        if topics_list
        else 0.0
    )

    return {
        "student_id": student_id,
        "is_new_student": is_new_student,
        "average_mastery": avg_mastery,
        "weak_topics": weak_topics,
        "mastered_topics": mastered_topics,
        "recommended_next_topic": recommended_next,
        "topics": topics_list,
    }
