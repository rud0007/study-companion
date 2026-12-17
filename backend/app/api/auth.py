import base64
import hashlib
import hmac
import json
import sqlite3
import time
from fastapi import APIRouter, Header, HTTPException
from google.auth.transport import requests as grequests
from google.oauth2 import id_token
from pydantic import BaseModel

from app.config import AUTH_SECRET, DB_PATH, GOOGLE_CLIENT_ID
from app.services.learner_model import ensure_student

router = APIRouter(prefix="/api/auth", tags=["Auth"])


class GoogleTokenRequest(BaseModel):
    credential: str


def _ensure_user_columns():
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(students)").fetchall()]
        if "email" not in cols:
            conn.execute("ALTER TABLE students ADD COLUMN email TEXT")
        if "name" not in cols:
            conn.execute("ALTER TABLE students ADD COLUMN name TEXT")
        if "picture" not in cols:
            conn.execute("ALTER TABLE students ADD COLUMN picture TEXT")
        conn.commit()
    finally:
        conn.close()


def _sign_token(payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    sig = hmac.new(AUTH_SECRET.encode(), body.encode(), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode().rstrip("=")
    return f"{body}.{sig_b64}"


def verify_app_token(token: str) -> dict:
    try:
        body, sig_b64 = token.split(".", 1)
        expected = hmac.new(AUTH_SECRET.encode(), body.encode(), hashlib.sha256).digest()
        expected_b64 = base64.urlsafe_b64encode(expected).decode().rstrip("=")
        if not hmac.compare_digest(sig_b64, expected_b64):
            raise ValueError("Invalid signature")
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode())
        if payload.get("exp", 0) < time.time():
            raise ValueError("Token expired")
        return payload
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired session token")


@router.get("/config")
def get_auth_config():
    return {"google_client_id": GOOGLE_CLIENT_ID}


@router.post("/google")
def google_login(req: GoogleTokenRequest):
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=500, detail="GOOGLE_CLIENT_ID is not configured on server")
    try:
        info = id_token.verify_oauth2_token(
            req.credential,
            grequests.Request(),
            GOOGLE_CLIENT_ID,
        )
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Google token verification failed: {e}")

    email = info.get("email")
    name = info.get("name") or (email.split("@")[0] if email else "Student")
    picture = info.get("picture") or ""
    if not email:
        raise HTTPException(status_code=400, detail="Google account email not available")

    student_id = email.lower()
    ensure_student(student_id)
    _ensure_user_columns()

    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    try:
        conn.execute(
            "UPDATE students SET email = ?, name = ?, picture = ? WHERE id = ?",
            (email, name, picture, student_id),
        )
        conn.commit()
    finally:
        conn.close()

    session_payload = {
        "student_id": student_id,
        "email": email,
        "name": name,
        "picture": picture,
        "exp": int(time.time()) + 7 * 24 * 3600,
    }
    token = _sign_token(session_payload)
    return {"token": token, "user": session_payload}


@router.get("/me")
def get_me(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    token = authorization.split(" ", 1)[1].strip()
    user = verify_app_token(token)
    return {"user": user}
