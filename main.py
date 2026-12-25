import asyncio
import logging
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import config
from bot.database import db
from bot.handlers import admin, card, products_and_profile, registration, start
from bot.middlewares import ForceJoinMiddleware


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    await db.init()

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
    dp.include_router(products_and_profile.router)

    await bot.delete_webhook(drop_pending_updates=True)
    logging.info(
        "DotOneSell_Bot started | ForceJoin=%s | DataChannel=%s | WalletBEP20=%s | MinUSDT=%s | Bonus=%s%% (min=%s, deduct_base=%s)",
        bool(config.required_channel_id),
        bool(config.data_channel_id),
        bool(config.wallet_bep20),
        config.required_usdt,
        config.bonus_rate_percent,
        config.bonus_min_usdt,
        config.bonus_deduct_base,
    )
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())