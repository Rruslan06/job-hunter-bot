import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.bot import router, scan_and_notify
from app.config import settings
from app.database import init_db
from app.llm_client import GigaChatAnalyzer


logging.basicConfig(level=logging.INFO)


async def main() -> None:
    await init_db()

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.include_router(router)

    analyzer = GigaChatAnalyzer()

    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        scan_and_notify,
        trigger="interval",
        minutes=settings.check_interval_minutes,
        kwargs={"bot": bot, "analyzer": analyzer, "notify_empty": False},
    )
    scheduler.start()

    print("🚀 Бот запущен и ждёт команды /start в Telegram...")
    try:
        await dp.start_polling(bot, analyzer=analyzer)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())