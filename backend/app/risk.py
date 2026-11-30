"""안전장치: 누적 손실 자동정지와 비상정지."""
from . import db, events
from .config import settings


def baseline() -> float | None:
    if settings.initial_equity:
        return settings.initial_equity
    return db.kv_get("baseline_equity")


def ensure_baseline(equity: float) -> float:
    b = baseline()
    if b is None and equity > 0:
        db.kv_set("baseline_equity", equity)
        b = equity
    return b or 0.0


def halted() -> dict | None:
    return db.kv_get("halted")


def halt(reason: str, by: str) -> None:
    db.kv_set("halted", {"reason": reason, "by": by, "at": db.now().isoformat()})
    events.publish("halt", {"reason": reason, "by": by})


def resume(by: str) -> None:
    db.kv_set("halted", None)
    events.publish("resume", {"by": by})


def drawdown_breached(equity: float) -> bool:
    """누적 손실이 한도(기본 50%)에 닿았는지."""
    b = baseline()
    if not b or equity <= 0:
        return False
    return equity <= b * (1 - settings.max_drawdown)


def return_rate(equity: float) -> float:
    b = baseline()
    return (equity / b - 1) * 100 if b else 0.0
