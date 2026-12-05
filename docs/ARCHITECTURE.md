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
16. `geofence_events`: Recorded entry/restricted alerts across safe, risk, and restricted zones.
17. `audit_logs`: Append-only security & compliance log.
