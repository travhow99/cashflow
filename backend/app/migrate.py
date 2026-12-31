"""Run Alembic migrations at startup, taking a backup first if any are pending."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from . import config
from .backup import backup_now
from .db import engine

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def alembic_cfg() -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", config.DATABASE_URL)
    return cfg


def upgrade_db() -> None:
    cfg = alembic_cfg()
    head = ScriptDirectory.from_config(cfg).get_current_head()
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    if current != head:
        if current is not None:
            backup_now("premigrate")
        command.upgrade(cfg, "head")
