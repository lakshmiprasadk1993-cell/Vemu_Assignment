"""Excel (.xlsx) and PDF (.pdf) academic report generators using openpyxl and ReportLab."""

import io
import os
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(BASE_DIR, "static", "images", "vemu_logo.jpg")

HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
SUBHEADER_FILL = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
ALT_ROW_FILL = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")


def _style_sheet(ws, title, subtitle, headers, rows):
    """Populate and style a worksheet cleanly."""
    ws.append([title])
    ws.append([subtitle])
    ws.append([f"Generated on: {datetime.now().strftime('%d %b %Y, %I:%M %p')}"])
    ws.append([])

    ws["A1"].font = Font(bold=True, size=14, color="0F172A")
    ws["A2"].font = Font(bold=True, size=11, color="1D4ED8")
    ws["A3"].font = Font(italic=True, size=9, color="475569")

    header_row_idx = 5
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row_idx, column=col_idx)
        cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for r_idx, row in enumerate(rows, start=header_row_idx + 1):
        ws.append(row)
        for c_idx in range(1, len(headers) + 1):
            c = ws.cell(row=r_idx, column=c_idx)
            c.alignment = Alignment(vertical="center", wrap_text=True)
            if r_idx % 2 == 0:
                c.fill = ALT_ROW_FILL

    # Auto-fit column widths with reasonable bounds
    for col_idx in range(1, len(headers) + 1):
        col_letter = get_column_letter(col_idx)
        max_len = len(str(headers[col_idx - 1]))
        for row in rows:
            val = row[col_idx - 1] if col_idx - 1 < len(row) else ""
            max_len = max(max_len, len(str(val or "")))
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 42)


def _pdf_header_elements(title, subtitle):
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("VemuTitle", parent=styles["Heading1"], fontSize=14, textColor=colors.HexColor("#0F172A"), spaceAfter=2)
    sub_style = ParagraphStyle("VemuSub", parent=styles["Normal"], fontSize=10, textColor=colors.HexColor("#1D4ED8"), spaceAfter=2)
    meta_style = ParagraphStyle("VemuMeta", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#475569"), spaceAfter=8)

    elems = []
    if os.path.exists(LOGO_PATH):
        logo = RLImage(LOGO_PATH, width=42, height=42)
        text_block = [
            Paragraph("VEMU Institute of Technology &bull; P. Kotha Kota", sub_style),
            Paragraph(title, title_style),
            Paragraph(f"{subtitle} &nbsp;|&nbsp; Generated: {datetime.now().strftime('%d %b %Y, %I:%M %p')}", meta_style),
        ]
        hdr = Table([[logo, text_block]], colWidths=[52, 680])
        hdr.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        elems.append(hdr)
    else:
        elems.append(Paragraph("VEMU Institute of Technology", sub_style))
        elems.append(Paragraph(title, title_style))
        elems.append(Paragraph(subtitle, meta_style))
    elems.append(Spacer(1, 8))
    return elems


def _styled_pdf_table(headers, rows, col_widths=None):
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle("CellText", parent=styles["Normal"], fontSize=8, leading=10)
    hdr_style = ParagraphStyle("HdrText", parent=styles["Normal"], fontSize=8.5, leading=10, textColor=colors.white, fontName="Helvetica-Bold")

    table_data = [[Paragraph(str(h), hdr_style) for h in headers]]
    for row in rows:
        table_data.append([Paragraph(str("" if v is None else v), cell_style) for v in row])

    tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A8A")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ])
    )
    return tbl


