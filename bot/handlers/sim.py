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
from bot.keyboards import BTN_SIM, MAIN_MENU_BUTTONS, cancel_kb, main_menu_kb
from bot.services.blockchain import verify_bsc_usdt_transaction
from bot.services.sim_catalog import NORMAL_LABEL, VIP_LABEL, format_sim_number
from bot.states import RegistrationStates, SimStates
from bot.utils import esc, extract_tx_hash, normalize_digits

logger = logging.getLogger(__name__)
router = Router()

NETWORK_DISPLAY = "BSC (BEP20)"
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
            [
                InlineKeyboardButton(
                    text="🔍 جستجوی ۴ رقم آخر دلخواه",
                    callback_data="sim:search",
                )
            ],
        ]
    )


def _build_home_text(counts: dict) -> str:
    return (
        "<b>📱 سیم‌کارت اختصاصی دات‌وان | پیش‌شماره <code>0999-772</code></b>\n\n"
        "<blockquote>سیم‌کارت‌های دات‌وان با پیش‌شماره خاص <b>0999772</b> در دو دسته <b>VIP++</b> و "
        "<b>اعتباری معمولی</b> عرضه می‌شوند. انتخاب شماره، پرداخت ارزی و ثبت مالکیت به‌صورت شفاف و مستقیم انجام می‌شود.</blockquote>\n\n"
        "📌 <b>وضعیت موجودی و شرایط:</b>\n"
        f"• <b>{VIP_LABEL}:</b> {counts['rond']} شماره موجود <i>(۵۰۰ تا ۱۰٬۰۰۰ تتر)</i>\n"
        f"• <b>{NORMAL_LABEL}:</b> {counts['normal']} شماره موجود <i>(۲۰ تا ۲۰۰ تتر)</i>\n"
        f"• <b>شبکه پرداخت:</b> تتر (USDT) روی <code>{NETWORK_DISPLAY}</code>\n"
        "• <b>هماهنگی تحویل:</b> حداکثر طی <b>۷۲ ساعت</b> پس از تایید تراکنش\n\n"
        "دسته مورد نظرتان را انتخاب کنید:"
    )


async def send_sim_home(message: Message) -> None:
    counts = await db.get_sim_available_counts()
    await message.answer(_build_home_text(counts), reply_markup=_sim_home_kb(counts))


def _render_telegram_table(items: list[dict], start_index: int) -> str:
    """جدول استاندارد مونو‌اسپیس تلگرام (۳۲ کاراکتر، هم‌تراز در موبایل و دسکتاپ)."""
    lines = [
        "#  |    NUMBER     |  USDT  |PTS",
        "---+---------------+--------+---",
    ]
    for offset, sim in enumerate(items, start=start_index):
        pretty = format_sim_number(sim["phone_number"])
        price_str = _fmt_price(sim["price_usdt"])
        score = int(sim.get("rond_score") or 50)
        lines.append(f"{offset:02d} | {pretty} | {price_str:>6} |{score:>3}")
    return "\n".join(lines)


