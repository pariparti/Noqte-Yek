from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Message

from bot.config import config
from bot.database import db
from bot.services.broadcast import (
    CARD_5000_SENT_KEY,
    CARD_NEWS_BROADCAST_TEXT,
    execute_broadcast,
    is_broadcast_busy,
    promo_cta_kb,
)
from bot.services.nodereal import NodeRealClient
from bot.services.price_feed import BnbPriceOracle, format_usd_micro, format_wei
from bot.services.sweeper import SweepManager
from bot.utils import esc

router = Router()

_pending_custom_broadcasts: dict[int, str] = {}
_nodereal_client: NodeRealClient | None = None
_price_oracle: BnbPriceOracle | None = None
_sweep_manager: SweepManager | None = None


def setup_admin_services(rpc: NodeRealClient, oracle: BnbPriceOracle, sweeper: SweepManager) -> None:
    global _nodereal_client, _price_oracle, _sweep_manager
    _nodereal_client = rpc
    _price_oracle = oracle
    _sweep_manager = sweeper


def _admin_panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🏦 ولت مادر و شبکه", callback_data="adm:master"),
                InlineKeyboardButton(text="📥 آخرین واریزی‌ها", callback_data="adm:deposits"),
            ],
            [
                InlineKeyboardButton(text="🧹 وضعیت تجمیع (Sweeps)", callback_data="adm:sweeps"),
                InlineKeyboardButton(text="🔁 تلاش مجدد ناموفق‌ها", callback_data="adm:retry_sweeps"),
            ],
            [InlineKeyboardButton(text="💳 مدیریت موجودی کاربر", callback_data="adm:bal_help")],
            [InlineKeyboardButton(text="🔄 بروزرسانی آمار", callback_data="adm:home")],
        ]
    )


def _broadcast_confirm_kb(mode: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 تایید و ارسال به همه ممبرها", callback_data=f"bc:send:{mode}")],
            [InlineKeyboardButton(text="❌ انصراف", callback_data="bc:cancel")],
        ]
    )


async def _build_admin_home_text() -> str:
    stats = await db.get_stats()
    promo = await db.get_promo_status()
    sim_counts = await db.get_sim_available_counts()
    sweeps = await db.get_sweeps_summary()
    sent_ts = await db.get_setting(CARD_5000_SENT_KEY)

    if sent_ts:
        schedule_status = "✅ ارسال شده"
    elif config.scheduled_broadcast_enabled:
        schedule_status = f"⏳ صف ساعت {config.scheduled_broadcast_hour:02d}:{config.scheduled_broadcast_minute:02d} ایران"
    else:
        schedule_status = "⚪️ غیرفعال"

    return (
        f"<b>📊 پنل مدیریت جامع DotOne ({esc(config.bsc_network)})</b>\n\n"
        f"• <b>کل ممبرها:</b> {stats['total_members']:,} | <b>احراز‌شده:</b> {stats['total_users']:,}\n"
        f"• <b>ولت‌های اختصاصی صادرشده:</b> {stats['total_wallets']:,}\n"
        f"• <b>تعداد واریزهای تاییدشده:</b> {stats['deposit_count']:,} "
        f"(<b>${format_usd_micro(stats['deposit_usd_micro'])}</b>)\n"
        f"• <b>صف تجمیع:</b> ⏳ {sweeps['pending'] + sweeps['in_progress']} | ✅ {sweeps['completed']} | ❌ {sweeps['failed']}\n"
        "──────────────\n"
        f"• <b>کارت‌ها:</b> {stats['paid_cards']:,} | <b>ظرفیت هدیه:</b> {promo['claimed']:,}/{promo['total']:,}\n"
        f"• <b>سیم‌کارت:</b> فروخته‌شده {stats['sold_sims']:,} | موجودی {sim_counts['rond']} VIP++ / {sim_counts['normal']} معمولی\n"
        f"• <b>پیام خبری ۵٬۰۰۰ کارت:</b> {schedule_status}\n\n"
        "<i>دستورات ارسال همگانی:</i> <code>/broadcast_card</code> | <code>/broadcast متن</code>"
    )


@router.message(Command("admin"))
async def cmd_admin_stats(message: Message) -> None:
    if message.from_user.id not in config.admin_ids:
        return
    await message.answer(await _build_admin_home_text(), reply_markup=_admin_panel_kb())


@router.callback_query(F.data == "adm:home")
async def cb_adm_home(callback: CallbackQuery) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return
    await callback.answer("بروزرسانی شد")
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(await _build_admin_home_text(), reply_markup=_admin_panel_kb())
        except TelegramBadRequest:
            pass


