import json
import math
from typing import Any, Optional
from app.db.database import get_conn
from app.services.gemini_client import embed_texts


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def search_chunks(
    query_text: str,
    top_k: int = 6,
    topic_filter: Optional[str] = None,
    source_type_filter: Optional[str] = None,
) -> list[dict[str, Any]]:
    query_vec = embed_texts([query_text])[0]

    sql = "SELECT * FROM chunks WHERE 1=1"
    params: list[Any] = []
    if topic_filter:
        sql += " AND LOWER(topic_name) = LOWER(?)"
        params.append(topic_filter)
    if source_type_filter:
        sql += " AND source_type = ?"
        params.append(source_type_filter)

    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()

    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        emb = json.loads(row["embedding_json"])
        score = cosine_similarity(query_vec, emb)
        scored.append((
            score,
            {
                "id": row["id"],
                "source_id": row["source_id"],
                "source_type": row["source_type"],
                "source_name": row["source_name"],
                "location_label": row["location_label"],
                "page_number": row["page_number"],
                "slide_number": row["slide_number"],
                "timestamp_start": row["timestamp_start"],
                "timestamp_end": row["timestamp_end"],
                "topic_name": row["topic_name"],
                "subtopic_name": row["subtopic_name"],
                "key_concepts": json.loads(row["key_concepts_json"] or "[]"),
                "content_text": row["content_text"],
                "visual_summary": row["visual_summary"],
                "score": round(score, 4),
            },
        ))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:top_k]]
