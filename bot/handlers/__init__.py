from aiogram import Router

from bot.handlers import admin, booking, common, fallback, manual, schedule_admin, works


def build_router() -> Router:
    """Порядок важен: команды и меню — первыми, fallback — строго последним."""
    root = Router(name="root")
    root.include_routers(common.router, admin.router, schedule_admin.router, manual.router,
                         booking.router, works.router, fallback.router)
    return root
