"""텔레그램 인증 로그인.

대시보드에서 '코드 받기'를 누르면 등록된 텔레그램 채팅(TELEGRAM_CHAT_ID)으로 6자리 코드를 보낸다.
코드를 입력하면 서명된 접속 토큰(7일)을 발급한다. 등록된 텔레그램 계정 주인만 로그인할 수 있다.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
from .config import settings

CODE_TTL = 300
MAX_TRIES = 5
TOKEN_TTL = 7 * 24 * 3600
_pending: dict = {}


def _key() -> bytes:
    return hashlib.sha256(("mykis:" + settings.secret_key).encode()).digest()


def new_code() -> str:
    code = f"{secrets.randbelow(1_000_000):06d}"
    _pending.clear()
    _pending.update({"hash": hashlib.sha256(code.encode()).hexdigest(), "exp": time.time() + CODE_TTL, "tries": 0})
    return code


def verify_code(code: str) -> str | None:
    if not _pending or time.time() > _pending["exp"] or _pending["tries"] >= MAX_TRIES:
        _pending.clear()
        return None
    _pending["tries"] += 1
    if not hmac.compare_digest(hashlib.sha256(code.strip().encode()).hexdigest(), _pending["hash"]):
        return None
    _pending.clear()
    return make_token()


def make_token(now: float | None = None) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({
        "sub": settings.telegram_chat_id, "exp": (time.time() if now is None else now) + TOKEN_TTL}).encode()).decode()
    sig = hmac.new(_key(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def check_token(token: str | None) -> bool:
    if not token or "." not in token or not settings.secret_key:
        return False
    payload, sig = token.rsplit(".", 1)
    good = hmac.new(_key(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
    except ValueError:
        return False
    return data.get("exp", 0) > time.time() and data.get("sub") == settings.telegram_chat_id