def _build_list_view(
    category: str,
    page: int,
    sort_by: str,
    items: list[dict],
    total_items: int,
) -> tuple[str, InlineKeyboardMarkup]:
    total_pages = max(1, math.ceil(total_items / PAGE_SIZE))
    page = max(1, min(page, total_pages))

    is_vip = category == "rond"
    title = "💎 سیم‌کارت‌های VIP++ دات‌وان" if is_vip else "📱 سیم‌کارت‌های اعتباری معمولی دات‌وان"

    if not items:
        text = (
            f"<b>{title}</b>\n\n"
            "<blockquote>در حال حاضر تمام شماره‌های این دسته به فروش رسیده‌اند.</blockquote>"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="🔙 بازگشت به بخش سیم‌کارت", callback_data="sim:home")]]
        )
        return text, kb

    start_idx = (page - 1) * PAGE_SIZE + 1
    table_block = _render_telegram_table(items, start_idx)

    text = (
        f"<b>{title}</b>\n"
        f"<i>صفحه {page} از {total_pages} • موجودی: {total_items} شماره • چیدمان: {SORT_TITLES[sort_by]}</i>\n\n"
        f"<pre>{table_block}</pre>\n"
        "<i>راهنمای جدول: ردیف (#) | شماره | قیمت (USDT) | امتیاز رندی و کیفیت (PTS)</i>\n"
        "برای خرید، شماره مورد نظرتان را از دکمه‌های زیر انتخاب کنید:"
    )

    # چیدمان دکمه‌های انتخاب به‌صورت ۲ ستونه منظم و بدون شلوغی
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

    # ردیف صفحه‌بندی
    nav_row: list[InlineKeyboardButton] = []
    if page > 1:
        nav_row.append(
            InlineKeyboardButton(text="◀️ قبلی", callback_data=f"sim:list:{category}:{page - 1}:{sort_by}")
        )
    nav_row.append(InlineKeyboardButton(text=f"📄 {page} / {total_pages}", callback_data="sim:noop"))
    if page < total_pages:
        nav_row.append(
            InlineKeyboardButton(text="بعدی ▶️", callback_data=f"sim:list:{category}:{page + 1}:{sort_by}")
        )
    rows.append(nav_row)

    # نوار سه‌دکمه‌ای ساده و شفاف مرتب‌سازی (با تیک روی حالت فعال)
    sort_row = [
        InlineKeyboardButton(
            text="✓ رندترین" if sort_by == "rond" else "رندترین",
            callback_data=f"sim:list:{category}:1:rond",
        ),
        InlineKeyboardButton(
            text="✓ ارزان‌ترین" if sort_by == "price_asc" else "ارزان‌ترین",
            callback_data=f"sim:list:{category}:1:price_asc",
        ),
        InlineKeyboardButton(
            text="✓ گران‌ترین" if sort_by == "price_desc" else "گران‌ترین",
            callback_data=f"sim:list:{category}:1:price_desc",
        ),
    ]
    rows.append(sort_row)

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
            "<b>مرحله ۱ از ۵</b>\n"
            "لطفاً <b>نام و نام خانوادگی</b> خود را به صورت کامل وارد کنید:",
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
    if len(parts) != 5:
        await callback.answer("درخواست نامعتبر است.", show_alert=True)
        return

    category = parts[2]
    if category not in ("rond", "normal"):
        await callback.answer("دسته‌بندی نامعتبر است.", show_alert=True)
        return

    try:
        page = max(1, int(parts[3]))
    except ValueError:
        page = 1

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
    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return

    await state.set_state(SimStates.waiting_search)
    await callback.answer()
    if isinstance(callback.message, Message):
        await _safe_edit(
            callback.message,
            "<b>🔍 جستجوی شماره سیم‌کارت دات‌وان</b>\n\n"
            "<blockquote>بخشی از <b>۴ رقم آخر</b> دلخواه خود را بفرستید (مثلاً <code>77</code>، <code>20</code> یا <code>1234</code>) تا شماره‌های موجود مرتبط نمایش داده شوند.</blockquote>",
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
            f"❌ شماره موجودی با الگوی <code>{esc(digits)}</code> در ۴ رقم آخر پیدا نشد.\n"
            "می‌توانید عدد دیگری جستجو کنید یا از لیست کامل شماره‌ها انتخاب نمایید:",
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
            InlineKeyboardButton(
                text=f"{idx:02d}) {pretty}",
                callback_data=f"sim:view:{sim['id']}:{sim['category']}:1:rond",
            )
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
        f"<pre>{table_block}</pre>\n"
        "برای خرید، شماره مورد نظرتان را از دکمه‌های زیر لمس کنید:",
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
        f"• <b>نسخه بدون خط تیره:</b> <code>{esc(sim['phone_number'])}</code>\n"
        f"• <b>دسته‌بندی:</b> {cat_label}\n"
        f"• <b>امتیاز رندی و کیفیت:</b> {score} از ۱۰۰\n"
        f"• <b>قیمت نهایی:</b> <b>{price_str} تتر (USDT)</b>"
        "</blockquote>\n\n"
        f"🌐 <b>شبکه پرداخت:</b> <code>{NETWORK_DISPLAY}</code>\n"
        "📞 <b>تحویل و ثبت سند:</b> ارتباط کارشناسان حداکثر طی <b>۷۲ ساعت</b> پس از تایید پرداخت.\n\n"
        "برای رزرو قطعی و دریافت آدرس کیف پول، دکمه زیر را لمس کنید:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"💳 خرید این شماره ({price_str} USDT)", callback_data=f"sim:buy:{sim_id}")],
            [InlineKeyboardButton(text="🔙 بازگشت به جدول شماره‌ها", callback_data=f"sim:list:{back_cat}:{back_page}:{back_sort}")],
        ]
    )
    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, text, reply_markup=kb)


