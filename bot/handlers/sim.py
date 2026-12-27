from decimal import Decimal
import logging
import math
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from bot.config import config
from bot.database import db
from bot.keyboards import BTN_SIM, MAIN_MENU_BUTTONS, cancel_kb
from bot.services.price_feed import format_usd_micro
from bot.services.sim_catalog import NORMAL_LABEL, VIP_LABEL, format_sim_number
from bot.states import RegistrationStates, SimStates
from bot.utils import esc, normalize_digits

logger = logging.getLogger(__name__)
router = Router()

PAGE_SIZE = 10
VALID_SORTS = {"rond", "price_asc", "price_desc"}
SORT_TITLES = {
    "rond": "رندی و کیفیت",
    "price_asc": "ارزان‌ترین",
    "price_desc": "گران‌ترین",
}


def _fmt_price(val: float | Decimal) -> str:
    d = Decimal(str(val))
    if d == d.to_integral_value():
        return f"{int(d):,}"
    return f"{d:,.2f}"


def _price_to_micro(val: float | Decimal) -> int:
    return int((Decimal(str(val)) * Decimal("1000000")).to_integral_value())


async def _safe_edit(message: Message, text: str, reply_markup=None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


def _sim_home_kb(counts: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"💎 سیم‌کارت‌های VIP++ ($500 تا $10,000) • {counts['rond']} عدد",
                    callback_data="sim:list:rond:1:rond",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"📱 سیم‌کارت اعتباری معمولی ($20 تا $200) • {counts['normal']} عدد",
                    callback_data="sim:list:normal:1:price_asc",
                )
            ],
            [InlineKeyboardButton(text="🔍 جستجوی ۴ رقم آخر دلخواه", callback_data="sim:search")],
        ]
    )


def _build_home_text(counts: dict) -> str:
    return (
        "<b>📱 سیم‌کارت اختصاصی دات‌وان | پیش‌شماره <code>0999-772</code></b>\n\n"
        "<blockquote>سیم‌کارت‌های دات‌وان با پیش‌شماره خاص <b>0999772</b> در دو دسته <b>VIP++</b> و "
        "<b>اعتباری معمولی</b> عرضه می‌شوند. پرداخت به‌صورت آنی از موجودی دلاری کیف پول شما انجام می‌شود.</blockquote>\n\n"
        "📌 <b>وضعیت موجودی و شرایط:</b>\n"
        f"• <b>{VIP_LABEL}:</b> {counts['rond']} شماره موجود <i>(۵۰۰ تا ۱۰٬۰۰۰ دلار)</i>\n"
        f"• <b>{NORMAL_LABEL}:</b> {counts['normal']} شماره موجود <i>(۲۰ تا ۲۰۰ دلار)</i>\n"
        "• <b>شارژ کیف پول:</b> USDT (BEP20) یا BNB روی شبکه BSC\n"
        "• <b>هماهنگی تحویل:</b> حداکثر طی <b>۷۲ ساعت</b> پس از ثبت سفارش\n\n"
        "دسته مورد نظرتان را انتخاب کنید:"
    )


async def send_sim_home(message: Message) -> None:
    counts = await db.get_sim_available_counts()
    await message.answer(_build_home_text(counts), reply_markup=_sim_home_kb(counts))


def _render_telegram_table(items: list[dict], start_index: int) -> str:
    lines = [
        "#  |    NUMBER     |  USD   |PTS",
        "---+---------------+--------+---",
    ]
    for offset, sim in enumerate(items, start=start_index):
        pretty = format_sim_number(sim["phone_number"])
        price_str = _fmt_price(sim["price_usdt"])
        score = int(sim.get("rond_score") or 50)
        lines.append(f"{offset:02d} | {pretty} | {price_str:>6} |{score:>3}")
    return "\n".join(lines)


