# TouristSafe AI — Intelligent Tourist Protection, Predictive Safety & Emergency Rescue Ecosystem

TouristSafe AI is a full-stack, AI-powered tourist protection and emergency response platform built with **Python Flask**, **Flask-SocketIO**, **SQLAlchemy**, **Leaflet.js**, **Chart.js**, **Scikit-learn**, and **OpenCV**, styled with a neutral charcoal glassmorphism command-center UI (light + dark + system theme).

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/gowrisankaran25/TouristSafe-AI)

> **Important Safety & Honesty Notice:**
> - This application coordinates emergency workflows and records alerts, but **does not automatically dispatch police or ambulance services**. For immediate danger in India, call **112**.
> - Email (SMTP), SMS Gateway, and Firebase Cloud Messaging (FCM) only send external alerts when valid credentials are configured in `.env`. Otherwise they are recorded as `Skipped` with the exact reason — delivery is never faked.
> - AI predictions clearly indicate `demo_synthetic` vs `validated_dataset` origin and are decision-support estimates, never a guarantee of safety.

### Operational vs simulated capabilities

| Capability | Status | What it actually does |
| --- | --- | --- |
| Accounts, RBAC, SOS workflow, dispatch state machine, audit log, GPS consent/history, geofence entry/exit events | **Operational** | Persisted in the database and enforced server-side (CSRF, role checks, API tokens). |
| Realtime admin/rescue feeds | **Operational (single process)** | Socket.IO rooms; multi-worker deployments need an external message queue. |
| Browser GPS + live map + movement history | **Operational** | Uses the device Geolocation API and consent-gated HTTPS updates; no third-party tracking feed. |
| AI risk, triage, safety score, crowd/weather/vision, safe route | **Decision support** | Real scikit-learn/OpenCV pipelines trained on deterministic synthetic data by default; retrain with a verified CSV to change `data_origin` to `validated_dataset`. Safe routes are grid-based estimates, not road-network routing. |
| Hospitals / police / pharmacies on the map | **Unverified directory data** | Admin-managed zone entries labelled with source and verification date. Verify locally before travelling. |
| Email / SMS / FCM | **Operational only when credentials are configured** | Otherwise recorded as `Skipped` with the exact reason — delivery is never faked. |
| Automatic police / ambulance dispatch | **Not implemented** | The platform records and coordinates; call 112 directly. |
| Offline mode | **Partial by design** | Public shell, `/offline`, login/register and queued SOS sync work offline; authenticated dashboards are never cached. |

---

## 1. Key Capabilities

### 8-Module AI Intelligence Suite (`app/ai_engine/`)
1. **AI-Based Crime Risk Prediction** — `RandomForestClassifier` + `GradientBoostingClassifier` with feature-importance explanations and confidence scores.
2. **Tourist Behaviour Anomaly Detection** — `IsolationForest` evaluating velocity spikes, night movement, accuracy drops, and route deviations.
3. **Crowd Density Prediction** — `GradientBoostingRegressor` predicting crowd density index (`0–100`) and crowd safety advice.
4. **AI-Based Safe Route Recommendation** — Risk-weighted A* pathfinding comparing **Fastest** vs **AI-Safest** routes avoiding high-risk and restricted zones while passing near safe checkpoints.
5. **Weather-Based Tourist Risk Prediction** — `MLPClassifier` neural network evaluating temperature, rain, wind, humidity, and visibility (with optional Open-Meteo live lookup or manual/offline input).
6. **AI Image-Based Accident Detection** — OpenCV computer-vision feature extraction (edges, Sobel gradients, HSV flame/blood ratios, entropy, contour clutter) + `MLPClassifier` screening uploaded evidence into *Normal*, *Traffic/Road Accident*, *Fire/Smoke Hazard*, or *Medical/Fall Emergency* (plus optional TensorFlow adapter hook on Python 3.9–3.12).
7. **Intelligent Emergency Classification** — TF-IDF + `LogisticRegression` multilingual triage classifier assigning emergency category, severity (`Low`/`Medium`/`High`/`Critical`), and recommended rescue unit.
8. **Predictive Tourist Safety Score** — Composite `0–100` Safety Score persisted to `tourist_safety_scores` and `ai_predictions`.

