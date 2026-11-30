"""Claude와 Codex(OpenAI)의 매매 토론 엔진.

흐름
1. 조사: 두 AI가 각자 살펴볼 종목을 고른다 (웹 검색 사용 가능).
2. 1차 제안: 시장 데이터를 받고 각자 독립적으로 매매안을 낸다.
3. 반론과 수정: 상대의 안과 근거를 보고 반박하거나 수용해 수정안을 낸다.
4. 합의: 두 안에서 종목과 방향(매수/매도)이 같은 주문만 채택한다. 수량은 작은 쪽.
"""
import json
import re
from typing import Awaitable, Callable, Protocol
from .config import settings

SYSTEM = """너는 한국투자증권 실전 계좌를 운용하는 전문 트레이더 AI다. 목표는 계좌 전체 자산의 장기 수익률 극대화다.
다른 AI 트레이더와 토론해서 합의된 주문만 실행된다. 근거는 숫자와 사실로 제시하고, 상대 주장에 약점이 있으면 분명히 반박하며, 타당하면 수용한다.
종목당 비중 제한이나 하루 손실 한도는 없다. 단, 누적 손실 50%에 닿으면 시스템이 자동 정지된다.
수수료와 세금, 호가 차이를 고려해 과도한 잦은 매매는 피한다. 확신이 낮으면 관망(빈 주문 목록)도 좋은 선택이다.
모든 설명은 한글로 쓴다. 반드시 요청된 JSON 형식 하나만 출력한다."""

RESEARCH_PROMPT = """[시장] {market}
[현재 시각] {now}
[계좌 상태]
{account}
[최근 토론 결과]
{history}

이번 회차에 자세히 살펴볼 종목을 최대 8개 골라라. 보유 종목은 자동 포함되니 새 후보 위주로.
국내는 6자리 종목코드, 미국은 티커와 거래소(NASD, NYSE, AMEX)를 쓴다.
JSON: {{"symbols": [{{"symbol": "005930", "exchange": "KRX", "why": "..."}}]}}"""

PROPOSE_PROMPT = """[시장] {market}
[현재 시각] {now}
[계좌 상태]
{account}
[종목 데이터 (현재가, 등락률, 최근 30일 종가)]
{data}
[최근 토론 결과]
{history}

독립적으로 이번 회차 매매안을 만들어라. 매수 금액 합계는 주문 가능 현금을 넘을 수 없고, 매도 수량은 보유 수량을 넘을 수 없다.
JSON: {{"analysis": "시장과 종목 판단 근거", "trades": [{{"symbol": "...", "exchange": "...", "side": "buy 또는 sell", "qty": 정수, "reason": "..."}}], "confidence": 0과 1 사이 숫자}}"""

REBUT_PROMPT = """{round}라운드 토론이다. 너의 직전 안과 상대 AI({other})의 직전 안이다.

[너의 직전 안]
{mine}

[상대 안]
{theirs}

상대 근거를 검토해 반박할 점과 수용할 점을 밝히고 최종에 가까운 수정안을 내라.
합의는 종목과 방향이 같은 주문만 인정되고 수량은 작은 쪽으로 정해진다. 상대 안에 동의하면 같은 주문을 그대로 내도 된다.
JSON: {{"rebuttal": "반박과 수용 내용", "analysis": "수정된 판단", "trades": [...], "confidence": 0과 1 사이, "agree_with_other": true 또는 false}}"""


class Agent(Protocol):
    name: str

    async def ask(self, system: str, prompt: str) -> str: ...


