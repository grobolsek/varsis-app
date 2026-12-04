"""Security events: who logged in from where, which account was changed by whom, what was refused.

One JSON object per line, in SECURITY_LOG_FILE (Docker: LOG_DIR/backend/security.log on the host), for a log
collector or a SIEM to read. Event names come from the OWASP Logging Vocabulary
(https://cheatsheetseries.owasp.org/cheatsheets/Logging_Vocabulary_Cheat_Sheet.html).

Never logged: passwords, password hashes, session cookies, email-link tokens, request bodies, query strings, file
names, and the email addresses of accounts (their ids are logged instead).
"""

import hashlib
import hmac
import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from logging.handlers import TimedRotatingFileHandler

from fastapi import Request

from .config import settings

log = logging.getLogger("varsis.security")
log.setLevel(logging.INFO)
log.propagate = False  # only into the security log, not into uvicorn's output as well
if settings.security_log_file:
    # A new file at midnight (UTC), the last 90 are kept: events are deleted after 90 days. Opened now, so a log
    # folder the backend can't write to stops it at startup instead of losing events.
    log.addHandler(
        TimedRotatingFileHandler(
            settings.security_log_file, when="midnight", backupCount=90, utc=True, encoding="utf-8"
        )
    )
else:
    log.addHandler(logging.StreamHandler(sys.stderr))  # development

# Key of email_ref(). Whoever reads the log doesn't have it, so they can't find out an address by hashing guesses.
_ref_key = settings.security_log_key.encode() or hmac.digest(settings.secret_key.encode(), b"security log", "sha256")

# The request being handled right now, set by RequestContext.
_request: ContextVar[Request | None] = ContextVar("request", default=None)


def client_ip(request: Request) -> str:
    """Find the address a request came from.

    Args:
        request: The incoming request.

    Returns:
        The IP address from the `X-Real-IP` header, else the address of the connection, else "unknown".
    """
    # nginx overwrites X-Real-IP with the address it sees, and the backend is only reachable through nginx.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


class RequestContext:
    """ASGI middleware: remember which request is being handled, so event() can say where it came from.

    Everything that runs for the request (dependencies, routes, background tasks) sees it without being handed the
    request.
    """

    def __init__(self, app):
        """Wrap an ASGI app.

        Args:
            app: The app (FastAPI passes it when the middleware is added).
        """
        self.app = app

    async def __call__(self, scope, receive, send):
        """Handle one connection: run the app with the request remembered."""
        token = _request.set(Request(scope) if scope["type"] == "http" else None)
        try:
            await self.app(scope, receive, send)
        finally:
            _request.reset(token)


def email_ref(email: str) -> str:
    """Make a pseudonym for an email address that has no account, so failed logins with it can be grouped.

    Args:
        email: The address as it was typed.

    Returns:
        16 hex characters of HMAC-SHA256 of the address in lower case. The same address always gets the same value.
    """
    return hmac.new(_ref_key, email.lower().encode(), hashlib.sha256).hexdigest()[:16]


def event(name: str, level: str = "INFO", **fields):
    """Write one security event as a JSON line.

    Inside a request, these are added: `srcip` (the visitor's address; the name Wazuh expects), `path` (without the
    query string), `request_id` (the same id is in Caddy's and nginx's log of the request) and `user_agent`.

    Args:
        name: What happened, e.g. "authn_login_fail".
        level: "INFO", "WARN" or "CRITICAL".
        **fields: Details: `user_id` (whose account), `actor_id` (the admin who did it), `target_id`, `reason`… Ids
            only: never secrets, email addresses or file names.
    """
    record = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "event": name, "level": level, **fields}
    request = _request.get()
    if request is not None:
        record |= {
            "srcip": client_ip(request),
            "path": request.url.path,
            "request_id": request.headers.get("x-request-id", "")[:64],
            "user_agent": request.headers.get("user-agent", "")[:300],
        }
    log.info(json.dumps(record, separators=(",", ":"), default=str))