@router.callback_query(F.data.startswith("sim:buy:"))
async def cb_sim_buy(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return

    wallet = config.wallet_bep20
    if not wallet:
        await callback.answer("آدرس کیف پول BSC (BEP20) هنوز تنظیم نشده است.", show_alert=True)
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

    await state.set_state(SimStates.waiting_tx_hash)
    await state.update_data(sim_id=sim_id)
    await callback.answer()

    pretty = format_sim_number(sim["phone_number"])
    price_str = _fmt_price(sim["price_usdt"])
    cat_label = VIP_LABEL if sim["category"] == "rond" else NORMAL_LABEL

    text = (
        f"<b>🌐 فاکتور پرداخت سیم‌کارت — شبکه {NETWORK_DISPLAY}</b>\n\n"
        "<blockquote>"
        f"• <b>شماره انتخابی:</b> <code>{esc(pretty)}</code> ({cat_label})\n"
        f"• <b>مبلغ دقیق قابل واریز:</b> <code>{price_str}</code> USDT\n"
        f"• <b>شبکه انتقال (الزامی):</b> <code>{NETWORK_DISPLAY}</code>"
        "</blockquote>\n\n"
        "<b>آدرس کیف پول (برای کپی لمس کنید):</b>\n"
        f"<code>{esc(wallet)}</code>\n\n"
        "⚠️ <b>مراحل تکمیل خرید:</b>\n"
        f"۱) کارمزد برداشت صرافی را جداگانه در نظر بگیرید تا دقیقاً <b>{price_str} USDT</b> روی شبکه <b>{NETWORK_DISPLAY}</b> واریز شود.\n"
        "۲) پس از واریز، <b>کد پیگیری تراکنش (TXID / Hash)</b> یا لینک BscScan را همین‌جا ارسال کنید تا سیستم به‌صورت خودکار خرید شما را ثبت کند."
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 انتخاب شماره دیگر", callback_data=f"sim:list:{sim['category']}:1:rond")],
            [InlineKeyboardButton(text="❌ انصراف", callback_data="sim:cancel")],
        ]
    )
    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, text, reply_markup=kb)


@router.callback_query(F.data == "sim:cancel")
async def cb_sim_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("فرآیند خرید سیم‌کارت لغو شد.")
    if isinstance(callback.message, Message):
        await _safe_edit(
            callback.message,
            "فرآیند خرید سیم‌کارت لغو شد. هر زمان مایل بودید می‌توانید مجدداً از منوی پایین اقدام کنید.",
        )


