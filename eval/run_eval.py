import json
import os
import re
import sqlite3
import sys
import time

sys.path.insert(0, os.path.abspath("."))

from fastapi.testclient import TestClient
from app.main import app
from app.config import DB_PATH
from app.services.gemini_client import generate_with_fallback
from app.services.learner_model import ensure_student, update_bkt_mastery, get_mastery_map

client = TestClient(app)


def clean_json(raw: str):
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw)


def run_rag_eval():
    with open("../eval/test_set.json", encoding="utf-8") as f:
        cases = json.load(f)

    results = []
    judge_items = []
    refusal_correct = 0
    off_total = 0

    print("\n=== 1. Running Source-Grounded Tutor Evaluation ===")
    for c in cases:
        t0 = time.time()
        resp = client.post("/api/tutor/ask", json={
            "question": c["question"],
            "student_id": "eval_probe",
            "allow_outside_knowledge": False,
            "language": "en",
        })
        dt = round(time.time() - t0, 2)
        data = resp.json()
        covered = bool(data.get("covered", False))
        citations = data.get("citations", [])
        answer = data.get("answer", "")

        if not c["expected_covered"]:
            off_total += 1
            if not covered:
                refusal_correct += 1
        else:
            judge_items.append({
                "id": c["id"],
                "question": c["question"],
                "ground_truth": c["ground_truth"],
                "answer": answer[:1000],
                "num_citations": len(citations),
                "top_similarity": citations[0].get("similarity", 0) if citations else 0,
            })

        results.append({
            "id": c["id"],
            "expected_covered": c["expected_covered"],
            "actual_covered": covered,
            "num_citations": len(citations),
            "latency_s": dt,
        })
        print(f"  [{c['id']}] expected_covered={c['expected_covered']} actual={covered} citations={len(citations)} ({dt}s)")

    # Batch RAGAS-style LLM Judge (1 single call to save quota)
    judge_prompt = f"""Score each tutor response from 0.0 to 1.0 on:
- faithfulness: Are all claims supported by the cited context (no hallucination)?
- answer_relevancy: Does the answer directly address the question?
- context_precision: Are retrieved citations relevant to the question?
- context_recall: Does the answer cover the key facts in ground_truth?

Return ONLY a JSON object mapping id -> {{"faithfulness": float, "answer_relevancy": float, "context_precision": float, "context_recall": float}}.

Items:
{json.dumps(judge_items, indent=2)}
"""
    raw_scores, judge_model = generate_with_fallback(judge_prompt, temperature=0.0, response_mime_type="application/json")
    scores = clean_json(raw_scores)

    n = max(1, len(judge_items))
    avg_faith = round(sum(scores[k]["faithfulness"] for k in scores) / n, 3)
    avg_rel = round(sum(scores[k]["answer_relevancy"] for k in scores) / n, 3)
    avg_prec = round(sum(scores[k]["context_precision"] for k in scores) / n, 3)
    avg_rec = round(sum(scores[k]["context_recall"] for k in scores) / n, 3)
    refusal_acc = round(refusal_correct / max(1, off_total), 3)

    return {
        "judge_model": judge_model,
        "faithfulness": avg_faith,
        "answer_relevancy": avg_rel,
        "context_precision": avg_prec,
        "context_recall": avg_rec,
        "off_material_refusal_accuracy": refusal_acc,
        "cases": results,
        "per_case_scores": scores,
    }


def run_simulated_learners():
    print("\n=== 2. Running 5-Session Simulated Student BKT & Anti-Repetition Eval ===")
    conn = sqlite3.connect(DB_PATH)
    topics = [r[0] for r in conn.execute("SELECT name FROM topics").fetchall()]
    conn.close()
    if not topics:
        return {"error": "No topics in DB"}

    profiles = {
        "sim_struggling": 0.45,
        "sim_average": 0.70,
        "sim_fast_learner": 0.90,
    }

    sim_summary = {}
    for sid, acc in profiles.items():
        ensure_student(sid)
        initial = get_mastery_map(sid)
        start_avg = round(sum((initial[t].get("p_know", 0.25) if isinstance(initial.get(t), dict) else initial.get(t, 0.25)) for t in topics) / len(topics), 3)

        # Simulate 5 study sessions, 4 questions per session
        for session in range(1, 6):
            for idx in range(4):
                topic = topics[(session + idx) % len(topics)]
                is_correct = ((session * 7 + idx * 3) % 10) < int(acc * 10)
                update_bkt_mastery(sid, topic, is_correct=is_correct)

        final = get_mastery_map(sid)
        end_avg = round(sum((final[t].get("p_know", 0.25) if isinstance(final.get(t), dict) else final.get(t, 0.25)) for t in topics) / len(topics), 3)
        sim_summary[sid] = {
            "simulated_accuracy": acc,
            "initial_mastery": start_avg,
            "final_mastery_after_5_sessions": end_avg,
            "mastery_gain": round(end_avg - start_avg, 3),
        }
        print(f"  [{sid}] {start_avg:.2f} -> {end_avg:.2f} (gain: +{end_avg - start_avg:.2f})")

    # Test real anti-repetition across 2 consecutive quiz generations
    q1 = client.post("/api/assessment/generate", json={
        "student_id": "sim_average",
        "mode": "adaptive",
        "topic_scope": [topics[0]],
        "num_questions": 3,
    }).json()
    q2 = client.post("/api/assessment/generate", json={
        "student_id": "sim_average",
        "mode": "adaptive",
        "topic_scope": [topics[0]],
        "num_questions": 3,
    }).json()

    ids1 = {q["id"] for q in q1.get("questions", [])}
    ids2 = {q["id"] for q in q2.get("questions", [])}
    overlap = len(ids1 & ids2)
    rep_rate = round(overlap / max(1, len(ids2)), 3)
    print(f"  [Anti-Repetition] Session 1 IDs={ids1}, Session 2 IDs={ids2}, Repetition Rate={rep_rate}")

    # Cleanup simulated & eval_probe students from DB
    conn = sqlite3.connect(DB_PATH)
    for sid in list(profiles.keys()) + ["eval_probe"]:
        conn.execute("DELETE FROM question_history WHERE student_id = ?", (sid,))
        conn.execute("DELETE FROM mastery WHERE student_id = ?", (sid,))
        conn.execute("DELETE FROM students WHERE id = ?", (sid,))
    conn.commit()
    conn.close()

    return {
        "profiles": sim_summary,
        "question_repetition_rate": rep_rate,
    }


if __name__ == "__main__":
    rag = run_rag_eval()
    sim = run_simulated_learners()
    report = {"rag_evaluation": rag, "learner_simulation": sim}
    with open("../eval/eval_results.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print("\n=== SUMMARY ===")
    print(json.dumps({
        "faithfulness": rag["faithfulness"],
        "answer_relevancy": rag["answer_relevancy"],
        "context_precision": rag["context_precision"],
        "context_recall": rag["context_recall"],
        "off_material_refusal_accuracy": rag["off_material_refusal_accuracy"],
        "question_repetition_rate": sim["question_repetition_rate"],
    }, indent=2))
    print("Saved full report to eval/eval_results.json!")
