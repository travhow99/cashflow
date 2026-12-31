import datetime as dt
import sqlite3

from app.backup import backup_now, prune


def test_backup_copies_db(tmp_path):
    db = tmp_path / "x.db"
    con = sqlite3.connect(db); con.execute("create table t(a)"); con.execute("insert into t values (1)"); con.commit(); con.close()
    out = backup_now("manual", db_path=db, backup_dir=tmp_path / "b")
    assert sqlite3.connect(out).execute("select a from t").fetchone() == (1,)


def test_prune_retention(tmp_path):
    start = dt.date(2026, 1, 1)
    for i in range(120):
        d = start + dt.timedelta(days=i)
        (tmp_path / f"cashflow-{d:%Y%m%d}-030000-daily.db").touch()
    (tmp_path / "cashflow-20250101-000000-premigrate.db").touch()
    prune(tmp_path, keep_daily=14, keep_weekly=8)
    left = list(tmp_path.glob("*.db"))
    assert any("premigrate" in f.name for f in left)
    assert 14 <= len(left) <= 14 + 8 + 1
