import os
from collections.abc import Mapping
from pathlib import Path

from dotenv import load_dotenv

# Project root: healthcare-dispute-platform/
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Load environment variables from project root
load_dotenv(PROJECT_ROOT / ".env")

# Database configuration
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "dbname": os.getenv("DB_NAME", "healthcare_dispute_db"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}


def validate_db_config(db_config: Mapping[str, str] | None = None) -> None:
    config = DB_CONFIG if db_config is None else db_config
    password = config.get("password")
    if not isinstance(password, str) or not password.strip():
        raise RuntimeError("Missing database configuration: DB_PASSWORD")


# PUF ingestion configuration
BATCH_SIZE = int(os.getenv("PUF_BATCH_SIZE", "5000"))

PUF_DATA_DIR = PROJECT_ROOT / os.getenv(
    "PUF_DATA_DIR", "data/cms_puf/raw"
)

REPORTING_YEAR = 2025
REPORTING_QUARTER = 4

if BATCH_SIZE < 1:
    raise ValueError("PUF_BATCH_SIZE must be greater than zero")
