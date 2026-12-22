"""Database seeder with sample students, faculty, assignments, and synthetic handwritten PDFs."""

import io
import json
import math
import os
import random
from datetime import datetime, timedelta

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from werkzeug.security import generate_password_hash

from app import QUESTIONS_DIR, SUBMISSIONS_DIR
from database import DB_PATH, db_session, init_db
from handwriting import extract_handwriting_features
from pdf_utils import compute_pdf_page_fingerprints, compute_raw_upload_hash, images_to_submission_pdf


def _create_question_pdf(filename, title, subject, lines):
    path = os.path.join(QUESTIONS_DIR, filename)
    pdf = canvas.Canvas(path, pagesize=A4)
    w, h = A4
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(50, h - 60, f"{subject} - {title}")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(50, h - 82, "Department of Computer Applications | Answer all questions neatly on A4 sheets and scan to PDF.")
    pdf.line(50, h - 92, w - 50, h - 92)
    y = h - 125
    pdf.setFont("Helvetica", 11)
    for line in lines:
        pdf.drawString(50, y, line)
        y -= 24
    pdf.save()
    return filename


def _draw_synthetic_handwriting_page(style, seed_num, lines_count=14):
    """Render a synthetic handwritten-style page image to demonstrate OpenCV handwriting analysis."""
    rng = random.Random(seed_num)
    w, h = 900, 1250
    img = Image.new("L", (w, h), 248)
    draw = ImageDraw.Draw(img)

    if style == "slanted_compact":
        slant = 0.42
        stroke_w = 3
        line_gap = 68
        char_w = 13
        char_h = 26
        word_gap = 20
        ink = 32
    else:
        slant = -0.04
        stroke_w = 5
        line_gap = 82
        char_w = 21
        char_h = 34
        word_gap = 34
        ink = 18

    # Subtle ruled paper lines
    for y_rule in range(110, h - 80, line_gap):
        draw.line([(45, y_rule + char_h + 4), (w - 45, y_rule + char_h + 4)], fill=228, width=1)

    for line_idx in range(lines_count):
        y_base = 110 + line_idx * line_gap
        x = 65 + rng.randint(-4, 6)
        words = rng.randint(6, 9)
        for _ in range(words):
            letters = rng.randint(4, 8)
            for _ in range(letters):
                if x > w - 90:
                    break
                pts = []
                steps = 5
                for s in range(steps):
                    px = x + (s / (steps - 1)) * char_w + (1 - (s % 2)) * char_h * slant * 0.45 + rng.uniform(-1.5, 1.5)
                    py = y_base + (char_h if s % 2 == 1 else 0) + rng.uniform(-2.5, 2.5)
                    pts.append((px, py))
                draw.line(pts, fill=ink, width=stroke_w)
                x += char_w + rng.uniform(2.5, 5.0)
            x += word_gap + rng.uniform(-2, 4)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def seed_database(force=False):
    if force and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    init_db()

    with db_session() as conn:
        existing_fac = conn.execute("SELECT COUNT(*) FROM faculty").fetchone()[0]
        if existing_fac > 0 and not force:
            return False

        now = datetime.now()
        now_str = now.strftime("%Y-%m-%dT%H:%M:%S")

        # 1. Faculty
        fac_cur = conn.execute(
            """
            INSERT INTO faculty (name, faculty_code, email, password_hash, department, designation, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "V Lakshmi Prasad",
                "FAC001",
                "vlakshmiprasad@vemu.edu",
                generate_password_hash("faculty123"),
                "Computer Applications(BCA)(MCA)",
                "Assistant Professor",
                now_str,
            ),
        )
        faculty_id = fac_cur.lastrowid

        # 2. Students across II MCA-A, II MCA-B, and II BCA-A
        students_seed = [
            ("Aarav Sharma", "24MCA001", "aarav@vemu.edu", "Computer Applications(BCA)(MCA)", "MCA", "II MCA", "A"),
            ("Priya Nair", "24MCA002", "priya@vemu.edu", "Computer Applications(BCA)(MCA)", "MCA", "II MCA", "A"),
            ("Rohan Verma", "24MCA003", "rohan@vemu.edu", "Computer Applications(BCA)(MCA)", "MCA", "II MCA", "A"),
            ("Sneha Reddy", "24MCA101", "sneha@vemu.edu", "Computer Applications(BCA)(MCA)", "MCA", "II MCA", "B"),
            ("Vikram Patel", "24BCA001", "vikram@vemu.edu", "Computer Applications(BCA)(MCA)", "BCA", "II BCA", "A"),
        ]
        student_ids = {}
        for name, roll, email, dept, br, yr, sec in students_seed:
            cur = conn.execute(
                """
                INSERT INTO students
                (name, roll_number, email, password_hash, department, branch, academic_year, section, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, roll, email, generate_password_hash("student123"), dept, br, yr, sec, now_str),
            )
            student_ids[roll] = {
                "id": cur.lastrowid,
                "name": name,
                "roll_number": roll,
                "department": dept,
                "branch": br,
                "academic_year": yr,
                "section": sec,
            }

        # 3. Assignments (matching abstract example)
        q1 = _create_question_pdf(
            "devops_unit1_questions.pdf",
            "DevOps – Unit 1",
            "DevOps Engineering",
            [
                "1. Explain the DevOps lifecycle and its continuous integration / delivery stages.",
                "2. Differentiate between Docker containers and Virtual Machines with architecture.",
                "3. Write a short note on Git branching workflows and automated testing.",
            ],
        )
        q2 = _create_question_pdf(
            "python_bca_assign1.pdf",
            "Python Basics – Assignment 1",
            "Python Programming",
            [
                "1. Explain lists, tuples, and dictionaries in Python with examples.",
                "2. Write a Python function to check whether a string is a palindrome.",
            ],
        )

        deadline_open = (now + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%S")
        deadline_closed = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
        deadline_bca = (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")

        a1_cur = conn.execute(
            """
            INSERT INTO assignments
            (faculty_id, title, subject_name, description, department, branch, academic_year,
             section, deadline, question_file, max_marks, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                faculty_id,
                "DevOps – Unit 1",
                "DevOps Engineering",
                "Answer all 3 questions cleanly on paper, scan using the Mobile/Web Scanner, and submit as PDF before deadline.",
                "Computer Applications(BCA)(MCA)",
                "MCA",
                "II MCA",
                "A",
                deadline_open,
                q1,
                20,
                now_str,
            ),
        )
        a1_id = a1_cur.lastrowid

        conn.execute(
            """
            INSERT INTO assignments
            (faculty_id, title, subject_name, description, department, branch, academic_year,
             section, deadline, question_file, max_marks, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                faculty_id,
                "Cloud Architecture – Lab 2",
                "Cloud Computing",
                "Closed assignment demonstrating automatic deadline enforcement.",
                "Computer Applications(BCA)(MCA)",
                "MCA",
                "II MCA",
                "A",
                deadline_closed,
                None,
                20,
                (now - timedelta(days=6)).strftime("%Y-%m-%dT%H:%M:%S"),
            ),
        )

        conn.execute(
            """
            INSERT INTO assignments
            (faculty_id, title, subject_name, description, department, branch, academic_year,
             section, deadline, question_file, max_marks, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                faculty_id,
                "Python Basics – Assignment 1",
                "Python Programming",
                "Complete both Python exercises and upload scanned answer sheet PDF.",
                "Computer Applications(BCA)(MCA)",
                "BCA",
                "II BCA",
                "A",
                deadline_bca,
                q2,
                20,
                now_str,
            ),
        )

        # 4. Seed two handwritten submissions for DevOps Unit 1 (leaving 24MCA001 pending so user can scan/submit live!)
        # 24MCA002 (upright bold) vs 24MCA003 (slanted compact)
        sample_subs = [
            ("24MCA002", "upright_bold", 102),
            ("24MCA003", "slanted_compact", 303),
        ]
        for roll, style, rseed in sample_subs:
            st = student_ids[roll]
            img_bytes = _draw_synthetic_handwriting_page(style, rseed)
            pdf_name = f"seed_{a1_id}_{roll}.pdf"
            pdf_path = os.path.join(SUBMISSIONS_DIR, pdf_name)
            meta = {
                "student_name": st["name"],
                "roll_number": st["roll_number"],
                "department": st["department"],
                "branch": st["branch"],
                "academic_year": st["academic_year"],
                "section": st["section"],
                "assignment_title": "DevOps – Unit 1",
                "submitted_at": now.strftime("%d %b %Y, %I:%M %p"),
            }
            pages = images_to_submission_pdf([img_bytes], pdf_path, meta, apply_scan_filter=False)
            hw_feats = extract_handwriting_features(pdf_path)
            raw_hash = compute_raw_upload_hash([img_bytes])
            page_fps = compute_pdf_page_fingerprints(pdf_path)
            conn.execute(
                """
                INSERT INTO submissions
                (assignment_id, student_id, pdf_file, page_count, submitted_at, status,
                 handwriting_features, doc_hash, page_fingerprints)
                VALUES (?, ?, ?, ?, ?, 'submitted', ?, ?, ?)
                """,
                (a1_id, st["id"], pdf_name, pages, now_str, json.dumps(hw_feats), raw_hash, json.dumps(page_fps)),
            )

    return True


if __name__ == "__main__":
    seed_database(force=True)
    print("Seeded smart_assignment.db with sample data successfully.")
