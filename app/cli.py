"""Useful Flask CLI commands: ``flask init-db``, ``flask seed``, ``flask reset-db``."""
from __future__ import annotations

import click
from flask.cli import with_appcontext

from .extensions import db


@click.command("seed")
@with_appcontext
def seed_command():
    """Populate demonstration users, zones and teams (idempotent)."""
    from scripts.seed_data import seed_database

    counts = seed_database()
    click.echo(f"Seeded: {counts}")


@click.command("reset-db")
@with_appcontext
def reset_db_command():
    """Drop and recreate tables. DESTROYS ALL DATA — use only in development."""
    if not click.confirm("This deletes all data. Continue?"):
        return
    db.drop_all()
    db.create_all()
    click.echo("Database reset.")


@click.command("train-model")
@with_appcontext
def train_model_command():
    """Train and persist the Random Forest risk model on the sample dataset."""
    from app.ai_engine.predictor import train_model

    result = train_model()
    click.echo(f"Model trained: {result}")


def register_commands(app):
    """Register commands on the app (called from the factory when available)."""
    app.cli.add_command(seed_command)
    app.cli.add_command(reset_db_command)
    app.cli.add_command(train_model_command)
