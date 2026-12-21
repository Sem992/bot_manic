import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402
from aiogram import Bot  # noqa: E402

from bot.config import Settings  # noqa: E402
from bot.db import Database  # noqa: E402
from bot.main import build_dispatcher  # noqa: E402
from helpers import ADMIN, TZ, FakeSession, Harness, fresh_routers  # noqa: E402


@pytest.fixture
async def h(tmp_path):
    fresh_routers()
    settings = Settings(bot_token="1:x", admin_id=ADMIN, db_path=str(tmp_path / "t.db"), tz=TZ)
    db = Database(settings.db_path)
    await db.connect()
    session = FakeSession()
    bot = Bot("1:x", session=session)
    yield Harness(build_dispatcher(settings, db), bot, session, db)
    await db.close()
