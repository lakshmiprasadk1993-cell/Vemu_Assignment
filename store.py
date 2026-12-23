"""Unified storage & database adapter supporting SQLite (offline/local) and Firebase (Firestore + Storage)."""

import base64
import json
import os
import tempfile
import threading
import time

from database import db_session, init_db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_ROOT = os.environ.get("SASS_UPLOAD_DIR") or os.path.join(BASE_DIR, "uploads")
QUESTIONS_DIR = os.path.join(UPLOAD_ROOT, "questions")
SUBMISSIONS_DIR = os.path.join(UPLOAD_ROOT, "submissions")

os.makedirs(QUESTIONS_DIR, exist_ok=True)
os.makedirs(SUBMISSIONS_DIR, exist_ok=True)


def _firebase_credentials_source():
    """Return (cred_dict_or_path, storage_bucket) if Firebase is configured, else (None, None)."""
    raw_json = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if raw_json:
        return json.loads(raw_json), os.environ.get("FIREBASE_STORAGE_BUCKET", "").strip()

    b64_json = os.environ.get("FIREBASE_SERVICE_ACCOUNT_B64", "").strip()
    if b64_json:
        decoded = base64.b64decode(b64_json).decode("utf-8")
        return json.loads(decoded), os.environ.get("FIREBASE_STORAGE_BUCKET", "").strip()

    for candidate in (
        os.environ.get("FIREBASE_CREDENTIALS_PATH", "").strip(),
        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip(),
        os.path.join(BASE_DIR, "firebase-service-account.json"),
    ):
        if candidate and os.path.exists(candidate):
            return candidate, os.environ.get("FIREBASE_STORAGE_BUCKET", "").strip()

    return None, None


