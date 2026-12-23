"""Database: tables team_aliases, unmatched_picks and oddspapi_usage."""
import logging
import threading
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Integer, String, create_engine, select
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


def make_engine(url: str):
    if url in ("sqlite://", "sqlite:///:memory:"):
        # In-memory DB (tests): share one connection so every session sees the same data.
        return create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url)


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
