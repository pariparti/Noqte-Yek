import asyncio
from contextlib import suppress
import logging
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import config, validate_deposit_config
from bot.database import db
from bot.handlers import admin, card, deposit, products_and_profile, registration, sim, start
from bot.middlewares import ForceJoinMiddleware
from bot.services.broadcast import scheduled_broadcast_loop
from bot.services.deposit_processor import DepositProcessor
from bot.services.nodereal import DepositScanner, NodeRealClient
from bot.services.price_feed import BnbPriceOracle
from bot.services.sweeper import SweepManager


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    validate_deposit_config(config)
    await db.init()

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    async def notify_admins(text: str) -> None:
        for admin_id in config.admin_ids:
            try:
                await bot.send_message(admin_id, text)
            except Exception as exc:
                logging.warning("ارسال هشدار به ادمین %s ناموفق بود: %s", admin_id, exc)

    nodereal = NodeRealClient(api_key=config.nodereal_api_key, network=config.bsc_network)
    scanner = DepositScanner(nodereal, usdt_contract=config.usdt_contract, is_testnet=config.is_testnet)
    price_oracle = BnbPriceOracle(nodereal)
    sweeper = SweepManager(
        cfg=config,
        database=db,
        rpc=nodereal,
        price_oracle=price_oracle,
        notify_admins=notify_admins,
    )
    deposit_processor = DepositProcessor(
        cfg=config,
        database=db,
        rpc=nodereal,
        scanner=scanner,
        price_oracle=price_oracle,
        on_sweep_queued=sweeper.trigger,
    )

    deposit.setup_deposit_handler(deposit_processor, nodereal)
    admin.setup_admin_services(nodereal, price_oracle, sweeper)

    dp = Dispatcher(storage=MemoryStorage())
    force_join = ForceJoinMiddleware()
    dp.message.outer_middleware(force_join)
    dp.callback_query.outer_middleware(force_join)

    dp.include_router(admin.router)
    dp.include_router(start.router)
    dp.include_router(registration.router)
    dp.include_router(deposit.router)
    dp.include_router(card.router)
    dp.include_router(sim.router)
    dp.include_router(products_and_profile.router)

    await bot.delete_webhook(drop_pending_updates=True)
    logging.info(
        "DotOneSell_Bot started | Network=%s | Master=%s | MinConfirmations=%s",
        config.bsc_network,
        config.master_wallet_address,
        config.min_confirmations,
    )

    scheduler_task = asyncio.create_task(scheduled_broadcast_loop(bot))
    sweeper_task = asyncio.create_task(sweeper.run_forever())
    try:
        await dp.start_polling(bot)
    finally:
        for task in (scheduler_task, sweeper_task):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await nodereal.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())