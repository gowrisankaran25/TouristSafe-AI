"""Rule-assisted NLP chatbot for tourist safety guidance.

Uses TF-IDF cosine similarity over a multilingual intent corpus plus explicit
keyword rules for emergency phrases. Structured for additional languages: add
utterances to ``INTENTS[language]`` — no model retraining is required.
"""
from __future__ import annotations

import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from ..models import SafeZone
from ..utils import haversine_km

INTENTS = {
    "emergency": {
        "en": [
            "what should i do during an emergency", "emergency help", "i am in danger",
            "someone is following me", "i feel unsafe", "help me now", "danger",
        ],
        "hi": ["आपातकाल में क्या करूँ", "मुझे खतरा है", "मदद करो", "Emergency", "खतरा"],
        "ta": ["அவசரநிலையில் என்ன செய்ய வேண்டும்", "எனக்கு ஆபத்து", "உதவி"],
        "te": ["అత్యవసరంలో ఏమి చేయాలి", "నాకు ప్రమాదం", "సహాయం"],
        "bn": ["জরুরি অবস্থায় করণীয়", "আমি বিপদে", "সাহায্য"],
    },
    "hospital": {
        "en": ["where is the nearest hospital", "find a hospital", "medical help", "clinic nearby", "hospital"],
        "hi": ["नज़दीकी अस्पताल कहाँ है", "अस्पताल", "डॉक्टर"],
        "ta": ["அருகிலுள்ள மருத்துவமனை", "மருத்துவமனை"],
        "te": ["దగ్గరి ఆసుపత్రి", "ఆసుపత్రి"],
        "bn": ["নিকটতম হাসপাতাল", "হাসপাতাল"],
    },
    "police": {
        "en": ["how can i contact the police", "call police", "police station", "report a crime"],
        "hi": ["पुलिस से कैसे संपर्क करूँ", "पुलिस", "थाना"],
        "ta": ["காவல்துறையை எவ்வாறு தொடர்பு கொள்வது", "காவல்நிலையம்"],
        "te": ["పోలీసులను ఎలా సంప్రదించాలి", "పోలీస్ స్టేషన్"],
        "bn": ["পুলিশের সাথে যোগাযোগ", "থানা"],
    },
    "lost": {
        "en": ["what should i do if i get lost", "i am lost", "i cannot find my hotel", "lost in a city"],
        "hi": ["अगर मैं रास्ता भूल जाऊँ तो क्या करूँ", "मैं खो गया हूँ", "रास्ता भूल गया"],
        "ta": ["நான் வழிதவறினால் என்ன செய்ய வேண்டும்", "வழி தவறி"],
        "te": ["నేను దారి తప్పితే ఏమి చేయాలి", "దారి తప్పింది"],
        "bn": ["পথ হারালে করণীয়", "আমি পথ হারিয়েছি"],
    },
    "sos": {
        "en": ["how do i use the sos feature", "sos button", "send sos alert", "emergency alert"],
        "hi": ["SOS कैसे इस्तेमाल करें", "एसओएस बटन"],
        "ta": ["SOS அம்சத்தை பயன்படுத்துவது எப்படி"],
        "te": ["SOS ఫీచర్ ఎలా వాడాలి"],
        "bn": ["SOS বৈশিষ্ট্য কীভাবে ব্যবহার করব"],
    },
    "precautions": {
        "en": ["what safety precautions should i follow", "travel safety tips", "how to stay safe while travelling", "safety advice"],
        "hi": ["यात्रा सुरक्षा सुझाव", "सुरक्षित रहने के तरीके"],
        "ta": ["பயண பாதுகாப்பு குறிப்புகள்"],
        "te": ["ప్రయాణ భద్రతా చిట్కాలు"],
        "bn": ["ভ্রমণ নিরাপত্তা পরামর্শ"],
    },
    "location": {
        "en": ["how does location sharing work", "share my location", "stop sharing location", "privacy"],
        "hi": ["लोकेशन शेयर कैसे करें", "गोपनीयता"],
        "ta": ["இருப்பிடத்தை பகிர்வது எப்படி"],
        "te": ["లొకేషన్ షేర్ చేయడం ఎలా"],
        "bn": ["লোকেশন শেয়ার কীভাবে"],
    },
    "greeting": {
        "en": ["hello", "hi", "namaste", "good morning", "hey"],
        "hi": ["नमस्ते", "हैलो"],
        "ta": ["வணக்கம்"],
        "te": ["నమస్తే"],
        "bn": ["নমস্কার"],
    },
}

