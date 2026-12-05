"""Authentication and profile forms with server-side validation."""
from __future__ import annotations

import re

from flask_login import current_user
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Email, EqualTo, Length, Optional, ValidationError

from ..models import User

PHONE_PATTERN = r"^\+?[0-9][0-9\s\-()]{6,19}$"

LANGUAGE_CHOICES = [
    ("en", "English"), ("hi", "हिन्दी (Hindi)"), ("ta", "தமிழ் (Tamil)"),
    ("te", "తెలుగు (Telugu)"), ("bn", "বাংলা (Bengali)"),
]
BLOOD_CHOICES = [
    ("", "Unknown"), ("A+", "A+"), ("A-", "A-"), ("B+", "B+"), ("B-", "B-"),
    ("AB+", "AB+"), ("AB-", "AB-"), ("O+", "O+"), ("O-", "O-"),
]


def validate_phone_format(value: str):
    return bool(re.fullmatch(PHONE_PATTERN, (value or "").strip()))


class UniqueUsername:
    def __call__(self, form, field):
        user = User.query.filter_by(username=field.data.strip().lower()).first()
        if user and (not current_user.is_authenticated or user.id != current_user.id):
            raise ValidationError("That username is already taken.")


class UniqueEmail:
    def __call__(self, form, field):
        user = User.query.filter_by(email=field.data.strip().lower()).first()
        if user and (not current_user.is_authenticated or user.id != current_user.id):
            raise ValidationError("That email address is already registered.")


class RegistrationForm(FlaskForm):
    username = StringField("Username", validators=[DataRequired(), Length(3, 64), UniqueUsername()])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=120), UniqueEmail()])
    full_name = StringField("Full name", validators=[DataRequired(), Length(2, 120)])
    phone = StringField("Mobile number", validators=[DataRequired(), Length(7, 32)])
    password = PasswordField("Password", validators=[DataRequired(), Length(8, 128)])
    confirm_password = PasswordField("Confirm password", validators=[DataRequired(), EqualTo("password")])
    blood_group = SelectField("Blood group", choices=BLOOD_CHOICES, default="")
    preferred_language = SelectField("Preferred language", choices=LANGUAGE_CHOICES, default="en")
    accept_privacy = BooleanField(
        "I understand that GPS location is optional and only shared while I explicitly enable it.",
        validators=[DataRequired(message="Please acknowledge the location privacy notice.")],
    )
    submit = SubmitField("Create my account")

    def validate_phone(self, field):
        if not validate_phone_format(field.data):
            raise ValidationError("Enter a valid phone number (7–20 digits, optional + and separators).")


class LoginForm(FlaskForm):
    identity = StringField("Username or email", validators=[DataRequired(), Length(max=120)])
    password = PasswordField("Password", validators=[DataRequired()])
    remember = BooleanField("Remember me")
    submit = SubmitField("Log in")


class ProfileForm(FlaskForm):
    username = StringField("Username", validators=[DataRequired(), Length(3, 64)])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=120)])
    full_name = StringField("Full name", validators=[DataRequired(), Length(2, 120)])
    phone = StringField("Mobile number", validators=[DataRequired(), Length(7, 32)])
    nationality = StringField("Nationality", validators=[Optional(), Length(max=80)])
    blood_group = SelectField("Blood group", choices=BLOOD_CHOICES, default="")
    address = StringField("Home address / city", validators=[Optional(), Length(max=255)])
    medical_notes = TextAreaField("Medical notes (optional)", validators=[Optional(), Length(max=500)])
    preferred_language = SelectField("Preferred language", choices=LANGUAGE_CHOICES, default="en")
    submit = SubmitField("Save profile")

    def validate_phone(self, field):
        if not validate_phone_format(field.data):
            raise ValidationError("Enter a valid phone number (7–20 digits).")

    def validate_username(self, field):
        if not current_user.is_authenticated:
            return
        user = User.query.filter_by(username=field.data.strip().lower()).first()
        if user and user.id != current_user.id:
            raise ValidationError("That username is already taken.")

    def validate_email(self, field):
        if not current_user.is_authenticated:
            return
        user = User.query.filter_by(email=field.data.strip().lower()).first()
        if user and user.id != current_user.id:
            raise ValidationError("That email address is already registered.")


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("Current password", validators=[DataRequired()])
    new_password = PasswordField("New password", validators=[DataRequired(), Length(8, 128)])
    confirm_password = PasswordField("Confirm new password", validators=[DataRequired(), EqualTo("new_password")])
    submit = SubmitField("Update password")

    def validate_current_password(self, field):
        if current_user.is_authenticated and not current_user.check_password(field.data):
            raise ValidationError("Your current password is incorrect.")
