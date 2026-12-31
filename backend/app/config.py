"""App settings, read from environment variables (prefix CASHFLOW_)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent  # cashflow/
DATA_DIR = Path(os.environ.get("CASHFLOW_DATA_DIR", BASE_DIR / "data"))
BACKUP_DIR = Path(os.environ.get("CASHFLOW_BACKUP_DIR", BASE_DIR / "backups"))
DB_PATH = Path(os.environ.get("CASHFLOW_DB_PATH", DATA_DIR / "cashflow.db"))
DATABASE_URL = os.environ.get("CASHFLOW_DATABASE_URL", f"sqlite:///{DB_PATH}")
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"

BACKUP_KEEP_DAILY = int(os.environ.get("CASHFLOW_BACKUP_KEEP_DAILY", 14))
BACKUP_KEEP_WEEKLY = int(os.environ.get("CASHFLOW_BACKUP_KEEP_WEEKLY", 8))
BACKUP_HOUR = int(os.environ.get("CASHFLOW_BACKUP_HOUR", 3))
DISABLE_SCHEDULER_SYNC = os.environ.get("CASHFLOW_DISABLE_SYNC", "") == "1"
