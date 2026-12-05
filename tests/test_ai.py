"""AI engine, chatbot and risk API tests."""
from __future__ import annotations

from app.extensions import db
from app.ai_engine.predictor import LABEL_TO_ID, generate_sample_data, predict_risk, train_model
from app.chatbot.engine import classify, get_response
from app.models import RiskZone, SafeZone


def test_sample_dataset_is_balanced():
    x, y = generate_sample_data(300)
    assert x.shape == (300, 9)
    assert set(y.tolist()).issubset({0, 1, 2})
    assert len(set(y.tolist())) == 3


def test_train_and_predict(app):
    with app.app_context():
        result = train_model(n_samples=400)
        assert result["samples"] == 400
        prediction = predict_risk(26.9124, 75.7873, None)
        assert prediction["risk_category"] in ("Low", "Medium", "High")
        assert 0 <= prediction["risk_score"] <= 100
        assert prediction["disclaimer"]
        assert prediction["recommendations"]


def test_risk_api(client, tourist):
    client.post("/login", data={"identity": "testtourist", "password": "Test@12345"})
    response = client.post("/api/risk/predict", json={"latitude": 26.92, "longitude": 75.78})
    assert response.status_code == 200
    data = response.get_json()
    assert data["risk_category"] in LABEL_TO_ID
    assert isinstance(data["reasons"], list)


def test_risk_api_rejects_invalid_coordinates(client, tourist):
    client.post("/login", data={"identity": "testtourist", "password": "Test@12345"})
    assert client.post("/api/risk/predict", json={"latitude": 999, "longitude": 0}).status_code == 400


def test_chatbot_intents():
    assert classify("What should I do during an emergency?")[0] == "emergency"
    assert classify("Where is the nearest hospital?")[0] == "hospital"
    assert classify("मुझे खतरा है")[0] == "emergency"
    result = get_response("how do I use the SOS feature?")
    assert "SOS" in result["response"]
    assert "112" in result["response"]


def test_chatbot_api_persists_history(client, tourist, app):
    client.post("/login", data={"identity": "testtourist", "password": "Test@12345"})
    response = client.post("/api/chat", json={"message": "What should I do if I get lost?"})
    assert response.status_code == 200
    with app.app_context():
        from app.models import ChatHistory
        assert ChatHistory.query.count() == 1
    assert client.get("/api/chat/history").get_json()["history"]


def test_chat_feedback_validation(client, tourist, app):
    client.post("/login", data={"identity": "testtourist", "password": "Test@12345"})
    assert client.post("/api/chat/feedback", json={}).status_code == 400
    assert client.post("/api/chat/feedback", json={"id": 99999}).status_code == 404
    entry_id = client.post("/api/chat", json={"message": "How do I use SOS?"}).get_json()["id"]
    assert client.post("/api/chat/feedback", json={"id": entry_id, "helpful": True}).status_code == 200
    with app.app_context():
        from app.models import ChatHistory
        assert db.session.get(ChatHistory, entry_id).helpful is True