@router.message(SimStates.waiting_tx_hash, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_sim_tx_hash(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.text:
        await message.answer("لطفاً شناسه تراکنش (TXID) را به صورت متن ارسال کنید.")
        return

    data = await state.get_data()
    sim_id = data.get("sim_id")
    if not sim_id:
        await state.clear()
        return

    sim = await db.get_sim_by_id(int(sim_id))
    if not sim or sim["status"] != "available":
        await state.clear()
        await message.answer(
            "⚠️ این شماره لحظاتی پیش توسط کاربر دیگری خریداری شد.\n"
            "در صورت واریز وجه، کد تراکنش شما استفاده نشده است؛ می‌توانید شماره دیگری انتخاب کنید یا با پشتیبانی در ارتباط باشید.",
            reply_markup=main_menu_kb(),
        )
        return

    tx_hash = extract_tx_hash(message.text, "BEP20")
    if not tx_hash:
        await message.answer(
            f"فرمت کد تراکنش (TXID) برای شبکه <b>{NETWORK_DISPLAY}</b> معتبر نیست.\n"
            "لطفاً هش ۶۴ کاراکتری (شروع‌شونده با <code>0x</code>) یا لینک BscScan را ارسال کنید."
        )
        return

    if await db.is_tx_used(tx_hash):
        await message.answer("این تراکنش قبلاً در سیستم ثبت و استفاده شده است.")
        return

    required_price = Decimal(str(sim["price_usdt"]))
    status_msg = await message.answer(f"⏳ در حال استعلام خودکار تراکنش از شبکه {NETWORK_DISPLAY}...")
    result = await verify_bsc_usdt_transaction(tx_hash, min_amount=required_price)

    if not result.ok:
        await _safe_edit(status_msg, f"❌ {esc(result.message)}")
        return

    payment_info = await db.record_verified_sim_payment(
        user_id=message.from_user.id,
        username=message.from_user.username,
        sim_id=int(sim_id),
        tx_hash=tx_hash,
        network=NETWORK_DISPLAY,
        amount_usdt=float(result.amount),
    )

    if not payment_info["ok"]:
        reason = payment_info.get("reason")
        if reason == "already_sold":
            await state.clear()
            await _safe_edit(
                status_msg,
                "⚠️ این شماره لحظاتی پیش توسط کاربر دیگری ثبت شد. کد تراکنش شما مصرف نشده است؛ لطفاً شماره دیگری انتخاب کنید یا به پشتیبانی اطلاع دهید.",
            )
        else:
            await _safe_edit(status_msg, "❌ این تراکنش قبلاً ثبت شده یا اطلاعات احراز هویت یافت نشد.")
        return

    await state.clear()
    user = await db.get_user(message.from_user.id)
    pretty = format_sim_number(sim["phone_number"])
    cat_label = VIP_LABEL if sim["category"] == "rond" else NORMAL_LABEL

    await _safe_edit(
        status_msg,
        "✅ <b>خرید سیم‌کارت دات‌وان شما با موفقیت ثبت و تایید شد!</b>\n\n"
        "<blockquote>"
        f"• <b>شماره خریداری‌شده:</b> <code>{esc(pretty)}</code>\n"
        f"• <b>دسته‌بندی:</b> {cat_label}\n"
        f"• <b>مبلغ تاییدشده:</b> <code>{result.amount:.2f}</code> USDT\n"
        f"• <b>شبکه:</b> {NETWORK_DISPLAY}\n"
        f"• <b>کد تراکنش:</b> <code>{esc(tx_hash)}</code>"
        "</blockquote>\n\n"
        "شماره شما در بخش <b>«👤 حساب کاربری و دارایی»</b> ثبت شد.\n\n"
        "📞 <b>کارشناسان ما طی ۷۲ ساعت آینده جهت هماهنگی نهایی، ثبت مالکیت و تحویل سیم‌کارت با شما ارتباط خواهند گرفت.</b>",
    )

    # ارسال گزارش خرید سیم‌کارت منحصراً به کانال «خریداران» (هرگز با کانال دیتا قاطی نمی‌شود)
    if user:
        username_str = f"@{esc(user['username'])}" if user.get("username") else "ندارد"
        direct_chat_link = f'<a href="tg://user?id={user["user_id"]}">پیام مستقیم به خریدار</a>'

        buyer_log = (
            "📱 <b>خریدار تاییدشده — سیم‌کارت دات‌وان</b>\n"
            f"#خریدار_سیمکارت  #کاربر_{user['user_id']}\n"
            "──────────────\n"
            "<b>📊 جزئیات سیم‌کارت و خلاصه مالی:</b>\n"
            f"• <b>شماره خریداری‌شده:</b> <code>{esc(pretty)}</code>\n"
            f"• <b>دسته‌بندی:</b> {cat_label}\n"
            f"• <b>قیمت مصوب شماره:</b> <code>{_fmt_price(sim['price_usdt'])}</code> USDT\n"
            f"• <b>مبلغ واریزی تاییدشده:</b> <code>{result.amount:.2f}</code> USDT\n"
            f"• <b>مجموع کل خریدهای این شخص:</b> <code>{payment_info['total_spent']:.2f}</code> USDT "
            f"({payment_info['tx_count']} تراکنش)\n"
            "──────────────\n"
            "<b>👤 مشخصات و راه ارتباطی خریدار:</b>\n"
            f"• <b>نام و نام خانوادگی:</b> {esc(user['full_name'])}\n"
            f"• <b>آیدی تلگرام:</b> {username_str} | {direct_chat_link}\n"
            f"• <b>آیدی عددی:</b> <code>{user['user_id']}</code>\n"
            f"• <b>شماره همراه:</b> <code>{esc(user['phone'])}</code>\n"
            f"• <b>کد ملی:</b> <code>{esc(user['national_id'])}</code>\n"
            f"• <b>آدرس منزل:</b> {esc(user['address'])}\n"
            f"• <b>کد پستی:</b> {esc(user['postal_code']) or 'ثبت نشده'}\n"
            "──────────────\n"
            "<b>🔗 جزئیات تراکنش:</b>\n"
            f"• <b>شبکه:</b> {NETWORK_DISPLAY}\n"
            f"• <b>TXID:</b> <code>{esc(tx_hash)}</code>\n"
            f'• <a href="https://bscscan.com/tx/{esc(tx_hash)}">مشاهده در BscScan</a>'
        )

        sent_to_buyers = False
        if config.buyers_channel_id:
            try:
                await bot.send_message(
                    config.buyers_channel_id,
                    buyer_log,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
                sent_to_buyers = True
            except Exception as exc:
                logger.error(
                    "ارسال گزارش خرید سیم‌کارت به کانال خریداران (%s) ناموفق بود: %s",
                    config.buyers_channel_id,
                    exc,
                )

        if not sent_to_buyers:
            for admin_id in config.admin_ids:
                try:
                    await bot.send_message(
                        admin_id,
                        buyer_log,
                        link_preview_options=LinkPreviewOptions(is_disabled=True),
                    )
                except Exception as exc:
                    logger.warning("ارسال گزارش خرید سیم‌کارت به ادمین %s ناموفق بود: %s", admin_id, exc)