"""Tiny in-memory rate limiter. The backend runs as one process, so memory is enough."""

import time
from collections import defaultdict, deque

from fastapi import HTTPException

from .audit import event
from .metrics import RATE_LIMITED


class Limiter:
    """At most `limit` hits per `window` seconds for each key.

    The window slides: a hit stops counting `window` seconds after it happened. Everything is forgotten when the
    backend restarts. A refused hit is counted in varsis_rate_limited_total and logged as a security event.

    Attributes:
        limit: How many hits a key may have inside one window.
        window: Length of the window in seconds.
        name: What the limiter is for, e.g. "login_ip": the label in the metric and the log.
        hits: The times of each key's recent hits, oldest first.
    """

    def __init__(self, limit: int, window: int, name: str = "other"):
        """Create a limiter.

        Args:
            limit: How many hits a key may have inside one window.
            window: Length of the window in seconds.
            name: What the limiter is for, e.g. "login_ip". Never something a user typed (it becomes a label).
        """
        self.limit, self.window, self.name = limit, window, name
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        RATE_LIMITED.labels(name)  # exists at 0 from the start, so rate() sees the first refusal

    def hit(self, key: str):
        """Count one hit for `key`.

        Args:
            key: What is being limited, e.g. an IP address, an email or a user id. It isn't logged.

        Raises:
            HTTPException: 429 when the key is already at its limit. That attempt is not counted.
        """
        now = time.monotonic()  # it never jumps when the system time is changed
        if len(self.hits) > 10_000:  # forget keys with no recent hits
            for k in [k for k, q in self.hits.items() if not q or now - q[-1] > self.window]:
                del self.hits[k]
        q = self.hits[key]
        while q and now - q[0] > self.window:  # drop the hits that have left the window
            q.popleft()
        if len(q) >= self.limit:
            RATE_LIMITED.labels(self.name).inc()
            event("excess_rate_limit_exceeded", "WARN", limiter=self.name)
            # The oldest hit is the next one to leave the window: that's when another attempt fits.
            minutes = int(self.window - (now - q[0])) // 60 + 1
            raise HTTPException(429, f"Too many attempts. Try again in {minutes} min.")
        q.append(now)
