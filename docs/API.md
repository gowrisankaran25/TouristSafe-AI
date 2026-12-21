# TouristSafe AI — REST API Reference

All `/api/*` endpoints accept either:
- **Session Cookie + CSRF Token** (`X-CSRFToken` header on state-changing `POST`/`PUT`/`DELETE` requests), or
- **Bearer API Token** (`Authorization: Bearer tsafe_...` or `X-API-Token: tsafe_...`).

Socket.IO clients authenticate the same way: a valid session cookie, an `Authorization: Bearer ...` / `X-API-Token` handshake header, or `auth: {"token": "tsafe_..."}` in the client connect options.

---

## 1. Authentication & Tokens

| Method | Endpoint | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/api/auth/token` | Public | Exchange JSON `{"identity", "password"}` for a personal Bearer token (`tsafe_...`). |
| `GET` | `/api/auth/me` | Any | Return authenticated user profile & role. |

## 2. 8-Module AI Intelligence APIs

| Method | Endpoint | Auth | Payload / Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/risk/predict` | Any | `{"latitude", "longitude"}` → Crime risk score, category, confidence, anomaly, top factors & disclaimer. |
| `POST` | `/api/ai/crowd-density` | Any | `{"latitude", "longitude", "hour?", "zone_category?"}` → Crowd index (0–100), level, advice & confidence. |
| `POST` | `/api/ai/safe-route` | Any | `{"start_lat", "start_lng", "end_lat", "end_lng"}` → Fastest vs AI-Safest waypoints, risk reduction %, checkpoints. |
| `POST` | `/api/ai/weather-risk` | Any | `{"latitude", "longitude", "temp_c?", "rain_mm?", "wind_kmh?", "visibility_km?"}` → MLP weather hazard level. |
| `POST` | `/api/ai/accident-detect` | Any | Multipart `image` file → OpenCV + MLP accident/fire/medical screening & visual feature breakdown. |
| `POST` | `/api/ai/classify-emergency` | Any | `{"description"}` → NLP triage category (`medical`, `crime`, `accident`, `lost`, `harassment`, `natural_hazard`, `general`) & severity. |
| `POST` | `/api/ai/safety-score` | Any | `{"latitude", "longitude"}` → Composite 0–100 Predictive Tourist Safety Score persisted to `tourist_safety_scores`. |
| `GET` | `/api/ai/predictions` | Any | Recent `ai_predictions` & `tourist_safety_scores` history (scoped to user unless Admin). |

## 3. GPS Tracking, Geofencing & Maps

| Method | Endpoint | Auth | Payload / Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/location/update` | Tourist (with consent) | `{"latitude", "longitude", "accuracy?"}` → Stores `LocationHistory`, evaluates Safe/Risk/Restricted geofences, emits Socket.IO `location_update`. |
| `GET` | `/api/zones.json` | Any | Active safe zones and risk/restricted zones. |
| `GET` | `/api/tourist/heatmap.json` | Any | Aggregated sample risk zone intensity points. |
| `GET` | `/api/admin/locations.json` | Admin / Rescue | Consented active tourists and rescue team positions. |
| `GET` | `/api/admin/heatmap.json` | Admin / Rescue | SOS emergency & tourist location heatmap arrays. |

## 4. Emergency SOS, Evidence, Escalation & Rescue Tracking

| Method | Endpoint | Auth | Payload / Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/emergency/sos` | Tourist | `{"latitude", "longitude", "description?", "trigger_source?", "emergency_category?", "confirm": true}` → Creates SOS with AI triage. |
| `POST` | `/api/emergency/sync-offline` | Tourist | `{"events": [...]}` → Idempotent sync of offline-queued SOS requests via `client_event_id`. Response includes `accepted_event_ids`, `rejected_event_ids` and `synced`; clients should remove only accepted IDs from local storage. Original `trigger_source` values (`voice`, `shake`, `one_tap`) are preserved for valid entries. |
| `GET` | `/api/emergency/<id>/tracking` | Owner / Admin / Assigned Rescue | Live status timeline, rescue team coordinates, distance & ETA. |
| `POST` | `/api/emergency/escalate-check` | Admin | Evaluates pending unacknowledged SOS alerts past SLA and escalates them. |
| `POST` | `/api/rescue/location` | Rescue | `{"latitude", "longitude"}` → Streams live rescue unit GPS to Admin & assigned Tourist. |

## 5. Chatbot, Notifications & Admin Model Ops

| Method | Endpoint | Auth | Payload / Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/chat` | Any | `{"message", "language?"}` → Multilingual NLP guidance + nearest sample hospital/police lookup. |
| `GET` | `/api/chat/history` | Any | Recent conversation turns. |
| `POST` | `/api/chat/feedback` | Any | `{"id", "helpful"}` → Record helpfulness rating. |
| `POST` | `/api/notifications/fcm-token` | Any | `{"token"}` → Register Firebase Cloud Messaging device token. |
| `POST` | `/api/notifications/mark-read` | Any | Mark user's notifications read. |
| `POST` | `/api/admin/retrain-model` | Admin | Retrain all models on deterministic sample data OR multipart `dataset` CSV file. |
| `GET` | `/health` | Public | Service health check JSON. |