@router.callback_query(F.data == "adm:master")
async def cb_adm_master(callback: CallbackQuery) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return
    if not _nodereal_client or not _price_oracle:
        await callback.answer("سرویس NodeReal متصل نیست.", show_alert=True)
        return

    await callback.answer("در حال استعلام از NodeReal...")
    try:
        blk = await _nodereal_client.get_block_number()
        bnb_wei = await _nodereal_client.get_balance(config.master_wallet_address)
        usdt_wei = await _nodereal_client.get_erc20_balance(config.usdt_contract, config.master_wallet_address)
        bnb_price_micro, src = await _price_oracle.get_bnb_usd_micro(force_refresh=True)

        text = (
            "<b>🏦 وضعیت ولت مادر و اتصال NodeReal</b>\n\n"
            f"• <b>شبکه فعال:</b> <code>{esc(config.bsc_network)}</code>\n"
            f"• <b>آخرین بلاک BSC:</b> <code>{blk:,}</code>\n"
            f"• <b>نرخ لحظه‌ای BNB:</b> <b>${format_usd_micro(bnb_price_micro)}</b> <i>({esc(src)})</i>\n"
            "──────────────\n"
            f"• <b>آدرس ولت مادر:</b> <code>{esc(config.master_wallet_address)}</code>\n"
            f"• <b>موجودی USDT ولت مادر:</b> <b>{format_wei(usdt_wei, 18, 2)} USDT</b>\n"
            f"• <b>موجودی BNB (گس):</b> <b>{format_wei(bnb_wei, 18, 5)} BNB</b>"
        )
    except Exception as exc:
        text = f"❌ <b>خطا در ارتباط با NodeReal:</b>\n<code>{esc(str(exc)[:300])}</code>"

    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(text, reply_markup=_admin_panel_kb())
        except TelegramBadRequest:
            pass


@router.callback_query(F.data == "adm:deposits")
async def cb_adm_deposits(callback: CallbackQuery) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return
    await callback.answer()
    rows = await db.get_recent_deposits(limit=10)
    if not rows:
        text = "<b>📥 آخرین واریزی‌ها</b>\n\nهنوز هیچ واریزی ثبت نشده است."
    else:
        lines = ["<b>📥 ۱۰ واریز تاییدشده اخیر:</b>\n"]
        for d in rows:
            ts = datetime.fromtimestamp(int(d["tx_timestamp"]), tz=timezone.utc).strftime("%m-%d %H:%M")
            tx_url = f"{config.explorer_tx_base}{d['txid']}"
            lines.append(
                f"• <code>{d['user_id']}</code> | <b>{format_wei(int(d['amount']), 18, 4)} {esc(d['token'])}</b> "
                f"(<b>${format_usd_micro(int(d['amount_usd_micro']))}</b>) | {ts} | "
                f'<a href="{tx_url}">TX</a>'
            )
        text = "\n".join(lines)

    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(
                text,
                reply_markup=_admin_panel_kb(),
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        except TelegramBadRequest:
            pass


@router.callback_query(F.data == "adm:sweeps")
async def cb_adm_sweeps(callback: CallbackQuery) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return
    await callback.answer()
    s = await db.get_sweeps_summary()
    lines = [
        "<b>🧹 وضعیت صف تجمیع به ولت مادر (Sweeps)</b>\n",
        f"• <b>در صف / در حال اجرا:</b> {s['pending'] + s['in_progress']}",
        f"• <b>تکمیل‌شده:</b> {s['completed']}",
        f"• <b>ناموفق:</b> {s['failed']}\n",
    ]
    if s["recent"]:
        lines.append("<b>موارد باز یا ناموفق اخیر:</b>")
        for item in s["recent"]:
            err = f" — <i>{esc(item['last_error'][:60])}</i>" if item.get("last_error") else ""
            lines.append(
                f"• #{item['id']} | کاربر <code>{item['user_id']}</code> | مرحله: <code>{item['current_step']}</code> "
                f"| وضعیت: <b>{item['status']}</b> ({item['retries']} تلاش){err}"
            )
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text("\n".join(lines), reply_markup=_admin_panel_kb())
        except TelegramBadRequest:
            pass


@router.callback_query(F.data == "adm:retry_sweeps")
async def cb_adm_retry_sweeps(callback: CallbackQuery) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return
    count = await db.retry_failed_sweeps()
    if _sweep_manager:
        await _sweep_manager.trigger()
    await callback.answer(f"{count} تجمیع ناموفق دوباره در صف قرار گرفت و کارگر تجمیع فعال شد.", show_alert=True)


@router.message(Command("broadcast_card"))
async def cmd_broadcast_card(message: Message) -> None:
    if message.from_user.id not in config.admin_ids:
        return
    member_ids = await db.get_all_member_ids()
    await message.answer("<b>👁 پیش‌نمایش پیام همگانی خبری (عبور از ۵٬۰۰۰ کارت):</b>")
    await message.answer(CARD_NEWS_BROADCAST_TEXT, reply_markup=promo_cta_kb())
    await message.answer(
        f"تعداد گیرندگان ثبت‌شده در ربات: <b>{len(member_ids):,} نفر</b>\nآیا این پیام ارسال شود؟",
        reply_markup=_broadcast_confirm_kb("card"),
    )


@router.message(Command("broadcast"))
async def cmd_broadcast_custom(message: Message) -> None:
    if message.from_user.id not in config.admin_ids:
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("مثال: <code>/broadcast پیام دلخواه شما</code>")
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
        f"تعداد گیرندگان ثبت‌شده: <b>{len(member_ids):,} نفر</b>\nآیا ارسال شود؟",
        reply_markup=_broadcast_confirm_kb("custom"),
    )