def _build_list_view(category: str, page: int, sort_by: str, items: list[dict], total_items: int) -> tuple[str, InlineKeyboardMarkup]:
    total_pages = max(1, math.ceil(total_items / PAGE_SIZE))
    page = max(1, min(page, total_pages))
    title = "💎 سیم‌کارت‌های VIP++ دات‌وان" if category == "rond" else "📱 سیم‌کارت‌های اعتباری معمولی دات‌وان"

    if not items:
        return (
            f"<b>{title}</b>\n\n<blockquote>در حال حاضر تمام شماره‌های این دسته به فروش رسیده‌اند.</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 بازگشت", callback_data="sim:home")]]),
        )

    start_idx = (page - 1) * PAGE_SIZE + 1
    table_block = _render_telegram_table(items, start_idx)
    text = (
        f"<b>{title}</b>\n"
        f"<i>صفحه {page} از {total_pages} • موجودی: {total_items} شماره • چیدمان: {SORT_TITLES[sort_by]}</i>\n\n"
        f"<pre>{table_block}</pre>\n"
        "<i>راهنمای جدول: ردیف (#) | شماره | قیمت (USD) | امتیاز رندی و کیفیت (PTS)</i>\n"
        "برای خرید، شماره مورد نظرتان را از دکمه‌های زیر انتخاب کنید:"
    )

    rows: list[list[InlineKeyboardButton]] = []
    pair_row: list[InlineKeyboardButton] = []
    for offset, sim in enumerate(items, start=start_idx):
        pretty = format_sim_number(sim["phone_number"])
        pair_row.append(
            InlineKeyboardButton(
                text=f"{offset:02d}) {pretty}",
                callback_data=f"sim:view:{sim['id']}:{category}:{page}:{sort_by}",
            )
        )
        if len(pair_row) == 2:
            rows.append(pair_row)
            pair_row = []
    if pair_row:
        rows.append(pair_row)

    nav_row: list[InlineKeyboardButton] = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="◀️ قبلی", callback_data=f"sim:list:{category}:{page - 1}:{sort_by}"))
    nav_row.append(InlineKeyboardButton(text=f"📄 {page} / {total_pages}", callback_data="sim:noop"))
    if page < total_pages:
        nav_row.append(InlineKeyboardButton(text="بعدی ▶️", callback_data=f"sim:list:{category}:{page + 1}:{sort_by}"))
    rows.append(nav_row)

    rows.append(
        [
            InlineKeyboardButton(text="✓ رندترین" if sort_by == "rond" else "رندترین", callback_data=f"sim:list:{category}:1:rond"),
            InlineKeyboardButton(text="✓ ارزان‌ترین" if sort_by == "price_asc" else "ارزان‌ترین", callback_data=f"sim:list:{category}:1:price_asc"),
            InlineKeyboardButton(text="✓ گران‌ترین" if sort_by == "price_desc" else "گران‌ترین", callback_data=f"sim:list:{category}:1:price_desc"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="🔍 جستجو", callback_data="sim:search"),
            InlineKeyboardButton(text="🔙 بازگشت", callback_data="sim:home"),
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(F.text == BTN_SIM)
async def handle_sim_entry(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await db.get_user(message.from_user.id)
    if not user:
        await state.set_state(RegistrationStates.full_name)
        await state.update_data(kyc_source="sim")
        await message.answer(
            "<b>احراز هویت برای خرید سیم‌کارت دات‌وان</b>\n\n"
            "<blockquote>برای ثبت سند و صدور سیم‌کارت اختصاصی دات‌وان (<code>0999-772</code>)، لازم است فقط یک‌بار اطلاعات هویتی خود را ثبت کنید (کمتر از ۱ دقیقه).</blockquote>\n\n"
            "<b>مرحله ۱ از ۵</b>\nلطفاً <b>نام و نام خانوادگی</b> خود را به صورت کامل وارد کنید:",
            reply_markup=cancel_kb(),
        )
        return
    await send_sim_home(message)


@router.callback_query(F.data == "sim:noop")
async def cb_sim_noop(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data == "sim:home")
async def cb_sim_home(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    counts = await db.get_sim_available_counts()
    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, _build_home_text(counts), reply_markup=_sim_home_kb(counts))


@router.callback_query(F.data.startswith("sim:list:"))
async def cb_sim_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    parts = callback.data.split(":")
    if len(parts) != 5 or parts[2] not in ("rond", "normal"):
        await callback.answer("درخواست نامعتبر است.", show_alert=True)
        return

    category = parts[2]
    page = max(1, int(parts[3])) if parts[3].isdigit() else 1
    sort_by = parts[4] if parts[4] in VALID_SORTS else "rond"
    items, total_items = await db.get_sim_page(category, page, PAGE_SIZE, sort_by)
    total_pages = max(1, math.ceil(total_items / PAGE_SIZE))
    if page > total_pages:
        page = total_pages
        items, total_items = await db.get_sim_page(category, page, PAGE_SIZE, sort_by)

    await callback.answer()
    text, kb = _build_list_view(category, page, sort_by, items, total_items)
    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, text, reply_markup=kb)


@router.callback_query(F.data == "sim:search")
async def cb_sim_search(callback: CallbackQuery, state: FSMContext) -> None:
    if not await db.get_user(callback.from_user.id):
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return
    await state.set_state(SimStates.waiting_search)
    await callback.answer()
    if isinstance(callback.message, Message):
        await _safe_edit(
            callback.message,
            "<b>🔍 جستجوی شماره سیم‌کارت دات‌وان</b>\n\n"
            "<blockquote>بخشی از <b>۴ رقم آخر</b> دلخواه خود را بفرستید (مثلاً <code>77</code>، <code>20</code> یا <code>1234</code>).</blockquote>",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="🔙 بازگشت", callback_data="sim:home")]]
            ),
        )


