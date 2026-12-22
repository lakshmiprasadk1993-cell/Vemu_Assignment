"""AI-based Handwriting Similarity Detection Module using OpenCV, NumPy, and PyMuPDF.

Note: This module assists faculty academic verification by comparing structural handwriting
characteristics (letter shapes, strokes, spacing, slant, and writing patterns).
It does NOT independently establish student identity or prove academic misconduct.
All flagged pairs must be reviewed and verified by faculty members.
"""

import cv2
import numpy as np
from pdf_utils import render_pdf_pages_as_png

SIMILARITY_FLAG_THRESHOLD = 75.0


def _decode_gray_png(png_bytes):
    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    return img


def _preprocess_handwriting_region(gray_img):
    """Crop out top metadata header band and binarize handwriting ink."""
    h, w = gray_img.shape
    # Ignore top 11% where standardized header strip lives, and 2% outer margins
    y_start = int(h * 0.11)
    y_end = int(h * 0.97)
    x_start = int(w * 0.03)
    x_end = int(w * 0.97)
    roi = gray_img[y_start:y_end, x_start:x_end]

    # Gentle blur + adaptive threshold to isolate pen strokes regardless of paper lighting
    blurred = cv2.GaussianBlur(roi, (3, 3), 0)
    binary = cv2.adaptiveThreshold(
        blurred,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        25,
        12,
    )

    # Remove tiny specks
    kernel = np.ones((2, 2), np.uint8)
    cleaned = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
    return roi, cleaned


