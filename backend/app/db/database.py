import json
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                source_type TEXT NOT NULL,
                file_path TEXT NOT NULL,
                total_units INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS topics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                parent_topic TEXT DEFAULT '',
                description TEXT DEFAULT '',
                prerequisites_json TEXT DEFAULT '[]',
                key_concepts_json TEXT DEFAULT '[]'
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                source_type TEXT NOT NULL,
                source_name TEXT NOT NULL,
                location_label TEXT NOT NULL,
                page_number INTEGER,
                slide_number INTEGER,
                timestamp_start TEXT,
                timestamp_end TEXT,
                topic_name TEXT DEFAULT '',
                subtopic_name TEXT DEFAULT '',
                key_concepts_json TEXT DEFAULT '[]',
                content_text TEXT NOT NULL,
                visual_summary TEXT DEFAULT '',
                embedding_json TEXT NOT NULL,
                FOREIGN KEY (source_id) REFERENCES sources(id)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS mastery (
                student_id TEXT NOT NULL,
                topic_name TEXT NOT NULL,
                p_know REAL DEFAULT 0.25,
                attempts INTEGER DEFAULT 0,
                correct_count INTEGER DEFAULT 0,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (student_id, topic_name)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic_name TEXT NOT NULL,
                difficulty TEXT NOT NULL,
                question_type TEXT NOT NULL,
                question_text TEXT NOT NULL,
                options_json TEXT DEFAULT '[]',
                correct_answer TEXT NOT NULL,
                explanation TEXT NOT NULL,
                source_name TEXT NOT NULL,
                location_label TEXT NOT NULL,
                verified INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS question_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT NOT NULL,
                question_id INTEGER NOT NULL,
                student_answer TEXT,
                is_correct INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
