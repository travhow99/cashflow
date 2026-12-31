"""Every migration must leave the FTS triggers in place (SQLite table rebuilds drop them)."""
import sqlite3

from alembic import command

from app.migrate import alembic_cfg


def test_fts_triggers_survive_all_migrations(tmp_path, monkeypatch):
    db = tmp_path / "m.db"
    cfg = alembic_cfg()
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "-1")
    command.upgrade(cfg, "head")
    con = sqlite3.connect(db)
    names = {r[0] for r in con.execute("select name from sqlite_master where type='trigger'")}
    assert {"transactions_fts_ai", "transactions_fts_ad", "transactions_fts_au"} <= names