### Advanced Emergency Response & Mapping
- **Multi-Trigger SOS**: One-Tap Express SOS, Voice-Activated SOS (Web Speech API), Shake-to-Alert (`devicemotion` with 5s cancel countdown), and standard confirmation SOS.
- **Offline Emergency Queue**: Local browser storage queue (`localStorage`) that automatically syncs via `POST /api/emergency/sync-offline` with `client_event_id` idempotency when connectivity returns.
- **Installable PWA & Offline Shell**: Web App Manifest + install prompt, a service worker that caches the app shell and a dedicated `/offline` fallback page, background-sync hand-off for queued SOS alerts, and a live offline banner. Install icons are generated by `scripts/generate_pwa_icons.py`.
- **Automatic Escalation & Background Safety Worker**: Unacknowledged `Pending` alerts past `SOS_ESCALATION_MINUTES` auto-escalate up to Level 3 and alert administrators. A lightweight in-process worker runs the SLA check every minute and retries failed notification deliveries without needing an admin dashboard open (disable with `BACKGROUND_JOBS_ENABLED=false` when using a dedicated scheduler).
- **Smart Leaflet Mapping**: Consent-gated live GPS sharing, Safe/Risk/Restricted zone geofencing (`GeofenceEvent`), Risk & Emergency Heatmaps, Safest Route navigation, and Live Rescue Team tracking.

### Tourist, Admin & Rescue Experiences
- **Dark / Light / System Theme & Mobile Experience**: A three-way theme selector persisted in `localStorage` (with system-preference fallback), full light-theme design tokens, matching Leaflet/Chart.js visuals, a responsive off-canvas sidebar, role-aware mobile bottom dock (tourist/admin/rescue), touch-friendly tables, forms and safe-area-aware layouts. Accessibility includes a skip-to-content link, visible focus rings, `prefers-reduced-motion` support and `aria-live` SOS status announcements.
- **Tourist Mobile-First Portal**: Digital Tourist Safety ID with scannable pure-Python SVG QR code, QR-based companion registration, Family Location Sharing (`/track/<token>`), Women & Solo Traveller Safety Mode, Emergency Medical Information Card, Multilingual Voice & Chat Assistant (EN/HI/TA/TE/BN), and Offline Assistance survival card.
- **Admin Command Center**: Live KPI cards, real-time Socket.IO alerts, live GPS + rescue map + heatmap toggle, monthly & yearly analytics, CSV export, rescue team performance metrics, notification delivery logs + retry engine, security audit logs, AI retraining (sample or verified CSV upload), and printable QR Kiosk poster. Large admin tables (tourists, incidents, reports, audit logs, notifications) use server-side pagination, search and filters.
- **Rescue Team Dashboard**: Accept / Reject assignment workflow, live unit GPS broadcast (`/api/rescue/location`), safest navigation map, Tourist Emergency Medical Card view, rescue evidence upload, and status progression (`In Progress` → `Resolved`).

---

## 2. Technology Stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.10+, Flask 3.x, Flask-SQLAlchemy, Flask-Login, Flask-WTF (CSRF), Flask-SocketIO, Flask-Mail, Flask-Migrate |
| Database | SQLite (dev default) · PostgreSQL (`psycopg`) / MySQL (`PyMySQL`) via `DATABASE_URL` |
| AI / CV | Scikit-learn (`RandomForestClassifier`, `GradientBoostingClassifier/Regressor`, `IsolationForest`, `MLPClassifier`, `TfidfVectorizer`, `LogisticRegression`), OpenCV (`opencv-python`), Pillow, NumPy (optional TensorFlow adapter on Python 3.9–3.12) |
| Frontend | HTML5, CSS3 (neutral charcoal & light glassmorphism), JavaScript (ES6+), Bootstrap 5, Leaflet.js + OpenStreetMap, Chart.js, Font Awesome 6 |
| PWA / Offline | Web App Manifest, Service Worker (app-shell + `/offline` fallback), background sync, install prompt |
| Push / Alerts | In-App + Socket.IO, SMTP Email, HTTP JSON SMS Gateway, Firebase Cloud Messaging (FCM) |

---

## 3. Windows & VS Code Installation Instructions

1. **Open the workspace in VS Code**: `File → Open Folder → C:\Users\HP\touristsafe-ai`.
2. **Open a PowerShell terminal** (`Ctrl + ~`) and set up a virtual environment:

