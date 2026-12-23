"""Build static HTML/CSS/JS frontend bundle inside netlify_dist/ for Netlify deployment."""

import os
import shutil

from database import ACADEMIC_CATALOG, SECTIONS
from handwriting import SIMILARITY_FLAG_THRESHOLD

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIST_DIR = os.path.join(BASE_DIR, "netlify_dist")


def build_netlify_bundle(output_dir=DIST_DIR, api_base_override=None):
    from flask import render_template
    from app import app

    if os.path.exists(output_dir):
        shutil.rmtree(output_dir)
    os.makedirs(output_dir, exist_ok=True)

    # Copy static assets
    static_src = os.path.join(BASE_DIR, "static")
    static_dst = os.path.join(output_dir, "static")
    shutil.copytree(static_src, static_dst)

    if api_base_override is not None:
        cfg_path = os.path.join(static_dst, "js", "config.js")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            fh.write(
                "window.SASS_CONFIG = window.SASS_CONFIG || {};\n"
                f"window.SASS_CONFIG.API_BASE = {api_base_override!r};\n"
            )

    # Expose PWA files at root
    for root_file in ("manifest.webmanifest", "sw.js"):
        src = os.path.join(static_src, root_file)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(output_dir, root_file))

    pages = [
        ("index.html", "index.html", {"user": None, "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("mobile/index.html", "mobile.html", {"user": None, "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("student/login/index.html", "auth.html", {"mode": "login", "role": "student", "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("student/register/index.html", "auth.html", {"mode": "register", "role": "student", "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("student/forgot-password/index.html", "auth.html", {"mode": "forgot", "role": "student", "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("student/dashboard/index.html", "student_dashboard.html", {"user": None, "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("faculty/login/index.html", "auth.html", {"mode": "login", "role": "faculty", "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("faculty/register/index.html", "auth.html", {"mode": "register", "role": "faculty", "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("faculty/forgot-password/index.html", "auth.html", {"mode": "forgot", "role": "faculty", "catalog": ACADEMIC_CATALOG, "sections": SECTIONS}),
        ("faculty/dashboard/index.html", "faculty_dashboard.html", {"user": None, "catalog": ACADEMIC_CATALOG, "sections": SECTIONS, "flag_threshold": SIMILARITY_FLAG_THRESHOLD}),
    ]

    with app.app_context():
        for rel_out, tpl_name, ctx in pages:
            html = render_template(tpl_name, **ctx)
            out_path = os.path.join(output_dir, rel_out)
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as fh:
                fh.write(html)

    # Clean extensionless/trailing-slash routing helper for static hosting
    redirects_path = os.path.join(output_dir, "_redirects")
    backend_url = (api_base_override or os.environ.get("SASS_BACKEND_URL", "")).strip().rstrip("/")
    lines = []
    if backend_url:
        lines.append(f"/api/*  {backend_url}/api/:splat  200!")
    with open(redirects_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + ("\n" if lines else ""))

    return len(pages)


if __name__ == "__main__":
    api_base = os.environ.get("SASS_BACKEND_URL")
    count = build_netlify_bundle(api_base_override=api_base)
    print(f"Built {count} static Netlify pages into {DIST_DIR}")
