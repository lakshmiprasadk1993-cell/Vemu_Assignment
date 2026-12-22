"""PDF generation, validation, and page rendering utilities using ReportLab, Pillow, and PyMuPDF."""

import hashlib
import io
import os
import numpy as np
import pymupdf as fitz
from PIL import Image, ImageOps, ImageEnhance
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def images_to_submission_pdf(image_bytes_list, output_path, metadata, apply_scan_filter=False):
    """Convert a list of raw image bytes into a standardized A4 PDF with academic metadata header.

    Returns the total page count written to output_path.
    """
    if not image_bytes_list:
        raise ValueError("At least one scanned page image is required.")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    page_width, page_height = A4
    margin_x = 28
    margin_bottom = 24
    header_height = 52

    pdf = canvas.Canvas(output_path, pagesize=A4)
    pdf.setTitle(f"{metadata.get('assignment_title', 'Assignment')} - {metadata.get('roll_number', '')}")

    for idx, raw_bytes in enumerate(image_bytes_list):
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img).convert("RGB")

        if apply_scan_filter:
            # High-contrast document scan enhancement while preserving stroke details
            gray = ImageOps.grayscale(img)
            gray = ImageOps.autocontrast(gray, cutoff=2)
            gray = ImageEnhance.Contrast(gray).enhance(1.35)
            img = gray.convert("RGB")

        # Reserve top strip for student & submission stamp
        pdf.setFillColorRGB(0.95, 0.97, 1.0)
        pdf.rect(margin_x, page_height - header_height - 12, page_width - 2 * margin_x, header_height, fill=1, stroke=0)
        pdf.setStrokeColorRGB(0.22, 0.42, 0.78)
        pdf.setLineWidth(0.8)
        pdf.rect(margin_x, page_height - header_height - 12, page_width - 2 * margin_x, header_height, fill=0, stroke=1)

        pdf.setFillColorRGB(0.1, 0.16, 0.28)
        pdf.setFont("Helvetica-Bold", 9)
        line1 = (
            f"{metadata.get('student_name', 'Student')} ({metadata.get('roll_number', '')})  |  "
            f"{metadata.get('department', '')} - {metadata.get('branch', '')} ({metadata.get('academic_year', '')}, Sec {metadata.get('section', '')})"
        )
        pdf.drawString(margin_x + 8, page_height - 28, line1[:110])

        pdf.setFont("Helvetica", 8)
        pdf.setFillColorRGB(0.25, 0.32, 0.45)
        line2 = (
            f"VEMU Institute of Technology  |  {metadata.get('assignment_title', '')}  |  "
            f"Submitted: {metadata.get('submitted_at', '')}  |  Page {idx + 1} of {len(image_bytes_list)}"
        )
        pdf.drawString(margin_x + 8, page_height - 44, line2[:120])

        avail_w = page_width - 2 * margin_x
        avail_h = page_height - header_height - 22 - margin_bottom

        img_w, img_h = img.size
        scale = min(avail_w / img_w, avail_h / img_h)
        draw_w = img_w * scale
        draw_h = img_h * scale
        draw_x = margin_x + (avail_w - draw_w) / 2
        draw_y = margin_bottom + (avail_h - draw_h) / 2

        img_buf = io.BytesIO()
        img.save(img_buf, format="JPEG", quality=88)
        img_buf.seek(0)
        pdf.drawImage(ImageReader(img_buf), draw_x, draw_y, width=draw_w, height=draw_h)
        pdf.showPage()

    pdf.save()
    return len(image_bytes_list)


def validate_and_count_pdf(pdf_path):
    """Validate a PDF file using PyMuPDF and return its page count."""
    with fitz.open(pdf_path) as doc:
        if doc.page_count < 1:
            raise ValueError("PDF contains zero pages.")
        return doc.page_count


def render_pdf_pages_as_png(pdf_path, max_pages=3, dpi=150):
    """Render up to max_pages of a PDF to PNG byte buffers for handwriting analysis."""
    rendered = []
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    with fitz.open(pdf_path) as doc:
        for i in range(min(doc.page_count, max_pages)):
            page = doc.load_page(i)
            pix = page.get_pixmap(matrix=mat, colorspace=fitz.csGRAY)
            rendered.append(pix.tobytes("png"))
    return rendered


def compute_raw_upload_hash(bytes_list):
    """Compute a deterministic SHA-256 hash over one or more uploaded raw byte payloads."""
    h = hashlib.sha256()
    for chunk in bytes_list:
        h.update(len(chunk).to_bytes(8, "big"))
        h.update(chunk)
    return h.hexdigest()


def compute_pdf_page_fingerprints(pdf_path, max_pages=5):
    """Compute perceptual dHash and 16x16 body thumbnails for duplicate document detection."""
    fingerprints = []
    png_pages = render_pdf_pages_as_png(pdf_path, max_pages=max_pages, dpi=100)
    for png in png_pages:
        img = Image.open(io.BytesIO(png)).convert("L")
        w, h = img.size
        # Crop out standardized top header banner (12%) and outer borders (3%)
        roi = img.crop((int(w * 0.03), int(h * 0.12), int(w * 0.97), int(h * 0.97)))

        # 64-bit dHash (9x8 grayscale comparison)
        small_9x8 = np.asarray(roi.resize((9, 8), Image.Resampling.BILINEAR), dtype=np.int16)
        bits = 0
        for row in range(8):
            for col in range(8):
                bits = (bits << 1) | (1 if small_9x8[row, col] > small_9x8[row, col + 1] else 0)
        dhash_hex = f"{bits:016x}"

        # 16x16 body thumbnail vector for high-confidence correlation check
        thumb_16 = np.asarray(roi.resize((16, 16), Image.Resampling.BILINEAR), dtype=np.uint8)
        std_val = float(np.std(thumb_16))
        fingerprints.append({
            "dhash": dhash_hex,
            "thumb": thumb_16.flatten().tolist(),
            "non_blank": std_val > 6.0,
        })
    return fingerprints


def _hamming_hex64(hex_a, hex_b):
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()


def _pearson_corr(vec_a, vec_b):
    a = np.asarray(vec_a, dtype=np.float64)
    b = np.asarray(vec_b, dtype=np.float64)
    a -= np.mean(a)
    b -= np.mean(b)
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    if denom < 1e-9:
        return 0.0
    return float(np.dot(a, b) / denom)


def are_documents_duplicate(hash_a, fps_a, hash_b, fps_b):
    """Return True if two submissions contain the same document or a reused identical page."""
    if hash_a and hash_b and hash_a == hash_b:
        return True
    if not fps_a or not fps_b:
        return False

    for pa in fps_a:
        if not pa.get("non_blank", True):
            continue
        for pb in fps_b:
            if not pb.get("non_blank", True):
                continue
            dist = _hamming_hex64(pa["dhash"], pb["dhash"])
            if dist <= 6:
                corr = _pearson_corr(pa["thumb"], pb["thumb"])
                if corr >= 0.92:
                    return True
    return False