```powershell
cd C:\Users\HP\touristsafe-ai

python -m venv .venv
.\.venv\Scripts\Activate.ps1
# If script execution is blocked in PowerShell:
# Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

pip install --upgrade pip
pip install -r requirements.txt
```

3. **Configure environment variables**:

```powershell
copy .env.example .env
# Edit .env to set a strong SECRET_KEY and optional PostgreSQL/SMTP/SMS/FCM keys
```

4. **Initialize / migrate database, train all 8 AI models, and seed sample zones**:

```powershell
python scripts/migrate_db.py
python scripts/train_model.py
python scripts/seed_data.py
```

*(Optional: to train on your own verified CSV dataset, run `python scripts/train_model.py --csv path\to\verified.csv`.)*

5. **Create user accounts** (password is prompted securely):

```powershell
python scripts/create_user.py --role admin --username myadmin --email admin@example.com --full-name "Admin User" --phone "+919876543210"
```

*(Or register a tourist account directly at `http://127.0.0.1:5000/register`, or seed temporary demo users for local evaluation with `$env:SEED_DEMO_USERS="true"; python scripts/seed_data.py`.)*

6. **Run the application**:

```powershell
python run.py
```

Open **http://127.0.0.1:5000** in your browser.

---

## 4. Folder Structure

```text
touristsafe-ai/
├── app/
│   ├── __init__.py              # App factory, TokenAwareCSRFProtect, security headers, blueprints
│   ├── extensions.py            # SQLAlchemy, Login, Mail, Migrate, TokenAwareCSRFProtect, SocketIO
│   ├── models.py                # 17 SQLAlchemy models with constraints & indexes
│   ├── security.py              # Sliding-window rate limiter, Bearer API auth, secure uploads, HTTP headers
│   ├── background.py            # Daemon worker: SLA escalation + notification retries
│   ├── qr_utils.py              # Pure-Python ISO/IEC 18004 scannable SVG QR generator
│   ├── utils.py                 # RBAC decorators, Haversine geo helpers, audit logger
│   ├── cli.py                   # Flask CLI commands (init-db, seed, reset-db, train-model)
│   ├── auth/                    # Landing, login, QR registration, profile, API tokens
│   ├── tourist/                 # Dashboard, Safety ID, medical card, geofencing, AI suite, offline assist
│   ├── emergency/               # One-tap/Voice/Shake/Offline SOS, evidence upload, SLA escalation, tracking
│   ├── ai_engine/               # 8-module AI suite (predictor.py + suite.py + routes.py + models/)
│   ├── chatbot/                 # Multilingual TF-IDF + Voice Assistant
│   ├── notifications/           # In-App, SMTP, SMS, FCM Push + retry handler
│   ├── admin/                   # Command center, zones, teams, analytics, CSV export, logs, QR kiosk
│   ├── rescue/                  # Accept/reject dispatch, live unit GPS, navigation & resolution
│   ├── templates/               # Neutral charcoal + light glassmorphism templates, PWA offline fallback
│   └── static/
│       ├── css/style.css        # Command-center glassmorphism design system (dark/light/system)
│       ├── manifest.webmanifest # PWA install manifest
│       ├── sw.js                # Service worker: app-shell cache + offline fallback
│       ├── icons/               # Generated 192/512/apple-touch/favicon icons
│       ├── js/                  # app.js (CSRF fetch + offline sync), theme.js (light/dark/system), pwa.js, map.js, admin-live.js, chatbot.js, risk.js
│       └── uploads/evidence/    # Secure UUID-named incident evidence storage
├── docs/
│   ├── API.md                   # Complete REST API reference
│   └── ARCHITECTURE.md          # Architecture diagram & 17-table database schema
├── migrations/                  # Flask-Migrate / Alembic instructions
├── scripts/
│   ├── init_db.py
│   ├── migrate_db.py            # Idempotent schema upgrader for existing DBs
│   ├── seed_data.py
│   ├── train_model.py           # Trains all 8 AI models (supports --csv verified dataset)
│   ├── generate_dataset.py
│   ├── generate_pwa_icons.py    # Regenerates PWA / install icons
│   ├── create_user.py
│   ├── remove_demo_accounts.py
│   ├── smoke_test.py
│   └── smoke_test_full.py
├── tests/                       # Comprehensive pytest suite
│   ├── conftest.py
│   ├── test_auth.py
│   ├── test_models.py
│   ├── test_ai.py
│   ├── test_ai_suite.py
│   ├── test_routes.py
│   └── test_ecosystem.py
├── config.py
├── requirements.txt
├── run.py
├── pytest.ini
├── .env.example
└── README.md
```

