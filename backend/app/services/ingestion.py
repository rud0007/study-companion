import io
import json
import os
import re
import time
from typing import Any
from PIL import Image
from pypdf import PdfReader
from pptx import Presentation

from app.config import GEMINI_MODELS
from app.db.database import get_conn
from app.services.gemini_client import embed_texts, generate_with_fallback, get_client

INGEST_PROGRESS = {"active": False, "filename": "", "step": "", "current": 0, "total": 0}


def _set_progress(active: bool, filename: str = "", step: str = "", current: int = 0, total: int = 0):
    INGEST_PROGRESS.update({
        "active": active,
        "filename": filename,
        "step": step,
        "current": current,
        "total": total,
    })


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


def _describe_image(pil_img: Image.Image, context_label: str) -> str:
    try:
        prompt = (
            f"You are analyzing a visual diagram, chart, figure, or slide image from {context_label}. "
            "Extract all factual text, labels, equations, axes, relationships, and key takeaways shown in the image. "
            "Be concise and accurate."
        )
        desc, _ = generate_with_fallback([pil_img, prompt], temperature=0.1)
        return desc
    except Exception:
        return ""


def _extract_pdf_units(file_path: str) -> list[dict[str, Any]]:
    reader = PdfReader(file_path)
    units: list[dict[str, Any]] = []
    vision_calls = 0
    total_pages = len(reader.pages)

    for idx, page in enumerate(reader.pages, start=1):
        print(f"[Ingest] Reading PDF page {idx}/{total_pages}...")
        _set_progress(True, INGEST_PROGRESS["filename"], f"Reading PDF page {idx}/{total_pages}", idx, total_pages)
        text = (page.extract_text() or "").strip()
        visual_parts: list[str] = []
        if vision_calls < 5:
            try:
                for img_idx, image_file in enumerate(page.images[:1]):
                    pil_img = Image.open(io.BytesIO(image_file.data)).convert("RGB")
                    if pil_img.width < 150 or pil_img.height < 150:
                        continue
                    print(f"[Ingest] Analyzing diagram on page {idx}...")
                    desc = _describe_image(pil_img, f"PDF Page {idx}, Figure {img_idx + 1}")
                    vision_calls += 1
                    if desc:
                        visual_parts.append(desc)
                    if vision_calls >= 5:
                        break
            except Exception:
                pass

        visual_summary = "\n".join(visual_parts).strip()
        if not text and not visual_summary:
            continue

        units.append({
            "location_label": f"Page {idx}",
            "page_number": idx,
            "slide_number": None,
            "timestamp_start": None,
            "timestamp_end": None,
            "content_text": text or "[Visual-only page]",
            "visual_summary": visual_summary,
        })
    return units


def _extract_pptx_units(file_path: str) -> list[dict[str, Any]]:
    prs = Presentation(file_path)
    units: list[dict[str, Any]] = []
    vision_calls = 0
    total_slides = len(prs.slides)

    for idx, slide in enumerate(prs.slides, start=1):
        print(f"[Ingest] Reading Slide {idx}/{total_slides}...")
        _set_progress(True, INGEST_PROGRESS["filename"], f"Reading Slide {idx}/{total_slides}", idx, total_slides)
        texts: list[str] = []
        visual_parts: list[str] = []

        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text_frame.text.strip()
                if t:
                    texts.append(t)
            if shape.shape_type == 13 and vision_calls < 5 and len(visual_parts) < 1:
                try:
                    pil_img = Image.open(io.BytesIO(shape.image.blob)).convert("RGB")
                    if pil_img.width < 150 or pil_img.height < 150:
                        continue
                    desc = _describe_image(pil_img, f"Slide {idx}")
                    vision_calls += 1
                    if desc:
                        visual_parts.append(desc)
                except Exception:
                    pass

        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                texts.append(f"Speaker Notes: {notes}")

        content_text = "\n".join(texts).strip()
        visual_summary = "\n".join(visual_parts).strip()
        if not content_text and not visual_summary:
            continue

        units.append({
            "location_label": f"Slide {idx}",
            "page_number": None,
            "slide_number": idx,
            "timestamp_start": None,
            "timestamp_end": None,
            "content_text": content_text or "[Visual-only slide]",
            "visual_summary": visual_summary,
        })
    return units


def _extract_video_units(file_path: str) -> list[dict[str, Any]]:
    print("[Ingest] Uploading video to Gemini Files API...")
    _set_progress(True, INGEST_PROGRESS["filename"], "Analyzing lecture video...", 1, 3)
    client = get_client()
    uploaded = client.files.upload(file=file_path)
    while uploaded.state.name == "PROCESSING":
        time.sleep(2)
        uploaded = client.files.get(name=uploaded.name)
    if uploaded.state.name != "ACTIVE":
        raise RuntimeError(f"Video processing failed with state: {uploaded.state.name}")

    prompt = """Analyze this lecture video and break it into logical timestamped segments (each 30-120 seconds).
Return ONLY valid JSON as a list of objects with these exact keys:
[
  {
    "timestamp_start": "MM:SS",
    "timestamp_end": "MM:SS",
    "content_text": "Detailed transcript/summary of what is taught in this segment",
    "visual_summary": "Any diagrams, equations, slides, or code shown on screen"
  }
]"""
    try:
        raw, _ = generate_with_fallback(
            [uploaded, prompt],
            response_mime_type="application/json",
            temperature=0.1,
            models=GEMINI_MODELS,
        )
        segments = _clean_json(raw)
    finally:
        try:
            client.files.delete(name=uploaded.name)
        except Exception:
            pass

    units: list[dict[str, Any]] = []
    for seg in segments:
        start = seg.get("timestamp_start", "00:00")
        end = seg.get("timestamp_end", "00:00")
        units.append({
            "location_label": f"{start} - {end}",
            "page_number": None,
            "slide_number": None,
            "timestamp_start": start,
            "timestamp_end": end,
            "content_text": seg.get("content_text", "").strip(),
            "visual_summary": seg.get("visual_summary", "").strip(),
        })
    return units


