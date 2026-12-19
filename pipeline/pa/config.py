import os

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://pa:pa@localhost:5432/procurement_alpha")
COMPANIES_HOUSE_API_KEY = os.environ.get("COMPANIES_HOUSE_API_KEY")  # free, see docs/SETUP.md
USER_AGENT = os.environ.get("PA_USER_AGENT", "ProcurementAlpha/0.1 (research; non-commercial)")
HTTP_TIMEOUT = float(os.environ.get("PA_HTTP_TIMEOUT", "60"))
