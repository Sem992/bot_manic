from aiogram import Router

from bot.handlers import admin, booking, common, fallback, works


def build_router() -> Router:
    """Порядок важен: команды и меню — первыми, fallback — строго последним."""
    root = Router(name="root")
    root.include_routers(common.router, admin.router, booking.router, works.router, fallback.router)
    return root
