"""Database: tables team_aliases, unmatched_picks, oddspapi_usage, provider_usage and
conversion_cache.

The usage tables hold the spending caps, so they must survive restarts and redeploys: on a
host with a temporary disk, point CROSSOVER_DATABASE_URL at a persistent volume
(sqlite:////data/crossover.db) or at Postgres (postgres://...). See "Deploying" in README.md.
"""
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Integer, String, Text, create_engine, delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import settings
from .teams import DEFAULT_ALIASES, TeamNames, normalize


class Base(DeclarativeBase):
    pass


class TeamAlias(Base):
    __tablename__ = "team_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String(120), unique=True, index=True)  # normalized
    canonical: Mapped[str] = mapped_column(String(120))


class UnmatchedPickLog(Base):
    """Every pick we could not move. Read this to discover missing aliases."""
    __tablename__ = "unmatched_picks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    source: Mapped[str] = mapped_column(String(50))
    target: Mapped[str] = mapped_column(String(50))
    home: Mapped[str] = mapped_column(String(120))
    away: Mapped[str] = mapped_column(String(120))
    kickoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    market: Mapped[str] = mapped_column(String(20))
    outcome: Mapped[str] = mapped_column(String(20))
    odds: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(40), index=True)


class OddsPapiUsage(Base):
    """How many OddsPapi requests were made in each calendar month (UTC)."""
    __tablename__ = "oddspapi_usage"

    month: Mapped[str] = mapped_column(String(7), primary_key=True)  # e.g. "2026-11"
    requests: Mapped[int] = mapped_column(Integer, default=0)


class ProviderUsage(Base):
    """Successful paid conversions per service, per UTC day ("d:2026-12-22") and month ("m:2026-12")."""
    __tablename__ = "provider_usage"

    provider: Mapped[str] = mapped_column(String(40), primary_key=True)
    period: Mapped[str] = mapped_column(String(12), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class ConversionCacheRow(Base):
    """A successful real-code conversion, reused until expires_at (Unix seconds)."""
    __tablename__ = "conversion_cache"

    source: Mapped[str] = mapped_column(String(40), primary_key=True)
    target: Mapped[str] = mapped_column(String(40), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), primary_key=True)  # exactly as sent
    result: Mapped[str] = mapped_column(Text)                        # RealConversion as JSON
    expires_at: Mapped[float] = mapped_column(Float, index=True)


def normalize_database_url(url: str) -> str:
    """Hosts hand out postgres://... URLs; SQLAlchemy wants postgresql+psycopg://..."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def database_is_temporary(url: str) -> bool:
    """True for storage that a restart or redeploy may wipe: in-memory SQLite, or a SQLite file
    given by a relative path (inside the app folder, which many hosts rebuild on deploy)."""
    if not url.startswith("sqlite"):
        return False
    path = url.split("///", 1)[1] if "///" in url else ""
    return path in ("", ":memory:") or not path.startswith("/")


def make_engine(url: str):
    url = normalize_database_url(url)
    if url in ("sqlite://", "sqlite:///:memory:"):
        # In-memory DB (tests): share one connection so every session sees the same data.
        return create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    # hide_parameters: database errors never include the values (e.g. booking codes) in logs.
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False}, hide_parameters=True)
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    """Create tables if missing and add any default aliases that aren't there yet."""
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        existing = set(db.scalars(select(TeamAlias.alias)))
        for alias, canonical in DEFAULT_ALIASES.items():
            if normalize(alias) not in existing:
                db.add(TeamAlias(alias=normalize(alias), canonical=normalize(canonical)))
        db.commit()


def get_db():
    """FastAPI dependency: one session per request."""
    with SessionLocal() as db:
        yield db


def load_team_names(db: Session) -> TeamNames:
    rows = db.execute(select(TeamAlias.alias, TeamAlias.canonical)).all()
    return TeamNames({alias: canonical for alias, canonical in rows})


