# TouristSafe AI — System Architecture & Database Schema

## 1. High-Level Ecosystem Flow

```text
+-------------------+       HTTPS / Socket.IO        +------------------------+
|  Tourist Mobile   | <----------------------------> |   Flask App Factory    |
|  & Browser UI     |   Consent GPS · SOS · Voice    |  RBAC · CSRF · Limiter |
+-------------------+                                +-----------+------------+
                                                                 |
       +---------------------------------------------------------+-----------------------------------+
       |                                                         |                                   |
       v                                                         v                                   v
+------+--------------------+                       +------------+-------------+        +------------+------------+
|  8-Module AI Engine       |                       | Emergency & Notification |        | Admin & Rescue Command  |
|  - Crime Risk (RF + GB)   |                       | - AI Triage & Severity   |        | - Live GPS + Heatmaps   |
|  - Anomaly (IsoForest)    |                       | - SLA Auto-Escalation    |        | - Accept / Reject Flow  |
|  - Crowd (GBR)            |                       | - Offline Sync Queue     |        | - Live Unit Tracking    |
|  - Safe Route (A*)        |                       | - Evidence + Vision      |        | - Monthly/Yearly Export |
|  - Weather Risk (MLP)     |                       | - In-App/Email/SMS/FCM   |        | - Audit & Notif Logs    |
|  - Accident Vision (CV+NN)|                       +--------------------------+        +-------------------------+
|  - Emergency NLP Triage   |
|  - Predictive Safety Score|
+---------------------------+
```

## 2. Database Schema (17 Tables)

1. `users`: Authentication (`scrypt`), role (`tourist`/`admin`/`rescue`), profile, consent-gated `last_latitude`/`last_longitude`, `fcm_token`, `api_token_hash`, lockout counters.
2. `tourist_profiles`: `digital_safety_id`, `qr_token`, `women_safety_mode`, `solo_traveler_mode`, allergies, medications, conditions, `family_share_enabled`, `family_share_token`, check-in interval.
3. `emergency_contacts`: Per-tourist ICE contacts with unique `(user_id, phone)`.
4. `location_history`: Consented GPS breadcrumb history indexed on `(user_id, recorded_at)`.
5. `sos_alerts`: Incident lifecycle (`Pending` → `Acknowledged` → `Assigned` → `In Progress` → `Resolved`), AI triage category/severity, trigger source, escalation tracking, offline idempotency `client_event_id`.
6. `safe_zones`: Hospitals, clinics, police stations, tourist assistance desks, meeting points.
7. `risk_zones`: Risk areas (`Low`/`Medium`/`High`) plus `is_restricted` flag for restricted-area geofence alerts.
8. `rescue_teams`: Dispatch teams, base & live `current_latitude`/`current_longitude`, availability.
9. `rescue_assignments`: Detailed team offer/accept/reject/en-route/on-scene/completed lifecycle with ETA & distance.
10. `emergency_evidence`: Uploaded photos/audio/docs with OpenCV + MLP accident analysis JSON.
11. `incident_reports`: Draft/Final printable incident reports.
12. `notifications`: In-app, Email, SMS, FCM Push records with delivery status, `retry_count`, `next_retry_at`, `last_error`, `is_read`.
13. `chat_history`: Multilingual chatbot turns and helpfulness feedback.
14. `tourist_safety_scores`: Historical 0–100 predictive safety scores & component breakdown.
15. `ai_predictions`: Audit store of predictions across all 8 AI modules with `data_origin` (`demo_synthetic` vs `validated_dataset`).
16. `geofence_events`: Recorded `entered`, `exited` and `restricted_alert` transitions across safe, risk and restricted zones. Only the latest event per zone is needed to dedupe repeated GPS pings and detect re-entry.
17. `audit_logs`: Append-only security & compliance log.

## Runtime & Deployment Notes

- `create_app()` runs idempotent additive schema upgrades (`scripts/migrate_db.py`) once per process at startup, before the first HTTP request or Socket.IO connection. No DDL runs on `/health`.
- The in-process maintenance worker (SLA escalation + notification retries) is single-process by design. Render uses one Gunicorn worker with the gevent-websocket worker class and `SOCKETIO_ASYNC_MODE=gevent`. Set `BACKGROUND_JOBS_ENABLED=false` and use an external scheduler when scaling out.
- The service worker caches only public pages and static assets; authenticated/admin pages, APIs and evidence uploads are never cached.
- Socket.IO accepts either the Flask-Login session cookie or a stateless Bearer/X-API-Token handshake. Multi-worker deployments require an external message queue (for example Redis) for room broadcast.