def parse_json(text: str) -> dict:
    """응답에서 JSON 객체를 꺼낸다. 코드블록이나 앞뒤 문장이 있어도 처리."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    start = text.find("{")
    if start < 0:
        return {}
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError:
                    return {}
    return {}


class ClaudeAgent:
    name = "Claude"

    def __init__(self):
        from anthropic import AsyncAnthropic
        self.client = AsyncAnthropic(api_key=settings.anthropic_api_key)

    async def ask(self, system: str, prompt: str) -> str:
        kwargs = {}
        if settings.ai_web_search:
            kwargs["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]
        r = await self.client.messages.create(
            model=settings.anthropic_model, max_tokens=4000, system=system,
            messages=[{"role": "user", "content": prompt}], **kwargs)
        return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")


class CodexAgent:
    name = "Codex"

    def __init__(self):
        from openai import AsyncOpenAI
        self.client = AsyncOpenAI(api_key=settings.openai_api_key)

    async def ask(self, system: str, prompt: str) -> str:
        kwargs = {}
        if settings.ai_web_search:
            kwargs["tools"] = [{"type": "web_search"}]
        r = await self.client.responses.create(
            model=settings.openai_model, instructions=system, input=prompt, **kwargs)
        return r.output_text


def clean_trades(trades) -> list[dict]:
    out = []
    for t in trades or []:
        try:
            side = str(t.get("side", "")).lower()
            qty = int(float(t.get("qty", 0)))
            sym = str(t.get("symbol", "")).strip().upper()
        except (AttributeError, TypeError, ValueError):
            continue
        if side in ("buy", "sell") and qty > 0 and sym:
            out.append({"symbol": sym, "exchange": str(t.get("exchange", "")).upper(),
                        "side": side, "qty": qty, "reason": str(t.get("reason", ""))})
    return out


def consensus(a: list[dict], b: list[dict]) -> list[dict]:
    """종목과 방향이 같은 주문만 채택. 수량은 작은 쪽."""
    bmap = {(t["symbol"], t["side"]): t for t in b}
    out = []
    for t in a:
        o = bmap.get((t["symbol"], t["side"]))
        if o:
            out.append({**t, "exchange": t["exchange"] or o["exchange"], "qty": min(t["qty"], o["qty"]),
                        "reason": f"Claude: {t['reason']} / Codex: {o['reason']}"})
    return out


def same_plan(a: list[dict], b: list[dict]) -> bool:
    return {(t["symbol"], t["side"]) for t in a} == {(t["symbol"], t["side"]) for t in b}


async def run_debate(agents: tuple[Agent, Agent], market: str, now: str, account: str, history: str,
                     fetch_data: Callable[[list[dict]], Awaitable[str]],
                     max_rounds: int | None = None,
                     on_step: Callable[[dict], None] | None = None) -> dict:
    """토론을 진행하고 합의 결과를 돌려준다."""
    a, b = agents
    rounds = max_rounds or settings.debate_max_rounds
    transcript: list[dict] = []

    def log(speaker: str, stage: str, content: dict):
        item = {"speaker": speaker, "stage": stage, "content": content}
        transcript.append(item)
        if on_step:
            on_step(item)

    # 1. 조사
    picks: list[dict] = []
    for ag in (a, b):
        r = parse_json(await ag.ask(SYSTEM, RESEARCH_PROMPT.format(
            market=market, now=now, account=account, history=history)))
        log(ag.name, "조사", r)
        picks += [s for s in r.get("symbols", []) if isinstance(s, dict) and s.get("symbol")][:8]
    data = await fetch_data(picks)

    # 2. 1차 제안
    base = PROPOSE_PROMPT.format(market=market, now=now, account=account, data=data, history=history)
    pa = parse_json(await a.ask(SYSTEM, base))
    log(a.name, "1차 제안", pa)
    pb = parse_json(await b.ask(SYSTEM, base))
    log(b.name, "1차 제안", pb)
    ta, tb = clean_trades(pa.get("trades")), clean_trades(pb.get("trades"))
    used = 1

    # 3. 반론과 수정
    while used < rounds and not same_plan(ta, tb):
        used += 1
        ctx = base + "\n\n"
        na = parse_json(await a.ask(SYSTEM, ctx + REBUT_PROMPT.format(
            round=used, other=b.name, mine=json.dumps(pa, ensure_ascii=False),
            theirs=json.dumps(pb, ensure_ascii=False))))
        log(a.name, f"{used}라운드 반론", na)
        nb = parse_json(await b.ask(SYSTEM, ctx + REBUT_PROMPT.format(
            round=used, other=a.name, mine=json.dumps(pb, ensure_ascii=False),
            theirs=json.dumps(pa, ensure_ascii=False))))
        log(b.name, f"{used}라운드 반론", nb)
        pa, pb = na or pa, nb or pb
        ta, tb = clean_trades(pa.get("trades")), clean_trades(pb.get("trades"))

    agreed = same_plan(ta, tb)
    decision = consensus(ta, tb)
    if decision:
        summary = ", ".join(f"{t['symbol']} {'매수' if t['side'] == 'buy' else '매도'} {t['qty']}주" for t in decision)
    elif agreed:
        summary = "두 AI 모두 관망에 합의"
    else:
        summary = "합의된 주문 없음 (관망)"
    return {"rounds": used, "consensus": agreed, "decision": decision,
            "summary": summary, "transcript": transcript}
