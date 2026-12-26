import asyncio
from datetime import datetime, timedelta, timezone
import logging
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import config
from bot.database import db

logger = logging.getLogger(__name__)

# منطقه زمانی رسمی ایران (UTC+3:30 ثابت) بدون وابستگی به بسته خارجی
IRAN_TZ = timezone(timedelta(hours=3, minutes=30))
CARD_5000_SENT_KEY = "card_5000_broadcast_sent_v1"

_broadcast_lock = asyncio.Lock()

CARD_NEWS_BROADCAST_TEXT = (
    "<b>📢 خبر فوری دات‌وان | عبور فروش کارت‌های دات‌وان پی از ۵٬۰۰۰ عدد</b>\n\n"
    "<blockquote>🔥 <b>به‌روزرسانی رسمی ظرفیت طرح ویژه:</b>\n"
    "تا این لحظه <b>بیش از ۵٬۰۰۰ کارت دات‌وان پی (DotOne Pay)</b> به فروش رسیده و "
    "بخش بزرگی از سهمیه <b>۱۰٬۰۰۰ نفر اول</b> تکمیل شده است!</blockquote>\n\n"
    "با استقبال گسترده کاربران، ظرفیت باقی‌مانده برای دریافت <b>بونس ۱۰۰ دلاری رایگان</b> "
    "به‌سرعت در حال اتمام است و پس از رسیدن به ۱۰٬۰۰۰ نفر، این شارژ هدیه برای همیشه متوقف خواهد شد.\n\n"
    "📌 <b>یادآوری مزایای سفارش در ظرفیت فعلی:</b>\n"
    "• <b>۱۰۰ دلار شارژ هدیه رایگان</b> روی کارت (مخصوص ۱۰٬۰۰۰ نفر اول)\n"
    "• شارژ کامل مبلغ پرداختی شما در قالب کوین <b>DOTO</b> و حفظ دلاری ارزش سرمایه\n"
    "• <b>۹٪ سود ویژه</b> در پنل کاربری برای خریدهای بالای ۱۰۰ دلار\n\n"
    "⏳ پیش از بسته شدن ظرفیت، همین الان جایگاه خود را قطعی کنید:"
)


def promo_cta_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💳 ثبت سفارش کارت و قفل بونس ۱۰۰ دلاری",
                    callback_data="promo_open_card",
                )
            ]
        ]
    )


def is_broadcast_busy() -> bool:
    return _broadcast_lock.locked()


async def post_promo_to_channel(bot: Bot) -> bool:
    if not config.required_channel_id:
        return False

    try:
        me = await bot.get_me()
        bot_url = f"https://t.me/{me.username}?start=card" if me.username else None
        kb = (
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="💳 ثبت سفارش کارت و قفل بونس ۱۰۰ دلاری", url=bot_url)]
                ]
            )
            if bot_url
            else None
        )
        await bot.send_message(config.required_channel_id, CARD_NEWS_BROADCAST_TEXT, reply_markup=kb)
        return True
    except Exception as exc:
        logger.error("پست پیام خبری در کانال اصلی (%s) ناموفق بود: %s", config.required_channel_id, exc)
        return False


async def execute_broadcast(
    bot: Bot,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    status_msg: Message | None = None,
    mark_card_news_sent: bool = False,
    also_post_channel: bool = False,
) -> dict:
    async with _broadcast_lock:
        if mark_card_news_sent:
            await db.set_setting(CARD_5000_SENT_KEY, datetime.now(IRAN_TZ).isoformat())

        channel_posted = False
        if also_post_channel:
            channel_posted = await post_promo_to_channel(bot)

        member_ids = await db.get_all_member_ids()
        sent = 0
        blocked = 0
        failed = 0

        for idx, uid in enumerate(member_ids, start=1):
            try:
                await bot.send_message(uid, text, reply_markup=reply_markup)
                sent += 1
            except TelegramRetryAfter as exc:
                await asyncio.sleep(float(exc.retry_after) + 0.5)
                try:
                    await bot.send_message(uid, text, reply_markup=reply_markup)
                    sent += 1
                except Exception:
                    failed += 1
            except TelegramForbiddenError:
                blocked += 1
            except TelegramBadRequest:
                failed += 1
            except Exception as exc:
                logger.warning("خطا در ارسال همگانی به %s: %s", uid, exc)
                failed += 1

            await asyncio.sleep(0.05)

            if status_msg and idx % 50 == 0:
                try:
                    await status_msg.edit_text(
                        f"🚀 ارسال همگانی در حال انجام ({idx:,} / {len(member_ids):,})...\n"
                        f"✅ موفق: {sent:,} | 🚫 بلاک: {blocked:,} | ❌ خطا: {failed:,}"
                    )
                except Exception:
                    pass

        return {
            "total": len(member_ids),
            "sent": sent,
            "blocked": blocked,
            "failed": failed,
            "channel_posted": channel_posted,
        }


