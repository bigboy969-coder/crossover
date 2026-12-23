"""Protecting the paid conversion services from overuse.

  VisitorLimiter   - per-visitor sliding windows (e.g. 3/minute and 20/hour), in memory
  ConversionCache  - successful conversions reused for a short time, stored in the database
  client_ip        - the visitor's address, trusting X-Forwarded-For only behind N proxies

The persistent daily/monthly caps per service are db.DbProviderBudget.
The per-visitor limit is kept in memory, per server process (run one process; on Render's free
plan a restart or sleep resets it, which only ever loosens it briefly). The caps and the cache
are in the database, shared and permanent.
"""
import ipaddress
import json
import logging
import threading
import time
from collections import OrderedDict, deque
from dataclasses import asdict
from typing import Callable

from fastapi import Request
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .adapters.code_converters import RealConversion, RealSelection

log = logging.getLogger("crossover.protection")


def visitor_key(address: str) -> str | None:
    """One key per visitor: IPv4 as is (IPv4-mapped IPv6 too); IPv6 grouped by its /64
    network, since one connection usually gets a whole /64 to rotate through.
    None if it isn't a valid IP address."""
    try:
        ip = ipaddress.ip_address(address.strip().strip("[]"))
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def client_ip(request: Request, trusted_proxies: int) -> str:
    """Behind N trusted proxies, the visitor is the N-th address from the right of
    X-Forwarded-For, counting across ALL header lines (addresses further left can be faked by
    the visitor). Invalid values fall back to the connection's own address."""
    peer = request.client.host if request.client else ""
    if trusted_proxies > 0:
        lines = request.headers.getlist("x-forwarded-for") if hasattr(request.headers, "getlist") \
            else [request.headers.get("x-forwarded-for", "")]
        hops = [h.strip() for h in ",".join(lines).split(",") if h.strip()]
        if len(hops) >= trusted_proxies:
            key = visitor_key(hops[-trusted_proxies])
            if key is not None:
                return key
    return visitor_key(peer) or peer or "unknown"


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
    """Successful conversions by (from, to, exact code), kept in the DATABASE for `ttl` seconds,
    so they survive restarts (e.g. Render's free web service sleeping). Failures are never stored.
    A database problem just means a cache miss: it never blocks a conversion."""

    def __init__(self, ttl_seconds: int, session_factory=None, clock: Callable[[], float] = time.time):
        self.ttl = ttl_seconds
        self._sessions = session_factory
        self._clock = clock

    def _session(self):
        if self._sessions is None:
            from .db import SessionLocal
            self._sessions = SessionLocal
        return self._sessions()

    def get(self, source: str, target: str, code: str) -> RealConversion | None:
        if self.ttl <= 0:
            return None
        from .db import ConversionCacheRow
        try:
            with self._session() as db:
                row = db.get(ConversionCacheRow, (source, target, code))
                if row is None or self._clock() >= row.expires_at:
                    return None
                return _from_json(row.result)
        except Exception as e:  # noqa: BLE001
            log.warning("Conversion cache read failed (%s)", type(e).__name__)  # no details: may hold codes
            return None

    def put(self, source: str, target: str, code: str, result: RealConversion) -> None:
        if self.ttl <= 0:
            return
        from .db import ConversionCacheRow
        now = self._clock()
        values = dict(source=source, target=target, code=code, result=_to_json(result),
                      expires_at=now + self.ttl)
        try:
            with self._session() as db:
                db.execute(delete(ConversionCacheRow).where(ConversionCacheRow.expires_at <= now))
                # Insert or update in one statement, so two identical requests at once don't clash.
                insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
                stmt = insert(ConversionCacheRow).values(**values)
                db.execute(stmt.on_conflict_do_update(
                    index_elements=["source", "target", "code"],
                    set_={"result": stmt.excluded.result, "expires_at": stmt.excluded.expires_at}))
                db.commit()
        except Exception as e:  # noqa: BLE001 - the cache is optional: never block a conversion
            log.warning("Conversion cache write skipped (%s)", type(e).__name__)  # no details: may hold codes


def _to_json(r: RealConversion) -> str:
    return json.dumps(asdict(r))


def _from_json(text: str) -> RealConversion:
    data = json.loads(text)
    data["selections"] = [RealSelection(**s) for s in data.get("selections", [])]
    return RealConversion(**data)
