"""Prometheus metrics of the app itself. HTTP metrics (requests, latency) come from prometheus-fastapi-instrumentator.

Prometheus reads them from /metrics on the backend; nginx only passes /api/ on, so it isn't reachable from outside.
Names start with `varsis_` (a plugin's with `varsis_<plugin>_`). Label values are never user ids, emails, file names
or IP addresses: every value is a time series of its own, and those would be personal data.

The numbers live in this process's memory, which works because the backend is one process (uvicorn without
--workers; ratelimit.py relies on that too). With several workers, prometheus_client's multiprocess mode is needed.
"""

import asyncio
import logging

from prometheus_client import Counter, Gauge, Histogram, Info
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .db import SessionLocal, engine
from .models import Album, Track, User

log = logging.getLogger("varsis.metrics")

UPLOAD_RESULTS = (
    "imported",
    "duplicate",
    "unsupported",
    "unreadable",
    "over_quota",
    "sidecar_too_large",
    "save_error",
    "db_error",
)
UPLOAD_FILES = Counter(
    "varsis_upload_files_total",
    "Files sent to /api/upload, by outcome. Pictures and XML/NFO files that were used aren't counted.",
    ["result"],
)
UPLOAD_BYTES = Counter("varsis_upload_bytes_total", "Bytes of audio that uploads added to the library.")
UPLOAD_SECONDS = Histogram(
    "varsis_upload_duration_seconds",
    "Time of one /api/upload request, receiving the files included.",
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1200, 1800),
)
COVER_LOOKUPS = Counter(
    "varsis_cover_lookups_total", "Album cover lookups on MusicBrainz + Cover Art Archive, by outcome.", ["result"]
)
COVER_LOOKUP_SECONDS = Histogram(
    "varsis_cover_lookup_duration_seconds",
    "Time of one MusicBrainz + Cover Art Archive lookup (it gives up after 15 s per request).",
    buckets=(0.25, 0.5, 1, 2, 5, 10, 15, 30),
)
MAIL_SENT = Counter("varsis_mail_sent_total", "Emails the app tried to send, by outcome.", ["result"])
RATE_LIMITED = Counter("varsis_rate_limited_total", "Requests refused with 429, by limiter.", ["limiter"])
LOGINS = Counter("varsis_logins_total", "Login attempts that got past the rate limits, by outcome.", ["result"])
SIGNUPS = Counter("varsis_signups_total", "Accounts created by signing up.")
USERS = Gauge("varsis_users", "Accounts, by state (pending: waiting for an admin to approve them).", ["state"])
TRACKS = Gauge("varsis_tracks", "Tracks in the library.")
ALBUMS = Gauge("varsis_albums", "Albums in the library.")
STORAGE_USED = Gauge("varsis_storage_used_bytes", "Size of all audio files in the library.")
DB_POOL_CHECKED_OUT = Gauge("varsis_db_pool_checked_out", "Database connections in use right now.")
DB_POOL_SIZE = Gauge("varsis_db_pool_size", "Database connections the pool keeps (it opens a few more when busy).")
BUILD = Info("varsis_build", "Version of the running backend.")

# Every label value exists from the start (at 0), so rate() and increase() see the first event too.
for result in UPLOAD_RESULTS:
    UPLOAD_FILES.labels(result)
for result in ("found", "not_found", "error"):
    COVER_LOOKUPS.labels(result)
for result in ("ok", "error"):
    MAIL_SENT.labels(result)
for result in ("success", "bad_credentials", "unverified", "disabled", "unapproved"):
    LOGINS.labels(result)

# Read when Prometheus asks: the pool knows these numbers without asking the database.
DB_POOL_CHECKED_OUT.set_function(lambda: engine.sync_engine.pool.checkedout())
DB_POOL_SIZE.set_function(lambda: engine.sync_engine.pool.size())


async def refresh_gauges(every: float = 60):
    """Count accounts, tracks and albums every `every` seconds, until cancelled.

    Runs as a background task (started by main.py's lifespan()), so answering Prometheus never waits for the
    database.

    Args:
        every: Seconds between two counts.
    """
    states = ("disabled", "unverified", "pending", "active")
    enabled = ~User.is_disabled
    while True:
        try:
            async with SessionLocal() as db:
                counts = await db.execute(
                    select(
                        func.count().filter(User.is_disabled),
                        func.count().filter(enabled & ~User.is_verified),
                        func.count().filter(enabled & User.is_verified & ~User.is_approved),
                        func.count().filter(enabled & User.is_verified & User.is_approved),
                    ).select_from(User)
                )
                for state, n in zip(states, counts.one()):
                    USERS.labels(state).set(n)
                totals = await db.execute(select(func.count(Track.id), func.coalesce(func.sum(Track.size), 0)))
                tracks, size = totals.one()
                TRACKS.set(tracks)
                STORAGE_USED.set(size)
                ALBUMS.set(await db.scalar(select(func.count(Album.id))))
        except (SQLAlchemyError, OSError):  # the database is down: the gauges keep their last values
            log.exception("could not count accounts and tracks for the metrics")
        await asyncio.sleep(every)
