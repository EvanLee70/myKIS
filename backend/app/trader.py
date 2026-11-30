"""24시간 매매 루프: 자산 확인, AI 토론, 합의 주문 실행."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from . import db, events, risk, markets
from .ai import run_debate, ClaudeAgent, CodexAgent
from .config import settings
from .kis import KIS, KISError

log = logging.getLogger("trader")


class Trader:
    def __init__(self, kis: KIS | None = None, agents=None, notify=None):
        self.kis = kis or KIS()
        self._agents = agents
        self.notify = notify or (lambda text: None)
        self.busy = asyncio.Lock()
        self.last_portfolio: dict | None = None
        self.last_run: dict[str, datetime] = {}
        self.current: dict | None = None  # 진행 중인 토론 정보

    @property
    def agents(self):
        if self._agents is None:
            self._agents = (ClaudeAgent(), CodexAgent())
        return self._agents

    # ---------- 자산 ----------
    async def snapshot(self) -> dict:
        p = await self.kis.portfolio()
        self.last_portfolio = p
        eq = p["equity_krw"]
        risk.ensure_baseline(eq)
        with db.Session() as s:
            s.add(db.Snapshot(equity_krw=eq, detail=json.dumps({
                "kr_total": p["kr"]["total"], "us_total_usd": p["us"]["total"], "fx": p["fx"]})))
            s.commit()
        events.publish("portfolio", {"equity_krw": eq, "return_rate": risk.return_rate(eq)})
        if risk.drawdown_breached(eq) and not risk.halted():
            reason = f"누적 손실 {settings.max_drawdown * 100:.0f}% 도달 (현재 수익률 {risk.return_rate(eq):.1f}%)"
            risk.halt(reason, "자동정지")
            self.notify(f"⛔ 자동정지: {reason}\n새 주문을 모두 멈췄습니다. 재개는 대시보드나 /resume 으로 하세요.")
        return p

    def _account_text(self, p: dict, market: str) -> str:
        m = p["kr"] if market == "KR" else p["us"]
        cur = "원" if market == "KR" else "달러"
        lines = [f"총자산(원화 환산): {p['equity_krw']:,.0f}원, 누적 수익률: {risk.return_rate(p['equity_krw']):.2f}%",
                 f"이 시장 주문 가능 현금: {m['cash']:,.2f}{cur}", f"환율: {p['fx']:,.2f}", "보유 종목:"]
        for h in m["holdings"]:
            lines.append(f"- {h['symbol']} {h['name']} ({h['exchange']}) {h['qty']}주, 평균단가 {h['avg_price']:,.2f}, "
                         f"현재가 {h['price']:,.2f}, 수익률 {h['pnl_rate']:.2f}%")
        if not m["holdings"]:
            lines.append("- 없음")
        return "\n".join(lines)

    def _history(self, market: str) -> str:
        with db.Session() as s:
            rows = s.scalars(select(db.Debate).where(db.Debate.market == market)
                             .order_by(db.Debate.id.desc()).limit(5)).all()
        return "\n".join(f"- {r.at:%m-%d %H:%M} {r.summary}" for r in rows) or "- 없음"

    async def _fetch_data(self, market: str, picks: list[dict], holdings: list[dict]) -> str:
        seen, items = set(), []
        for x in holdings + picks:
            sym = str(x.get("symbol", "")).upper()
            if sym and sym not in seen and len(items) < 14:
                seen.add(sym)
                items.append((sym, str(x.get("exchange", "")).upper()))
        lines = []
        for sym, ex in items:
            try:
                q = await self.kis.quote(market, sym, ex)
                closes = await self.kis.daily(market, sym, q.get("exchange", ex))
                lines.append(f"- {sym} ({q.get('exchange', ex)}) 현재가 {q['price']:,.2f}, 등락률 {q.get('change_rate', 0):.2f}%, "
                             f"30일 종가 {[round(c, 2) for c in closes]}")
            except Exception as e:  # 잘못된 종목코드 등
                lines.append(f"- {sym}: 데이터 조회 실패 ({e})")
        return "\n".join(lines) or "- 없음"

    # ---------- 주문 검증과 실행 ----------
    async def _prepare(self, market: str, decision: list[dict], p: dict) -> list[dict]:
        m = p["kr"] if market == "KR" else p["us"]
        held = {h["symbol"]: h for h in m["holdings"]}
        cash = m["cash"]
        out = []
        for t in sorted(decision, key=lambda t: t["side"] != "sell"):  # 매도 먼저
            try:
                q = await self.kis.quote(market, t["symbol"], t["exchange"] or held.get(t["symbol"], {}).get("exchange", ""))
            except Exception as e:
                out.append({**t, "price": 0, "skip": f"시세 조회 실패: {e}"})
                continue
            price, ex = q["price"], q.get("exchange", t["exchange"])
            qty = t["qty"]
            if t["side"] == "sell":
                qty = min(qty, held.get(t["symbol"], {}).get("qty", 0))
                if qty <= 0:
                    out.append({**t, "price": price, "skip": "보유 수량 없음"})
                    continue
                cash += qty * price
            else:
                buf = 1.005 if market == "US" else 1.003  # 체결 여유분
                qty = min(qty, int(cash // (price * buf))) if price > 0 else 0
                if qty <= 0:
                    out.append({**t, "price": price, "skip": "현금 부족"})
                    continue
                cash -= qty * price * buf
            limit = round(price * (1.005 if t["side"] == "buy" else 0.995), 2) if market == "US" else price
            out.append({**t, "exchange": ex, "qty": qty, "price": limit})
        return out

    async def _execute(self, market: str, debate_id: int, orders: list[dict]) -> list[dict]:
        results = []
        for o in orders:
            status, oid, msg = "simulated", "", ""
            if o.get("skip"):
                status, msg = "skipped", o["skip"]
            elif risk.halted():
                status, msg = "skipped", "정지 상태"
            elif settings.live_trading:
                try:
                    r = await (self.kis.kr_order(o["symbol"], o["side"], o["qty"]) if market == "KR"
                               else self.kis.us_order(o["symbol"], o["exchange"], o["side"], o["qty"], o["price"]))
                    status, oid, msg = "submitted", r["order_id"], r["message"]
                except KISError as e:
                    status, msg = "failed", str(e)
            else:
                msg = "모의 기록 (LIVE_TRADING=false)"
            with db.Session() as s:
                row = db.Order(debate_id=debate_id, market=market, symbol=o["symbol"], exchange=o.get("exchange", ""),
                               side=o["side"], qty=o["qty"], price=o.get("price", 0), status=status,
                               broker_order_id=oid, message=msg)
                s.add(row)
                s.commit()
            item = {**o, "status": status, "message": msg}
            results.append(item)
            events.publish("order", item)
        return results

    # ---------- 한 회차 ----------
    async def run_cycle(self, market: str, reason: str = "정기") -> dict | None:
        if self.busy.locked():
            return None
        async with self.busy:
            if risk.halted():
                return None
            self.last_run[market] = datetime.now(timezone.utc)
            p = await self.snapshot()
            if risk.halted():
                return None
            m = p["kr"] if market == "KR" else p["us"]
            self.current = {"market": market, "steps": [], "started": db.now().isoformat()}
            events.publish("debate_start", {"market": market, "reason": reason})

            def on_step(item):
                self.current["steps"].append(item)
                events.publish("debate_step", {"market": market, **item})

            now = datetime.now(markets.KST).strftime("%Y-%m-%d %H:%M KST")
            try:
                res = await run_debate(self.agents, market, now, self._account_text(p, market),
                                       self._history(market),
                                       lambda picks: self._fetch_data(market, picks, m["holdings"]),
                                       on_step=on_step)
            finally:
                self.current = None
            with db.Session() as s:
                d = db.Debate(market=market, rounds=res["rounds"], consensus=res["consensus"],
                              summary=res["summary"],
                              transcript=json.dumps(res["transcript"], ensure_ascii=False),
                              decision=json.dumps(res["decision"], ensure_ascii=False))
                s.add(d)
                s.commit()
                debate_id = d.id
            orders = await self._prepare(market, res["decision"], p) if res["decision"] else []
            results = await self._execute(market, debate_id, orders)
            events.publish("debate_end", {"id": debate_id, "market": market, "summary": res["summary"]})
            if results:
                mode = "실전" if settings.live_trading else "모의"
                lines = [f"{'🟢' if r['side'] == 'buy' else '🔴'} {r['symbol']} {'매수' if r['side'] == 'buy' else '매도'} "
                         f"{r['qty']}주 @ {r.get('price', 0):,.2f} → {r['status']} {r['message']}" for r in results]
                self.notify(f"[{mode} {market}] AI 합의 주문 ({res['rounds']}라운드)\n" + "\n".join(lines))
            return {"debate_id": debate_id, **res, "orders": results}

    async def loop(self) -> None:
        """1분마다 깨어나 열린 시장의 회차를 돌리고 10분마다 자산을 기록한다."""
        last_snap = datetime.min.replace(tzinfo=timezone.utc)
        while True:
            now = datetime.now(timezone.utc)
            try:
                ran = False
                for mk in settings.markets:
                    due = self.last_run.get(mk, datetime.min.replace(tzinfo=timezone.utc)) + timedelta(minutes=settings.cycle_minutes)
                    if markets.is_open(mk, now) and now >= due and not risk.halted():
                        await self.run_cycle(mk)
                        ran = True
                if not ran and now - last_snap >= timedelta(minutes=10):
                    await self.snapshot()
                    last_snap = now
            except Exception as e:
                log.exception("매매 루프 오류")
                events.publish("error", {"message": str(e)})
                self.notify(f"⚠️ 매매 루프 오류: {e}")
                await asyncio.sleep(60)
            await asyncio.sleep(60)
