import logging
from contextlib import asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config, ledger
from .api import router
from .api_plan import router as plan_router
from .api_rules import router as rules_router
from .api_simplefin import router as simplefin_router
from .api_import import router as import_router
from .api_reports import router as reports_router
from .api_ai import router as ai_router
from .api_chat import router as chat_router
from .api_goals import router as goals_router
from .api_auth import router as auth_router
from . import auth
from fastapi import Request
from fastapi.responses import JSONResponse
from . import networth
from . import simplefin
from .backup import backup_now
from .db import SessionLocal
from .migrate import upgrade_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    upgrade_db()
    with SessionLocal() as s:
        ledger.seed_categories(s)
    sched = BackgroundScheduler()
    sched.add_job(backup_now, "cron", hour=config.BACKUP_HOUR, minute=0, id="backup")
    if not config.DISABLE_SCHEDULER_SYNC:
        with SessionLocal() as s:
            networth.record_snapshots(s)
        sched.add_job(_snapshot, "cron", hour=23, minute=55, id="snapshots")
    if not config.DISABLE_SCHEDULER_SYNC:
        sched.add_job(simplefin.sync_due, "interval", minutes=15, args=[SessionLocal], id="simplefin",
                      max_instances=1, coalesce=True)
    sched.start()
    yield
    sched.shutdown(wait=False)


def _snapshot():
    with SessionLocal() as s:
        networth.record_snapshots(s)


app = FastAPI(title="Cashflow", lifespan=lifespan)


@app.middleware("http")
async def require_passcode(request: Request, call_next):
    p = request.url.path
    if p.startswith("/api/") and not p.startswith(auth.OPEN_PATHS) and not auth.is_local(request):
        with SessionLocal() as s:
            if not auth.passcode_set(s):  # no passcode for anyone yet
                return JSONResponse({"detail": "Set a passcode on the Mac running Cashflow (Settings) to use it from other devices.",
                                     "auth": "setup"}, status_code=401)
            if not auth.cookie_ok(s, request):
                return JSONResponse({"detail": "Passcode required", "auth": "login"}, status_code=401)
    return await call_next(request)


app.include_router(auth_router)
app.include_router(router)
app.include_router(plan_router)
app.include_router(rules_router)
app.include_router(simplefin_router)
app.include_router(import_router)
app.include_router(reports_router)
app.include_router(ai_router)
app.include_router(chat_router)
app.include_router(goals_router)


@app.get("/api/health")
def health():
    return {"ok": True}


# Serve the built frontend (npm run build) from the same port.
if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = config.FRONTEND_DIST / path
        if path and f.is_file() and config.FRONTEND_DIST in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(config.FRONTEND_DIST / "index.html")