@router.callback_query(F.data == "bc:cancel")
async def cb_broadcast_cancel(callback: CallbackQuery) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return
    _pending_custom_broadcasts.pop(callback.from_user.id, None)
    await callback.answer("لغو شد.")
    if isinstance(callback.message, Message):
        await callback.message.edit_text("❌ ارسال همگانی لغو شد.")


@router.callback_query(F.data.startswith("bc:send:"))
async def cb_broadcast_send(callback: CallbackQuery, bot: Bot) -> None:
    if callback.from_user.id not in config.admin_ids:
        await callback.answer()
        return
    if is_broadcast_busy():
        await callback.answer("یک ارسال همگانی در حال اجراست.", show_alert=True)
        return

    mode = callback.data.split(":", 2)[2]
    if mode == "card":
        text, reply_markup, mark_sent, also_channel = (
            CARD_NEWS_BROADCAST_TEXT,
            promo_cta_kb(),
            True,
            config.scheduled_broadcast_to_channel,
        )
    elif mode == "custom":
        text = _pending_custom_broadcasts.pop(callback.from_user.id, "")
        reply_markup, mark_sent, also_channel = None, False, False
        if not text:
            await callback.answer("متن پیش‌نویس منقضی شده است.", show_alert=True)
            return
    else:
        await callback.answer("حالت نامعتبر است.", show_alert=True)
        return

    await callback.answer("ارسال همگانی آغاز شد!")
    status_msg = None
    if isinstance(callback.message, Message):
        try:
            status_msg = await callback.message.edit_text("🚀 در حال ارسال همگانی...")
        except Exception:
            pass

    stats = await execute_broadcast(
        bot=bot,
        text=text,
        reply_markup=reply_markup,
        status_msg=status_msg,
        mark_card_news_sent=mark_sent,
        also_post_channel=also_channel,
    )
    report = (
        "✅ <b>ارسال همگانی به پایان رسید</b>\n\n"
        f"• <b>کل گیرندگان:</b> {stats['total']:,}\n"
        f"• <b>ارسال موفق:</b> {stats['sent']:,}\n"
        f"• <b>بلاک کرده بودند:</b> {stats['blocked']:,}\n"
        f"• <b>ناموفق:</b> {stats['failed']:,}"
    )
    if status_msg:
        try:
            await status_msg.edit_text(report)
            return
        except Exception:
            pass
    await bot.send_message(callback.from_user.id, report)


def _is_admin_user(user_id: int | None) -> bool:
    return bool(user_id and user_id in config.admin_ids)