---

## 5. Testing & Verification

Run the full automated `pytest` suite (in-memory SQLite, zero external side effects). The same suite runs automatically in GitHub Actions (`.github/workflows/tests.yml`) on every push and pull request:

```powershell
python -m pytest -v
```

Run the standalone end-to-end smoke suites:

```powershell
python scripts/smoke_test.py
python scripts/smoke_test_full.py
```

PWA / offline checks:
- Open `/offline` directly to preview the cached fallback page.
- In browser DevTools → Application → Service Workers, confirm `/sw.js` is activated.
- Toggle DevTools “Offline”, reload a public page, and confirm the fallback appears; queued SOS alerts remain in `localStorage` and sync when back online.
- Regenerate install icons at any time with `python scripts/generate_pwa_icons.py`.

---

## 6. Cloud Deployment (Render / Docker)

### Render (recommended, blueprint included)

`render.yaml` provisions a single Gunicorn + gevent-webSocket web service and a free PostgreSQL database.

1. Push this repository to GitHub (already wired to `origin`).
2. Open [Render Dashboard → New → Blueprint](https://dashboard.render.com/blueprints) and select the repository.
3. Render reads `render.yaml`, creates `touristsafe-ai` + `touristsafe-db`, and deploys automatically.
4. Wait for the `/health` check to pass. Tables are created and additively upgraded once at process startup, so health checks never trigger schema changes.
5. (Optional) create the demo accounts from the Render Shell:
   ```bash
   python scripts/seed_data.py
   ```
   Or create a real admin: `python scripts/create_user.py --role admin`.

`SECRET_KEY` is generated by Render. Production startup deliberately fails if `SECRET_KEY` is missing/insecure or `DEMO_MODE` is not `false`. `SOCKETIO_ASYNC_MODE=gevent` is set in the blueprint to match the gevent-websocket worker. Set `MAIL_*` / `SMS_GATEWAY_*` in the dashboard only if you want live alert delivery.

### Docker (any host: Fly.io, Railway, VPS, Azure, AWS)

```bash
docker build -t touristsafe-ai .
docker run -p 8000:8000 \
  -e SECRET_KEY="$(openssl rand -hex 32)" \
  -e DATABASE_URL="postgresql://user:pass@host:5432/touristsafe" \
  touristsafe-ai
```

The image uses `requirements-prod.txt` (Gunicorn, gevent, gevent-websocket, psycopg) and one Gunicorn worker so the in-process background worker stays single-instance. Set `BACKGROUND_JOBS_ENABLED=false` if you scale to multiple containers and run the jobs from a dedicated scheduler.

---

## 7. Deployment Checklist

1. Set `FLASK_CONFIG=production` and a cryptographically random `SECRET_KEY` in `.env`.
2. Point `DATABASE_URL` to a managed PostgreSQL instance (`postgresql://...`, install `psycopg[binary]`).
3. Configure verified `MAIL_*`, `SMS_GATEWAY_*`, and `FCM_SERVER_KEY` credentials.
4. Run behind a TLS reverse proxy (Nginx / Caddy / Cloud Load Balancer) with Gunicorn + gevent on Linux: `SOCKETIO_ASYNC_MODE=gevent gunicorn -k geventwebsocket.gunicorn.workers.GeventWebSocketWorker -w 1 run:app`. Multiple workers require an external Socket.IO message queue.
5. Keep the background safety worker to a single process, or set `BACKGROUND_JOBS_ENABLED=false` and run SLA escalation + notification retries from a dedicated scheduler/Celery/RQ worker. Service workers require HTTPS in production (`localhost` is exempt).
6. Replace sample Jaipur zones and synthetic AI datasets with verified municipal/police datasets via `python scripts/train_model.py --csv <verified.csv>`.

See [docs/API.md](docs/API.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for full API and database details.
