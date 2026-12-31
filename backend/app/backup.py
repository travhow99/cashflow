"""SQLite online backups with daily/weekly retention."""
import datetime as dt
import logging
import sqlite3
from pathlib import Path
from typing import Optional

from . import config

log = logging.getLogger(__name__)


def backup_now(reason: str = "daily", db_path: Optional[Path] = None,
               backup_dir: Optional[Path] = None) -> Optional[Path]:
    db_path = db_path or config.DB_PATH
    backup_dir = backup_dir or config.BACKUP_DIR
    if not db_path.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = backup_dir / f"cashflow-{stamp}-{reason}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)  # consistent even while the app is writing
    finally:
        dst.close()
        src.close()
    log.info("backup written: %s", dest)
    prune(backup_dir)
    return dest


def prune(backup_dir: Path, keep_daily: int = None, keep_weekly: int = None) -> None:
    """Keep the newest backup per day for N days and per ISO week for M weeks.
    Pre-migration backups are kept (they're rare and valuable)."""
    keep_daily = keep_daily or config.BACKUP_KEEP_DAILY
    keep_weekly = keep_weekly or config.BACKUP_KEEP_WEEKLY
    files = sorted(backup_dir.glob("cashflow-*.db"), reverse=True)
    keep, days, weeks = set(), [], []
    for f in files:
        if f.stem.endswith("-premigrate"):
            keep.add(f)
            continue
        try:
            d = dt.datetime.strptime(f.stem.split("-")[1], "%Y%m%d").date()
        except (IndexError, ValueError):
            keep.add(f)
            continue
        if d not in days and len(days) < keep_daily:
            days.append(d)
            keep.add(f)
        wk = d.isocalendar()[:2]
        if wk not in weeks and len(weeks) < keep_weekly:
            weeks.append(wk)
            keep.add(f)
    for f in files:
        if f not in keep:
            f.unlink()
