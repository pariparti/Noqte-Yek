import asyncio
from contextlib import suppress
import logging
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import config
from bot.database import db
from bot.handlers import admin, card, products_and_profile, registration, sim, start
from bot.middlewares import ForceJoinMiddleware
from bot.services.broadcast import scheduled_broadcast_loop


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    await db.init()

    if (
        config.data_channel_id
        and config.buyers_channel_id
        and config.data_channel_id == config.buyers_channel_id
    ):
        logging.warning(
            "هشدار: DATA_CHANNEL_ID و BUYERS_CHANNEL_ID یکسان تنظیم شده‌اند! لطفاً آیدی کانال خریداران را جدا کنید."
        )

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    force_join = ForceJoinMiddleware()
    dp.message.outer_middleware(force_join)
    dp.callback_query.outer_middleware(force_join)

    dp.include_router(admin.router)
    dp.include_router(start.router)
    dp.include_router(registration.router)
    dp.include_router(card.router)
    dp.include_router(sim.router)
    dp.include_router(products_and_profile.router)

    await bot.delete_webhook(drop_pending_updates=True)
    promo = await db.get_promo_status()
    sim_counts = await db.get_sim_available_counts()
    logging.info(
        "DotOneSell_Bot started | ForceJoin=%s | DataChannel=%s | BuyersChannel=%s | WalletBEP20=%s | Promo=%s/%s | SIMs=VIP++:%s,Normal:%s | AutoBroadcast=%s(%02d:%02d IR)",
        bool(config.required_channel_id),
        bool(config.data_channel_id),
        bool(config.buyers_channel_id),
        bool(config.wallet_bep20),
        promo["claimed"],
        promo["total"],
        sim_counts["rond"],
        sim_counts["normal"],
        config.scheduled_broadcast_enabled,
        config.scheduled_broadcast_hour,
        config.scheduled_broadcast_minute,
    )

    scheduler_task = asyncio.create_task(scheduled_broadcast_loop(bot))
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler_task
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())