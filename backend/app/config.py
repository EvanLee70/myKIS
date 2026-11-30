"""환경변수 설정. 모든 비밀값은 Render 환경변수로만 주입한다."""
import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float | None) -> float | None:
    v = os.getenv(name)
    if v is None or v.strip() == "":
        return default
    return float(v)


@dataclass
class Settings:
    kis_app_key: str = field(default_factory=lambda: os.getenv("KIS_APP_KEY", ""))
    kis_app_secret: str = field(default_factory=lambda: os.getenv("KIS_APP_SECRET", ""))
    kis_account: str = field(default_factory=lambda: os.getenv("KIS_ACCOUNT", ""))
    kis_base_url: str = field(default_factory=lambda: os.getenv(
        "KIS_BASE_URL", "https://openapi.koreainvestment.com:9443"))

    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"))
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-5"))
    ai_web_search: bool = field(default_factory=lambda: _bool("AI_WEB_SEARCH", True))
    debate_max_rounds: int = field(default_factory=lambda: int(os.getenv("DEBATE_MAX_ROUNDS", "3")))

    telegram_bot_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))
    telegram_chat_id: str = field(default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", ""))

    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", ""))
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./mykis.db"))

    live_trading: bool = field(default_factory=lambda: _bool("LIVE_TRADING", False))
    cycle_minutes: int = field(default_factory=lambda: int(os.getenv("CYCLE_MINUTES", "30")))
    markets: list[str] = field(default_factory=lambda: [
        m.strip().upper() for m in os.getenv("MARKETS", "KR,US").split(",") if m.strip()])
    max_drawdown: float = field(default_factory=lambda: _float("MAX_DRAWDOWN", 0.5))
    initial_equity: float | None = field(default_factory=lambda: _float("INITIAL_EQUITY", None))
    run_background: bool = field(default_factory=lambda: _bool("RUN_BACKGROUND", True))

    @property
    def cano(self) -> str:
        return self.kis_account.split("-")[0] if self.kis_account else ""

    @property
    def acnt_prdt_cd(self) -> str:
        parts = self.kis_account.split("-")
        return parts[1] if len(parts) > 1 else "01"

    def missing(self) -> list[str]:
        """필수 환경변수 중 비어있는 항목 이름."""
        need = {
            "KIS_APP_KEY": self.kis_app_key, "KIS_APP_SECRET": self.kis_app_secret,
            "KIS_ACCOUNT": self.kis_account, "ANTHROPIC_API_KEY": self.anthropic_api_key,
            "OPENAI_API_KEY": self.openai_api_key, "TELEGRAM_BOT_TOKEN": self.telegram_bot_token,
            "TELEGRAM_CHAT_ID": self.telegram_chat_id, "SECRET_KEY": self.secret_key,
        }
        return [k for k, v in need.items() if not v]


settings = Settings()
