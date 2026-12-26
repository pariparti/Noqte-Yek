from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import config
from bot.database import db
from bot.services.broadcast import (
    CARD_5000_SENT_KEY,
    CARD_NEWS_BROADCAST_TEXT,
    execute_broadcast,
    is_broadcast_busy,
    promo_cta_kb,
)
from bot.utils import esc

router = Router()

_pending_custom_broadcasts: dict[int, str] = {}


def _broadcast_confirm_kb(mode: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 تایید و ارسال به همه ممبرها", callback_data=f"bc:send:{mode}")],
            [InlineKeyboardButton(text="❌ انصراف", callback_data="bc:cancel")],
        ]
    )


@router.message(Command("admin"))
async def cmd_admin_stats(message: Message) -> None:
    if message.from_user.id not in config.admin_ids:
        return

    stats = await db.get_stats()
    promo = await db.get_promo_status()
    sim_counts = await db.get_sim_available_counts()
    sent_ts = await db.get_setting(CARD_5000_SENT_KEY)

    if sent_ts:
        schedule_status = "✅ ارسال شده"
    elif config.scheduled_broadcast_enabled:
        schedule_status = f"⏳ صف ارسال خودکار رأس ساعت {config.scheduled_broadcast_hour:02d}:{config.scheduled_broadcast_minute:02d} ایران"
    else:
        schedule_status = "⚪️ غیرفعال"

    await message.answer(
        "<b>📊 پنل آمار و مدیریت DotOne</b>\n\n"
        f"• <b>کل ممبرهای ربات (قابل ارسال همگانی):</b> {stats['total_members']:,}\n"
        f"• <b>کاربران احراز هویت‌شده:</b> {stats['total_users']:,}\n"
        f"• <b>خریداران کارت دات‌وان پی:</b> {stats['paid_cards']:,}\n"
        f"• <b>ظرفیت طرح هدیه:</b> {promo['claimed']:,} از {promo['total']:,} (باقی‌مانده: {promo['remaining']:,})\n"
        "──────────────\n"
        f"• <b>سیم‌کارت‌های فروخته‌شده:</b> {stats['sold_sims']:,}\n"
        f"• <b>موجودی سیم‌کارت:</b> {sim_counts['rond']} VIP++ | {sim_counts['normal']} اعتباری معمولی\n"
        "──────────────\n"
        f"• <b>مجموع واریزی تاییدشده:</b> {stats['total_usdt']:.2f} USDT\n"
        f"• <b>مجموع سود ۹٪ ثبت‌شده:</b> {stats['total_bonus']:.2f} USDT\n"
        f"• <b>پیام خبری ۵٬۰۰۰ کارت:</b> {schedule_status}\n\n"
        "<b>دستورات ارسال همگانی:</b>\n"
        "• <code>/broadcast_card</code> — پیش‌نمایش و ارسال دستی خبر عبور از ۵٬۰۰۰ کارت\n"
        "• <code>/broadcast متن دلخواه</code> — ارسال پیام همگانی سفارشی"
    )


@router.message(Command("broadcast_card"))
async def cmd_broadcast_card(message: Message) -> None:
    if message.from_user.id not in config.admin_ids:
        return

    member_ids = await db.get_all_member_ids()
    await message.answer("<b>👁 پیش‌نمایش پیام همگانی خبری (عبور از ۵٬۰۰۰ کارت):</b>")
    await message.answer(CARD_NEWS_BROADCAST_TEXT, reply_markup=promo_cta_kb())
    await message.answer(
        f"تعداد گیرندگان ثبت‌شده در ربات: <b>{len(member_ids):,} نفر</b>\n"
        "آیا این پیام همین الان برای همه ارسال شود؟",
        reply_markup=_broadcast_confirm_kb("card"),
    )


@router.message(Command("broadcast"))
async def cmd_broadcast_custom(message: Message) -> None:
    if message.from_user.id not in config.admin_ids:
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "برای ارسال پیام دلخواه، متن را بعد از دستور بنویسید:\n"
            "<code>/broadcast سلام، ظرفیت طرح ویژه رو به اتمام است!</code>"
        )
        return

    custom_text = parts[1].strip()
    _pending_custom_broadcasts[message.from_user.id] = custom_text
    member_ids = await db.get_all_member_ids()

    try:
        await message.answer("<b>👁 پیش‌نمایش پیام همگانی سفارشی:</b>")
        await message.answer(custom_text)
    except TelegramBadRequest:
        safe_text = esc(custom_text)
        _pending_custom_broadcasts[message.from_user.id] = safe_text
        await message.answer(safe_text)

    await message.answer(
        f"تعداد گیرندگان ثبت‌شده در ربات: <b>{len(member_ids):,} نفر</b>\n"
        "آیا این پیام برای همه ارسال شود؟",
        reply_markup=_broadcast_confirm_kb("custom"),
    )


@router.callback_query(F.data == "bc:cancel")
async def cb_broadcast_cancel(callback: CallbackQuery) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return

    _pending_custom_broadcasts.pop(callback.from_user.id, None)
    await callback.answer("ارسال همگانی لغو شد.")
    if isinstance(callback.message, Message):
        await callback.message.edit_text("❌ ارسال همگانی لغو شد.")


@router.callback_query(F.data.startswith("bc:send:"))
async def cb_broadcast_send(callback: CallbackQuery, bot: Bot) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return

    if is_broadcast_busy():
        await callback.answer("یک ارسال همگانی در حال اجراست؛ لطفاً صبر کنید.", show_alert=True)
        return

    mode = callback.data.split(":", 2)[2]
    if mode == "card":
        text = CARD_NEWS_BROADCAST_TEXT
        reply_markup = promo_cta_kb()
        mark_sent = True
        also_channel = config.scheduled_broadcast_to_channel
    elif mode == "custom":
        text = _pending_custom_broadcasts.pop(callback.from_user.id, "")
        reply_markup = None
        mark_sent = False
        also_channel = False
        if not text:
            await callback.answer("متن پیش‌نویس منقضی شده است؛ مجدداً دستور /broadcast را بزنید.", show_alert=True)
            return
    else:
        await callback.answer("حالت نامعتبر است.", show_alert=True)
        return

    await callback.answer("ارسال همگانی آغاز شد!")
    status_msg: Message | None = None
    if isinstance(callback.message, Message):
        try:
            status_msg = await callback.message.edit_text("🚀 در حال ارسال همگانی...")
        except Exception:
            status_msg = None

    stats = await execute_broadcast(
        bot=bot,
        text=text,
        reply_markup=reply_markup,
        status_msg=status_msg,
        mark_card_news_sent=mark_sent,
        also_post_channel=also_channel,
    )

    channel_line = f"\n• <b>پست در کانال اصلی:</b> {'✅ انجام شد' if stats['channel_posted'] else '⚪️ ارسال نشد'}" if also_channel else ""
    report = (
        "✅ <b>ارسال همگانی به پایان رسید</b>\n\n"
        f"• <b>کل گیرندگان:</b> {stats['total']:,}\n"
        f"• <b>ارسال موفق:</b> {stats['sent']:,}\n"
        f"• <b>ربات را بلاک کرده بودند:</b> {stats['blocked']:,}\n"
        f"• <b>ناموفق / خطا:</b> {stats['failed']:,}"
        f"{channel_line}"
    )
    if status_msg:
        try:
            await status_msg.edit_text(report)
            return
        except Exception:
            pass
    await bot.send_message(callback.from_user.id, report)