def _tag_topics_and_prerequisites(units: list[dict[str, Any]]) -> dict[str, Any]:
    print(f"[Ingest] Tagging topics & prerequisites for {len(units)} units...")
    preview_items = [
        {
            "index": i,
            "location": u["location_label"],
            "snippet": (u["content_text"] + " " + u["visual_summary"])[:250],
        }
        for i, u in enumerate(units[:30])
    ]
    prompt = f"""You are building a structured educational knowledge base.
Given these course units, identify:
1. Major topics, subtopics, key concepts, and prerequisite topic names.
2. Assign each unit index to a topic_name, subtopic_name, and 2-4 key_concepts.

Return ONLY valid JSON with this exact schema:
{{
  "topics": [
    {{
      "name": "Topic Name",
      "parent_topic": "",
      "description": "Brief 1-sentence description",
      "prerequisites": ["Prerequisite Topic Name"],
      "key_concepts": ["concept1", "concept2"]
    }}
  ],
  "unit_tags": [
    {{
      "index": 0,
      "topic_name": "Topic Name",
      "subtopic_name": "Subtopic Name",
      "key_concepts": ["concept1", "concept2"]
    }}
  ]
}}

Units:
{json.dumps(preview_items, ensure_ascii=False)}"""
    raw, model_used = generate_with_fallback(
        prompt,
        response_mime_type="application/json",
        temperature=0.1,
    )
    data = _clean_json(raw)
    data["model_used"] = model_used
    return data


def ingest_file(file_path: str, filename: str) -> dict[str, Any]:
    _set_progress(True, filename, "Starting extraction...", 0, 1)
    units: list[dict[str, Any]] = []
    try:
        ext = os.path.splitext(filename)[1].lower()
        if ext == ".pdf":
            source_type = "pdf"
            units = _extract_pdf_units(file_path)
        elif ext in (".pptx", ".ppt"):
            source_type = "pptx"
            units = _extract_pptx_units(file_path)
        elif ext in (".mp4", ".mov", ".webm", ".mkv", ".mp3", ".wav"):
            source_type = "video"
            units = _extract_video_units(file_path)
        else:
            raise ValueError(f"Unsupported file type: {ext}. Supported: .pdf, .pptx, .mp4, .webm, .mov, .mkv")

        if not units:
            raise ValueError("No readable text, slides, or visual content found in file.")

        _set_progress(True, filename, f"Tagging topics for {len(units)} units...", len(units), len(units))
        tagging = _tag_topics_and_prerequisites(units)
        tag_map = {t["index"]: t for t in tagging.get("unit_tags", [])}

        _set_progress(True, filename, f"Indexing embeddings for {len(units)} units...", len(units), len(units))
        print(f"[Ingest] Embedding {len(units)} units...")
        texts_to_embed = [
            f"{u['content_text']}\nVisuals: {u['visual_summary']}".strip()[:4000]
            for u in units
        ]
        embeddings: list[list[float]] = []
        batch_size = 20
        for i in range(0, len(texts_to_embed), batch_size):
            embeddings.extend(embed_texts(texts_to_embed[i : i + batch_size]))

        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO sources (filename, source_type, file_path, total_units) VALUES (?, ?, ?, ?)",
                (filename, source_type, file_path, len(units)),
            )
            source_id = cur.lastrowid

            for topic in tagging.get("topics", []):
                cur.execute(
                    """
                    INSERT INTO topics (name, parent_topic, description, prerequisites_json, key_concepts_json)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        description=excluded.description,
                        prerequisites_json=excluded.prerequisites_json,
                        key_concepts_json=excluded.key_concepts_json
                    """,
                    (
                        topic["name"],
                        topic.get("parent_topic", ""),
                        topic.get("description", ""),
                        json.dumps(topic.get("prerequisites", [])),
                        json.dumps(topic.get("key_concepts", [])),
                    ),
                )

            for idx, (unit, emb) in enumerate(zip(units, embeddings)):
                tag = tag_map.get(idx, {})
                topic_name = tag.get("topic_name") or (
                    tagging["topics"][0]["name"] if tagging.get("topics") else "General"
                )
                cur.execute(
                    """
                    INSERT INTO chunks (
                        source_id, source_type, source_name, location_label,
                        page_number, slide_number, timestamp_start, timestamp_end,
                        topic_name, subtopic_name, key_concepts_json,
                        content_text, visual_summary, embedding_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        source_type,
                        filename,
                        unit["location_label"],
                        unit["page_number"],
                        unit["slide_number"],
                        unit["timestamp_start"],
                        unit["timestamp_end"],
                        topic_name,
                        tag.get("subtopic_name", ""),
                        json.dumps(tag.get("key_concepts", [])),
                        unit["content_text"],
                        unit["visual_summary"],
                        json.dumps(emb),
                    ),
                )

        print(f"[Ingest] Done! Indexed {len(units)} units.")
        return {
            "source_id": source_id,
            "filename": filename,
            "source_type": source_type,
            "units_indexed": len(units),
            "topics_extracted": [t["name"] for t in tagging.get("topics", [])],
            "model_used": tagging.get("model_used"),
        }
    finally:
        _set_progress(False, filename, "Done", len(units), len(units))
