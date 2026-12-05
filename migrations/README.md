# Database migrations (Flask-Migrate / Alembic)

The app creates missing tables automatically on first run, which is ideal for a
demo. For version-controlled schema changes use Flask-Migrate:

```powershell
# Once, from the project root (use `python -m flask` if `flask` is not on PATH):
python -m flask --app run db init

# After editing app/models.py:
python -m flask --app run db migrate -m "describe change"
python -m flask --app run db upgrade

# Roll back one revision:
python -m flask --app run db downgrade
```

Migration files created here can be committed to version control. Never run
`flask db downgrade` on a production database without a backup.