@router.message(SimStates.waiting_search, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_sim_search(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("لطفاً ۱ تا ۴ رقم دلخواه خود را به صورت عدد ارسال کنید.")
        return

    digits = "".join(ch for ch in normalize_digits(message.text) if ch.isdigit())
    if not digits or len(digits) > 4:
        await message.answer("لطفاً بین ۱ تا ۴ رقم انگلیسی یا فارسی ارسال کنید (مثلاً: <code>772</code> یا <code>00</code>).")
        return

    results = await db.search_available_sims(digits, limit=10)
    await state.clear()
    if not results:
        await message.answer(
            f"❌ شماره موجودی با الگوی <code>{esc(digits)}</code> در ۴ رقم آخر پیدا نشد.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🔍 جستجوی مجدد", callback_data="sim:search")],
                    [InlineKeyboardButton(text="🔙 بازگشت به بخش سیم‌کارت", callback_data="sim:home")],
                ]
            ),
        )
        return

    table_block = _render_telegram_table(results, start_index=1)
    rows: list[list[InlineKeyboardButton]] = []
    pair_row: list[InlineKeyboardButton] = []
    for idx, sim in enumerate(results, start=1):
        pretty = format_sim_number(sim["phone_number"])
        pair_row.append(
            InlineKeyboardButton(text=f"{idx:02d}) {pretty}", callback_data=f"sim:view:{sim['id']}:{sim['category']}:1:rond")
        )
        if len(pair_row) == 2:
            rows.append(pair_row)
            pair_row = []
    if pair_row:
        rows.append(pair_row)
    rows.append(
        [
            InlineKeyboardButton(text="🔍 جستجوی جدید", callback_data="sim:search"),
            InlineKeyboardButton(text="🔙 بازگشت", callback_data="sim:home"),
        ]
    )

    await message.answer(
        f"<b>🔍 نتایج جستجو برای <code>{esc(digits)}</code> ({len(results)} مورد)</b>\n\n"
        f"<pre>{table_block}</pre>\nبرای خرید، شماره مورد نظرتان را انتخاب کنید:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("sim:view:"))
async def cb_sim_view(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    parts = callback.data.split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await callback.answer("شماره نامعتبر است.", show_alert=True)
        return

    sim_id = int(parts[2])
    back_cat = parts[3] if len(parts) > 3 and parts[3] in ("rond", "normal") else "rond"
    back_page = parts[4] if len(parts) > 4 and parts[4].isdigit() else "1"
    back_sort = parts[5] if (len(parts) > 5 and parts[5] in VALID_SORTS) else "rond"

    sim = await db.get_sim_by_id(sim_id)
    if not sim or sim["status"] != "available":
        await callback.answer("این شماره به‌تازگی توسط کاربر دیگری خریداری شده است.", show_alert=True)
        return

    await callback.answer()
    pretty = format_sim_number(sim["phone_number"])
    price_str = _fmt_price(sim["price_usdt"])
    cat_label = VIP_LABEL if sim["category"] == "rond" else NORMAL_LABEL
    score = int(sim.get("rond_score") or 50)

    text = (
        "<b>📱 مشخصات سیم‌کارت دات‌وان</b>\n\n"
        "<blockquote>"
        f"• <b>شماره خط:</b> <code>{esc(pretty)}</code>\n"
        f"• <b>دسته‌بندی:</b> {cat_label}\n"
        f"• <b>امتیاز رندی و کیفیت:</b> {score} از ۱۰۰\n"
        f"• <b>قیمت نهایی:</b> <b>${price_str}</b>"
        "</blockquote>\n\n"
        "📞 <b>تحویل و ثبت سند:</b> ارتباط کارشناسان حداکثر طی <b>۷۲ ساعت</b> پس از خرید.\n"
        "برای خرید آنی از موجودی کیف پول دلاری خود، دکمه زیر را لمس کنید:"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"💳 خرید این شماره (${price_str})", callback_data=f"sim:buy:{sim_id}")],
            [InlineKeyboardButton(text="🔙 بازگشت به جدول شماره‌ها", callback_data=f"sim:list:{back_cat}:{back_page}:{back_sort}")],
        ]
    )
    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, text, reply_markup=kb)


