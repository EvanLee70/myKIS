import os
import sys
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///./test_mykis.db"
os.environ["SECRET_KEY"] = "test-secret"
os.environ["TELEGRAM_CHAT_ID"] = "111"
os.environ["RUN_BACKGROUND"] = "false"
os.environ["LIVE_TRADING"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from app import db  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    db.Base.metadata.drop_all(db.engine)
    db.init_db()
    yield
