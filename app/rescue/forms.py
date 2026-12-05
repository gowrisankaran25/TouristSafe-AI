"""Rescue team response forms."""
from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import SelectField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional


class RescueUpdateForm(FlaskForm):
    status = SelectField(
        "Response status",
        choices=[
            ("In Progress", "In Progress (En Route / On Scene)"),
            ("Resolved", "Resolved"),
        ],
        validators=[DataRequired()],
    )
    stage = SelectField(
        "Field stage",
        choices=[
            ("En Route", "En Route to Tourist"),
            ("On Scene", "On Scene / Assisting"),
            ("Completed", "Handover Completed"),
        ],
        default="En Route",
    )
    notes = TextAreaField("Response notes", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Update response")
