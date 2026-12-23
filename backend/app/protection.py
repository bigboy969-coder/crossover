"""Protecting the paid conversion services from overuse.

  VisitorLimiter   - per-visitor sliding windows (e.g. 3/minute and 20/hour), in memory
  ConversionCache  - successful conversions reused for a short time (failures never cached)
  client_ip        - the visitor's address, trusting X-Forwarded-For only behind N proxies

The persistent daily/monthly caps per service are db.DbProviderBudget.
In-memory state is per server process: run one process (the default for uvicorn) or the
per-visitor limit applies per process. The caps in the database are shared either way.
"""
import threading
import time
from collections import OrderedDict, deque
from typing import Callable

from fastapi import Request

from .adapters.code_converters import RealConversion


def client_ip(request: Request, trusted_proxies: int) -> str:
    """Behind N trusted proxies, the visitor is the N-th address from the right of
    X-Forwarded-For (addresses further left can be faked by the visitor)."""
    if trusted_proxies > 0:
        hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
        if len(hops) >= trusted_proxies:
            return hops[-trusted_proxies]
    return request.client.host if request.client else "unknown"


class VisitorLimiter:
    """Allows at most `count` events per `seconds` window, for every (count, seconds) given."""

    MAX_VISITORS = 10_000  # forget the least recently seen visitors beyond this

    def __init__(self, limits: list[tuple[int, int]], clock: Callable[[], float] = time.monotonic):
        self.limits = [(c, s) for c, s in limits if c > 0]
        self._clock = clock
        self._events: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, visitor: str) -> int | None:
        """Record one event. Returns None if allowed, else seconds to wait (nothing recorded)."""
        if not self.limits:
            return None
        now = self._clock()
        longest = max(s for _, s in self.limits)
        with self._lock:
            events = self._events.setdefault(visitor, deque())
            self._events.move_to_end(visitor)
            while events and now - events[0] >= longest:
                events.popleft()
            for count, seconds in self.limits:
                recent = [t for t in events if now - t < seconds]
                if len(recent) >= count:
                    return max(1, int(seconds - (now - recent[0])) + 1)
            events.append(now)
            while len(self._events) > self.MAX_VISITORS:
                self._events.popitem(last=False)
            return None


class ConversionCache:
    """Successful conversions by (from, to, code) for `ttl` seconds."""

    MAX_ENTRIES = 1_000

    def __init__(self, ttl_seconds: int, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl_seconds
        self._clock = clock
        self._items: OrderedDict[tuple[str, str, str], tuple[float, RealConversion]] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(source: str, target: str, code: str) -> tuple[str, str, str]:
        return source, target, "".join(code.split()).upper()

    def get(self, source: str, target: str, code: str) -> RealConversion | None:
        if self.ttl <= 0:
            return None
        k = self.key(source, target, code)
        with self._lock:
            item = self._items.get(k)
            if item is None or self._clock() >= item[0]:
                self._items.pop(k, None)
                return None
            return item[1]

    def put(self, source: str, target: str, code: str, result: RealConversion) -> None:
        if self.ttl <= 0:
            return
        with self._lock:
            self._items[self.key(source, target, code)] = (self._clock() + self.ttl, result)
            while len(self._items) > self.MAX_ENTRIES:
                self._items.popitem(last=False)
