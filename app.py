"""Smart Assignment Submission System - Flask Backend & Offline Web/Mobile Server."""

import base64
import gzip
import json
import os
import socket
import uuid
from datetime import datetime
from functools import wraps

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from database import ACADEMIC_CATALOG, SECTIONS
from store import QUESTIONS_DIR, SUBMISSIONS_DIR, store

# Keep default threshold here so normal web/API requests do not eagerly load OpenCV/PyMuPDF/ReportLab
SIMILARITY_FLAG_THRESHOLD = 75.0

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

os.makedirs(QUESTIONS_DIR, exist_ok=True)
os.makedirs(SUBMISSIONS_DIR, exist_ok=True)

ALLOWED_QUESTION_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".doc", ".docx"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

app = Flask(__name__, static_folder="static", template_folder="templates")
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.secret_key = os.environ.get("SASS_SECRET_KEY", "smart-assignment-offline-secret-2026")
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024  # 32 MB max upload
if os.environ.get("RENDER") or os.environ.get("SASS_CROSS_SITE_COOKIES") == "1":
    app.config["SESSION_COOKIE_SAMESITE"] = "None"
    app.config["SESSION_COOKIE_SECURE"] = True

store.init()
_TOKEN_SERIALIZER = URLSafeTimedSerializer(app.secret_key, salt="sass-auth-token-v1")
TOKEN_MAX_AGE_SECONDS = 30 * 24 * 3600


def generate_auth_token(role, user_id):
    """Return a signed token for cross-origin Netlify/Render/mobile API & download requests."""
    return _TOKEN_SERIALIZER.dumps({"role": role, "user_id": int(user_id)})


def verify_auth_token(token):
    if not token:
        return None, None
    try:
        data = _TOKEN_SERIALIZER.loads(token, max_age=TOKEN_MAX_AGE_SECONDS)
        return data.get("role"), data.get("user_id")
    except (BadSignature, SignatureExpired, TypeError, ValueError):
        return None, None


def get_auth_identity():
    """Resolve authenticated (role, user_id) from Flask session, Bearer header, or query token."""
    user_role = session.get("role")
    user_id = session.get("user_id")
    if user_role and user_id:
        return user_role, user_id
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return verify_auth_token(auth_header[7:].strip())
    q_token = request.args.get("token", "").strip()
    if q_token:
        return verify_auth_token(q_token)
    return None, None


def now_iso():
    """Return local ISO timestamp truncated to seconds."""
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def format_readable_dt(iso_str):
    """Format YYYY-MM-DDTHH:MM(:SS) cleanly for display."""
    if not iso_str:
        return ""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(iso_str, fmt).strftime("%d %b %Y, %I:%M %p")
        except ValueError:
            continue
    return iso_str


def parse_dt(iso_str):
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(iso_str, fmt)
        except ValueError:
            continue
    raise ValueError(f"Unsupported datetime format: {iso_str}")


def get_local_lan_ips():
    """Discover non-loopback local IPv4 addresses for offline LAN/Wi-Fi access."""
    ips = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.add(ip)
    except OSError:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            ips.add(ip)
        sock.close()
    except OSError:
        pass
    return sorted(ips)


@app.after_request
def add_cors_and_pwa_headers(response):
    """Allow cross-origin clients, cache static assets, set SW header, and gzip text/JSON payloads."""
    origin = request.headers.get("Origin")
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    if request.path == "/sw.js":
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
    elif request.path.startswith("/static/") and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=86400"

    # Compress HTML/CSS/JS/JSON >= 1 KB when client supports gzip
    if (
        response.status_code == 200
        and not response.direct_passthrough
        and "Content-Encoding" not in response.headers
        and "gzip" in request.headers.get("Accept-Encoding", "").lower()
    ):
        ctype = response.content_type or ""
        if any(t in ctype for t in ("text/", "application/json", "application/javascript")):
            raw = response.get_data()
            if len(raw) >= 1024:
                compressed = gzip.compress(raw, compresslevel=5)
                response.set_data(compressed)
                response.headers["Content-Encoding"] = "gzip"
                response.headers["Content-Length"] = str(len(compressed))
                vary = response.headers.get("Vary", "")
                if "Accept-Encoding" not in vary:
                    response.headers["Vary"] = f"{vary}, Accept-Encoding".strip(", ")
    return response


@app.route("/api/<path:_any>", methods=["OPTIONS"])
def api_options(_any):
    return ("", 204)


