import os
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./loan_rag.db")
POLICY_DIR = Path(os.getenv("POLICY_DIR", "./data/policies"))
DEMO_TENANT_ID = os.getenv("DEMO_TENANT_ID", "demo-bank")
# No credential is required or stored by this demo. Production must use OIDC/JWT.
