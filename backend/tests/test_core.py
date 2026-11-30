import asyncio
import json
from datetime import datetime, timezone
from app import ai, auth, markets, risk, db
from app.config import settings
from app.trader import Trader


# ---------- 토론 합의 규칙 ----------
def test_parse_json_codeblock():
    assert ai.parse_json('설명\n```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}
    assert ai.parse_json('앞 문장 {"x": 2} 뒤 문장') == {"x": 2}
    assert ai.parse_json("없음") == {}


def test_consensus_min_qty_and_side():
    a = ai.clean_trades([{"symbol": "005930", "side": "buy", "qty": 10}, {"symbol": "AAPL", "side": "sell", "qty": 3}])
    b = ai.clean_trades([{"symbol": "005930", "side": "buy", "qty": 4}, {"symbol": "AAPL", "side": "buy", "qty": 3}])
    c = ai.consensus(a, b)
    assert len(c) == 1 and c[0]["symbol"] == "005930" and c[0]["qty"] == 4


def test_clean_trades_drops_invalid():
    assert ai.clean_trades([{"symbol": "", "side": "buy", "qty": 1}, {"symbol": "A", "side": "hold", "qty": 1},
                            {"symbol": "B", "side": "buy", "qty": 0}, "잘못된값"]) == []


class FakeAgent:
    def __init__(self, name, answers):
        self.name, self.answers, self.calls = name, list(answers), 0

    async def ask(self, system, prompt):
        self.calls += 1
        return json.dumps(self.answers.pop(0), ensure_ascii=False)


def test_debate_converges_in_round_two():
    research = {"symbols": [{"symbol": "005930", "exchange": "KRX"}]}
    a = FakeAgent("Claude", [research, {"trades": [{"symbol": "005930", "side": "buy", "qty": 5}]},
                             {"trades": [{"symbol": "005930", "side": "buy", "qty": 5}]}])
    b = FakeAgent("Codex", [research, {"trades": []},
                            {"trades": [{"symbol": "005930", "side": "buy", "qty": 3}], "agree_with_other": True}])

    async def fetch(picks):
        return "데이터"

    r = asyncio.run(ai.run_debate((a, b), "KR", "지금", "계좌", "없음", fetch, max_rounds=3))
    assert r["rounds"] == 2 and r["consensus"]
    assert r["decision"][0]["qty"] == 3
    assert len(r["transcript"]) == 6


def test_debate_no_consensus_means_hold():
    research = {"symbols": []}
    a = FakeAgent("Claude", [research] + [{"trades": [{"symbol": "A", "side": "buy", "qty": 1}]}] * 2)
    b = FakeAgent("Codex", [research] + [{"trades": [{"symbol": "B", "side": "buy", "qty": 1}]}] * 2)

    async def fetch(picks):
        return ""

    r = asyncio.run(ai.run_debate((a, b), "US", "지금", "계좌", "없음", fetch, max_rounds=2))
    assert r["decision"] == [] and not r["consensus"]


# ---------- 장 시간 ----------
def test_market_hours():
    # 2026-11-30 월요일 10:00 KST = 01:00 UTC
    assert markets.is_open("KR", datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc))
    assert not markets.is_open("KR", datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc))  # 일요일
    # 미국 겨울(서머타임 아님) 10:00 뉴욕 = 15:00 UTC
    assert markets.is_open("US", datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc))
    assert not markets.is_open("US", datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc))


# ---------- 안전장치 ----------
def test_drawdown_halt_at_50_percent():
    risk.ensure_baseline(1_000_000)
    assert not risk.drawdown_breached(500_001)
    assert risk.drawdown_breached(500_000)


class FakeKIS:
    def __init__(self, equity):
        self.equity = equity
        self.orders = []

    async def portfolio(self):
        return {"kr": {"holdings": [{"symbol": "005930", "name": "삼성전자", "exchange": "KRX", "qty": 2,
                                     "avg_price": 1, "price": 1, "pnl_rate": 0}], "cash": 100_000, "total": self.equity},
                "us": {"holdings": [], "cash": 0, "total": 0, "fx": 1400}, "fx": 1400, "equity_krw": self.equity}

    async def quote(self, market, symbol, exchange=""):
        return {"price": 30_000, "exchange": "KRX"}

    async def kr_order(self, *a):
        self.orders.append(a)
        return {"order_id": "1", "message": "ok"}


def test_snapshot_triggers_auto_halt():
    sent = []
    t = Trader(kis=FakeKIS(1_000_000), agents=(None, None), notify=sent.append)
    asyncio.run(t.snapshot())
    assert not risk.halted()
    t.kis.equity = 400_000
    asyncio.run(t.snapshot())
    assert risk.halted() and "자동정지" in sent[0]


def test_prepare_caps_cash_and_holdings():
    t = Trader(kis=FakeKIS(1_000_000), agents=(None, None))
    p = asyncio.run(t.kis.portfolio())
    out = asyncio.run(t._prepare("KR", [{"symbol": "005930", "exchange": "KRX", "side": "sell", "qty": 10, "reason": ""},
                                        {"symbol": "000660", "exchange": "KRX", "side": "buy", "qty": 100, "reason": ""}], p))
    sell = next(o for o in out if o["side"] == "sell")
    buy = next(o for o in out if o["side"] == "buy")
    assert sell["qty"] == 2  # 보유 수량까지만
    assert buy["qty"] == 5   # (100000 + 60000) / (30000 * 1.003)


def test_halted_blocks_orders_and_sim_mode():
    t = Trader(kis=FakeKIS(1_000_000), agents=(None, None))
    r = asyncio.run(t._execute("KR", 1, [{"symbol": "005930", "side": "buy", "qty": 1, "price": 1}]))
    assert r[0]["status"] == "simulated" and t.kis.orders == []
    risk.halt("테스트", "테스트")
    r = asyncio.run(t._execute("KR", 1, [{"symbol": "005930", "side": "buy", "qty": 1, "price": 1}]))
    assert r[0]["status"] == "skipped"


# ---------- 로그인 ----------
def test_auth_code_and_token():
    code = auth.new_code()
    assert auth.verify_code("000000" if code != "000000" else "111111") is None
    token = auth.verify_code(code)
    assert token and auth.check_token(token)
    assert auth.verify_code(code) is None  # 1회용
    assert not auth.check_token(token[:-1] + ("0" if token[-1] != "0" else "1"))
    assert not auth.check_token(auth.make_token(now=0))  # 만료