@router.callback_query(F.data.startswith("sim:buy:"))
async def cb_sim_buy(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if not await db.get_user(callback.from_user.id):
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return

    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer("شناسه شماره نامعتبر است.", show_alert=True)
        return

    sim_id = int(parts[2])
    sim = await db.get_sim_by_id(sim_id)
    if not sim or sim["status"] != "available":
        await callback.answer("متاسفانه این شماره لحظاتی پیش فروخته شد.", show_alert=True)
        return

    await callback.answer()
    pretty = format_sim_number(sim["phone_number"])
    price_micro = _price_to_micro(sim["price_usdt"])
    balance_micro = await db.get_user_usd_balance_micro(callback.from_user.id)
    cat_label = VIP_LABEL if sim["category"] == "rond" else NORMAL_LABEL

    if balance_micro < price_micro:
        shortfall = price_micro - balance_micro
        text = (
            "<b>📱 فاکتور خرید سیم‌کارت دات‌وان</b>\n\n"
            "<blockquote>"
            f"• <b>شماره انتخابی:</b> <code>{esc(pretty)}</code> ({cat_label})\n"
            f"• <b>قیمت شماره:</b> <b>${format_usd_micro(price_micro)}</b>\n"
            f"• <b>موجودی فعلی کیف پول:</b> <b>${format_usd_micro(balance_micro)}</b>\n"
            f"• <b>کسری موجودی:</b> <b>${format_usd_micro(shortfall)}</b>"
            "</blockquote>\n\n"
            "ابتدا کیف پول اختصاصی خود را با <b>USDT (BEP20)</b> یا <b>BNB</b> شارژ کنید و سپس خرید را نهایی نمایید:"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💰 شارژ کیف پول (USDT / BNB)", callback_data="dep:open")],
                [InlineKeyboardButton(text="🔙 بازگشت به لیست", callback_data=f"sim:list:{sim['category']}:1:rond")],
            ]
        )
    else:
        text = (
            "<b>📱 تایید نهایی خرید سیم‌کارت دات‌وان</b>\n\n"
            "<blockquote>"
            f"• <b>شماره انتخابی:</b> <code>{esc(pretty)}</code> ({cat_label})\n"
            f"• <b>مبلغ قابل کسر:</b> <b>${format_usd_micro(price_micro)}</b>\n"
            f"• <b>موجودی فعلی شما:</b> <b>${format_usd_micro(balance_micro)}</b>\n"
            f"• <b>موجودی پس از خرید:</b> <b>${format_usd_micro(balance_micro - price_micro)}</b>"
            "</blockquote>\n\n"
            "آیا خرید قطعی این شماره از موجودی حساب شما تایید است؟"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=f"✅ تایید و پرداخت (${format_usd_micro(price_micro)})", callback_data=f"sim:confirm:{sim_id}")],
                [InlineKeyboardButton(text="🔙 بازگشت", callback_data=f"sim:list:{sim['category']}:1:rond")],
            ]
        )

    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, text, reply_markup=kb)