class DbRequestBudget:
    """Monthly OddsPapi request counter stored in the database, so restarts don't reset it."""

    def __init__(self, monthly_limit: int):
        self.monthly_limit = monthly_limit
        self._lock = threading.Lock()

    def try_spend(self) -> bool:
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        with self._lock:
            try:
                with SessionLocal() as db:
                    row = db.get(OddsPapiUsage, month) or OddsPapiUsage(month=month, requests=0)
                    if row.requests >= self.monthly_limit:
                        return False
                    row.requests += 1
                    db.add(row)
                    db.commit()
                    return True
            except Exception:  # noqa: BLE001 - if we can't count, don't spend quota
                logging.getLogger("crossover").exception("Could not record OddsPapi usage")
                return False


@dataclass(frozen=True)
class Reservation:
    """The exact day and month a slot was taken from (so release() undoes those, even after
    midnight or the end of the month)."""
    provider: str
    day: str
    month: str


class DbProviderBudget:
    """Daily and monthly caps per paid service, stored in the database (survives restarts).

    reserve() takes a slot BEFORE the call (one atomic "add 1 only if under the cap" update per
    period, so parallel requests can't overshoot) and returns a Reservation. release() gives that
    exact slot back, and is only called when the service definitely didn't charge (see
    ConversionError.not_charged); otherwise the slot stays counted (fail closed).
    """

    def __init__(self, caps: dict[str, tuple[int, int]], session_factory=None,
                 now=lambda: datetime.now(timezone.utc)):
        self.caps = caps  # provider -> (daily cap, monthly cap)
        self._sessions = session_factory or SessionLocal
        self._now = now

    def _periods(self) -> tuple[str, str]:
        now = self._now()
        return now.strftime("d:%Y-%m-%d"), now.strftime("m:%Y-%m")

    def reserve(self, provider: str) -> "Reservation | str":
        """A Reservation (slot taken), or a short reason (shown to users) with nothing taken."""
        daily, monthly = self.caps.get(provider, (0, 0))
        day, month = self._periods()
        try:
            with self._sessions() as db:
                for period in (day, month):
                    if db.get(ProviderUsage, (provider, period)) is None:
                        try:
                            with db.begin_nested():
                                db.add(ProviderUsage(provider=provider, period=period, count=0))
                        except IntegrityError:
                            pass  # another request created it first
                for period, cap, label in ((day, daily, "daily"), (month, monthly, "monthly")):
                    res = db.execute(update(ProviderUsage)
                                     .where(ProviderUsage.provider == provider,
                                            ProviderUsage.period == period,
                                            ProviderUsage.count < cap)
                                     .values(count=ProviderUsage.count + 1))
                    if res.rowcount != 1:
                        db.rollback()
                        return f"{label} conversion limit reached"
                db.commit()
                return Reservation(provider, day, month)
        except Exception:  # noqa: BLE001 - if we can't count, don't spend money
            logging.getLogger("crossover").exception("Could not record %s usage", provider)
            return "usage couldn't be recorded"

    def release(self, reservation: Reservation) -> None:
        """Give back exactly the slot reserve() took (the call definitely didn't charge)."""
        try:
            with self._sessions() as db:
                for period in (reservation.day, reservation.month):
                    db.execute(update(ProviderUsage)
                               .where(ProviderUsage.provider == reservation.provider,
                                      ProviderUsage.period == period, ProviderUsage.count > 0)
                               .values(count=ProviderUsage.count - 1))
                db.commit()
        except Exception:  # noqa: BLE001
            logging.getLogger("crossover").exception("Could not release %s usage", reservation.provider)

    def used(self, provider: str) -> tuple[int, int]:
        """(used today, used this month)."""
        with self._sessions() as db:
            day, month = self._periods()
            return tuple((db.get(ProviderUsage, (provider, p)) or ProviderUsage(count=0)).count or 0
                         for p in (day, month))