async def scheduled_broadcast_loop(bot: Bot) -> None:
    if not config.scheduled_broadcast_enabled:
        logger.info("Scheduled broadcast is disabled in .env.")
        return

    try:
        already_sent = await db.get_setting(CARD_5000_SENT_KEY)
        if already_sent:
            logger.info("Scheduled 5000-card broadcast was already sent at %s.", already_sent)
            return

        now_iran = datetime.now(IRAN_TZ)
        target_iran = now_iran.replace(
            hour=config.scheduled_broadcast_hour,
            minute=config.scheduled_broadcast_minute,
            second=0,
            microsecond=0,
        )

        logger.info(
            "Scheduled 5000-card broadcast armed for %02d:%02d Iran time (now: %s).",
            config.scheduled_broadcast_hour,
            config.scheduled_broadcast_minute,
            now_iran.strftime("%H:%M:%S"),
        )

        # انتظار دقیق تا رسیدن ساعت ۱۸:۰۰ به وقت ایران
        while True:
            if await db.get_setting(CARD_5000_SENT_KEY):
                logger.info("Scheduled broadcast skipped because it was already sent manually.")
                return

            now_iran = datetime.now(IRAN_TZ)
            remaining = (target_iran - now_iran).total_seconds()
            if remaining <= 0:
                break
            await asyncio.sleep(min(remaining, 20.0))

        # مکث کوتاه برای اطمینان از آماده بودن کامل ربات
        await asyncio.sleep(2.0)

        if await db.get_setting(CARD_5000_SENT_KEY):
            return

        logger.info("Triggering scheduled 5000-card broadcast at Iran time %s.", datetime.now(IRAN_TZ).strftime("%H:%M:%S"))
        stats = await execute_broadcast(
            bot=bot,
            text=CARD_NEWS_BROADCAST_TEXT,
            reply_markup=promo_cta_kb(),
            mark_card_news_sent=True,
            also_post_channel=config.scheduled_broadcast_to_channel,
        )

        channel_line = "✅ ارسال شد" if stats["channel_posted"] else "⚪️ غیرفعال / ناموفق"
        report = (
            "⏰ <b>گزارش ارسال خودکار پیام خبری (ساعت ۱۸:۰۰ ایران)</b>\n\n"
            f"• <b>پست در کانال اصلی:</b> {channel_line}\n"
            f"• <b>کل ممبرهای ربات:</b> {stats['total']:,}\n"
            f"• <b>ارسال موفق:</b> {stats['sent']:,}\n"
            f"• <b>بلاک کرده بودند:</b> {stats['blocked']:,}\n"
            f"• <b>خطا:</b> {stats['failed']:,}"
        )
        for admin_id in config.admin_ids:
            try:
                await bot.send_message(admin_id, report)
            except Exception as exc:
                logger.warning("ارسال گزارش زمان‌بندی به ادمین %s ناموفق بود: %s", admin_id, exc)

    except asyncio.CancelledError:
        logger.info("Scheduled broadcast task cancelled cleanly.")
        raise
    except Exception as exc:
        logger.exception("خطای غیرمنتظره در زمان‌بندی پیام همگانی: %s", exc)