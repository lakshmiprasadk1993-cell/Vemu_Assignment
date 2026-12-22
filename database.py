"""SQLite database initialization and helpers for Smart Assignment Submission System."""

import os
import sqlite3
from contextlib import contextmanager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "smart_assignment.db")

ACADEMIC_CATALOG = {
    "Computer Science and Engineering": {
        "CSE": ["I Year", "II Year", "III Year", "IV Year"],
        "AI&ML": ["I Year", "II Year", "III Year", "IV Year"],
        "AI": ["I Year", "II Year", "III Year", "IV Year"],
        "AI&DS": ["I Year", "II Year", "III Year", "IV Year"],
        "CSIT": ["I Year", "II Year", "III Year", "IV Year"],
    },
    "Electronics and Communication Engineering (ECE)": {
        "ECE": ["I Year", "II Year", "III Year", "IV Year"],
    },
    "Electrical and Electronics Engineering (EEE)": {
        "EEE": ["I Year", "II Year", "III Year", "IV Year"],
    },
    "Mechanical Engineering (ME)": {
        "ME": ["I Year", "II Year", "III Year", "IV Year"],
    },
    "Civil Engineering (CE)": {
        "CE": ["I Year", "II Year", "III Year", "IV Year"],
    },
    "Master of Business Administration (MBA)": {
        "MBA": ["I MBA", "II MBA"],
    },
    "Bachelor of Business Administration(BBA)": {
        "BBA": ["I BBA", "II BBA", "III BBA"],
    },
    "Computer Applications(BCA)(MCA)": {
        "BCA": ["I BCA", "II BCA", "III BCA"],
        "MCA": ["I MCA", "II MCA"],
    },
}

SECTIONS = ["A", "B", "C", "D", "E", "F"]


def get_connection():
    """Return a SQLite connection with row_factory and foreign keys enabled."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session():
    """Context manager yielding an auto-committing/closing SQLite connection."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Create all tables if they do not exist."""
    with db_session() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                roll_number TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                department TEXT NOT NULL,
                branch TEXT NOT NULL,
                academic_year TEXT NOT NULL,
                section TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS faculty (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                faculty_code TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                department TEXT NOT NULL,
                designation TEXT NOT NULL DEFAULT 'Assistant Professor',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                faculty_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                subject_name TEXT NOT NULL,
                description TEXT NOT NULL,
                department TEXT NOT NULL,
                branch TEXT NOT NULL,
                academic_year TEXT NOT NULL,
                section TEXT NOT NULL,
                deadline TEXT NOT NULL,
                question_file TEXT,
                max_marks INTEGER NOT NULL DEFAULT 100,
                created_at TEXT NOT NULL,
                FOREIGN KEY (faculty_id) REFERENCES faculty(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                assignment_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                pdf_file TEXT NOT NULL,
                page_count INTEGER NOT NULL DEFAULT 1,
                submitted_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'submitted',
                marks INTEGER,
                remarks TEXT,
                handwriting_features TEXT,
                doc_hash TEXT,
                page_fingerprints TEXT,
                UNIQUE(assignment_id, student_id),
                FOREIGN KEY (assignment_id) REFERENCES assignments(id) ON DELETE CASCADE,
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS similarity_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                assignment_id INTEGER NOT NULL,
                submission_a_id INTEGER NOT NULL,
                submission_b_id INTEGER NOT NULL,
                similarity_score REAL NOT NULL,
                feature_breakdown TEXT NOT NULL,
                is_flagged INTEGER NOT NULL DEFAULT 0,
                reviewed INTEGER NOT NULL DEFAULT 0,
                review_note TEXT DEFAULT '',
                analyzed_at TEXT NOT NULL,
                UNIQUE(assignment_id, submission_a_id, submission_b_id),
                FOREIGN KEY (assignment_id) REFERENCES assignments(id) ON DELETE CASCADE,
                FOREIGN KEY (submission_a_id) REFERENCES submissions(id) ON DELETE CASCADE,
                FOREIGN KEY (submission_b_id) REFERENCES submissions(id) ON DELETE CASCADE
            );
            """
        )
        # Safe migration for existing databases missing doc_hash/page_fingerprints
        cols = {row[1] for row in conn.execute("PRAGMA table_info(submissions)").fetchall()}
        if "doc_hash" not in cols:
            conn.execute("ALTER TABLE submissions ADD COLUMN doc_hash TEXT")
        if "page_fingerprints" not in cols:
            conn.execute("ALTER TABLE submissions ADD COLUMN page_fingerprints TEXT")
        # Migrate legacy department label to updated catalog label
        for tbl in ("students", "faculty", "assignments"):
            conn.execute(
                f"UPDATE {tbl} SET department = 'Computer Applications(BCA)(MCA)' WHERE department = 'Computer Applications'"
            )
