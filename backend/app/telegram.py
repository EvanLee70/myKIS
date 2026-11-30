"""텔레그램 봇: 알림 전송과 명령 처리 (/status, /stop, /resume, /run, /last, /help)."""
import asyncio
import logging
import httpx
from sqlalchemy import select
from . import db, risk
from .config import settings

log = logging.getLogger("telegram")

HELP = """MYKIS 명령어
/status 자산, 수익률, 보유 종목
/stop 비상정지 (새 주문 중단)
/resume 정지 해제
/run KR 또는 /run US 지금 토론 실행
/last 최근 AI 토론 결과
/help 도움말"""


class Bot:
    def __init__(self, trader=None):
        self.trader = trader
        self.http = httpx.AsyncClient(timeout=40)
        self.base = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
        self.offset = 0

    async def send(self, text: str) -> None:
        if not settings.telegram_bot_token or not settings.telegram_chat_id:
            return
        try:
            await self.http.post(f"{self.base}/sendMessage",
                                 json={"chat_id": settings.telegram_chat_id, "text": text[:4000]})
        except httpx.HTTPError:
            log.warning("텔레그램 전송 실패")

    def send_soon(self, text: str) -> None:
        asyncio.get_event_loop().create_task(self.send(text))

    async def handle(self, text: str) -> str:
        cmd, *args = (text.strip().split() or [""])
        cmd = cmd.split("@")[0].lower()
        if cmd == "/stop":
            risk.halt("텔레그램 비상정지", "텔레그램")
            return "⛔ 비상정지했습니다. 새 주문은 나가지 않습니다. /resume 으로 재개합니다."
        if cmd == "/resume":
            risk.resume("텔레그램")
            return "▶️ 정지를 해제했습니다. 다음 회차부터 매매를 재개합니다."
        if cmd == "/status":
            p = self.trader.last_portfolio if self.trader else None
            if self.trader:
                try:
                    p = await self.trader.snapshot()
                except Exception as e:
                    return f"잔고 조회 실패: {e}"
            if not p:
                return "아직 잔고 정보가 없습니다."
            h = risk.halted()
            lines = [f"총자산 {p['equity_krw']:,.0f}원 (누적 {risk.return_rate(p['equity_krw']):+.2f}%)",
                     f"상태: {'정지 - ' + h['reason'] if h else '운용 중'} / {'실전' if settings.live_trading else '모의'} 모드",
                     f"국내 현금 {p['kr']['cash']:,.0f}원, 미국 현금 {p['us']['cash']:,.2f}달러"]
            for x in p["kr"]["holdings"] + p["us"]["holdings"]:
                lines.append(f"- {x['name'] or x['symbol']} {x['qty']}주 {x['pnl_rate']:+.2f}%")
            return "\n".join(lines)
        if cmd == "/run":
            mk = (args[0].upper() if args else "KR")
            if mk not in ("KR", "US"):
                return "/run KR 또는 /run US 로 입력하세요."
            asyncio.get_event_loop().create_task(self.trader.run_cycle(mk, "텔레그램 요청"))
            return f"{mk} 토론을 시작합니다. 결과는 알림으로 보냅니다."
        if cmd == "/last":
            with db.Session() as s:
                rows = s.scalars(select(db.Debate).order_by(db.Debate.id.desc()).limit(3)).all()
            return "\n".join(f"[{r.market} {r.at:%m-%d %H:%M}] {r.summary}" for r in rows) or "토론 기록이 없습니다."
        return HELP

    async def poll(self) -> None:
        if not settings.telegram_bot_token:
            return
        while True:
            try:
                r = await self.http.get(f"{self.base}/getUpdates", params={"timeout": 30, "offset": self.offset})
                for u in r.json().get("result", []):
                    self.offset = u["update_id"] + 1
                    msg = u.get("message") or {}
                    # 등록된 채팅만 응답 (다른 사람 명령 무시)
                    if str(msg.get("chat", {}).get("id")) != str(settings.telegram_chat_id):
                        continue
                    if msg.get("text", "").startswith("/"):
                        await self.send(await self.handle(msg["text"]))
            except Exception:
                log.exception("텔레그램 수신 오류")
                await asyncio.sleep(5)
