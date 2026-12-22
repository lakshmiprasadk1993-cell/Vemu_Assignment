# VEMU Institute of Technology — Smart Assignment Submission System

Web and mobile assignment management platform built with **HTML5, CSS3, JavaScript, Python Flask**, **Firebase Cloud Firestore** (with SQLite offline fallback), document-scanning-to-PDF conversion, duplicate document detection, deadline enforcement, Excel/PDF reports, and AI-assisted handwriting similarity detection.

## Deployment Architecture
- **Frontend:** Netlify (`netlify_dist/` static bundle configured via `netlify.toml`)
- **Backend API:** Render (Python Flask + Gunicorn configured via `render.yaml` & `Procfile`)
- **Database & Files:** Firebase Cloud Firestore (`vemuassignement`; supports Firebase Storage or automatic free Spark-plan Firestore chunked storage)

## Local / Offline Run
```powershell
.\start_offline.ps1
```
Or manually:
```powershell
.\.venv\Scripts\python.exe .\app.py
```
- **Web Portal:** `http://127.0.0.1:5000`
- **Mobile View / PWA:** `http://127.0.0.1:5000/mobile`

## Netlify Static Build
```powershell
.\.venv\Scripts\python.exe .\build_netlify.py
```
Outputs the static frontend into `netlify_dist/`.

## Render Environment Variables
- `PYTHON_VERSION`: `3.11.9`
- `SASS_DB_BACKEND`: `firebase`
- `SASS_CROSS_SITE_COOKIES`: `1`
- `SASS_SECRET_KEY`: Random secret key
- `FIREBASE_SERVICE_ACCOUNT_JSON`: Full JSON content of your Firebase service account key
- `FIREBASE_STORAGE_BUCKET`: *(Optional — leave blank on Firebase Spark plan)*

## Android Mobile App Project (`mobile-app/`)
```powershell
cd mobile-app
npx.cmd cap sync android
npx.cmd cap open android
```

## AI Handwriting Similarity Disclaimer
The AI Handwriting Similarity Detection Module analyzes letter shapes, stroke widths, spacing, slant angles, and writing patterns using OpenCV and NumPy to assist faculty verification. It does not independently establish student identity or prove academic misconduct. All flagged results require manual faculty review.
