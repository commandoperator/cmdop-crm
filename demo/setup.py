"""Make this copy's own passwords, once. Runs before everything else."""
import os
import secrets
from pathlib import Path

folder = Path("/run/secrets")
for name in ("bootstrap_password", "owner_password", "db_password", "django_secret", "smtp_username", "smtp_password", "visitor_secret"):
    file = folder / name
    if not file.exists():
        file.write_text(secrets.token_urlsafe(64))
    file.chmod(0o444)
os.chown("/state", 1000, 1000)
print("passwords are ready")
