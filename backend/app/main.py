"""웹 서버: 대시보드 API, 실시간 스트림, 프론트엔드 정적 파일."""
import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.responses import StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select
from . import auth, db, events, risk, markets
from .config import settings
from .telegram import Bot
from .trader import Trader

logging.basicConfig(level=logging.INFO)
bot = Bot()
trader = Trader(notify=bot.send_soon)
bot.trader = trader
_tasks: list[asyncio.Task] = []


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    if settings.run_background and not settings.missing():
        _tasks.append(asyncio.create_task(trader.loop()))
        _tasks.append(asyncio.create_task(bot.poll()))
        await bot.send(f"🚀 MYKIS 시작 ({'실전' if settings.live_trading else '모의'} 모드). /help 로 명령어 확인")
    yield
    for t in _tasks:
        t.cancel()


app = FastAPI(title="MYKIS", lifespan=lifespan)


def require_auth(authorization: str | None = Header(default=None)):
    token = authorization.split(" ", 1)[1] if authorization and " " in authorization else None
    if not auth.check_token(token):
        raise HTTPException(401, "로그인이 필요합니다")


# ---------- 인증 ----------
_last_code_at = 0.0


@app.post("/api/auth/request")
async def auth_request():
    global _last_code_at
    if time.time() - _last_code_at < 30:
        raise HTTPException(429, "30초 후에 다시 요청하세요")
    if not settings.telegram_bot_token or not settings.telegram_chat_id or not settings.secret_key:
        raise HTTPException(503, "텔레그램 또는 SECRET_KEY 환경변수가 설정되지 않았습니다")
    _last_code_at = time.time()
    await bot.send(f"🔐 MYKIS 대시보드 로그인 코드: {auth.new_code()}\n5분 동안 유효합니다. 요청한 적이 없다면 무시하세요.")
    return {"ok": True}


class CodeIn(BaseModel):
    code: str


@app.post("/api/auth/verify")
async def auth_verify(body: CodeIn):
    token = auth.verify_code(body.code)
    if not token:
        raise HTTPException(401, "코드가 틀렸거나 만료되었습니다")
    await bot.send("✅ 대시보드에 로그인했습니다.")
    return {"token": token}


# ---------- 조회 ----------
@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/state", dependencies=[Depends(require_auth)])
def state():
    now = datetime.now(timezone.utc)
    p = trader.last_portfolio
    with db.Session() as s:
        last = s.scalars(select(db.Snapshot).order_by(db.Snapshot.id.desc()).limit(1)).first()
    eq = p["equity_krw"] if p else (last.equity_krw if last else None)
    return {
        "live_trading": settings.live_trading, "halted": risk.halted(), "baseline": risk.baseline(),
        "max_drawdown": settings.max_drawdown, "missing_env": settings.missing(),
        "markets": {m: markets.is_open(m, now) for m in settings.markets},
        "cycle_minutes": settings.cycle_minutes, "current_debate": trader.current,
        "portfolio": p, "equity_krw": eq, "return_rate": risk.return_rate(eq) if eq else None,
        "models": {"claude": settings.anthropic_model, "codex": settings.openai_model},
    }


@app.post("/api/portfolio/refresh", dependencies=[Depends(require_auth)])
async def refresh():
    try:
        return await trader.snapshot()
    except Exception as e:
        raise HTTPException(502, f"잔고 조회 실패: {e}")


@app.get("/api/equity", dependencies=[Depends(require_auth)])
def equity(limit: int = 2000):
    with db.Session() as s:
        rows = s.scalars(select(db.Snapshot).order_by(db.Snapshot.id.desc()).limit(limit)).all()
    return [{"at": r.at.isoformat(), "equity": r.equity_krw} for r in reversed(rows)]


@app.get("/api/debates", dependencies=[Depends(require_auth)])
def debates(limit: int = 50):
    with db.Session() as s:
        rows = s.scalars(select(db.Debate).order_by(db.Debate.id.desc()).limit(limit)).all()
    return [{"id": r.id, "at": r.at.isoformat(), "market": r.market, "rounds": r.rounds,
             "consensus": r.consensus, "summary": r.summary, "decision": json.loads(r.decision)} for r in rows]


@app.get("/api/debates/{debate_id}", dependencies=[Depends(require_auth)])
def debate(debate_id: int):
    with db.Session() as s:
        r = s.get(db.Debate, debate_id)
    if not r:
        raise HTTPException(404)
    return {"id": r.id, "at": r.at.isoformat(), "market": r.market, "rounds": r.rounds,
            "consensus": r.consensus, "summary": r.summary, "decision": json.loads(r.decision),
            "transcript": json.loads(r.transcript)}


@app.get("/api/orders", dependencies=[Depends(require_auth)])
def orders(limit: int = 100):
    with db.Session() as s:
        rows = s.scalars(select(db.Order).order_by(db.Order.id.desc()).limit(limit)).all()
    return [{"id": r.id, "at": r.at.isoformat(), "market": r.market, "symbol": r.symbol, "side": r.side,
             "qty": r.qty, "price": r.price, "status": r.status, "message": r.message,
             "debate_id": r.debate_id, "broker_order_id": r.broker_order_id} for r in rows]


# ---------- 제어 ----------
@app.post("/api/stop", dependencies=[Depends(require_auth)])
async def stop():
    risk.halt("대시보드 비상정지", "대시보드")
    await bot.send("⛔ 대시보드에서 비상정지했습니다.")
    return {"ok": True}


@app.post("/api/resume", dependencies=[Depends(require_auth)])
async def resume():
    risk.resume("대시보드")
    await bot.send("▶️ 대시보드에서 정지를 해제했습니다.")
    return {"ok": True}


@app.post("/api/run/{market}", dependencies=[Depends(require_auth)])
async def run_now(market: str):
    market = market.upper()
    if market not in ("KR", "US"):
        raise HTTPException(400, "KR 또는 US")
    if trader.busy.locked():
        raise HTTPException(409, "이미 토론이 진행 중입니다")
    if risk.halted():
        raise HTTPException(409, "정지 상태입니다")
    asyncio.create_task(trader.run_cycle(market, "대시보드 요청"))
    return {"ok": True}


# ---------- 실시간 스트림 (SSE) ----------
@app.get("/api/stream")
async def stream(request: Request, token: str = ""):
    if not auth.check_token(token):
        raise HTTPException(401)
    q = events.subscribe()

    async def gen():
        try:
            yield "event: hello\ndata: {}\n\n"
            while not await request.is_disconnected():
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            events.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- 프론트엔드 ----------
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
