import json
import os
import shutil
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from app.config import UPLOAD_DIR
from app.db.database import get_conn
from app.services.ingestion import ingest_file

router = APIRouter(prefix="/api/ingest", tags=["Ingestion"])


@router.post("/upload")
async def upload_material(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename")

    safe_name = os.path.basename(file.filename)
    dest_path = os.path.join(UPLOAD_DIR, safe_name)
    with open(dest_path, "wb") as out:
        shutil.copyfileobj(file.file, out)

    try:
        result = ingest_file(dest_path, safe_name)
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/sources")
def list_sources():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, filename, source_type, total_units, created_at FROM sources ORDER BY id DESC"
        ).fetchall()
    return {"sources": [dict(r) for r in rows]}


@router.get("/topics")
def list_topics():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM topics ORDER BY id ASC").fetchall()
    topics = [
        {
            "id": r["id"],
            "name": r["name"],
            "parent_topic": r["parent_topic"],
            "description": r["description"],
            "prerequisites": json.loads(r["prerequisites_json"] or "[]"),
            "key_concepts": json.loads(r["key_concepts_json"] or "[]"),
        }
        for r in rows
    ]
    return {"topics": topics}


@router.get("/files/{filename}")
def serve_source_file(filename: str):
    file_path = os.path.join(UPLOAD_DIR, os.path.basename(filename))
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(file_path)
