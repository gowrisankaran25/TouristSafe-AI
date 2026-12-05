"""Forms for administrator management pages."""
from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import (
    BooleanField, DateField, EmailField, FloatField, HiddenField, IntegerField,
    PasswordField, SelectField, StringField, SubmitField, TextAreaField,
)
from wtforms.validators import DataRequired, Email, Length, NumberRange, Optional, ValidationError

from ..models import EmergencyContact, RescueTeam, SOSStatus, User
from ..tourist.helpers import phone_is_valid


class ZoneForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(2, 120)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=1000)])
    category = StringField("Category (e.g. hospital, police, tourist_assistance, safe_area)", validators=[Optional(), Length(max=40)])
    latitude = FloatField("Latitude", validators=[DataRequired(), NumberRange(-90, 90)])
    longitude = FloatField("Longitude", validators=[DataRequired(), NumberRange(-180, 180)])
    radius_m = IntegerField("Radius (metres)", validators=[DataRequired(), NumberRange(50, 20000)], default=500)
    address = StringField("Address / locality", validators=[Optional(), Length(max=255)])
    contact_phone = StringField("Contact phone", validators=[Optional(), Length(max=32)])
    opening_hours = StringField("Opening hours", validators=[Optional(), Length(max=80)])
    source = StringField("Data source", validators=[Optional(), Length(max=255)])
    verified_on = DateField("Last verified on", validators=[Optional()], format="%Y-%m-%d")
    is_active = BooleanField("Active / visible on maps", default=True)
    risk_level = SelectField("Risk level", choices=[("Low", "Low"), ("Medium", "Medium"), ("High", "High")], default="Medium")
    incident_count = IntegerField("Recorded incidents (sample)", validators=[Optional(), NumberRange(0, 100000)], default=0)
    advice = TextAreaField("Safety advice", validators=[Optional(), Length(max=1000)])
    is_restricted = BooleanField("Restricted area (triggers restricted-zone alerts)", default=False)
    submit = SubmitField("Save zone")

    def validate_contact_phone(self, field):
        if field.data and not phone_is_valid(field.data):
            raise ValidationError("Enter a valid phone number.")


class AssignTeamForm(FlaskForm):
    rescue_team_id = SelectField("Rescue team", coerce=int, validators=[DataRequired()])
    submit = SubmitField("Assign team")


class StatusForm(FlaskForm):
    status = SelectField("Incident status", choices=[(s, s) for s in SOSStatus.choices()], validators=[DataRequired()])
    resolution_notes = TextAreaField("Response / resolution notes", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Update status")


class ReportForm(FlaskForm):
    title = StringField("Report title", validators=[DataRequired(), Length(3, 160)])
    summary = TextAreaField("Summary", validators=[DataRequired(), Length(max=3000)])
    findings = TextAreaField("Findings and actions taken", validators=[Optional(), Length(max=5000)])
    status = SelectField("Report status", choices=[("Draft", "Draft"), ("Final", "Final")], default="Final")
    submit = SubmitField("Save report")


class RescueTeamForm(FlaskForm):
    name = StringField("Team name", validators=[DataRequired(), Length(2, 100)])
    team_code = StringField("Team code", validators=[DataRequired(), Length(2, 24)])
    phone = StringField("Team phone", validators=[DataRequired(), Length(7, 32)])
    email = EmailField("Login email", validators=[DataRequired(), Email(), Length(max=120)])
    username = StringField("Login username", validators=[DataRequired(), Length(3, 64)])
    password = PasswordField("Initial password", validators=[DataRequired(), Length(8, 128)])
    base_location = StringField("Base location", validators=[Optional(), Length(max=120)])
    latitude = FloatField("Base latitude", validators=[Optional(), NumberRange(-90, 90)])
    longitude = FloatField("Base longitude", validators=[Optional(), NumberRange(-180, 180)])
    members_count = IntegerField("Members", validators=[Optional(), NumberRange(1, 100)], default=2)
    availability = SelectField(
        "Availability", choices=[("Available", "Available"), ("Busy", "Busy"), ("Offline", "Offline")],
        default="Available",
    )
    notes = TextAreaField("Notes", validators=[Optional(), Length(max=1000)])
    submit = SubmitField("Save rescue team")

    def validate_phone(self, field):
        if not phone_is_valid(field.data):
            raise ValidationError("Enter a valid phone number.")

    def validate_username(self, field):
        existing = User.query.filter_by(username=field.data.strip().lower()).first()
        if existing:
            raise ValidationError("That username is already in use.")

    def validate_email(self, field):
        existing = User.query.filter_by(email=field.data.strip().lower()).first()
        if existing:
            raise ValidationError("That email is already registered.")


class EditTeamForm(FlaskForm):
    name = StringField("Team name", validators=[DataRequired(), Length(2, 100)])
    team_code = StringField("Team code", validators=[DataRequired(), Length(2, 24)])
    phone = StringField("Team phone", validators=[DataRequired(), Length(7, 32)])
    base_location = StringField("Base location", validators=[Optional(), Length(max=120)])
    latitude = FloatField("Base latitude", validators=[Optional(), NumberRange(-90, 90)])
    longitude = FloatField("Base longitude", validators=[Optional(), NumberRange(-180, 180)])
    members_count = IntegerField("Members", validators=[Optional(), NumberRange(1, 100)], default=2)
    availability = SelectField(
        "Availability", choices=[("Available", "Available"), ("Busy", "Busy"), ("Offline", "Offline")]
    )
    notes = TextAreaField("Notes", validators=[Optional(), Length(max=1000)])
    submit = SubmitField("Save changes")

    def validate_phone(self, field):
        if not phone_is_valid(field.data):
            raise ValidationError("Enter a valid phone number.")
