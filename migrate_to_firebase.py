"""Migrate existing SQLite database (smart_assignment.db) and uploads/ into Firebase Firestore + Storage."""

import os
import sys

from database import DB_PATH, db_session, init_db
from store import QUESTIONS_DIR, SUBMISSIONS_DIR, FirebaseStore, _firebase_credentials_source


def migrate_sqlite_to_firebase(cred_path=None, storage_bucket=None):
    if not cred_path:
        cred_src, env_bucket = _firebase_credentials_source()
        if not storage_bucket:
            storage_bucket = env_bucket
    else:
        cred_src = cred_path
        storage_bucket = storage_bucket or os.environ.get("FIREBASE_STORAGE_BUCKET", "").strip()

    if not cred_src:
        raise RuntimeError(
            "No Firebase credentials found. Pass service account JSON path as an argument, "
            "place firebase-service-account.json in the project root, or set FIREBASE_SERVICE_ACCOUNT_JSON."
        )

    if not os.path.exists(DB_PATH):
        raise FileNotFoundError(f"SQLite database not found at {DB_PATH}")

    init_db()
    fb = FirebaseStore(cred_src, storage_bucket or "")
    fb.init()

    collections = ("faculty", "students", "assignments", "submissions", "similarity_reports")
    counts = {}

    with db_session() as conn:
        for col in collections:
            rows = [dict(r) for r in conn.execute(f"SELECT * FROM {col} ORDER BY id ASC").fetchall()]
            max_id = 0
            for row in rows:
                doc_id = int(row["id"])
                max_id = max(max_id, doc_id)
                fb.db.collection(col).document(str(doc_id)).set(row)
            fb.db.collection("_counters").document(col).set({"next_id": max_id + 1})
            counts[col] = len(rows)

            # Upload files referenced by assignments & submissions
            if col == "assignments":
                for r in rows:
                    qf = r.get("question_file")
                    if qf:
                        lp = os.path.join(QUESTIONS_DIR, qf)
                        if os.path.exists(lp):
                            fb._upload_blob(f"questions/{qf}", lp)
            elif col == "submissions":
                for r in rows:
                    pf = r.get("pdf_file")
                    if pf:
                        lp = os.path.join(SUBMISSIONS_DIR, pf)
                        if os.path.exists(lp):
                            fb._upload_blob(f"submissions/{pf}", lp)

    return counts


if __name__ == "__main__":
    arg_cred = sys.argv[1] if len(sys.argv) > 1 else None
    arg_bucket = sys.argv[2] if len(sys.argv) > 2 else None
    res = migrate_sqlite_to_firebase(arg_cred, arg_bucket)
    print("Migrated to Firebase Firestore + Storage:", res)