RESPONSES = {
    "emergency": (
        "🚨 **If you are in immediate danger, call 112 (India) right now.**\n"
        "1. Move to a safe, well-lit public place if you can do so safely.\n"
        "2. Use the red **SOS** button in this app — it records your GPS position and alerts your configured contacts "
        "inside the app.\n"
        "3. Contact your emergency contacts by phone.\n"
        "This app does **not** automatically dispatch police or an ambulance."
    ),
    "hospital": (
        "For a medical emergency call **112 (India)** first. I can only list mapped facilities from sample data — "
        "verify them locally before relying on them."
    ),
    "police": (
        "For immediate danger call **112 (India)** — it connects to emergency services. "
        "For non-emergency police assistance, use the official local police helpline for your area. "
        "The app cannot contact the police automatically."
    ),
    "lost": (
        "If you are lost:\n"
        "1. Stay where you are if it is safe; do not follow strangers offering unsolicited help.\n"
        "2. Share your live location with a trusted contact from the **Live Location Map** page.\n"
        "3. Show your hotel name/address to an official help desk or shopkeeper.\n"
        "4. In immediate danger, call **112 (India)**."
    ),
    "sos": (
        "To send an SOS:\n"
        "1. Open **SOS Alert** from the sidebar.\n"
        "2. Allow browser location access when asked.\n"
        "3. Optionally add a short description.\n"
        "4. Tick the confirmation box and press **Send Emergency SOS**.\n"
        "You will receive an incident ID. An admin can assign a rescue team, and you can track the status. "
        "Call **112 (India)** directly for immediate danger."
    ),
    "precautions": (
        "Travel safely:\n"
        "• Keep copies of ID and emergency numbers offline.\n"
        "• Avoid isolated areas after dark; wander in groups where possible.\n"
        "• Do not display expensive jewellery or electronics.\n"
        "• Check the AI risk estimate and nearby zones before heading out.\n"
        "• Keep your phone charged and turn on location sharing with a trusted contact.\n"
        "AI estimates are guidance only — they cannot guarantee safety."
    ),
    "location": (
        "Location sharing is **off by default**. You must explicitly enable it on the Live Location Map page. "
        "Only administrators and assigned rescue teams can view it, and only while sharing is on. "
        "You can stop sharing at any time — previously recorded history remains in your private account."
    ),
    "greeting": (
        "Namaste! I'm your TouristSafe AI safety assistant. Ask me about emergencies, hospitals, police contact, "
        "getting lost, the SOS button or travel precautions. For immediate danger call **112 (India)**."
    ),
    "general": (
        "I can help with emergency guidance, nearby mapped facilities, police contact, getting lost, how to use SOS, "
        "location privacy and travel precautions. For immediate danger call **112 (India)**."
    ),
}


def _flatten_corpus():
    texts, labels = [], []
    for intent, languages in INTENTS.items():
        for utterances in languages.values():
            for text in utterances:
                texts.append(text.lower())
                labels.append(intent)
    return texts, labels


TEXTS, LABELS = _flatten_corpus()
VECTORIZER = TfidfVectorizer(lowercase=True, ngram_range=(1, 2), sublinear_tf=True)
TFIDF_MATRIX = VECTORIZER.fit_transform(TEXTS)

KEYWORD_RULES = [
    ("hospital", re.compile(r"(hospital|clinic|अस्पताल|மருத்துவமனை|ఆసుపత్రి|হাসপাতাল)", re.I)),
    ("police", re.compile(r"(police|thana|पुलिस|थाना|காவல்|పోలీస్|পুলিশ)", re.I)),
    ("lost", re.compile(r"(lost|खो गया|रास्ता भूल|வழி தவற|దారి తప్ప|পথ হারা)", re.I)),
    ("sos", re.compile(r"(sos|एसओएस)", re.I)),
    ("emergency", re.compile(r"(danger|emergency|खतरा|आपात|आपद|ஆபத்து|ప్రమాదం|বিপদ)", re.I)),
    ("precautions", re.compile(r"(precaution|safety tips|सुझाव|குறிப்பு|చిట్కా|পরামর্শ)", re.I)),
]


def classify(message: str, language: str = "en") -> tuple[str, float]:
    """Return (intent, confidence) for a user message."""
    text = (message or "").strip().lower()
    if not text:
        return "general", 0.0
    for intent, pattern in KEYWORD_RULES:
        if pattern.search(text):
            return intent, 0.9
    try:
        vector = VECTORIZER.transform([text])
        scores = cosine_similarity(vector, TFIDF_MATRIX)[0]
        index = int(scores.argmax())
        confidence = float(scores[index])
        if confidence >= 0.12:
            return LABELS[index], confidence
    except Exception:
        pass
    return "general", 0.0


def nearby_facility(lat, lng, categories):
    """Find the closest mapped safe facility from sample data."""
    zones = SafeZone.query.filter_by(is_active=True).all()
    candidates = [(haversine_km(lat, lng, z.latitude, z.longitude), z) for z in zones if z.category in categories]
    if not candidates:
        return None
    distance, zone = min(candidates, key=lambda item: item[0])
    return distance, zone


def get_response(message: str, language: str = "en", lat=None, lng=None) -> dict:
    intent, confidence = classify(message, language)
    response = RESPONSES.get(intent, RESPONSES["general"])
    suggestions = []

    if intent == "hospital" and lat is not None and lng is not None:
        result = nearby_facility(lat, lng, {"hospital", "clinic"})
        if result:
            distance, zone = result
            response += (
                f"\n\n📍 **Closest mapped facility (sample data):** {zone.name} — {distance:.1f} km away."
                f"\nAddress: {zone.address or 'Not provided'}"
                f"\nPhone: {zone.contact_phone or 'Not provided'}"
                f"\nSource: {zone.source}"
                + (f" | Verified: {zone.verified_on}" if zone.verified_on else " | Not independently verified")
            )
            suggestions.append("Show nearby safe zones on the map")
        else:
            response += "\n\nNo hospital is mapped near your current position in the sample dataset."

    if intent == "police":
        result = nearby_facility(lat, lng, {"police"}) if lat is not None and lng is not None else None
        if result:
            distance, zone = result
            response += f"\n\n📍 Mapped police assistance point (sample data): {zone.name}, {distance:.1f} km away."

    if intent in ("lost", "emergency", "general"):
        suggestions.append("Use SOS Alert")
    suggestions.append("View AI Risk Prediction")

    return {
        "response": response,
        "intent": intent,
        "confidence": round(confidence, 3),
        "suggestions": list(dict.fromkeys(suggestions)),
        "disclaimer": (
            "Guidance only. Verify facilities locally; AI guidance is not a guarantee of safety. "
            "Call 112 (India) in immediate danger."
        ),
    }
