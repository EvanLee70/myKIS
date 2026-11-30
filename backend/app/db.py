"""데이터 저장소. Render Postgres 또는 로컬 SQLite."""
import json
from datetime import datetime, timezone
from sqlalchemy import create_engine, String, Float, Integer, Text, DateTime, Boolean
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from .config import settings


def _url(u: str) -> str:
    if u.startswith("postgres://"):
        u = "postgresql+psycopg://" + u[len("postgres://"):]
    elif u.startswith("postgresql://"):
        u = "postgresql+psycopg://" + u[len("postgresql://"):]
    return u


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class KV(Base):
    """상태값 (정지 여부, 기준 자산, 토큰 캐시 등)."""
    __tablename__ = "kv"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Snapshot(Base):
    """자산 스냅샷. 수익률 그래프에 사용."""
    __tablename__ = "snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    equity_krw: Mapped[float] = mapped_column(Float)
    detail: Mapped[str] = mapped_column(Text, default="{}")


class Debate(Base):
    """AI 토론 기록."""
    __tablename__ = "debates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    market: Mapped[str] = mapped_column(String(8))
    rounds: Mapped[int] = mapped_column(Integer, default=0)
    consensus: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    transcript: Mapped[str] = mapped_column(Text, default="[]")
    decision: Mapped[str] = mapped_column(Text, default="[]")


class Order(Base):
    """주문 내역."""
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    debate_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    market: Mapped[str] = mapped_column(String(8))
    symbol: Mapped[str] = mapped_column(String(32))
    exchange: Mapped[str] = mapped_column(String(8), default="")
    side: Mapped[str] = mapped_column(String(8))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(16))  # submitted / simulated / failed
    broker_order_id: Mapped[str] = mapped_column(String(64), default="")
    message: Mapped[str] = mapped_column(Text, default="")


engine = create_engine(_url(settings.database_url), pool_pre_ping=True,
                       connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {})
Session = sessionmaker(engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)


def kv_get(key: str, default=None):
    with Session() as s:
        row = s.get(KV, key)
        return json.loads(row.value) if row else default


def kv_set(key: str, value) -> None:
    with Session() as s:
        row = s.get(KV, key)
        if row:
            row.value = json.dumps(value, ensure_ascii=False)
        else:
            s.add(KV(key=key, value=json.dumps(value, ensure_ascii=False)))
        s.commit()