@router.callback_query(F.data.startswith("sim:confirm:"))
async def cb_sim_confirm(callback: CallbackQuery, bot: Bot) -> None:
    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user:
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return

    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer("شناسه نامعتبر است.", show_alert=True)
        return

    sim_id = int(parts[2])
    sim = await db.get_sim_by_id(sim_id)
    if not sim or sim["status"] != "available":
        await callback.answer("متاسفانه این شماره لحظاتی پیش فروخته شد.", show_alert=True)
        return

    price_micro = _price_to_micro(sim["price_usdt"])
    res = await db.purchase_sim_from_balance(
        user_id=user_id,
        username=callback.from_user.username,
        sim_id=sim_id,
        price_usd_micro=price_micro,
    )
    if not res["ok"]:
        reason = res.get("reason")
        if reason == "already_sold":
            await callback.answer("این شماره لحظاتی پیش توسط کاربر دیگری خریداری شد.", show_alert=True)
        else:
            await callback.answer("موجودی کیف پول شما کافی نیست.", show_alert=True)
        return

    await callback.answer("خرید سیم‌کارت با موفقیت ثبت شد!")
    pretty = format_sim_number(sim["phone_number"])
    cat_label = VIP_LABEL if sim["category"] == "rond" else NORMAL_LABEL

    if isinstance(callback.message, Message):
        await _safe_edit(
            callback.message,
            "✅ <b>خرید سیم‌کارت دات‌وان شما با موفقیت ثبت و تایید شد!</b>\n\n"
            "<blockquote>"
            f"• <b>کد سفارش:</b> <code>{esc(res['order_ref'])}</code>\n"
            f"• <b>شماره خریداری‌شده:</b> <code>{esc(pretty)}</code>\n"
            f"• <b>دسته‌بندی:</b> {cat_label}\n"
            f"• <b>مبلغ پرداخت‌شده:</b> <code>${format_usd_micro(price_micro)}</code>\n"
            f"• <b>باقیمانده کیف پول:</b> <code>${format_usd_micro(res['new_balance_micro'])}</code>"
            "</blockquote>\n\n"
            "شماره شما در بخش <b>«👤 حساب کاربری و دارایی»</b> ثبت شد.\n\n"
            "📞 <b>کارشناسان ما طی ۷۲ ساعت آینده جهت هماهنگی نهایی، ثبت مالکیت و تحویل سیم‌کارت با شما ارتباط خواهند گرفت.</b>",
        )

    username_str = f"@{esc(callback.from_user.username)}" if callback.from_user.username else "ندارد"
    direct_chat_link = f'<a href="tg://user?id={user_id}">پیام مستقیم به خریدار</a>'
    buyer_log = (
        "📱 <b>خریدار تاییدشده — سیم‌کارت دات‌وان</b>\n"
        f"#خریدار_سیمکارت  #کاربر_{user_id}\n"
        "──────────────\n"
        "<b>📊 جزئیات سیم‌کارت و خلاصه مالی:</b>\n"
        f"• <b>کد سفارش:</b> <code>{esc(res['order_ref'])}</code>\n"
        f"• <b>شماره خریداری‌شده:</b> <code>{esc(pretty)}</code> ({cat_label})\n"
        f"• <b>مبلغ پرداخت‌شده:</b> <code>${format_usd_micro(price_micro)}</code>\n"
        f"• <b>مجموع کل خریدهای این شخص:</b> <code>${res['total_spent']:.2f}</code> ({res['tx_count']} سفارش)\n"
        "──────────────\n"
        "<b>👤 مشخصات و راه ارتباطی خریدار:</b>\n"
        f"• <b>نام و نام خانوادگی:</b> {esc(user['full_name'])}\n"
        f"• <b>آیدی تلگرام:</b> {username_str} | {direct_chat_link}\n"
        f"• <b>آیدی عددی:</b> <code>{user_id}</code>\n"
        f"• <b>شماره همراه:</b> <code>{esc(user['phone'])}</code>\n"
        f"• <b>کد ملی:</b> <code>{esc(user['national_id'])}</code>\n"
        f"• <b>آدرس منزل:</b> {esc(user['address'])}\n"
        f"• <b>کد پستی:</b> {esc(user['postal_code']) or 'ثبت نشده'}"
    )

    sent = False
    if config.buyers_channel_id:
        try:
            await bot.send_message(
                config.buyers_channel_id,
                buyer_log,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
            sent = True
        except Exception as exc:
            logger.error("ارسال گزارش خرید سیم‌کارت به کانال خریداران ناموفق بود: %s", exc)

    if not sent:
        for admin_id in config.admin_ids:
            try:
                await bot.send_message(admin_id, buyer_log, link_preview_options=LinkPreviewOptions(is_disabled=True))
            except Exception:
                pass