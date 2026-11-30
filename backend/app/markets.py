"""장 운영 시간 판단. 국내(KST)와 미국 정규장(뉴욕 시간, 서머타임 자동 반영)."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")


def is_open(market: str, at: datetime) -> bool:
    if market == "KR":
        t = at.astimezone(KST)
        return t.weekday() < 5 and time(9, 0) <= t.time() < time(15, 20)
    if market == "US":
        t = at.astimezone(NY)
        return t.weekday() < 5 and time(9, 30) <= t.time() < time(15, 50)
    return False