def _extract_page_features(gray_img):
    """Extract quantitative handwriting features from a single page image."""
    roi, ink_mask = _preprocess_handwriting_region(gray_img)
    total_pixels = float(ink_mask.size)
    ink_pixels = float(np.count_nonzero(ink_mask))
    if ink_pixels < 150:
        return None

    ink_density = ink_pixels / total_pixels

    # 1. Stroke width via Euclidean distance transform on foreground ink
    dist = cv2.distanceTransform(ink_mask, cv2.DIST_L2, 3)
    stroke_vals = dist[ink_mask > 0]
    mean_stroke_width = float(np.mean(stroke_vals) * 2.0) if stroke_vals.size else 1.0
    std_stroke_width = float(np.std(stroke_vals) * 2.0) if stroke_vals.size else 0.0

    # 2. Slant & Stroke Orientation Histogram (Sobel gradients masked to stroke edges)
    gx = cv2.Sobel(roi, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(roi, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    # Edge angle in [0, 180)
    angle = (np.arctan2(gy, gx) * 180.0 / np.pi) % 180.0

    edge_mask = (mag > np.percentile(mag, 78)) & (cv2.dilate(ink_mask, np.ones((3, 3), np.uint8)) > 0)
    if np.count_nonzero(edge_mask) > 50:
        hist, _ = np.histogram(angle[edge_mask], bins=12, range=(0.0, 180.0), weights=mag[edge_mask])
        hist = hist.astype(np.float64)
        hist /= (np.sum(hist) + 1e-9)
    else:
        hist = np.full(12, 1.0 / 12.0, dtype=np.float64)

    # 3. Letter shapes: Connected-component bounding box statistics
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(ink_mask, connectivity=8)
    aspect_ratios = []
    heights = []
    fill_ratios = []
    h_img, w_img = ink_mask.shape
    for lbl in range(1, num_labels):
        bw = stats[lbl, cv2.CC_STAT_WIDTH]
        bh = stats[lbl, cv2.CC_STAT_HEIGHT]
        area = stats[lbl, cv2.CC_STAT_AREA]
        # Filter out noise specks and full-page frames
        if area < 16 or bh < 5 or bw < 3 or bh > h_img * 0.25 or bw > w_img * 0.5:
            continue
        aspect_ratios.append(bw / float(bh))
        heights.append(bh / float(h_img))
        fill_ratios.append(area / float(bw * bh))

    if aspect_ratios:
        med_aspect = float(np.median(aspect_ratios))
        iqr_aspect = float(np.percentile(aspect_ratios, 75) - np.percentile(aspect_ratios, 25))
        med_height = float(np.median(heights))
        med_fill = float(np.median(fill_ratios))
    else:
        med_aspect, iqr_aspect, med_height, med_fill = 0.8, 0.3, 0.02, 0.4

    # 4. Line & Word Spacing Rhythm via projection profiles
    row_proj = np.mean(ink_mask > 0, axis=1)
    active_rows = row_proj > (np.max(row_proj) * 0.12 if np.max(row_proj) > 0 else 0.01)
    # Transitions between text lines and blank gaps
    transitions = np.diff(active_rows.astype(np.int8))
    line_starts = np.where(transitions == 1)[0]
    if len(line_starts) >= 2:
        line_gaps = np.diff(line_starts) / float(h_img)
        med_line_spacing = float(np.median(line_gaps))
        std_line_spacing = float(np.std(line_gaps))
    else:
        med_line_spacing, std_line_spacing = 0.05, 0.01

    col_proj = np.mean(ink_mask > 0, axis=0)
    col_blank_ratio = float(np.mean(col_proj < 0.01))

    # 5. Writing Pattern Texture via log-scaled Hu moments
    moments = cv2.moments(ink_mask)
    hu = cv2.HuMoments(moments).flatten()
    log_hu = []
    for v in hu[:5]:
        if v == 0:
            log_hu.append(0.0)
        else:
            log_hu.append(float(-np.sign(v) * np.log10(abs(v) + 1e-12)))

    return {
        "slant_hist": hist.tolist(),
        "ink_density": ink_density,
        "mean_stroke_width": mean_stroke_width,
        "std_stroke_width": std_stroke_width,
        "med_aspect": med_aspect,
        "iqr_aspect": iqr_aspect,
        "med_height": med_height,
        "med_fill": med_fill,
        "med_line_spacing": med_line_spacing,
        "std_line_spacing": std_line_spacing,
        "col_blank_ratio": col_blank_ratio,
        "log_hu": log_hu,
    }


def extract_handwriting_features(pdf_path):
    """Extract aggregated handwriting features across up to 3 pages of a submitted PDF."""
    png_pages = render_pdf_pages_as_png(pdf_path, max_pages=3, dpi=140)
    page_feats = []
    for png in png_pages:
        gray = _decode_gray_png(png)
        if gray is None:
            continue
        feats = _extract_page_features(gray)
        if feats is not None:
            page_feats.append(feats)

    if not page_feats:
        return {
            "valid": False,
            "slant_hist": [1.0 / 12.0] * 12,
            "ink_density": 0.0,
            "mean_stroke_width": 0.0,
            "std_stroke_width": 0.0,
            "med_aspect": 0.0,
            "iqr_aspect": 0.0,
            "med_height": 0.0,
            "med_fill": 0.0,
            "med_line_spacing": 0.0,
            "std_line_spacing": 0.0,
            "col_blank_ratio": 0.0,
            "log_hu": [0.0] * 5,
            "pages_analyzed": 0,
        }

    # Average across analyzed pages
    agg = {"valid": True, "pages_analyzed": len(page_feats)}
    scalar_keys = [
        "ink_density",
        "mean_stroke_width",
        "std_stroke_width",
        "med_aspect",
        "iqr_aspect",
        "med_height",
        "med_fill",
        "med_line_spacing",
        "std_line_spacing",
        "col_blank_ratio",
    ]
    for k in scalar_keys:
        agg[k] = float(np.mean([pf[k] for pf in page_feats]))

    slant_mat = np.array([pf["slant_hist"] for pf in page_feats], dtype=np.float64)
    mean_slant = np.mean(slant_mat, axis=0)
    mean_slant /= (np.sum(mean_slant) + 1e-9)
    agg["slant_hist"] = mean_slant.tolist()

    hu_mat = np.array([pf["log_hu"] for pf in page_feats], dtype=np.float64)
    agg["log_hu"] = np.mean(hu_mat, axis=0).tolist()
    return agg


def _cosine_similarity(a, b):
    va = np.asarray(a, dtype=np.float64)
    vb = np.asarray(b, dtype=np.float64)
    na = np.linalg.norm(va)
    nb = np.linalg.norm(vb)
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return float(np.clip(np.dot(va, vb) / (na * nb), 0.0, 1.0))


def _rbf_vector_similarity(vec_a, vec_b, scales):
    va = np.asarray(vec_a, dtype=np.float64)
    vb = np.asarray(vec_b, dtype=np.float64)
    sc = np.asarray(scales, dtype=np.float64)
    diff = (va - vb) / sc
    dist_sq = float(np.mean(diff * diff))
    return float(np.exp(-0.65 * dist_sq))


def compare_handwriting(feat_a, feat_b):
    """Compare two extracted handwriting feature dictionaries and return (score_pct, breakdown)."""
    if not feat_a.get("valid") or not feat_b.get("valid"):
        breakdown = {
            "slant_similarity": 0.0,
            "stroke_similarity": 0.0,
            "letter_shape_similarity": 0.0,
            "spacing_similarity": 0.0,
            "pattern_similarity": 0.0,
        }
        return 0.0, breakdown

    # 1. Slant & directional stroke distribution (cosine + histogram intersection)
    slant_cos = _cosine_similarity(feat_a["slant_hist"], feat_b["slant_hist"])
    ha = np.asarray(feat_a["slant_hist"], dtype=np.float64)
    hb = np.asarray(feat_b["slant_hist"], dtype=np.float64)
    slant_inter = float(np.sum(np.minimum(ha, hb)))
    slant_sim = 0.5 * slant_cos + 0.5 * slant_inter

    # 2. Stroke thickness & ink density
    stroke_sim = _rbf_vector_similarity(
        [feat_a["mean_stroke_width"], feat_a["std_stroke_width"], feat_a["ink_density"]],
        [feat_b["mean_stroke_width"], feat_b["std_stroke_width"], feat_b["ink_density"]],
        [1.2, 0.8, 0.04],
    )

    # 3. Letter shape geometry (aspect ratio, relative char height, fill ratio)
    shape_sim = _rbf_vector_similarity(
        [feat_a["med_aspect"], feat_a["iqr_aspect"], feat_a["med_height"], feat_a["med_fill"]],
        [feat_b["med_aspect"], feat_b["iqr_aspect"], feat_b["med_height"], feat_b["med_fill"]],
        [0.30, 0.25, 0.012, 0.14],
    )

    # 4. Line & horizontal spacing pattern
    spacing_sim = _rbf_vector_similarity(
        [feat_a["med_line_spacing"], feat_a["std_line_spacing"], feat_a["col_blank_ratio"]],
        [feat_b["med_line_spacing"], feat_b["std_line_spacing"], feat_b["col_blank_ratio"]],
        [0.025, 0.015, 0.18],
    )

    # 5. Writing pattern Hu-moment signature
    pattern_sim = _rbf_vector_similarity(
        feat_a["log_hu"],
        feat_b["log_hu"],
        [1.5, 2.0, 2.5, 2.5, 3.5],
    )

    overall = (
        0.30 * slant_sim
        + 0.22 * stroke_sim
        + 0.24 * shape_sim
        + 0.14 * spacing_sim
        + 0.10 * pattern_sim
    )
    score_pct = round(float(np.clip(overall * 100.0, 0.0, 99.9)), 1)

    breakdown = {
        "slant_similarity": round(slant_sim * 100.0, 1),
        "stroke_similarity": round(stroke_sim * 100.0, 1),
        "letter_shape_similarity": round(shape_sim * 100.0, 1),
        "spacing_similarity": round(spacing_sim * 100.0, 1),
        "pattern_similarity": round(pattern_sim * 100.0, 1),
    }
    return score_pct, breakdown