def login_required(role=None):
    """Decorator enforcing session or Bearer token login and optional user role ('student' or 'faculty')."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user_role, user_id = get_auth_identity()
            if not user_id or (role and user_role != role):
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required."}), 401
                target = "student_login_page" if role == "student" else "faculty_login_page"
                return redirect(url_for(target))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def get_current_user():
    role, user_id = get_auth_identity()
    if not role or not user_id:
        return None
    return store.get_user(role, user_id)


# ---------------------------------------------------------------------------
# Web & Mobile HTML Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    port = request.host.split(":")[-1] if ":" in request.host else "5000"
    lan_ips = get_local_lan_ips()
    lan_urls = [f"http://{ip}:{port}" for ip in lan_ips]
    local_url = f"http://127.0.0.1:{port}"
    return render_template(
        "index.html",
        user=get_current_user(),
        local_url=local_url,
        lan_urls=lan_urls,
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/mobile")
def mobile_app():
    port = request.host.split(":")[-1] if ":" in request.host else "5000"
    lan_ips = get_local_lan_ips()
    lan_urls = [f"http://{ip}:{port}/mobile" for ip in lan_ips]
    return render_template(
        "mobile.html",
        user=get_current_user(),
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
        lan_urls=lan_urls,
        local_url=f"http://127.0.0.1:{port}/mobile",
    )


@app.route("/manifest.webmanifest")
def manifest():
    return send_from_directory(
        os.path.join(BASE_DIR, "static"),
        "manifest.webmanifest",
        mimetype="application/manifest+json",
    )


@app.route("/sw.js")
def service_worker():
    return send_from_directory(
        os.path.join(BASE_DIR, "static"),
        "sw.js",
        mimetype="application/javascript",
    )


@app.route("/student/register")
def student_register_page():
    if session.get("role") == "student":
        return redirect(url_for("student_dashboard_page"))
    return render_template(
        "auth.html",
        mode="register",
        role="student",
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/student/login")
def student_login_page():
    if session.get("role") == "student":
        return redirect(url_for("student_dashboard_page"))
    return render_template(
        "auth.html",
        mode="login",
        role="student",
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/faculty/register")
def faculty_register_page():
    if session.get("role") == "faculty":
        return redirect(url_for("faculty_dashboard_page"))
    return render_template(
        "auth.html",
        mode="register",
        role="faculty",
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/faculty/login")
def faculty_login_page():
    if session.get("role") == "faculty":
        return redirect(url_for("faculty_dashboard_page"))
    return render_template(
        "auth.html",
        mode="login",
        role="faculty",
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/student/forgot-password")
def student_forgot_password_page():
    return render_template(
        "auth.html",
        mode="forgot",
        role="student",
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/faculty/forgot-password")
def faculty_forgot_password_page():
    return render_template(
        "auth.html",
        mode="forgot",
        role="faculty",
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/student/dashboard")
@login_required("student")
def student_dashboard_page():
    return render_template(
        "student_dashboard.html",
        user=get_current_user(),
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
    )


@app.route("/faculty/dashboard")
@login_required("faculty")
def faculty_dashboard_page():
    return render_template(
        "faculty_dashboard.html",
        user=get_current_user(),
        catalog=ACADEMIC_CATALOG,
        sections=SECTIONS,
        flag_threshold=SIMILARITY_FLAG_THRESHOLD,
    )


@app.route("/logout")
def logout_page():
    session.clear()
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Public / Auth API Routes
# ---------------------------------------------------------------------------

@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify({
        "ok": True,
        "backend": store.backend_name,
        "storage_mode": getattr(store, "storage_mode", "local"),
    })


@app.route("/api/catalog", methods=["GET"])
def api_catalog():
    port = request.host.split(":")[-1] if ":" in request.host else "5000"
    lan_ips = get_local_lan_ips()
    return jsonify({
        "catalog": ACADEMIC_CATALOG,
        "sections": SECTIONS,
        "flag_threshold": SIMILARITY_FLAG_THRESHOLD,
        "backend": store.backend_name,
        "local_url": f"http://127.0.0.1:{port}",
        "lan_urls": [f"http://{ip}:{port}" for ip in lan_ips],
        "mobile_urls": [f"http://{ip}:{port}/mobile" for ip in lan_ips],
    })


@app.route("/api/me", methods=["GET"])
def api_me():
    user = get_current_user()
    if not user:
        return jsonify({"authenticated": False, "user": None})
    return jsonify({"authenticated": True, "user": user})


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/student/register", methods=["POST"])
def api_student_register():
    data = request.get_json(silent=True) or request.form
    required = ["name", "roll_number", "email", "password", "department", "branch", "academic_year", "section"]
    missing = [f for f in required if not str(data.get(f, "")).strip()]
    if missing:
        return jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400

    name = data["name"].strip()
    roll_number = data["roll_number"].strip().upper()
    email = data["email"].strip().lower()
    password = data["password"]
    department = data["department"].strip()
    branch = data["branch"].strip()
    academic_year = data["academic_year"].strip()
    section = _normalize_section_token(data["section"])

    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400

    if store.find_student_duplicate(roll_number, email):
        return jsonify({"error": "A student with this Roll Number or Email already exists."}), 409

    user_id = store.create_student(
        name,
        roll_number,
        email,
        generate_password_hash(password),
        department,
        branch,
        academic_year,
        section,
        now_iso(),
    )
    session["role"] = "student"
    session["user_id"] = user_id

    user = store.get_user("student", user_id)
    return jsonify({
        "ok": True,
        "redirect": "/student/dashboard",
        "token": generate_auth_token("student", user_id),
        "user": user,
    }), 201


@app.route("/api/student/login", methods=["POST"])
def api_student_login():
    data = request.get_json(silent=True) or request.form
    identifier = str(data.get("identifier", data.get("email", ""))).strip()
    password = str(data.get("password", ""))
    if not identifier or not password:
        return jsonify({"error": "Roll number / email and password are required."}), 400

    student = store.find_student_by_identifier(identifier)

    if not student or not check_password_hash(student["password_hash"], password):
        return jsonify({"error": "Invalid student credentials."}), 401

    session["role"] = "student"
    session["user_id"] = student["id"]
    user = store.get_user("student", student["id"])
    return jsonify({
        "ok": True,
        "redirect": "/student/dashboard",
        "token": generate_auth_token("student", student["id"]),
        "user": user,
    })


@app.route("/api/faculty/register", methods=["POST"])
def api_faculty_register():
    data = request.get_json(silent=True) or request.form
    required = ["name", "faculty_code", "email", "password", "department"]
    missing = [f for f in required if not str(data.get(f, "")).strip()]
    if missing:
        return jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400

    name = data["name"].strip()
    faculty_code = data["faculty_code"].strip().upper()
    email = data["email"].strip().lower()
    password = data["password"]
    department = data["department"].strip()
    designation = str(data.get("designation", "Assistant Professor")).strip() or "Assistant Professor"

    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400

    if store.find_faculty_duplicate(faculty_code, email):
        return jsonify({"error": "A faculty account with this Faculty ID or Email already exists."}), 409

    user_id = store.create_faculty(
        name,
        faculty_code,
        email,
        generate_password_hash(password),
        department,
        designation,
        now_iso(),
    )
    session["role"] = "faculty"
    session["user_id"] = user_id

    user = store.get_user("faculty", user_id)
    return jsonify({
        "ok": True,
        "redirect": "/faculty/dashboard",
        "token": generate_auth_token("faculty", user_id),
        "user": user,
    }), 201


@app.route("/api/faculty/login", methods=["POST"])
def api_faculty_login():
    data = request.get_json(silent=True) or request.form
    identifier = str(data.get("identifier", data.get("email", ""))).strip()
    password = str(data.get("password", ""))
    if not identifier or not password:
        return jsonify({"error": "Faculty ID / email and password are required."}), 400

    fac = store.find_faculty_by_identifier(identifier)

    if not fac or not check_password_hash(fac["password_hash"], password):
        return jsonify({"error": "Invalid faculty credentials."}), 401

    session["role"] = "faculty"
    session["user_id"] = fac["id"]
    user = store.get_user("faculty", fac["id"])
    return jsonify({
        "ok": True,
        "redirect": "/faculty/dashboard",
        "token": generate_auth_token("faculty", fac["id"]),
        "user": user,
    })


@app.route("/api/student/forgot-password", methods=["POST"])
def api_student_forgot_password():
    data = request.get_json(silent=True) or request.form
    roll_number = str(data.get("roll_number", "")).strip().upper()
    email = str(data.get("email", "")).strip().lower()
    new_password = str(data.get("new_password", ""))
    confirm_password = data.get("confirm_password")

    if not roll_number or not email or not new_password:
        return jsonify({"error": "Roll number, registered email, and new password are required."}), 400
    if len(new_password) < 4:
        return jsonify({"error": "New password must be at least 4 characters."}), 400
    if confirm_password is not None and str(confirm_password) != new_password:
        return jsonify({"error": "New password and confirm password do not match."}), 400

    student = store.find_student_for_reset(roll_number, email)
    if not student:
        return jsonify({"error": "No student account matches that Roll Number and registered Email."}), 404

    store.update_student_password(student["id"], generate_password_hash(new_password))
    return jsonify({
        "ok": True,
        "redirect": "/student/login",
        "message": "Password reset successfully! You can now sign in with your new password.",
    })


@app.route("/api/faculty/forgot-password", methods=["POST"])
def api_faculty_forgot_password():
    data = request.get_json(silent=True) or request.form
    faculty_code = str(data.get("faculty_code", "")).strip().upper()
    email = str(data.get("email", "")).strip().lower()
    new_password = str(data.get("new_password", ""))
    confirm_password = data.get("confirm_password")

    if not faculty_code or not email or not new_password:
        return jsonify({"error": "Faculty ID, registered email, and new password are required."}), 400
    if len(new_password) < 4:
        return jsonify({"error": "New password must be at least 4 characters."}), 400
    if confirm_password is not None and str(confirm_password) != new_password:
        return jsonify({"error": "New password and confirm password do not match."}), 400

    fac = store.find_faculty_for_reset(faculty_code, email)
    if not fac:
        return jsonify({"error": "No faculty account matches that Faculty ID and registered Email."}), 404

    store.update_faculty_password(fac["id"], generate_password_hash(new_password))
    return jsonify({
        "ok": True,
        "redirect": "/faculty/login",
        "message": "Password reset successfully! You can now sign in with your new password.",
    })


# ---------------------------------------------------------------------------
# Student APIs (Targeted Visibility + Scan-to-PDF + Deadline Enforcement)
# ---------------------------------------------------------------------------

def _normalize_section_token(raw_token):
    """Normalize section input, stripping redundant leading 'SEC' or 'SECTION' labels."""
    s = str(raw_token or "").strip().upper()
    for prefix in ("SECTION ", "SEC "):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
    return s


def _parse_sections(raw_val):
    """Parse single, comma-separated, or list section values into ordered unique uppercase tokens."""
    if raw_val is None:
        return []
    tokens = []
    if isinstance(raw_val, (list, tuple)):
        for item in raw_val:
            tokens.extend(str(item).split(","))
    else:
        tokens.extend(str(raw_val).split(","))
    cleaned = []
    for t in tokens:
        s = _normalize_section_token(t)
        if s and s not in cleaned:
            cleaned.append(s)
    return cleaned


@app.route("/api/student/assignments", methods=["GET"])
@login_required("student")
def api_student_assignments():
    student = get_current_user()
    now_dt = datetime.now()
    rows = store.list_student_assignments_joined(student)

    assignments = []
    stats = {"total": 0, "not_submitted": 0, "pending": 0, "submitted": 0, "missed": 0, "evaluated": 0}
    for r in rows:
        item = dict(r)
        if student["section"].upper() not in _parse_sections(item["section"]):
            continue
        deadline_dt = parse_dt(item["deadline"])
        is_past_deadline = now_dt > deadline_dt
        item["is_past_deadline"] = is_past_deadline
        item["deadline_readable"] = format_readable_dt(item["deadline"])
        item["created_readable"] = format_readable_dt(item["created_at"])
        item["submitted_readable"] = format_readable_dt(item["submitted_at"])

        stats["total"] += 1
        if item["submission_id"]:
            is_verified = item["marks"] is not None or item["submission_status"] in ("evaluated", "verified")
            item["is_verified"] = is_verified
            if is_verified:
                item["display_state"] = "submitted"
                stats["submitted"] += 1
                if item["marks"] is not None or item["submission_status"] == "evaluated":
                    stats["evaluated"] += 1
            else:
                item["display_state"] = "pending"
                stats["pending"] += 1
        elif is_past_deadline:
            item["is_verified"] = False
            item["display_state"] = "missed"
            stats["missed"] += 1
        else:
            item["is_verified"] = False
            item["display_state"] = "not_submitted"
            stats["not_submitted"] += 1

        assignments.append(item)

    return jsonify({"student": student, "stats": stats, "assignments": assignments})


@app.route("/api/student/assignments/<int:assignment_id>/submit", methods=["POST"])
@login_required("student")
def api_student_submit_assignment(assignment_id):
    student = get_current_user()
    now_dt = datetime.now()
    submitted_ts = now_dt.strftime("%Y-%m-%dT%H:%M:%S")

    assignment = store.get_assignment(assignment_id)
    if not assignment:
        return jsonify({"error": "Assignment not found."}), 404

    # Verify department, branch, academic year, and section access control
    if (
        assignment["department"] != student["department"]
        or assignment["branch"] != student["branch"]
        or assignment["academic_year"] != student["academic_year"]
        or student["section"].upper() not in _parse_sections(assignment["section"])
    ):
        return jsonify({"error": "Access denied: this assignment is not assigned to your branch/section."}), 403

    # Automatic deadline verification
    deadline_dt = parse_dt(assignment["deadline"])
    if now_dt > deadline_dt:
        return jsonify({
            "error": f"Submission closed! The deadline ({format_readable_dt(assignment['deadline'])}) has passed."
        }), 403

    existing = store.get_student_submission(assignment_id, student["id"])
    payload_json = request.get_json(silent=True) if request.is_json else None
    allow_replace = (
        request.args.get("replace") == "1"
        or (payload_json and bool(payload_json.get("replace")))
        or request.form.get("replace", "").lower() == "true"
    )
    if existing:
        if not allow_replace:
            return jsonify({"error": "You have already submitted this assignment."}), 409
        if existing["marks"] is not None or existing["status"] in ("evaluated", "verified"):
            return jsonify({"error": "Verified/evaluated submissions cannot be re-uploaded."}), 403

    # Accept either:
    # 1) Multipart form 'images' (scanned pages) -> converted to PDF
    # 2) JSON 'base64_pages' (list of data URLs from browser/mobile camera canvas) -> converted to PDF
    # 3) Multipart form 'pdf_file' -> validated PDF
    filename = f"sub_{assignment_id}_{student['roll_number']}_{uuid.uuid4().hex[:8]}.pdf"
    output_path = os.path.join(SUBMISSIONS_DIR, filename)

    metadata = {
        "student_name": student["name"],
        "roll_number": student["roll_number"],
        "department": student["department"],
        "branch": student["branch"],
        "academic_year": student["academic_year"],
        "section": student["section"],
        "assignment_title": assignment["title"],
        "submitted_at": format_readable_dt(submitted_ts),
    }

    from pdf_utils import (
        are_documents_duplicate,
        compute_pdf_page_fingerprints,
        compute_raw_upload_hash,
        images_to_submission_pdf,
        validate_and_count_pdf,
    )

    raw_list = []
    try:
        if request.is_json:
            payload = payload_json or {}
            b64_pages = payload.get("base64_pages") or []
            apply_filter = bool(payload.get("enhance_scan", True))
            if not b64_pages:
                return jsonify({"error": "No scanned pages provided."}), 400
            for item in b64_pages:
                if "," in item:
                    item = item.split(",", 1)[1]
                raw_list.append(base64.b64decode(item))
            page_count = images_to_submission_pdf(raw_list, output_path, metadata, apply_scan_filter=apply_filter)
        elif "pdf_file" in request.files and request.files["pdf_file"].filename:
            pdf_upload = request.files["pdf_file"]
            ext = os.path.splitext(pdf_upload.filename)[1].lower()
            if ext != ".pdf":
                return jsonify({"error": "Direct document upload must be a .pdf file."}), 400
            pdf_bytes = pdf_upload.read()
            raw_list = [pdf_bytes]
            with open(output_path, "wb") as out_f:
                out_f.write(pdf_bytes)
            page_count = validate_and_count_pdf(output_path)
        else:
            img_files = request.files.getlist("images")
            apply_filter = request.form.get("enhance_scan", "true").lower() == "true"
            for f in img_files:
                if not f.filename:
                    continue
                ext = os.path.splitext(f.filename)[1].lower()
                if ext not in ALLOWED_IMAGE_EXTS:
                    return jsonify({"error": f"Unsupported image format: {ext}"}), 400
                raw_list.append(f.read())
            if not raw_list:
                return jsonify({"error": "Please capture/upload scanned images or a PDF file."}), 400
            page_count = images_to_submission_pdf(raw_list, output_path, metadata, apply_scan_filter=apply_filter)
    except Exception as exc:
        if os.path.exists(output_path):
            os.remove(output_path)
        return jsonify({"error": f"Failed to process submission PDF: {exc}"}), 400

    # Duplicate document check: one document may only be uploaded by one student
    raw_hash = compute_raw_upload_hash(raw_list)
    try:
        page_fps = compute_pdf_page_fingerprints(output_path)
    except Exception:
        page_fps = []

    other_subs = store.list_other_submissions(student["id"])

    for other in other_subs:
        other_fps = None
        if other["page_fingerprints"]:
            try:
                other_fps = json.loads(other["page_fingerprints"])
            except json.JSONDecodeError:
                other_fps = None
        if other_fps is None:
            other_path = store.get_submission_file_path(other["pdf_file"])
            if other_path and os.path.exists(other_path):
                try:
                    other_fps = compute_pdf_page_fingerprints(other_path)
                    store.update_submission_fingerprints(other["id"], json.dumps(other_fps))
                except Exception:
                    other_fps = []
            else:
                other_fps = []

        if are_documents_duplicate(raw_hash, page_fps, other["doc_hash"], other_fps):
            if os.path.exists(output_path):
                os.remove(output_path)
            return jsonify({
                "error": (
                    "Duplicate document detected! This document has already been submitted by another student. "
                    "Only one student can upload a document — please clear and re-upload your own original file."
                ),
                "duplicate_detected": True,
                "reupload_required": True,
            }), 409

    # Extract handwriting feature signature immediately for fast similarity checks
    try:
        from handwriting import extract_handwriting_features
        hw_features = extract_handwriting_features(output_path)
    except Exception:
        hw_features = {"valid": False}

    store.save_submission_file(filename, output_path)
    if existing:
        store.delete_submission_file(existing["pdf_file"])

    submission_id = store.upsert_submission_on_upload(
        existing["id"] if existing else None,
        assignment_id,
        student["id"],
        filename,
        page_count,
        submitted_ts,
        json.dumps(hw_features),
        raw_hash,
        json.dumps(page_fps),
    )

    return jsonify({
        "ok": True,
        "submission_id": submission_id,
        "pdf_file": filename,
        "page_count": page_count,
        "submitted_at": format_readable_dt(submitted_ts),
        "message": "Assignment uploaded! Status is Pending until verified by faculty.",
    }), 201


# ---------------------------------------------------------------------------
# File Download Endpoints (Question Files & Submitted PDFs)
# ---------------------------------------------------------------------------

@app.route("/api/assignments/<int:assignment_id>/question", methods=["GET"])
@login_required()
def api_download_question(assignment_id):
    user = get_current_user()
    assignment = store.get_assignment(assignment_id)
    if not assignment or not assignment["question_file"]:
        return jsonify({"error": "Question file not found."}), 404

    if user["role"] == "student":
        if (
            assignment["department"] != user["department"]
            or assignment["branch"] != user["branch"]
            or assignment["academic_year"] != user["academic_year"]
            or user["section"].upper() not in _parse_sections(assignment["section"])
        ):
            return jsonify({"error": "Access denied for your branch/section."}), 403
    elif user["role"] == "faculty" and assignment["faculty_id"] != user["id"]:
        return jsonify({"error": "Access denied: this assignment belongs to another faculty member."}), 403

    file_path = store.get_question_file_path(assignment["question_file"])
    if not file_path or not os.path.exists(file_path):
        return jsonify({"error": "Question file missing on server."}), 404
    as_attachment = request.args.get("download", "1") == "1"
    return send_file(file_path, as_attachment=as_attachment)


@app.route("/api/submissions/<int:submission_id>/pdf", methods=["GET"])
@login_required()
def api_download_submission_pdf(submission_id):
    user = get_current_user()
    sub = store.get_submission_with_assignment(submission_id)
    if not sub:
        return jsonify({"error": "Submission not found."}), 404

    if user["role"] == "student" and sub["student_id"] != user["id"]:
        return jsonify({"error": "Access denied."}), 403
    if user["role"] == "faculty" and sub["faculty_id"] != user["id"]:
        return jsonify({"error": "Access denied: submission belongs to another faculty member's assignment."}), 403

    file_path = store.get_submission_file_path(sub["pdf_file"])
    if not file_path or not os.path.exists(file_path):
        return jsonify({"error": "Submitted PDF missing on server."}), 404
    as_attachment = request.args.get("download", "0") == "1"
    return send_file(file_path, mimetype="application/pdf", as_attachment=as_attachment)


# ---------------------------------------------------------------------------
# Faculty APIs (Dashboard, Create Assignments, Evaluate, AI Similarity)
# ---------------------------------------------------------------------------

AI_DISCLAIMER = (
    "AI Handwriting Similarity Detection assists faculty verification only. "
    "It does not independently establish student identity or prove academic misconduct. "
    "All flagged pairs must be manually reviewed and verified by faculty."
)


def _fetch_faculty_dashboard_data(faculty):
    now_dt = datetime.now()
    students_rows = store.list_students_by_department(faculty["department"])
    total_students = len(students_rows)
    assignments_rows = store.list_assignments_for_faculty(faculty["id"])
    total_flagged = store.count_flagged_for_faculty(faculty["id"])

    total_submitted = 0
    total_pending = 0
    total_not_submitted = 0
    total_missed = 0

    assignments = []
    for a in assignments_rows:
        item = dict(a)
        deadline_dt = parse_dt(item["deadline"])
        is_past = now_dt > deadline_dt
        item["is_past_deadline"] = is_past
        item["deadline_readable"] = format_readable_dt(item["deadline"])
        item["created_readable"] = format_readable_dt(item["created_at"])

        sec_list = _parse_sections(item["section"])
        target_students, verified_count, pending_count, flagged_count = store.get_assignment_metrics(item, sec_list)

        uploaded_count = verified_count + pending_count
        unsubmitted = max(0, target_students - uploaded_count)
        not_submitted_count = 0 if is_past else unsubmitted
        missed_count = unsubmitted if is_past else 0

        total_submitted += verified_count
        total_pending += pending_count
        total_not_submitted += not_submitted_count
        total_missed += missed_count

        item["target_students"] = target_students
        item["submitted_count"] = verified_count
        item["pending_count"] = pending_count
        item["not_submitted_count"] = not_submitted_count
        item["missed_count"] = missed_count
        item["flagged_count"] = flagged_count
        assignments.append(item)

    return {
        "faculty": faculty,
        "summary": {
            "total_students": total_students,
            "assignments_posted": len(assignments),
            "submitted_assignments": total_submitted,
            "pending_submissions": total_pending,
            "not_submitted_submissions": total_not_submitted,
            "missed_submissions": total_missed,
            "flagged_similarity_pairs": total_flagged,
        },
        "assignments": assignments,
        "students": [dict(s) for s in students_rows],
    }


def _fetch_assignment_details(assignment_id, faculty_id=None):
    now_dt = datetime.now()
    assignment = store.get_assignment(assignment_id, faculty_id=faculty_id)
    if not assignment:
        return None

    a_dict = dict(assignment)
    deadline_dt = parse_dt(a_dict["deadline"])
    is_past = now_dt > deadline_dt
    a_dict["is_past_deadline"] = is_past
    a_dict["deadline_readable"] = format_readable_dt(a_dict["deadline"])

    sec_list = _parse_sections(a_dict["section"])
    roster_rows = store.get_assignment_roster_rows(a_dict, sec_list)

    roster = []
    for r in roster_rows:
        row = dict(r)
        if row["submission_id"]:
            is_verified = row["marks"] is not None or row["submission_status"] in ("evaluated", "verified")
            row["is_verified"] = is_verified
            row["display_status"] = "submitted" if is_verified else "pending"
            row["submitted_readable"] = format_readable_dt(row["submitted_at"])
        else:
            row["is_verified"] = False
            row["display_status"] = "missed" if is_past else "not_submitted"
            row["submitted_readable"] = "-"
        roster.append(row)

    sim_rows = store.list_similarity_reports_joined(assignment_id)

    similarity_reports = []
    for sr in sim_rows:
        d = dict(sr)
        if isinstance(d["feature_breakdown"], str):
            d["feature_breakdown"] = json.loads(d["feature_breakdown"])
        d["analyzed_readable"] = format_readable_dt(d["analyzed_at"])
        similarity_reports.append(d)

    return {
        "assignment": a_dict,
        "roster": roster,
        "similarity_reports": similarity_reports,
        "flag_threshold": SIMILARITY_FLAG_THRESHOLD,
        "disclaimer": AI_DISCLAIMER,
    }


@app.route("/api/faculty/dashboard", methods=["GET"])
@login_required("faculty")
def api_faculty_dashboard():
    return jsonify(_fetch_faculty_dashboard_data(get_current_user()))


def _parse_assignment_payload(existing_question_file=None):
    """Validate create/update assignment payload and save an uploaded question file if present."""
    data = request.form if request.form else (request.get_json(silent=True) or {})

    required = ["title", "subject_name", "description", "department", "branch", "academic_year", "deadline"]
    missing = [f for f in required if not str(data.get(f, "")).strip()]
    if missing:
        return None, (jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400)

    raw_sections = (
        request.form.getlist("sections")
        if request.form and request.form.getlist("sections")
        else data.get("sections", data.get("section", ""))
    )
    sec_list = _parse_sections(raw_sections)
    if not sec_list:
        return None, (jsonify({"error": "Please select at least one Section."}), 400)

    deadline_raw = data["deadline"].strip()
    try:
        deadline_dt = parse_dt(deadline_raw)
        deadline_iso = deadline_dt.strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None, (jsonify({"error": "Invalid deadline date/time format."}), 400)

    question_filename = existing_question_file
    remove_question = str(data.get("remove_question", "")).lower() in ("true", "1", "yes")
    if remove_question and existing_question_file:
        store.delete_question_file(existing_question_file)
        question_filename = None

    if "question_file" in request.files and request.files["question_file"].filename:
        qf = request.files["question_file"]
        ext = os.path.splitext(qf.filename)[1].lower()
        if ext not in ALLOWED_QUESTION_EXTS:
            return None, (jsonify({"error": f"Unsupported question file extension: {ext}"}), 400)
        safe = secure_filename(os.path.splitext(qf.filename)[0])[:40] or "question"
        new_filename = f"q_{uuid.uuid4().hex[:8]}_{safe}{ext}"
        store.save_question_file(new_filename, qf)
        if existing_question_file and existing_question_file != new_filename:
            store.delete_question_file(existing_question_file)
        question_filename = new_filename

    parsed = {
        "title": data["title"].strip(),
        "subject_name": data["subject_name"].strip(),
        "description": data["description"].strip(),
        "department": data["department"].strip(),
        "branch": data["branch"].strip(),
        "academic_year": data["academic_year"].strip(),
        "section": ",".join(sec_list),
        "deadline": deadline_iso,
        "max_marks": int(data.get("max_marks") or 100),
        "question_file": question_filename,
    }
    return parsed, None


@app.route("/api/faculty/assignments", methods=["POST"])
@login_required("faculty")
def api_faculty_create_assignment():
    faculty = get_current_user()
    parsed, err_resp = _parse_assignment_payload()
    if err_resp:
        return err_resp

    assignment_id = store.create_assignment(faculty["id"], parsed, now_iso())
    return jsonify({"ok": True, "assignment_id": assignment_id, "message": "Assignment published successfully!"}), 201


@app.route("/api/faculty/assignments/<int:assignment_id>", methods=["PUT"])
@login_required("faculty")
def api_faculty_update_assignment(assignment_id):
    faculty = get_current_user()
    existing = store.get_assignment(assignment_id, faculty_id=faculty["id"])
    if not existing:
        return jsonify({"error": "Assignment not found for your account."}), 404

    parsed, err_resp = _parse_assignment_payload(existing_question_file=existing["question_file"])
    if err_resp:
        return err_resp

    store.update_assignment(assignment_id, faculty["id"], parsed)
    return jsonify({"ok": True, "assignment_id": assignment_id, "message": "Assignment updated successfully!"})


@app.route("/api/faculty/assignments/<int:assignment_id>", methods=["DELETE"])
@login_required("faculty")
def api_faculty_delete_assignment(assignment_id):
    faculty = get_current_user()
    deleted = store.delete_assignment(assignment_id, faculty["id"])
    if not deleted:
        return jsonify({"error": "Assignment not found for your account."}), 404
    q_file, sub_files = deleted
    store.delete_question_file(q_file)
    for pf in sub_files:
        store.delete_submission_file(pf)

    return jsonify({"ok": True})


@app.route("/api/faculty/assignments/<int:assignment_id>/details", methods=["GET"])
@login_required("faculty")
def api_faculty_assignment_details(assignment_id):
    details = _fetch_assignment_details(assignment_id, faculty_id=get_current_user()["id"])
    if not details:
        return jsonify({"error": "Assignment not found for your account."}), 404
    return jsonify(details)


@app.route("/api/faculty/reports/overview", methods=["GET"])
@login_required("faculty")
def api_faculty_overview_report():
    from report_utils import build_overview_excel, build_overview_pdf
    fmt = request.args.get("format", "pdf").lower()
    data = _fetch_faculty_dashboard_data(get_current_user())
    if fmt == "excel":
        buf = build_overview_excel(data["faculty"], data["summary"], data["assignments"], data["students"])
        return send_file(
            buf,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name="VEMU_Faculty_Assignments_Report.xlsx",
        )
    buf = build_overview_pdf(data["faculty"], data["summary"], data["assignments"])
    return send_file(
        buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="VEMU_Faculty_Assignments_Report.pdf",
    )


@app.route("/api/faculty/assignments/<int:assignment_id>/report", methods=["GET"])
@login_required("faculty")
def api_faculty_assignment_report(assignment_id):
    from report_utils import build_assignment_excel, build_assignment_pdf
    fmt = request.args.get("format", "pdf").lower()
    scope = request.args.get("scope", "all").lower()
    details = _fetch_assignment_details(assignment_id, faculty_id=get_current_user()["id"])
    if not details:
        return jsonify({"error": "Assignment not found for your account."}), 404

    safe_title = secure_filename(details["assignment"]["title"])[:35] or f"Assignment_{assignment_id}"
    if fmt == "excel":
        buf = build_assignment_excel(
            details["assignment"],
            details["roster"],
            details["similarity_reports"],
            details["disclaimer"],
        )
        return send_file(
            buf,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=f"VEMU_{safe_title}_Report.xlsx",
        )
    buf = build_assignment_pdf(
        details["assignment"],
        details["roster"],
        details["similarity_reports"],
        details["disclaimer"],
        similarity_only=(scope == "similarity"),
    )
    suffix = "Similarity_Report" if scope == "similarity" else "Report"
    return send_file(
        buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"VEMU_{safe_title}_{suffix}.pdf",
    )


@app.route("/api/faculty/submissions/<int:submission_id>/evaluate", methods=["POST"])
@login_required("faculty")
def api_faculty_evaluate_submission(submission_id):
    data = request.get_json(silent=True) or {}
    verify_only = bool(data.get("verify_only", False))
    marks = data.get("marks")
    remarks = str(data.get("remarks", "")).strip()

    has_marks = marks is not None and str(marks).strip() != ""

    marks_val = None
    if has_marks:
        try:
            parsed = float(str(marks).strip())
            if parsed != parsed or parsed in (float("inf"), float("-inf")):
                raise ValueError("non-finite")
            marks_val = int(parsed) if parsed.is_integer() else round(parsed, 2)
        except ValueError:
            return jsonify({"error": "Marks must be a valid number."}), 400

    faculty = get_current_user()
    sub = store.get_submission_with_assignment(submission_id)
    if not sub or sub["faculty_id"] != faculty["id"]:
        return jsonify({"error": "Submission not found."}), 404
    if marks_val is not None and (marks_val < 0 or marks_val > sub["max_marks"]):
        return jsonify({"error": f"Marks must be between 0 and {sub['max_marks']}."}), 400

    if verify_only and not has_marks:
        new_status = "evaluated" if sub["marks"] is not None else "verified"
        new_remarks = remarks if remarks else (sub["remarks"] or "")
        store.evaluate_submission(submission_id, new_status, remarks=new_remarks, update_marks=False)
        return jsonify(
            {
                "ok": True,
                "status": new_status,
                "marks": sub["marks"],
                "remarks": new_remarks,
                "message": "Submission verified and marked as Submitted!",
            }
        )

    if has_marks:
        store.evaluate_submission(submission_id, "evaluated", marks=marks_val, remarks=remarks, update_marks=True)
        return jsonify(
            {
                "ok": True,
                "status": "evaluated",
                "marks": marks_val,
                "remarks": remarks,
                "message": "Marks and remarks saved!",
            }
        )

    if sub["status"] in ("verified", "evaluated"):
        if remarks:
            store.update_submission_remarks(submission_id, remarks)
            return jsonify(
                {
                    "ok": True,
                    "status": sub["status"],
                    "marks": sub["marks"],
                    "remarks": remarks,
                    "message": "Remarks saved!",
                }
            )
        return jsonify({"error": "Please enter marks before clicking Save."}), 400

    return jsonify({"error": "Enter marks or click Verify to approve submission."}), 400


@app.route("/api/faculty/assignments/<int:assignment_id>/analyze-handwriting", methods=["POST"])
@login_required("faculty")
def api_faculty_analyze_handwriting(assignment_id):
    from handwriting import compare_handwriting, extract_handwriting_features
    payload = request.get_json(silent=True) or {}
    threshold = float(payload.get("threshold", SIMILARITY_FLAG_THRESHOLD))

    faculty = get_current_user()
    assignment = store.get_assignment(assignment_id, faculty_id=faculty["id"])
    if not assignment:
        return jsonify({"error": "Assignment not found for your account."}), 404

    subs = store.list_submissions_for_analysis(assignment_id)
    if len(subs) < 2:
        return jsonify({
            "error": "At least 2 student submissions are required to run pairwise handwriting similarity comparison."
        }), 400

    # Ensure every submission has extracted handwriting features
    features_map = {}
    for s in subs:
        feats = None
        if s["handwriting_features"]:
            try:
                parsed = json.loads(s["handwriting_features"]) if isinstance(s["handwriting_features"], str) else s["handwriting_features"]
                if parsed.get("valid"):
                    feats = parsed
            except json.JSONDecodeError:
                feats = None

        if feats is None:
            pdf_path = store.get_submission_file_path(s["pdf_file"])
            feats = extract_handwriting_features(pdf_path) if pdf_path else {"valid": False}
            store.update_submission_handwriting_features(s["id"], json.dumps(feats))
        features_map[s["id"]] = feats

    analyzed_ts = now_iso()
    flagged_count = 0
    reports = []

    for i in range(len(subs)):
        for j in range(i + 1, len(subs)):
            sa = subs[i]
            sb = subs[j]
            score, breakdown = compare_handwriting(features_map[sa["id"]], features_map[sb["id"]])
            is_flagged = 1 if score >= threshold else 0
            if is_flagged:
                flagged_count += 1
            reports.append(
                {
                    "submission_a_id": sa["id"],
                    "submission_b_id": sb["id"],
                    "similarity_score": score,
                    "feature_breakdown": json.dumps(breakdown),
                    "is_flagged": is_flagged,
                    "analyzed_at": analyzed_ts,
                }
            )

    store.replace_similarity_reports(assignment_id, reports)

    return jsonify({
        "ok": True,
        "pairs_analyzed": len(reports),
        "flagged_count": flagged_count,
        "threshold": threshold,
        "message": f"Analyzed {len(reports)} submission pair(s). {flagged_count} pair(s) flagged for faculty review.",
    })


@app.route("/api/faculty/similarity/<int:report_id>/review", methods=["POST"])
@login_required("faculty")
def api_faculty_review_similarity(report_id):
    data = request.get_json(silent=True) or {}
    reviewed = 1 if data.get("reviewed", True) else 0
    note = str(data.get("review_note", "")).strip()

    faculty = get_current_user()
    if not store.review_similarity_report(report_id, faculty["id"], reviewed, note):
        return jsonify({"error": "Similarity report not found for your account."}), 404

    return jsonify({"ok": True})


if __name__ == "__main__":
    store.init()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
