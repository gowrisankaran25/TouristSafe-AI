"""Forms used by tourist-facing pages."""
from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import BooleanField, EmailField, HiddenField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Email, Length, Optional, ValidationError

from ..models import EmergencyContact
from .helpers import phone_is_valid


class ContactForm(FlaskForm):
    name = StringField("Contact name", validators=[DataRequired(), Length(2, 100)])
    phone = StringField("Phone number", validators=[DataRequired(), Length(7, 32)])
    relationship = SelectField(
        "Relationship",
        choices=[
            ("Family", "Family"), ("Friend", "Friend"), ("Spouse", "Spouse"),
            ("Parent", "Parent"), ("Colleague", "Colleague"), ("Other", "Other"),
        ],
        default="Family",
    )
    is_primary = BooleanField("Set as primary contact")
    notify_by_email = BooleanField("Also send email alerts to this contact")
    email = EmailField("Email address (optional)", validators=[Optional(), Email(), Length(max=120)])
    submit = SubmitField("Save contact")

    def validate_phone(self, field):
        if not phone_is_valid(field.data):
            raise ValidationError("Enter a valid phone number (7–20 digits, optional + and separators).")

    def validate_email(self, field):
        if self.notify_by_email.data and not field.data:
            raise ValidationError("An email address is required when email alerts are enabled.")


class LocationSharingForm(FlaskForm):
    sharing = BooleanField("I explicitly consent to sharing my live location")
    submit = SubmitField("Update consent")


class SOSForm(FlaskForm):
    latitude = HiddenField("Latitude")
    longitude = HiddenField("Longitude")
    accuracy = HiddenField("Accuracy")
    description = TextAreaField("What is happening? (optional)", validators=[Optional(), Length(max=500)])
    confirm = BooleanField(
        "I confirm this is a real emergency and understand an alert will be recorded.",
        validators=[DataRequired(message="Please confirm before sending an SOS.")],
    )
    submit = SubmitField("Send Emergency SOS")