def build_overview_excel(faculty, summary, assignments, students):
    """Build overall faculty Excel report (.xlsx) bytes."""
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Assignments Summary"
    a_headers = [
        "ID", "Assignment Title", "Subject", "Department", "Branch",
        "Year", "Section", "Deadline", "Target Students", "Submitted",
        "Pending", "Missed", "AI Flagged Pairs",
    ]
    a_rows = [
        [
            a["id"], a["title"], a["subject_name"], a["department"], a["branch"],
            a["academic_year"], a["section"], a["deadline_readable"], a["target_students"],
            a["submitted_count"], a["pending_count"], a["missed_count"], a["flagged_count"],
        ]
        for a in assignments
    ]
    _style_sheet(
        ws1,
        "VEMU Institute of Technology - Smart Assignment Submission Report",
        f"Faculty: {faculty['name']} ({faculty['faculty_code']}) | Total Students: {summary['total_students']} | Posted: {summary['assignments_posted']} | Submitted: {summary['submitted_assignments']}",
        a_headers,
        a_rows,
    )

    ws2 = wb.create_sheet("Registered Students")
    s_headers = ["Roll Number", "Name", "Department", "Branch", "Academic Year", "Section", "Email"]
    s_rows = [
        [s["roll_number"], s["name"], s["department"], s["branch"], s["academic_year"], s["section"], s["email"]]
        for s in students
    ]
    _style_sheet(
        ws2,
        "VEMU Institute of Technology - Registered Student Directory",
        f"Total Registered Students: {len(students)}",
        s_headers,
        s_rows,
    )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_overview_pdf(faculty, summary, assignments):
    """Build overall faculty PDF report (.pdf) bytes."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=26, bottomMargin=26)
    styles = getSampleStyleSheet()
    elems = _pdf_header_elements(
        "Faculty Assignment Summary Report",
        f"Faculty: {faculty['name']} ({faculty['faculty_code']}) &bull; Department: {faculty['department']}",
    )

    kpi_line = (
        f"<b>Total Students:</b> {summary['total_students']} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>Assignments Posted:</b> {summary['assignments_posted']} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>Submitted:</b> {summary['submitted_assignments']} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>Pending:</b> {summary['pending_submissions']} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>Missed:</b> {summary['missed_submissions']} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>AI Flags:</b> {summary['flagged_similarity_pairs']}"
    )
    elems.append(Paragraph(kpi_line, styles["Normal"]))
    elems.append(Spacer(1, 10))

    headers = ["Title", "Subject", "Branch / Year / Sec", "Deadline", "Students", "Submitted", "Pending", "Missed", "AI Flags"]
    rows = [
        [
            a["title"], a["subject_name"],
            f"{a['branch']} - {a['academic_year']} ({a['section']})",
            a["deadline_readable"], a["target_students"],
            a["submitted_count"], a["pending_count"], a["missed_count"], a["flagged_count"],
        ]
        for a in assignments
    ]
    if rows:
        elems.append(_styled_pdf_table(headers, rows, col_widths=[120, 105, 130, 105, 55, 58, 52, 48, 52]))
    else:
        elems.append(Paragraph("No assignments posted yet.", styles["Normal"]))

    doc.build(elems)
    buf.seek(0)
    return buf


def _status_label(status_code):
    return {
        "submitted": "Submitted (Verified)",
        "pending": "Pending Verification",
        "not_submitted": "Not Submitted",
        "missed": "Not Submitted (Missed)",
    }.get(status_code, str(status_code).upper())


def build_assignment_excel(assignment, roster, similarity_reports, disclaimer):
    """Build per-assignment submissions, marks, and AI similarity Excel workbook."""
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Submissions & Marks"
    r_headers = [
        "Roll Number", "Student Name", "Email", "Status", "Submitted At",
        "Pages", "Marks", "Max Marks", "Remarks",
    ]
    r_rows = [
        [
            r["roll_number"], r["student_name"], r["email"], _status_label(r["display_status"]),
            r["submitted_readable"], r["page_count"] or 0,
            r["marks"] if r["marks"] is not None else "-", assignment["max_marks"],
            r["remarks"] or "",
        ]
        for r in roster
    ]
    _style_sheet(
        ws1,
        f"VEMU Institute of Technology - {assignment['title']} ({assignment['subject_name']})",
        f"Target: {assignment['department']} | {assignment['branch']} | {assignment['academic_year']} Sec {assignment['section']} | Deadline: {assignment['deadline_readable']}",
        r_headers,
        r_rows,
    )

    ws2 = wb.create_sheet("AI Handwriting Similarity")
    sim_headers = [
        "Student A", "Roll A", "Student B", "Roll B",
        "Overall Similarity (%)", "Slant (%)", "Stroke (%)",
        "Letter Shape (%)", "Spacing (%)", "Pattern (%)",
        "Flagged", "Faculty Reviewed", "Review Note",
    ]
    sim_rows = []
    for sr in similarity_reports:
        fb = sr.get("feature_breakdown") or {}
        sim_rows.append([
            sr["student_a_name"], sr["roll_a"], sr["student_b_name"], sr["roll_b"],
            sr["similarity_score"], fb.get("slant_similarity", 0), fb.get("stroke_similarity", 0),
            fb.get("letter_shape_similarity", 0), fb.get("spacing_similarity", 0), fb.get("pattern_similarity", 0),
            "YES" if sr["is_flagged"] else "No",
            "YES" if sr["reviewed"] else "Pending",
            sr.get("review_note", ""),
        ])
    _style_sheet(
        ws2,
        f"AI Handwriting Similarity Report - {assignment['title']}",
        disclaimer,
        sim_headers,
        sim_rows,
    )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_assignment_pdf(assignment, roster, similarity_reports, disclaimer, similarity_only=False):
    """Build per-assignment submissions & AI similarity PDF report."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=26, bottomMargin=26)
    styles = getSampleStyleSheet()
    heading = f"AI Handwriting Similarity Report: {assignment['title']}" if similarity_only else f"Assignment Report: {assignment['title']}"
    elems = _pdf_header_elements(
        heading,
        f"{assignment['subject_name']} &bull; {assignment['department']} / {assignment['branch']} / {assignment['academic_year']} Sec {assignment['section']} &bull; Deadline: {assignment['deadline_readable']}",
    )

    if not similarity_only:
        elems.append(Paragraph("<b>Student Submissions &amp; Evaluation Roster</b>", styles["Heading3"]))
        elems.append(Spacer(1, 4))
        r_headers = ["Roll No", "Student Name", "Status", "Submitted At", "Pages", "Marks", "Remarks"]
        r_rows = [
            [
                r["roll_number"], r["student_name"], _status_label(r["display_status"]),
                r["submitted_readable"], r["page_count"] or "-",
                f"{r['marks']} / {assignment['max_marks']}" if r["marks"] is not None else "-",
                r["remarks"] or "",
            ]
            for r in roster
        ]
        if r_rows:
            elems.append(_styled_pdf_table(r_headers, r_rows, col_widths=[80, 140, 75, 125, 45, 70, 200]))
        else:
            elems.append(Paragraph("No students registered in this branch/section.", styles["Normal"]))
        elems.append(Spacer(1, 14))

    if similarity_reports or similarity_only:
        elems.append(Paragraph("<b>AI Handwriting Similarity Analysis</b>", styles["Heading3"]))
        elems.append(Paragraph(f"<i>{disclaimer}</i>", ParagraphStyle("Disc", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#92400E"), spaceAfter=6)))
        sim_headers = ["Pair", "Match %", "Slant %", "Stroke %", "Shape %", "Spacing %", "Flagged", "Reviewed", "Note"]
        sim_rows = []
        for sr in similarity_reports:
            fb = sr.get("feature_breakdown") or {}
            sim_rows.append([
                f"{sr['roll_a']} vs {sr['roll_b']}",
                f"{sr['similarity_score']}%",
                f"{fb.get('slant_similarity', 0)}%",
                f"{fb.get('stroke_similarity', 0)}%",
                f"{fb.get('letter_shape_similarity', 0)}%",
                f"{fb.get('spacing_similarity', 0)}%",
                "FLAGGED" if sr["is_flagged"] else "No",
                "Yes" if sr["reviewed"] else "No",
                sr.get("review_note", ""),
            ])
        if sim_rows:
            elems.append(_styled_pdf_table(sim_headers, sim_rows, col_widths=[125, 55, 52, 52, 52, 55, 62, 55, 220]))
        else:
            elems.append(Paragraph("No AI similarity analysis has been run for this assignment yet.", styles["Normal"]))

    doc.build(elems)
    buf.seek(0)
    return buf
