import os

from urllib.parse import quote


def _database_url() -> str:
    # Simplest set-up: only the Supabase database password is secret; the rest of the address is not.
    pw = os.environ.get("SUPABASE_DB_PASSWORD", "").strip()
    ref = os.environ.get("SUPABASE_PROJECT_REF", "").strip()
    host = os.environ.get("SUPABASE_POOLER_HOST", "").strip()
    if pw and ref and host:
        return f"postgresql://postgres.{ref}:{quote(pw, safe='')}@{host}:5432/postgres"
    return os.environ.get("DATABASE_URL", "").strip() or "postgresql://pa:pa@localhost:5432/procurement_alpha"


DATABASE_URL = _database_url()
COMPANIES_HOUSE_API_KEY = os.environ.get("COMPANIES_HOUSE_API_KEY")  # free, see docs/SETUP.md
USER_AGENT = os.environ.get("PA_USER_AGENT", "ProcurementAlpha/0.1 (research; non-commercial)")
HTTP_TIMEOUT = float(os.environ.get("PA_HTTP_TIMEOUT", "60"))