class SQLiteStore:
    """Default offline SQLite + local disk storage adapter."""

    backend_name = "sqlite"

    def init(self):
        os.makedirs(QUESTIONS_DIR, exist_ok=True)
        os.makedirs(SUBMISSIONS_DIR, exist_ok=True)
        init_db()

    # ---- Files ----
    def save_question_file(self, filename, file_storage):
        dest = os.path.join(QUESTIONS_DIR, filename)
        file_storage.save(dest)
        return dest

    def delete_question_file(self, filename):
        if not filename:
            return
        path = os.path.join(QUESTIONS_DIR, filename)
        if os.path.exists(path):
            os.remove(path)

    def get_question_file_path(self, filename):
        if not filename:
            return None
        path = os.path.join(QUESTIONS_DIR, filename)
        return path if os.path.exists(path) else None

    def save_submission_file(self, filename, local_path):
        # Already written to local_path inside SUBMISSIONS_DIR
        return local_path

    def delete_submission_file(self, filename):
        if not filename:
            return
        path = os.path.join(SUBMISSIONS_DIR, filename)
        if os.path.exists(path):
            os.remove(path)

    def get_submission_file_path(self, filename):
        if not filename:
            return None
        path = os.path.join(SUBMISSIONS_DIR, filename)
        return path if os.path.exists(path) else None

    # ---- Users / Auth ----
    def get_user(self, role, user_id):
        with db_session() as conn:
            if role == "student":
                row = conn.execute(
                    "SELECT id, name, roll_number, email, department, branch, academic_year, section, created_at "
                    "FROM students WHERE id = ?",
                    (user_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, name, faculty_code, email, department, designation, created_at "
                    "FROM faculty WHERE id = ?",
                    (user_id,),
                ).fetchone()
            if not row:
                return None
            user = dict(row)
            user["role"] = role
            return user

    def find_student_duplicate(self, roll_number, email):
        with db_session() as conn:
            row = conn.execute(
                "SELECT id FROM students WHERE roll_number = ? OR email = ?",
                (roll_number, email),
            ).fetchone()
            return row is not None

    def create_student(self, name, roll_number, email, password_hash, department, branch, academic_year, section, created_at):
        with db_session() as conn:
            cur = conn.execute(
                """
                INSERT INTO students
                (name, roll_number, email, password_hash, department, branch, academic_year, section, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, roll_number, email, password_hash, department, branch, academic_year, section, created_at),
            )
            return cur.lastrowid

    def find_student_by_identifier(self, identifier):
        with db_session() as conn:
            row = conn.execute(
                "SELECT * FROM students WHERE lower(email) = lower(?) OR upper(roll_number) = upper(?)",
                (identifier, identifier),
            ).fetchone()
            return dict(row) if row else None

    def find_faculty_duplicate(self, faculty_code, email):
        with db_session() as conn:
            row = conn.execute(
                "SELECT id FROM faculty WHERE faculty_code = ? OR email = ?",
                (faculty_code, email),
            ).fetchone()
            return row is not None

    def create_faculty(self, name, faculty_code, email, password_hash, department, designation, created_at):
        with db_session() as conn:
            cur = conn.execute(
                """
                INSERT INTO faculty
                (name, faculty_code, email, password_hash, department, designation, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (name, faculty_code, email, password_hash, department, designation, created_at),
            )
            return cur.lastrowid

    def find_faculty_by_identifier(self, identifier):
        with db_session() as conn:
            row = conn.execute(
                "SELECT * FROM faculty WHERE lower(email) = lower(?) OR upper(faculty_code) = upper(?)",
                (identifier, identifier),
            ).fetchone()
            return dict(row) if row else None

    def find_student_for_reset(self, roll_number, email):
        with db_session() as conn:
            row = conn.execute(
                "SELECT id, name, roll_number, email FROM students WHERE upper(roll_number) = upper(?) AND lower(email) = lower(?)",
                (roll_number, email),
            ).fetchone()
            return dict(row) if row else None

    def find_faculty_for_reset(self, faculty_code, email):
        with db_session() as conn:
            row = conn.execute(
                "SELECT id, name, faculty_code, email FROM faculty WHERE upper(faculty_code) = upper(?) AND lower(email) = lower(?)",
                (faculty_code, email),
            ).fetchone()
            return dict(row) if row else None

    def update_student_password(self, student_id, password_hash):
        with db_session() as conn:
            conn.execute("UPDATE students SET password_hash = ? WHERE id = ?", (password_hash, student_id))

    def update_faculty_password(self, faculty_id, password_hash):
        with db_session() as conn:
            conn.execute("UPDATE faculty SET password_hash = ? WHERE id = ?", (password_hash, faculty_id))

    # ---- Student Assignments ----
    def list_student_assignments_joined(self, student):
        with db_session() as conn:
            rows = conn.execute(
                """
                SELECT a.*, f.name AS faculty_name, f.designation AS faculty_designation,
                       s.id AS submission_id, s.pdf_file AS submitted_pdf, s.page_count,
                       s.submitted_at, s.status AS submission_status, s.marks, s.remarks
                FROM assignments a
                JOIN faculty f ON f.id = a.faculty_id
                LEFT JOIN submissions s ON s.assignment_id = a.id AND s.student_id = ?
                WHERE a.department = ?
                  AND a.branch = ?
                  AND a.academic_year = ?
                ORDER BY a.deadline ASC
                """,
                (
                    student["id"],
                    student["department"],
                    student["branch"],
                    student["academic_year"],
                ),
            ).fetchall()
            return [dict(r) for r in rows]

    # ---- Assignments CRUD ----
    def get_assignment(self, assignment_id, faculty_id=None):
        with db_session() as conn:
            if faculty_id is not None:
                row = conn.execute(
                    "SELECT a.*, f.name AS faculty_name FROM assignments a JOIN faculty f ON f.id = a.faculty_id "
                    "WHERE a.id = ? AND a.faculty_id = ?",
                    (assignment_id, faculty_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT a.*, f.name AS faculty_name FROM assignments a JOIN faculty f ON f.id = a.faculty_id "
                    "WHERE a.id = ?",
                    (assignment_id,),
                ).fetchone()
            return dict(row) if row else None

    def create_assignment(self, faculty_id, parsed, created_at):
        with db_session() as conn:
            cur = conn.execute(
                """
                INSERT INTO assignments
                (faculty_id, title, subject_name, description, department, branch, academic_year,
                 section, deadline, question_file, max_marks, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    faculty_id,
                    parsed["title"],
                    parsed["subject_name"],
                    parsed["description"],
                    parsed["department"],
                    parsed["branch"],
                    parsed["academic_year"],
                    parsed["section"],
                    parsed["deadline"],
                    parsed["question_file"],
                    parsed["max_marks"],
                    created_at,
                ),
            )
            return cur.lastrowid

    def update_assignment(self, assignment_id, faculty_id, parsed):
        with db_session() as conn:
            conn.execute(
                """
                UPDATE assignments
                SET title = ?, subject_name = ?, description = ?, department = ?, branch = ?,
                    academic_year = ?, section = ?, deadline = ?, question_file = ?, max_marks = ?
                WHERE id = ? AND faculty_id = ?
                """,
                (
                    parsed["title"],
                    parsed["subject_name"],
                    parsed["description"],
                    parsed["department"],
                    parsed["branch"],
                    parsed["academic_year"],
                    parsed["section"],
                    parsed["deadline"],
                    parsed["question_file"],
                    parsed["max_marks"],
                    assignment_id,
                    faculty_id,
                ),
            )
            return True

    def delete_assignment(self, assignment_id, faculty_id):
        with db_session() as conn:
            row = conn.execute(
                "SELECT id, question_file FROM assignments WHERE id = ? AND faculty_id = ?",
                (assignment_id, faculty_id),
            ).fetchone()
            if not row:
                return None
            subs = conn.execute("SELECT pdf_file FROM submissions WHERE assignment_id = ?", (assignment_id,)).fetchall()
            conn.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
            return row["question_file"], [s["pdf_file"] for s in subs]

    # ---- Submissions ----
    def get_student_submission(self, assignment_id, student_id):
        with db_session() as conn:
            row = conn.execute(
                "SELECT id, pdf_file, marks, status FROM submissions WHERE assignment_id = ? AND student_id = ?",
                (assignment_id, student_id),
            ).fetchone()
            return dict(row) if row else None

    def get_submission_with_assignment(self, submission_id):
        with db_session() as conn:
            row = conn.execute(
                "SELECT s.*, a.faculty_id, a.max_marks FROM submissions s JOIN assignments a ON a.id = s.assignment_id "
                "WHERE s.id = ?",
                (submission_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_other_submissions(self, exclude_student_id):
        with db_session() as conn:
            rows = conn.execute(
                "SELECT id, pdf_file, doc_hash, page_fingerprints FROM submissions WHERE student_id != ?",
                (exclude_student_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_submission_fingerprints(self, submission_id, page_fingerprints_json):
        with db_session() as conn:
            conn.execute(
                "UPDATE submissions SET page_fingerprints = ? WHERE id = ?",
                (page_fingerprints_json, submission_id),
            )

    def upsert_submission_on_upload(
        self,
        existing_submission_id,
        assignment_id,
        student_id,
        filename,
        page_count,
        submitted_ts,
        hw_features_json,
        raw_hash,
        page_fps_json,
    ):
        with db_session() as conn:
            if existing_submission_id is not None:
                conn.execute(
                    "DELETE FROM similarity_reports WHERE submission_a_id = ? OR submission_b_id = ?",
                    (existing_submission_id, existing_submission_id),
                )
                conn.execute(
                    """
                    UPDATE submissions
                    SET pdf_file = ?, page_count = ?, submitted_at = ?, status = 'submitted',
                        handwriting_features = ?, doc_hash = ?, page_fingerprints = ?
                    WHERE id = ?
                    """,
                    (
                        filename,
                        page_count,
                        submitted_ts,
                        hw_features_json,
                        raw_hash,
                        page_fps_json,
                        existing_submission_id,
                    ),
                )
                return existing_submission_id

            cur = conn.execute(
                """
                INSERT INTO submissions
                (assignment_id, student_id, pdf_file, page_count, submitted_at, status,
                 handwriting_features, doc_hash, page_fingerprints)
                VALUES (?, ?, ?, ?, ?, 'submitted', ?, ?, ?)
                """,
                (
                    assignment_id,
                    student_id,
                    filename,
                    page_count,
                    submitted_ts,
                    hw_features_json,
                    raw_hash,
                    page_fps_json,
                ),
            )
            return cur.lastrowid

    def evaluate_submission(self, submission_id, status, marks=None, remarks="", update_marks=False):
        with db_session() as conn:
            if update_marks:
                conn.execute(
                    "UPDATE submissions SET marks = ?, remarks = ?, status = ? WHERE id = ?",
                    (marks, remarks, status, submission_id),
                )
            else:
                conn.execute(
                    "UPDATE submissions SET status = ?, remarks = ? WHERE id = ?",
                    (status, remarks, submission_id),
                )

    def update_submission_remarks(self, submission_id, remarks):
        with db_session() as conn:
            conn.execute(
                "UPDATE submissions SET remarks = ? WHERE id = ?",
                (remarks, submission_id),
            )

    # ---- Faculty Dashboard & Details ----
    def list_students_by_department(self, department):
        with db_session() as conn:
            rows = conn.execute(
                "SELECT id, name, roll_number, email, department, branch, academic_year, section "
                "FROM students WHERE department = ? ORDER BY department, branch, academic_year, section, roll_number",
                (department,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_assignments_for_faculty(self, faculty_id):
        with db_session() as conn:
            rows = conn.execute(
                """
                SELECT a.*, f.name AS faculty_name
                FROM assignments a
                JOIN faculty f ON f.id = a.faculty_id
                WHERE a.faculty_id = ?
                ORDER BY a.created_at DESC
                """,
                (faculty_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def count_flagged_for_faculty(self, faculty_id):
        with db_session() as conn:
            return conn.execute(
                """
                SELECT COUNT(*)
                FROM similarity_reports sr
                JOIN assignments a ON a.id = sr.assignment_id
                WHERE a.faculty_id = ? AND sr.is_flagged = 1
                """,
                (faculty_id,),
            ).fetchone()[0]

    def get_assignment_metrics(self, assignment, sec_list):
        with db_session() as conn:
            if sec_list:
                placeholders = ",".join("?" for _ in sec_list)
                target_students = conn.execute(
                    f"""
                    SELECT COUNT(*) FROM students
                    WHERE department = ? AND branch = ? AND academic_year = ? AND section IN ({placeholders})
                    """,
                    (assignment["department"], assignment["branch"], assignment["academic_year"], *sec_list),
                ).fetchone()[0]
            else:
                target_students = 0

            verified_count = conn.execute(
                """
                SELECT COUNT(*) FROM submissions
                WHERE assignment_id = ? AND (status IN ('verified', 'evaluated') OR marks IS NOT NULL)
                """,
                (assignment["id"],),
            ).fetchone()[0]

            pending_count = conn.execute(
                """
                SELECT COUNT(*) FROM submissions
                WHERE assignment_id = ? AND status = 'submitted' AND marks IS NULL
                """,
                (assignment["id"],),
            ).fetchone()[0]

            flagged_count = conn.execute(
                "SELECT COUNT(*) FROM similarity_reports WHERE assignment_id = ? AND is_flagged = 1",
                (assignment["id"],),
            ).fetchone()[0]

            return target_students, verified_count, pending_count, flagged_count

    def get_assignment_roster_rows(self, assignment, sec_list):
        if not sec_list:
            return []
        with db_session() as conn:
            placeholders = ",".join("?" for _ in sec_list)
            rows = conn.execute(
                f"""
                SELECT st.id AS student_id, st.name AS student_name, st.roll_number, st.email,
                       st.department, st.branch, st.academic_year, st.section,
                       sub.id AS submission_id, sub.pdf_file, sub.page_count, sub.submitted_at,
                       sub.status AS submission_status, sub.marks, sub.remarks
                FROM students st
                LEFT JOIN submissions sub ON sub.student_id = st.id AND sub.assignment_id = ?
                WHERE st.department = ? AND st.branch = ? AND st.academic_year = ? AND st.section IN ({placeholders})
                ORDER BY st.section ASC, st.roll_number ASC
                """,
                (
                    assignment["id"],
                    assignment["department"],
                    assignment["branch"],
                    assignment["academic_year"],
                    *sec_list,
                ),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_similarity_reports_joined(self, assignment_id):
        with db_session() as conn:
            rows = conn.execute(
                """
                SELECT sr.*,
                       sa.student_id AS student_a_id, sta.name AS student_a_name, sta.roll_number AS roll_a,
                       sb.student_id AS student_b_id, stb.name AS student_b_name, stb.roll_number AS roll_b
                FROM similarity_reports sr
                JOIN submissions sa ON sa.id = sr.submission_a_id
                JOIN students sta ON sta.id = sa.student_id
                JOIN submissions sb ON sb.id = sr.submission_b_id
                JOIN students stb ON stb.id = sb.student_id
                WHERE sr.assignment_id = ?
                ORDER BY sr.similarity_score DESC
                """,
                (assignment_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_submissions_for_analysis(self, assignment_id):
        with db_session() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.pdf_file, s.handwriting_features, st.name AS student_name, st.roll_number
                FROM submissions s
                JOIN students st ON st.id = s.student_id
                WHERE s.assignment_id = ?
                ORDER BY s.id ASC
                """,
                (assignment_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_submission_handwriting_features(self, submission_id, hw_features_json):
        with db_session() as conn:
            conn.execute(
                "UPDATE submissions SET handwriting_features = ? WHERE id = ?",
                (hw_features_json, submission_id),
            )

    def replace_similarity_reports(self, assignment_id, reports):
        with db_session() as conn:
            conn.execute("DELETE FROM similarity_reports WHERE assignment_id = ?", (assignment_id,))
            for r in reports:
                conn.execute(
                    """
                    INSERT INTO similarity_reports
                    (assignment_id, submission_a_id, submission_b_id, similarity_score,
                     feature_breakdown, is_flagged, analyzed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        assignment_id,
                        r["submission_a_id"],
                        r["submission_b_id"],
                        r["similarity_score"],
                        r["feature_breakdown"],
                        r["is_flagged"],
                        r["analyzed_at"],
                    ),
                )

    def review_similarity_report(self, report_id, faculty_id, reviewed, review_note):
        with db_session() as conn:
            row = conn.execute(
                "SELECT sr.id FROM similarity_reports sr JOIN assignments a ON a.id = sr.assignment_id "
                "WHERE sr.id = ? AND a.faculty_id = ?",
                (report_id, faculty_id),
            ).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE similarity_reports SET reviewed = ?, review_note = ? WHERE id = ?",
                (reviewed, review_note, report_id),
            )
            return True


class FirebaseStore:
    """Cloud Firestore + Firebase Storage adapter preserving numeric IDs & zero composite-index queries."""

    backend_name = "firebase"

    def __init__(self, cred_source, storage_bucket=""):
        self.cred_source = cred_source
        self.storage_bucket_name = storage_bucket
        self.db = None
        self.bucket = None
        self.storage_mode = "firestore_chunks"
        self._initialized = False
        self._cache = {}
        self._cache_lock = threading.Lock()
        self._cache_ttl = float(os.environ.get("SASS_CACHE_TTL", "60"))

    def init(self):
        if self._initialized:
            return
        os.makedirs(QUESTIONS_DIR, exist_ok=True)
        os.makedirs(SUBMISSIONS_DIR, exist_ok=True)

        import firebase_admin
        from firebase_admin import credentials, firestore, storage

        if isinstance(self.cred_source, dict):
            cred = credentials.Certificate(self.cred_source)
            project_id = self.cred_source.get("project_id", "")
        else:
            cred = credentials.Certificate(self.cred_source)
            with open(self.cred_source, "r", encoding="utf-8") as fh:
                project_id = json.load(fh).get("project_id", "")

        bucket_candidates = []
        if self.storage_bucket_name:
            bucket_candidates.append(self.storage_bucket_name)
        elif os.environ.get("SASS_ENABLE_STORAGE") == "1" and project_id:
            bucket_candidates.extend([f"{project_id}.firebasestorage.app", f"{project_id}.appspot.com"])

        if not firebase_admin._apps:
            opts = {"storageBucket": bucket_candidates[0]} if bucket_candidates else {}
            firebase_admin.initialize_app(cred, opts)

        self.db = firestore.client()
        self.bucket = None
        for bname in bucket_candidates:
            try:
                b = storage.bucket(bname)
                if b.exists():
                    self.bucket = b
                    self.storage_bucket_name = bname
                    break
            except Exception:
                continue
        # If no Firebase Storage bucket exists (e.g., free Spark plan),
        # automatically use Firestore chunked storage (_files collection).
        self.storage_mode = "firebase_storage" if self.bucket is not None else "firestore_chunks"
        self._initialized = True

    def _next_id(self, collection_name):
        from firebase_admin import firestore

        counter_ref = self.db.collection("_counters").document(collection_name)

        @firestore.transactional
        def _increment(tx):
            snap = counter_ref.get(transaction=tx)
            curr = int(snap.to_dict().get("next_id", 1)) if snap.exists else 1
            while self.db.collection(collection_name).document(str(curr)).get(transaction=tx).exists:
                curr += 1
            tx.set(counter_ref, {"next_id": curr + 1})
            return curr

        return _increment(self.db.transaction())

    # ---- Files (Firebase Storage if enabled, else free Spark-plan Firestore chunks + local cache) ----
    _FIRESTORE_CHUNK_SIZE = 700_000  # ~700 KB base64 chars, safely under Firestore's 1 MiB doc limit

    @staticmethod
    def _file_doc_key(remote_path):
        return remote_path.replace("/", "__")

    def _upload_blob(self, remote_path, local_path):
        if not os.path.exists(local_path):
            return
        if self.bucket:
            try:
                blob = self.bucket.blob(remote_path)
                blob.upload_from_filename(local_path)
                return
            except Exception:
                pass
        # Fallback / Spark plan: store file chunks directly inside Firestore (_files collection)
        with open(local_path, "rb") as fh:
            raw = fh.read()
        b64 = base64.b64encode(raw).decode("ascii")
        chunk_size = self._FIRESTORE_CHUNK_SIZE
        chunks = [b64[i:i + chunk_size] for i in range(0, len(b64), chunk_size)] or [""]
        doc_key = self._file_doc_key(remote_path)
        meta_ref = self.db.collection("_files").document(doc_key)
        # Clean up any old chunks if overwriting
        for old_chunk in meta_ref.collection("chunks").stream():
            old_chunk.reference.delete()
        for idx, chunk_data in enumerate(chunks):
            meta_ref.collection("chunks").document(f"{idx:05d}").set({"index": idx, "data": chunk_data})
        meta_ref.set({
            "remote_path": remote_path,
            "byte_size": len(raw),
            "chunk_count": len(chunks),
        })

    def _download_blob(self, remote_path, local_path):
        if os.path.exists(local_path):
            return local_path
        if self.bucket:
            try:
                blob = self.bucket.blob(remote_path)
                if blob.exists():
                    os.makedirs(os.path.dirname(local_path), exist_ok=True)
                    blob.download_to_filename(local_path)
                    return local_path
            except Exception:
                pass
        # Fallback / Spark plan: reconstruct file from Firestore chunks
        doc_key = self._file_doc_key(remote_path)
        meta_ref = self.db.collection("_files").document(doc_key)
        meta_snap = meta_ref.get()
        if not meta_snap.exists:
            return None
        chunk_docs = [s.to_dict() for s in meta_ref.collection("chunks").stream() if s.exists]
        chunk_docs.sort(key=lambda c: int(c.get("index", 0)))
        b64 = "".join(c.get("data", "") for c in chunk_docs)
        raw = base64.b64decode(b64.encode("ascii"))
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, "wb") as fh:
            fh.write(raw)
        return local_path

    def _delete_blob(self, remote_path, local_path):
        if os.path.exists(local_path):
            os.remove(local_path)
        if self.bucket:
            try:
                blob = self.bucket.blob(remote_path)
                if blob.exists():
                    blob.delete()
            except Exception:
                pass
        try:
            doc_key = self._file_doc_key(remote_path)
            meta_ref = self.db.collection("_files").document(doc_key)
            if meta_ref.get().exists:
                for chunk_snap in meta_ref.collection("chunks").stream():
                    chunk_snap.reference.delete()
                meta_ref.delete()
        except Exception:
            pass

    def save_question_file(self, filename, file_storage):
        local_path = os.path.join(QUESTIONS_DIR, filename)
        file_storage.save(local_path)
        self._upload_blob(f"questions/{filename}", local_path)
        return local_path

    def delete_question_file(self, filename):
        if not filename:
            return
        self._delete_blob(f"questions/{filename}", os.path.join(QUESTIONS_DIR, filename))

    def get_question_file_path(self, filename):
        if not filename:
            return None
        return self._download_blob(f"questions/{filename}", os.path.join(QUESTIONS_DIR, filename))

    def save_submission_file(self, filename, local_path):
        self._upload_blob(f"submissions/{filename}", local_path)
        return local_path

    def delete_submission_file(self, filename):
        if not filename:
            return
        self._delete_blob(f"submissions/{filename}", os.path.join(SUBMISSIONS_DIR, filename))

    def get_submission_file_path(self, filename):
        if not filename:
            return None
        return self._download_blob(f"submissions/{filename}", os.path.join(SUBMISSIONS_DIR, filename))

    # ---- Helpers ----
    @staticmethod
    def _doc_to_dict(snap):
        if not snap or not snap.exists:
            return None
        d = snap.to_dict() or {}
        if "id" not in d:
            try:
                d["id"] = int(snap.id)
            except ValueError:
                d["id"] = snap.id
        return d

    def _invalidate(self, *collection_names):
        with self._cache_lock:
            if not collection_names:
                self._cache.clear()
            else:
                for col in collection_names:
                    self._cache.pop(col, None)

    def _get_all(self, collection_name):
        """Return shallow copies of all docs in a collection using a thread-safe TTL cache."""
        now = time.monotonic()
        with self._cache_lock:
            entry = self._cache.get(collection_name)
            if entry is not None and (now - entry[0]) < self._cache_ttl:
                return [dict(d) for d in entry[1]]
        snaps = self.db.collection(collection_name).stream()
        docs = [self._doc_to_dict(s) for s in snaps if s.exists]
        docs = [d for d in docs if d is not None]
        with self._cache_lock:
            self._cache[collection_name] = (time.monotonic(), docs)
        return [dict(d) for d in docs]

    def _get_by_id(self, collection_name, doc_id):
        target_str = str(doc_id)
        for d in self._get_all(collection_name):
            if str(d.get("id")) == target_str:
                return d
        return None

    def _query_one(self, collection_name, field, value):
        for d in self._get_all(collection_name):
            if d.get(field) == value:
                return d
        return None

    def _query_all(self, collection_name, field, value):
        return [d for d in self._get_all(collection_name) if d.get(field) == value]

    # ---- Users / Auth ----
    def get_user(self, role, user_id):
        col = "students" if role == "student" else "faculty"
        d = self._get_by_id(col, user_id)
        if not d:
            return None
        d.pop("password_hash", None)
        d["role"] = role
        return d

    def find_student_duplicate(self, roll_number, email):
        return (
            self._query_one("students", "roll_number", roll_number) is not None
            or self._query_one("students", "email", email) is not None
        )

    def create_student(self, name, roll_number, email, password_hash, department, branch, academic_year, section, created_at):
        new_id = self._next_id("students")
        doc = {
            "id": new_id,
            "name": name,
            "roll_number": roll_number,
            "email": email,
            "password_hash": password_hash,
            "department": department,
            "branch": branch,
            "academic_year": academic_year,
            "section": section,
            "created_at": created_at,
        }
        self.db.collection("students").document(str(new_id)).set(doc)
        self._invalidate("students")
        return new_id

    def find_student_by_identifier(self, identifier):
        row = self._query_one("students", "email", identifier.lower())
        if row:
            return row
        return self._query_one("students", "roll_number", identifier.upper())

    def find_faculty_duplicate(self, faculty_code, email):
        return (
            self._query_one("faculty", "faculty_code", faculty_code) is not None
            or self._query_one("faculty", "email", email) is not None
        )

    def create_faculty(self, name, faculty_code, email, password_hash, department, designation, created_at):
        new_id = self._next_id("faculty")
        doc = {
            "id": new_id,
            "name": name,
            "faculty_code": faculty_code,
            "email": email,
            "password_hash": password_hash,
            "department": department,
            "designation": designation,
            "created_at": created_at,
        }
        self.db.collection("faculty").document(str(new_id)).set(doc)
        self._invalidate("faculty")
        return new_id

    def find_faculty_by_identifier(self, identifier):
        row = self._query_one("faculty", "email", identifier.lower())
        if row:
            return row
        return self._query_one("faculty", "faculty_code", identifier.upper())

    def find_student_for_reset(self, roll_number, email):
        row = self._query_one("students", "roll_number", roll_number.upper())
        if row and str(row.get("email", "")).strip().lower() == email.strip().lower():
            return row
        return None

    def find_faculty_for_reset(self, faculty_code, email):
        row = self._query_one("faculty", "faculty_code", faculty_code.upper())
        if row and str(row.get("email", "")).strip().lower() == email.strip().lower():
            return row
        return None

    def update_student_password(self, student_id, password_hash):
        self.db.collection("students").document(str(student_id)).update({"password_hash": password_hash})
        self._invalidate("students")

    def update_faculty_password(self, faculty_id, password_hash):
        self.db.collection("faculty").document(str(faculty_id)).update({"password_hash": password_hash})
        self._invalidate("faculty")

    # ---- Student Assignments ----
    def list_student_assignments_joined(self, student):
        dept_assigns = self._query_all("assignments", "department", student["department"])
        matching = [
            a
            for a in dept_assigns
            if a.get("branch") == student["branch"] and a.get("academic_year") == student["academic_year"]
        ]
        matching.sort(key=lambda x: x.get("deadline", ""))
        if not matching:
            return []

        subs = self._query_all("submissions", "student_id", student["id"])
        sub_by_assign = {s["assignment_id"]: s for s in subs}

        fac_by_id = {f["id"]: f for f in self._get_all("faculty")}
        joined = []
        for a in matching:
            fac = fac_by_id.get(a["faculty_id"]) or {}
            sub = sub_by_assign.get(a["id"])
            item = dict(a)
            item["faculty_name"] = fac.get("name", "")
            item["faculty_designation"] = fac.get("designation", "")
            item["submission_id"] = sub["id"] if sub else None
            item["submitted_pdf"] = sub.get("pdf_file") if sub else None
            item["page_count"] = sub.get("page_count") if sub else None
            item["submitted_at"] = sub.get("submitted_at") if sub else None
            item["submission_status"] = sub.get("status") if sub else None
            item["marks"] = sub.get("marks") if sub else None
            item["remarks"] = sub.get("remarks") if sub else None
            joined.append(item)
        return joined

    # ---- Assignments CRUD ----
    def get_assignment(self, assignment_id, faculty_id=None):
        a = self._get_by_id("assignments", assignment_id)
        if not a:
            return None
        if faculty_id is not None and a.get("faculty_id") != faculty_id:
            return None
        fac = self._get_by_id("faculty", a["faculty_id"]) or {}
        a["faculty_name"] = fac.get("name", "")
        return a

    def create_assignment(self, faculty_id, parsed, created_at):
        new_id = self._next_id("assignments")
        doc = {
            "id": new_id,
            "faculty_id": faculty_id,
            "title": parsed["title"],
            "subject_name": parsed["subject_name"],
            "description": parsed["description"],
            "department": parsed["department"],
            "branch": parsed["branch"],
            "academic_year": parsed["academic_year"],
            "section": parsed["section"],
            "deadline": parsed["deadline"],
            "question_file": parsed["question_file"],
            "max_marks": int(parsed["max_marks"]),
            "created_at": created_at,
        }
        self.db.collection("assignments").document(str(new_id)).set(doc)
        self._invalidate("assignments")
        return new_id

    def update_assignment(self, assignment_id, faculty_id, parsed):
        existing = self._get_by_id("assignments", assignment_id)
        if not existing or existing.get("faculty_id") != faculty_id:
            return False
        self.db.collection("assignments").document(str(assignment_id)).update(
            {
                "title": parsed["title"],
                "subject_name": parsed["subject_name"],
                "description": parsed["description"],
                "department": parsed["department"],
                "branch": parsed["branch"],
                "academic_year": parsed["academic_year"],
                "section": parsed["section"],
                "deadline": parsed["deadline"],
                "question_file": parsed["question_file"],
                "max_marks": int(parsed["max_marks"]),
            }
        )
        self._invalidate("assignments")
        return True

    def delete_assignment(self, assignment_id, faculty_id):
        a = self._get_by_id("assignments", assignment_id)
        if not a or a.get("faculty_id") != faculty_id:
            return None

        subs = self._query_all("submissions", "assignment_id", assignment_id)
        pdf_files = [s["pdf_file"] for s in subs if s.get("pdf_file")]

        for sr in self._query_all("similarity_reports", "assignment_id", assignment_id):
            self.db.collection("similarity_reports").document(str(sr["id"])).delete()
        for s in subs:
            self.db.collection("submissions").document(str(s["id"])).delete()
        self.db.collection("assignments").document(str(assignment_id)).delete()
        self._invalidate("assignments", "submissions", "similarity_reports")
        return a.get("question_file"), pdf_files

    # ---- Submissions ----
    def get_student_submission(self, assignment_id, student_id):
        subs = self._query_all("submissions", "assignment_id", assignment_id)
        for s in subs:
            if s.get("student_id") == student_id:
                return {
                    "id": s["id"],
                    "pdf_file": s.get("pdf_file"),
                    "marks": s.get("marks"),
                    "status": s.get("status"),
                }
        return None

    def get_submission_with_assignment(self, submission_id):
        sub = self._get_by_id("submissions", submission_id)
        if not sub:
            return None
        a = self._get_by_id("assignments", sub["assignment_id"])
        if not a:
            return None
        sub["faculty_id"] = a.get("faculty_id")
        sub["max_marks"] = a.get("max_marks", 100)
        return sub

    def list_other_submissions(self, exclude_student_id):
        return [
            {
                "id": d["id"],
                "pdf_file": d.get("pdf_file"),
                "doc_hash": d.get("doc_hash"),
                "page_fingerprints": d.get("page_fingerprints"),
            }
            for d in self._get_all("submissions")
            if d.get("student_id") != exclude_student_id
        ]

    def update_submission_fingerprints(self, submission_id, page_fingerprints_json):
        self.db.collection("submissions").document(str(submission_id)).update(
            {"page_fingerprints": page_fingerprints_json}
        )
        self._invalidate("submissions")

    def upsert_submission_on_upload(
        self,
        existing_submission_id,
        assignment_id,
        student_id,
        filename,
        page_count,
        submitted_ts,
        hw_features_json,
        raw_hash,
        page_fps_json,
    ):
        if existing_submission_id is not None:
            for sr in self._query_all("similarity_reports", "assignment_id", assignment_id):
                if (
                    sr.get("submission_a_id") == existing_submission_id
                    or sr.get("submission_b_id") == existing_submission_id
                ):
                    self.db.collection("similarity_reports").document(str(sr["id"])).delete()
            self.db.collection("submissions").document(str(existing_submission_id)).update(
                {
                    "pdf_file": filename,
                    "page_count": page_count,
                    "submitted_at": submitted_ts,
                    "status": "submitted",
                    "handwriting_features": hw_features_json,
                    "doc_hash": raw_hash,
                    "page_fingerprints": page_fps_json,
                }
            )
            self._invalidate("submissions", "similarity_reports")
            return existing_submission_id

        new_id = self._next_id("submissions")
        doc = {
            "id": new_id,
            "assignment_id": assignment_id,
            "student_id": student_id,
            "pdf_file": filename,
            "page_count": page_count,
            "submitted_at": submitted_ts,
            "status": "submitted",
            "marks": None,
            "remarks": None,
            "handwriting_features": hw_features_json,
            "doc_hash": raw_hash,
            "page_fingerprints": page_fps_json,
        }
        self.db.collection("submissions").document(str(new_id)).set(doc)
        self._invalidate("submissions")
        return new_id

    def evaluate_submission(self, submission_id, status, marks=None, remarks="", update_marks=False):
        updates = {"status": status, "remarks": remarks}
        if update_marks:
            updates["marks"] = marks
        self.db.collection("submissions").document(str(submission_id)).update(updates)
        self._invalidate("submissions")

    def update_submission_remarks(self, submission_id, remarks):
        self.db.collection("submissions").document(str(submission_id)).update({"remarks": remarks})
        self._invalidate("submissions")

    # ---- Faculty Dashboard & Details ----
    def list_students_by_department(self, department):
        rows = self._query_all("students", "department", department)
        for r in rows:
            r.pop("password_hash", None)
        rows.sort(
            key=lambda s: (
                s.get("department", ""),
                s.get("branch", ""),
                s.get("academic_year", ""),
                s.get("section", ""),
                s.get("roll_number", ""),
            )
        )
        return rows

    def list_assignments_for_faculty(self, faculty_id):
        rows = self._query_all("assignments", "faculty_id", faculty_id)
        fac = self._get_by_id("faculty", faculty_id) or {}
        fac_name = fac.get("name", "")
        for r in rows:
            r["faculty_name"] = fac_name
        rows.sort(key=lambda a: a.get("created_at", ""), reverse=True)
        return rows

    def count_flagged_for_faculty(self, faculty_id):
        assigns = self._query_all("assignments", "faculty_id", faculty_id)
        total = 0
        for a in assigns:
            srs = self._query_all("similarity_reports", "assignment_id", a["id"])
            total += sum(1 for sr in srs if sr.get("is_flagged") == 1)
        return total

    def get_assignment_metrics(self, assignment, sec_list):
        if sec_list:
            sec_set = {s.upper() for s in sec_list}
            dept_students = self._query_all("students", "department", assignment["department"])
            target_students = sum(
                1
                for st in dept_students
                if st.get("branch") == assignment["branch"]
                and st.get("academic_year") == assignment["academic_year"]
                and str(st.get("section", "")).upper() in sec_set
            )
        else:
            target_students = 0

        subs = self._query_all("submissions", "assignment_id", assignment["id"])
        verified_count = sum(
            1 for s in subs if s.get("status") in ("verified", "evaluated") or s.get("marks") is not None
        )
        pending_count = sum(
            1 for s in subs if s.get("status") == "submitted" and s.get("marks") is None
        )
        srs = self._query_all("similarity_reports", "assignment_id", assignment["id"])
        flagged_count = sum(1 for sr in srs if sr.get("is_flagged") == 1)
        return target_students, verified_count, pending_count, flagged_count

    def get_assignment_roster_rows(self, assignment, sec_list):
        if not sec_list:
            return []
        sec_set = {s.upper() for s in sec_list}
        dept_students = self._query_all("students", "department", assignment["department"])
        matching_students = [
            st
            for st in dept_students
            if st.get("branch") == assignment["branch"]
            and st.get("academic_year") == assignment["academic_year"]
            and str(st.get("section", "")).upper() in sec_set
        ]
        matching_students.sort(key=lambda st: (st.get("section", ""), st.get("roll_number", "")))

        subs = self._query_all("submissions", "assignment_id", assignment["id"])
        sub_by_stu = {s["student_id"]: s for s in subs}

        roster = []
        for st in matching_students:
            sub = sub_by_stu.get(st["id"])
            roster.append(
                {
                    "student_id": st["id"],
                    "student_name": st.get("name"),
                    "roll_number": st.get("roll_number"),
                    "email": st.get("email"),
                    "department": st.get("department"),
                    "branch": st.get("branch"),
                    "academic_year": st.get("academic_year"),
                    "section": st.get("section"),
                    "submission_id": sub["id"] if sub else None,
                    "pdf_file": sub.get("pdf_file") if sub else None,
                    "page_count": sub.get("page_count") if sub else None,
                    "submitted_at": sub.get("submitted_at") if sub else None,
                    "submission_status": sub.get("status") if sub else None,
                    "marks": sub.get("marks") if sub else None,
                    "remarks": sub.get("remarks") if sub else None,
                }
            )
        return roster

    def list_similarity_reports_joined(self, assignment_id):
        srs = self._query_all("similarity_reports", "assignment_id", assignment_id)
        if not srs:
            return []
        subs = {s["id"]: s for s in self._query_all("submissions", "assignment_id", assignment_id)}
        stu_by_id = {st["id"]: st for st in self._get_all("students")}

        joined = []
        for sr in srs:
            sa = subs.get(sr.get("submission_a_id")) or {}
            sb = subs.get(sr.get("submission_b_id")) or {}
            sta = stu_by_id.get(sa.get("student_id")) or {}
            stb = stu_by_id.get(sb.get("student_id")) or {}
            d = dict(sr)
            d["student_a_id"] = sa.get("student_id")
            d["student_a_name"] = sta.get("name", "")
            d["roll_a"] = sta.get("roll_number", "")
            d["student_b_id"] = sb.get("student_id")
            d["student_b_name"] = stb.get("name", "")
            d["roll_b"] = stb.get("roll_number", "")
            joined.append(d)

        joined.sort(key=lambda x: x.get("similarity_score", 0), reverse=True)
        return joined

    def list_submissions_for_analysis(self, assignment_id):
        subs = self._query_all("submissions", "assignment_id", assignment_id)
        subs.sort(key=lambda x: x.get("id", 0))
        stu_by_id = {st["id"]: st for st in self._get_all("students")}
        out = []
        for s in subs:
            st = stu_by_id.get(s["student_id"]) or {}
            out.append(
                {
                    "id": s["id"],
                    "pdf_file": s.get("pdf_file"),
                    "handwriting_features": s.get("handwriting_features"),
                    "student_name": st.get("name", ""),
                    "roll_number": st.get("roll_number", ""),
                }
            )
        return out

    def update_submission_handwriting_features(self, submission_id, hw_features_json):
        self.db.collection("submissions").document(str(submission_id)).update(
            {"handwriting_features": hw_features_json}
        )
        self._invalidate("submissions")

    def replace_similarity_reports(self, assignment_id, reports):
        for sr in self._query_all("similarity_reports", "assignment_id", assignment_id):
            self.db.collection("similarity_reports").document(str(sr["id"])).delete()
        for r in reports:
            new_id = self._next_id("similarity_reports")
            doc = {
                "id": new_id,
                "assignment_id": assignment_id,
                "submission_a_id": r["submission_a_id"],
                "submission_b_id": r["submission_b_id"],
                "similarity_score": r["similarity_score"],
                "feature_breakdown": r["feature_breakdown"],
                "is_flagged": r["is_flagged"],
                "reviewed": 0,
                "review_note": "",
                "analyzed_at": r["analyzed_at"],
            }
            self.db.collection("similarity_reports").document(str(new_id)).set(doc)
        self._invalidate("similarity_reports")

    def review_similarity_report(self, report_id, faculty_id, reviewed, review_note):
        sr = self._get_by_id("similarity_reports", report_id)
        if not sr:
            return False
        a = self._get_by_id("assignments", sr["assignment_id"])
        if not a or a.get("faculty_id") != faculty_id:
            return False
        self.db.collection("similarity_reports").document(str(report_id)).update(
            {"reviewed": reviewed, "review_note": review_note}
        )
        self._invalidate("similarity_reports")
        return True


def create_store():
    """Instantiate SQLiteStore (offline) or FirebaseStore (if Firebase credentials are configured)."""
    backend_pref = os.environ.get("SASS_DB_BACKEND", "").strip().lower()
    cred_src, bucket = _firebase_credentials_source()
    if backend_pref == "sqlite":
        return SQLiteStore()
    if cred_src or backend_pref == "firebase":
        if not cred_src:
            raise RuntimeError(
                "SASS_DB_BACKEND=firebase is set, but no Firebase credentials were found. "
                "Provide FIREBASE_SERVICE_ACCOUNT_JSON, FIREBASE_SERVICE_ACCOUNT_B64, or FIREBASE_CREDENTIALS_PATH."
            )
        return FirebaseStore(cred_src, bucket)
    return SQLiteStore()


store = create_store()
