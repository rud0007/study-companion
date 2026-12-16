# ScholarMind AI ? Architecture & Technical Design

**Track D: Personalized Tutoring & Adaptive Learning (Multimodal AI Hackathon 2026)**

## 1. System Overview
ScholarMind AI is a source-grounded, multimodal adaptive study companion built with:
- **Backend:** FastAPI + SQLite (WAL mode) + `google-genai` SDK
- **Vector Retrieval:** Pure-Python cosine similarity over `gemini-embedding-001` embeddings (no native C-extension dependencies)
- **Frontend:** Single-file React 18 + Tailwind CSS + Marked.js + KaTeX (`frontend/index.html`), featuring a split-screen Source Viewer for PDFs, slides, and lecture videos.

## 2. Multimodal Knowledge Base & Source Grounding
- **Supported Formats:** Textbooks (`.pdf`), Slide Decks (`.pptx`), and Lecture Videos (`.mp4`, `.webm`, `.mov`).
- **Fine-Grained Provenance:** Every indexed unit stores exact origin metadata (`page_number`, `slide_number`, or `timestamp_start`?`timestamp_end`) and generates clickable deep-links (`#page=N`, `#t=SS`).
- **Diagram & Figure Extraction:** Sparse-text slides/pages with embedded images (`>=150x150px`) are analyzed via Gemini Vision and appended as `[Visual/Diagram]` context.
- **Strict Grounding & Refusal:** `POST /api/tutor/ask` retrieves top-4 chunks. Queries below the `0.40` cosine similarity threshold?or marked `covered: false` by the LLM?are explicitly refused/flagged. Optional outside knowledge (`allow_outside_knowledge: true`) is rendered in a strictly separated section.

## 3. Multi-Model Fallback & Circuit Breaker
`backend/app/services/gemini_client.py` maintains a prioritized fallback chain (`GEMINI_MODELS`) with per-model cooldowns:
- `429 RESOURCE_EXHAUSTED` / `404 NOT_FOUND`: 3600s cooldown
- `503 UNAVAILABLE`: 30s cooldown
- Automatic `400` retry without `thinking_config` / `response_mime_type` for lightweight & Gemma models, with a 60s HTTP timeout.

## 4. Adaptive Assessment & Learner Model (BKT)
- **Bayesian Knowledge Tracing (`learner_model.py`):** Per-topic mastery $P(L)$ initialized at `0.25` (`P_TRANSIT=0.15`, `P_SLIP=0.10`, `P_GUESS=0.25` MCQ / `0.05` open-ended).
- **Assessment Modes:** `Diagnostic` (cross-course baseline for new students), `Adaptive` (targets weak/unmastered topics & adjusts difficulty), and `Mock Exam`.
- **Cross-Model Verification & Anti-Repetition:** Generated questions are batch-verified (`_verify_questions_batch`) and tracked per student in `question_history` to guarantee `0%` repetition across sessions.

## 5. System Evaluation Results (`eval/eval_results.json`)
Evaluated end-to-end against live ingested course materials (`.pptx` + `.pdf`) and 5-session simulated learners:

| Metric | Score |
| :--- | :--- |
| **Faithfulness** | `1.00` |
| **Answer Relevancy** | `1.00` |
| **Context Precision** | `1.00` |
| **Context Recall** | `1.00` |
| **Off-Material Refusal Accuracy** | `1.00` (100%) |
| **Question Repetition Rate** | `0.00` (0%) |

### 5-Session Simulated Learner Mastery Trajectory
- **Struggling (45% accuracy):** `0.25 -> 0.34` (`+0.09`)
- **Average (70% accuracy):** `0.25 -> 0.87` (`+0.62`)
- **Fast Learner (90% accuracy):** `0.25 -> 0.99` (`+0.74`)