def _parse_usd_to_micro(raw: str) -> int | None:
    try:
        val = Decimal(raw.strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if not val.is_finite():
        return None
    return int((val * Decimal("1000000")).quantize(Decimal("1")))


@router.callback_query(F.data == "adm:bal_help")
async def cb_adm_bal_help(callback: CallbackQuery) -> None:
    if not _is_admin_user(callback.from_user.id if callback.from_user else None):
        await callback.answer("دسترسی غیرمجاز", show_alert=True)
        return
    text = (
        "💳 <b>مدیریت موجودی دلاری کاربران (بی‌صدا)</b>\n\n"
        "برای مشاهده یا تغییر موجودی، یکی از دستورهای زیر را بفرستید "
        "(آیدی عددی یا <code>@username</code> هر دو پشتیبانی می‌شود):\n\n"
        "1️⃣ <b>مشاهده موجودی فعلی:</b>\n"
        "<code>/bal 9272080490</code>\n\n"
        "2️⃣ <b>افزایش یا کاهش موجودی:</b>\n"
        "<code>/addbal 9272080490 25</code>\n"
        "<code>/addbal 9272080490 -10</code>\n\n"
        "3️⃣ <b>تنظیم دقیق موجودی روی یک عدد:</b>\n"
        "<code>/setbal 9272080490 100</code>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔙 بازگشت به پنل ادمین", callback_data="adm:home")]]
    )
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.message(Command("bal"))
async def cmd_admin_get_balance(message: Message) -> None:
    if not _is_admin_user(message.from_user.id if message.from_user else None):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("فرمت صحیح: <code>/bal آیدی_یا_یوزرنیم</code>", parse_mode="HTML")
        return
    user = await db.admin_find_user(parts[1])
    if not user:
        await message.answer("❌ کاربری با این آیدی یا یوزرنیم در دیتابیس یافت نشد.")
        return
    uname = f"@{esc(user['username'])}" if user.get("username") else "—"
    bal_str = format_usd_micro(int(user["usd_balance_micro"] or 0))
    await message.answer(
        f"👤 <b>{esc(user['full_name'])}</b> ({uname})\n"
        f"🆔 <code>{user['user_id']}</code>\n"
        f"💰 موجودی فعلی: <b>${bal_str}</b>",
        parse_mode="HTML",
    )


@router.message(Command("addbal"))
async def cmd_admin_add_balance(message: Message) -> None:
    if not _is_admin_user(message.from_user.id if message.from_user else None):
        return
    parts = (message.text or "").split()
    if len(parts) < 3:
        await message.answer("فرمت صحیح: <code>/addbal آیدی_یا_یوزرنیم مبلغ_دلار</code>", parse_mode="HTML")
        return
    delta_micro = _parse_usd_to_micro(parts[2])
    if delta_micro is None:
        await message.answer("❌ مبلغ نامعتبر است. مثال: <code>25</code> یا <code>-5.5</code>", parse_mode="HTML")
        return
    user = await db.admin_find_user(parts[1])
    if not user:
        await message.answer("❌ کاربری با این آیدی یا یوزرنیم در دیتابیس یافت نشد.")
        return
    res = await db.admin_adjust_usd_balance(user["user_id"], delta_micro)
    if not res:
        await message.answer("❌ خطا در بروزرسانی موجودی.")
        return
    old_m, new_m = res
    uname = f"@{esc(user['username'])}" if user.get("username") else "—"
    await message.answer(
        f"✅ <b>موجودی بروزرسانی شد (بی‌صدا)</b>\n"
        f"👤 {esc(user['full_name'])} ({uname}) | <code>{user['user_id']}</code>\n"
        f"📉 قبلی: <code>${format_usd_micro(old_m)}</code>\n"
        f"📈 جدید: <b>${format_usd_micro(new_m)}</b>",
        parse_mode="HTML",
    )


@router.message(Command("setbal"))
async def cmd_admin_set_balance(message: Message) -> None:
    if not _is_admin_user(message.from_user.id if message.from_user else None):
        return
    parts = (message.text or "").split()
    if len(parts) < 3:
        await message.answer("فرمت صحیح: <code>/setbal آیدی_یا_یوزرنیم مبلغ_جدید</code>", parse_mode="HTML")
        return
    new_micro = _parse_usd_to_micro(parts[2])
    if new_micro is None or new_micro < 0:
        await message.answer("❌ مبلغ جدید باید عدد غیرمنفی باشد. مثال: <code>100</code>", parse_mode="HTML")
        return
    user = await db.admin_find_user(parts[1])
    if not user:
        await message.answer("❌ کاربری با این آیدی یا یوزرنیم در دیتابیس یافت نشد.")
        return
    res = await db.admin_set_usd_balance(user["user_id"], new_micro)
    if not res:
        await message.answer("❌ خطا در بروزرسانی موجودی.")
        return
    old_m, final_m = res
    uname = f"@{esc(user['username'])}" if user.get("username") else "—"
    await message.answer(
        f"✅ <b>موجودی تنظیم شد (بی‌صدا)</b>\n"
        f"👤 {esc(user['full_name'])} ({uname}) | <code>{user['user_id']}</code>\n"
        f"📉 قبلی: <code>${format_usd_micro(old_m)}</code>\n"
        f"🎯 جدید: <b>${format_usd_micro(final_m)}</b>",
        parse_mode="HTML",
    )
