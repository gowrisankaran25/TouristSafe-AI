"""Small tourist-module helpers."""
from ..models import EmergencyContact


def phone_is_valid(value: str) -> bool:
    return EmergencyContact.valid_phone(value)
