from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from bot.config import config
from bot.database import db

router = Router()


@router.message(Command("admin"))
async def cmd_admin_stats(message: Message) -> None:
    if message.from_user.id not in config.admin_ids:
        return

    stats = await db.get_stats()
    promo = await db.get_promo_status()
    await message.answer(
        "<b>📊 پنل آمار سریع DotOne</b>\n\n"
        f"• <b>کاربران احراز هویت‌شده:</b> {stats['total_users']}\n"
        f"• <b>خریداران تاییدشده کارت:</b> {stats['paid_cards']}\n"
        f"• <b>ظرفیت پرشده طرح هدیه:</b> {promo['claimed']:,} از {promo['total']:,} "
        f"(باقی‌مانده: {promo['remaining']:,})\n"
        "──────────────\n"
        f"• <b>مجموع واریزی تاییدشده:</b> {stats['total_usdt']:.2f} USDT\n"
        f"• <b>مجموع سود ۹٪ ثبت‌شده:</b> {stats['total_bonus']:.2f} USDT"
    )