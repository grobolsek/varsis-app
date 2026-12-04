"""FastAPI entry point: app, lifespan (DB setup, admins, plugins, metrics) and routers."""

import asyncio
import contextlib
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import or_, text, update

from . import account, admin, audit, auth, library, metrics, playlists, plugins
from .auth import current_user
from .config import settings
from .db import Base, engine
from .models import STARTUP_SQL, User

VERSION = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"]["version"]
metrics.BUILD.info({"version": VERSION})

plugins.load()  # before the lifespan runs: plugins add their tables, routes and hooks


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Set the app up before it takes requests, and clean up when it stops.

    Before: create the storage folders and the database tables, run STARTUP_SQL (the app's, then each plugin's),
    give ADMIN_EMAILS their rights, start the plugins and the task that keeps the metrics' counts current. After:
    stop that task and the plugins, and close the database connections.

    Args:
        app: The app being started (FastAPI passes it; not used).

    Yields:
        Nothing. The app serves requests between the two halves.
    """
    for d in (settings.music_dir, settings.covers_dir):
        Path(d).mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for sql in [*STARTUP_SQL, *(sql for sqls in plugins.each("STARTUP_SQL") for sql in sqls)]:
            await conn.execute(text(sql))
        if settings.admins:  # they still need a verified email to log in
            # Only the accounts that change, so the security log names who got admin rights from ADMIN_EMAILS.
            promoted = await conn.execute(
                update(User)
                .where(User.email.in_(settings.admins), or_(~User.is_admin, ~User.is_approved, User.is_disabled))
                .values(is_admin=True, is_approved=True, is_disabled=False)
                .returning(User.id)
            )
            for user_id in promoted.scalars():
                audit.event("privilege_permissions_changed", "CRITICAL", target_id=user_id, via="ADMIN_EMAILS")
    for startup in plugins.each("startup"):
        await startup()
    gauges = asyncio.create_task(metrics.refresh_gauges())
    audit.event("sys_startup", version=VERSION, plugins=[p.__name__.rsplit(".", 1)[-1] for p in plugins.loaded])
    yield
    audit.event("sys_shutdown", version=VERSION)
    gauges.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await gauges
    for shutdown in plugins.each("shutdown"):
        await shutdown()
    await engine.dispose()


app = FastAPI(title="Varsis", lifespan=lifespan)
app.add_middleware(audit.RequestContext)  # security events know the request they happen in
app.include_router(auth.router)
app.include_router(account.router)
app.include_router(admin.router)
app.include_router(library.router)
app.include_router(playlists.router)
for router in plugins.each("router"):  # login required, whether or not the plugin's routes ask for it themselves
    app.include_router(router, dependencies=[Depends(current_user)])
for router in plugins.each("public_router"):
    app.include_router(router)

# HTTP metrics on /metrics, for Prometheus. /metrics stays outside /api/: nginx only passes /api/ on, which is what
# keeps it private. Nothing is .add()ed: the default metrics (http_requests_total…) only exist when nothing is.
Instrumentator(
    excluded_handlers=["/metrics", "/api/health"],
    should_instrument_requests_inprogress=True,
    inprogress_labels=True,
    should_exclude_streaming_duration=True,  # stream/download: time to the first byte, not the whole transfer
).instrument(
    app,
    latency_lowr_buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 120),  # http_request_duration_seconds
).expose(app, include_in_schema=False)


@app.get("/api/health")
async def health():
    """Tell a monitor that the backend process is up. Needs no login and doesn't touch the database.

    Returns:
        Always `{"ok": true}`.
    """
    return {"ok": True}
