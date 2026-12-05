"""AI engine blueprint and public prediction API."""
from .routes import ai_bp
from .predictor import predict_risk, train_model

__all__ = ["ai_bp", "predict_risk", "train_model"]
