from datetime import datetime, timezone
import io
import logging
import qrcode
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

try:
    from aiogram.types import CopyTextButton
except ImportError:
    CopyTextButton = None

from bot.config import config
from bot.database import db
from bot.keyboards import BTN_DEPOSIT
from bot.services.deposit_processor import DepositProcessor
from bot.services.nodereal import NodeRealClient
from bot.services.price_feed import format_usd_micro, format_wei
from bot.utils import esc

logger = logging.getLogger(__name__)
router = Router()

_deposit_processor: DepositProcessor | None = None
_nodereal_client: NodeRealClient | None = None


def setup_deposit_handler(processor: DepositProcessor, rpc: NodeRealClient) -> None:
    global _deposit_processor, _nodereal_client
    _deposit_processor = processor
    _nodereal_client = rpc


def _make_qr_png(address: str) -> bytes:
    qr = qrcode.QRCode(version=2, box_size=8, border=2)
    qr.add_data(address)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _deposit_kb(address: str) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if CopyTextButton is not None:
        rows.append([InlineKeyboardButton(text="📋 کپی آدرس ولت", copy_text=CopyTextButton(text=address))])
    else:
        rows.append([InlineKeyboardButton(text="📋 دریافت آدرس برای کپی", callback_data="dep:copy")])

    rows.append([InlineKeyboardButton(text="🔄 بررسی و ثبت پرداخت (Process Payment)", callback_data="dep:process")])
    rows.append([InlineKeyboardButton(text="📜 تاریخچه واریزی‌ها", callback_data="dep:history")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit_msg_smart(message: Message, text: str, reply_markup=None) -> None:
    try:
        if message.photo:
            await message.edit_caption(caption=text, reply_markup=reply_markup)
        else:
            await message.edit_text(
                text,
                reply_markup=reply_markup,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


def _build_deposit_caption(address: str, balance_micro: int, status_note: str = "") -> str:
    net_tag = "BSC Mainnet" if not config.is_testnet else "BSC Testnet"
    note_block = f"\n\n{status_note}" if status_note else ""
    return (
        f"<b>💰 کیف پول اختصاصی شارژ حساب ({net_tag})</b>\n"
        f"💵 <b>موجودی دلاری شما:</b> <b>${format_usd_micro(balance_micro)}</b>\n\n"
        "<b>آدرس اختصاصی شما (لمس برای کپی):</b>\n"
        f"<code>{esc(address)}</code>\n\n"
        "⚠️ <b>فقط USDT (BEP20) یا BNB روی شبکه BSC ارسال کنید.</b>\n"
        "<i>Only send USDT (BEP20) or BNB on BSC.</i>\n"
        "• واریز BNB به نرخ لحظه‌ای معادل دلاری ثبت می‌شود.\n"
        "• پس از واریز دکمه <b>«بررسی و ثبت پرداخت»</b> را بزنید."
        f"{note_block}"
    )


async def send_deposit_screen(message: Message, user_id: int) -> None:
    if not _nodereal_client:
        await message.answer("سیستم واریز هنوز راه‌اندازی نشده است.")
        return

    try:
        latest_block = await _nodereal_client.get_block_number()
    except Exception:
        latest_block = 0

    wallet = await db.get_or_create_wallet(
        user_id=user_id,
        hd_seed=config.hd_seed,
        initial_block=max(0, latest_block - 5),
    )
    balance_micro = await db.get_user_usd_balance_micro(user_id)
    caption = _build_deposit_caption(wallet["address"], balance_micro)
    qr_bytes = _make_qr_png(wallet["address"])

    await message.answer_photo(
        photo=BufferedInputFile(qr_bytes, filename="bsc_deposit_qr.png"),
        caption=caption,
        reply_markup=_deposit_kb(wallet["address"]),
    )


@router.message(F.text == BTN_DEPOSIT)
async def handle_deposit_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await send_deposit_screen(message, message.from_user.id)


@router.callback_query(F.data == "dep:open")
async def cb_open_deposit_from_product(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    if isinstance(callback.message, Message):
        await send_deposit_screen(callback.message, callback.from_user.id)


@router.callback_query(F.data == "dep:copy")
async def cb_copy_fallback(callback: CallbackQuery) -> None:
    wallet = await db.get_wallet(callback.from_user.id)
    await callback.answer()
    if wallet and isinstance(callback.message, Message):
        await callback.message.answer(f"<code>{esc(wallet['address'])}</code>")


@router.callback_query(F.data == "dep:process")
async def cb_process_payment(callback: CallbackQuery, bot: Bot) -> None:
    if not _deposit_processor:
        await callback.answer("سرویس پردازش پرداخت در دسترس نیست.", show_alert=True)
        return

    user_id = callback.from_user.id
    wallet = await db.get_wallet(user_id)
    if not wallet:
        await callback.answer("ابتدا صفحه واریز را باز کنید.", show_alert=True)
        return

    await callback.answer("در حال بررسی شبکه BSC...")
    balance_micro = await db.get_user_usd_balance_micro(user_id)

    if isinstance(callback.message, Message):
        await _edit_msg_smart(
            callback.message,
            _build_deposit_caption(
                wallet["address"],
                balance_micro,
                status_note="⏳ <b>وضعیت: در حال بررسی تراکنش‌های جدید روی شبکه BSC...</b>",
            ),
            reply_markup=_deposit_kb(wallet["address"]),
        )

    result = await _deposit_processor.process_user_deposits(user_id)
    new_balance_micro = await db.get_user_usd_balance_micro(user_id)

    if result.state == "credited":
        lines = ["✅ <b>وضعیت: واریز تایید و به حساب شما اضافه شد!</b>"]
        for item in result.credited[:3]:
            lines.append(
                f"• +{format_wei(item.amount_wei, 18, 4)} {item.token} "
                f"(<b>${format_usd_micro(item.amount_usd_micro)}</b>)"
            )
        if len(result.credited) > 3:
            lines.append(f"• و {len(result.credited) - 3} واریز تاییدشده دیگر")
        if result.pending:
            lines.append(f"⏳ {len(result.pending)} تراکنش دیگر در انتظار تاییدیه است.")
        lines.append("حالا می‌توانید خرید کارت یا سیم‌کارت خود را نهایی کنید.")
        status_note = "\n".join(lines)

        if config.buyers_channel_id:
            username_str = f"@{esc(callback.from_user.username)}" if callback.from_user.username else "ندارد"
            dm_link = f'<a href="tg://user?id={user_id}">پیام مستقیم</a>'
            dep_lines = "\n".join(
                f"• <code>{format_wei(i.amount_wei, 18, 4)} {i.token}</code> → <b>${format_usd_micro(i.amount_usd_micro)}</b> | "
                f'<a href="{config.explorer_tx_base}{esc(i.txid)}">TX</a>'
                for i in result.credited
            )
            log_text = (
                "💵 <b>شارژ کیف پول اختصاصی (تاییدشده)</b>\n"
                f"#واریز_کیف_پول  #کاربر_{user_id}\n"
                "──────────────\n"
                f"• <b>کاربر:</b> {username_str} | {dm_link} (<code>{user_id}</code>)\n"
                f"• <b>ولت اختصاصی:</b> <code>{esc(wallet['address'])}</code>\n"
                f"{dep_lines}\n"
                f"• <b>موجودی دلاری فعلی کاربر:</b> <b>${format_usd_micro(new_balance_micro)}</b>"
            )
            try:
                await bot.send_message(
                    config.buyers_channel_id,
                    log_text,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            except Exception as exc:
                logger.error("ارسال گزارش واریز به کانال خریداران ناموفق بود: %s", exc)

    elif result.state == "waiting_confirmations":
        p_lines = ["⏳ <b>وضعیت: در انتظار تاییدیه شبکه</b>"]
        for p in result.pending[:2]:
            p_lines.append(f"• {p.token}: {p.confirmations} از {p.required} تاییدیه")
        p_lines.append("۳۰ تا ۶۰ ثانیه دیگر مجدداً بررسی کنید.")
        status_note = "\n".join(p_lines)

    elif result.state == "not_found":
        status_note = "ℹ️ <b>وضعیت: واریز جدیدی یافت نشد.</b>\nاگر به‌تازگی واریز کرده‌اید، ۳۰ ثانیه صبر کرده و دوباره بزنید."

    elif result.state in {"rate_limited", "busy"}:
        status_note = f"⏱ <b>{esc(result.message)}</b>"

    else:
        status_note = f"❌ <b>خطا:</b> {esc(result.message[:140])}"

    if isinstance(callback.message, Message):
        await _edit_msg_smart(
            callback.message,
            _build_deposit_caption(wallet["address"], new_balance_micro, status_note=status_note),
            reply_markup=_deposit_kb(wallet["address"]),
        )


@router.callback_query(F.data == "dep:history")
async def cb_deposit_history(callback: CallbackQuery) -> None:
    await callback.answer()
    deposits = await db.get_user_deposits(callback.from_user.id, limit=10)
    if not deposits:
        if isinstance(callback.message, Message):
            await callback.message.answer("📜 هنوز هیچ واریز تاییدشده‌ای برای حساب شما ثبت نشده است.")
        return

    lines = ["<b>📜 تاریخچه ۱۰ واریز اخیر شما:</b>\n"]
    for dep in deposits:
        ts_str = datetime.fromtimestamp(int(dep["tx_timestamp"]), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        amt_str = format_wei(int(dep["amount"]), 18, 4)
        usd_str = format_usd_micro(int(dep["amount_usd_micro"]))
        short_tx = dep["txid"][:10] + "..." + dep["txid"][-6:]
        tx_url = f"{config.explorer_tx_base}{dep['txid']}"
        status_fa = "✅ شارژ شده" if dep["status"] == "credited" else esc(dep["status"])
        lines.append(
            f"• <b>{amt_str} {esc(dep['token'])}</b> (≈ <b>${usd_str}</b>) — {status_fa}\n"
            f'  🕒 {ts_str} | 🔗 <a href="{tx_url}"><code>{esc(short_tx)}</code></a>'
        )

    if isinstance(callback.message, Message):
        await callback.message.answer(
            "\n".join(lines),
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )