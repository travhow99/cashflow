import os
import tempfile
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp())
os.environ["CASHFLOW_DB_PATH"] = str(_tmp / "test.db")
os.environ["CASHFLOW_DATABASE_URL"] = f"sqlite:///{_tmp / 'test.db'}"
os.environ["CASHFLOW_BACKUP_DIR"] = str(_tmp / "backups")
os.environ["CASHFLOW_DISABLE_SYNC"] = "1"
os.environ["CASHFLOW_SECRET_KEY_FILE"] = str(_tmp / "secret.key")

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    with TestClient(app) as c:  # runs migrations + seed
        yield c
    with engine.begin() as conn:  # wipe data between tests, keep schema
        for t in reversed(Base.metadata.sorted_tables):
            conn.execute(t.delete())
