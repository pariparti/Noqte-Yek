from decimal import Decimal, ROUND_HALF_UP
import logging
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Message

from bot.config import config
from bot.database import db
from bot.keyboards import BTN_CARD, cancel_kb, card_intro_kb
from bot.services.price_feed import format_usd_micro
from bot.states import RegistrationStates
from bot.utils import esc

logger = logging.getLogger(__name__)
router = Router()


def build_card_description(promo: dict, user: dict | None = None) -> str:
    total_str = f"{promo['total']:,}"
    remaining_str = f"{promo['remaining']:,}"
    next_rank_str = f"{promo['next_rank']:,}"

    if user and user.get("card_status") == "paid":
        rank = user.get("promo_rank")
        if rank and rank <= promo["total"]:
            promo_status_block = (
                "🏆 <b>وضعیت جایگاه شما:</b>\n"
                f"تبریک! شما به‌عنوان <b>نفر {rank:,} از {total_str} نفر اول</b> ثبت شده‌اید "
                "و <b>بونس ۱۰۰ دلاری</b> به حساب کارت شما تعلق گرفته است."
            )
        else:
            promo_status_block = (
                "🏆 <b>وضعیت کارت شما:</b>\n"
                "سفارش کارت دات‌وان پی شما ثبت شده است؛ می‌توانید در صورت تمایل حساب خود را مجدداً شارژ کنید."
            )
    elif promo["is_open"]:
        promo_status_block = (
            f"🔥 <b>جایگاه شما در طرح هدیه ۱۰۰ دلاری: نفر {next_rank_str} از {total_str}</b>\n"
            f"⏳ ظرفیت باقی‌مانده تا پایان بونس: <b>تنها {remaining_str} کارت</b>\n"
            f"اگر همین الان سفارش خود را تکمیل کنید، جایگاه شما به‌عنوان <b>نفر {next_rank_str}</b> قفل می‌شود "
            "و <b>۱۰۰ دلار شارژ هدیه رایگان</b> بدون قرعه‌کشی در کارتتان می‌نشیند؛ "
            "پس از تکمیل ظرفیت ۱۰٬۰۰۰ نفر، این هدیه برای همیشه غیرفعال خواهد شد."
        )
    else:
        promo_status_block = (
            "ℹ️ ظرفیت طرح بونس ۱۰۰ دلاری ۱۰٬۰۰۰ نفر اول تکمیل شده است؛ "
            "همچنان می‌توانید کارت دات‌وان پی خود را با سود ۹٪ خریدهای بالای ۱۰۰ دلار تهیه کنید."
        )

    return (
        "<b>💳 دات‌وان پی؛ دارایی دیجیتال، خرید ریالی</b>\n\n"
        "آنچه کارت‌های <b>دات‌وان پی (DotOne Pay)</b> را متمایز می‌کند، فعالیت بر بستر بلاک‌چین اختصاصی دات‌وان "
        "و امکان دریافت، نگهداری و استیکینگ رمزارزهای پشتیبانی‌شده است.\n\n"
        "🔹 <b>پشتوانه چندارزی کارت:</b> طلا، تتر (USDT)، دوتو (DOTO)، بیت‌کوین، اتریوم و تمامی رمزارزهای "
        "پشتیبانی‌شده بر بستر شبکه بلاک‌چین دات‌وان، پشتوانه اعتبار کارت شما خواهند بود.\n\n"
        "🔹 <b>تبدیل خودکار هنگام خرید:</b> شما به ریال خرید یا برداشت می‌کنید و تنها به میزان مصرفتان، "
        "دارایی دیجیتال شما به‌صورت خودکار به ریال تبدیل می‌شود و باقی دارایی شما به‌صورت دلاری نگهداری می‌شود.\n\n"
        "🎁 <b>۵٪ پاداش خرید:</b> با هر خرید، معادل ۵ درصد مبلغ خرید به‌صورت کوین دوتو (DOTO) به کارت شما بازمی‌گردد.\n"
        "<i>«کوین DOTO نگهداری کنید، ریالی خرید کنید و دوتو پاداش بگیرید.»</i>\n\n"
        "🛡 <b>حفظ ارزش دلاری سرمایه:</b> ارزش پول شما به دلار حفظ می‌شود و هلدینگ دات‌وان تضمین می‌کند "
        "تا عید قیمت دوتو به ۱ دلار برسد و دیگر پایین‌تر از این عدد نیاید.\n\n"
        "──────────────\n"
        f"{promo_status_block}\n"
        "──────────────\n"
        "📌 <b>شرایط دریافت و شارژ کارت:</b>\n"
        f"• حداقل مبلغ صدور کارت <b>${config.required_usdt}</b> است (شارژ کیف پول با USDT یا BNB روی شبکه BSC) "
        "و می‌توانید مبالغ بالاتری نیز واریز کنید.\n"
        "• تمام مبلغ پرداختی شما بلافاصله در قالب کوین دوتو (DOTO) در کارت شما شارژ می‌شود.\n"
        f"• <b>سود ویژه {config.bonus_rate_percent}٪ برای خریدهای بالای {config.required_usdt} دلار:</b> "
        "با خرید بالاتر از مبلغ پایه، پنل کاربری شما ۹ درصد سود دریافت می‌کند "
        "<i>(برای مثال با ۱٬۰۰۰ دلار خرید، ۹۰ دلار سود می‌کنید)</i>."
    )


def calculate_bonus_micro(amount_usd_micro: int) -> tuple[int, int]:
    """محاسبه دقیق صحیح (مبلغ مشمول سود، سود ۹ درصد) به میکرو‌دلار بدون float."""
    if amount_usd_micro < config.bonus_min_usdt_micro:
        return 0, 0
    eligible_micro = (
        amount_usd_micro - config.required_usdt_micro
        if config.bonus_deduct_base
        else amount_usd_micro
    )
    if eligible_micro <= 0:
        return 0, 0
    bonus_micro = int(
        (Decimal(eligible_micro) * config.bonus_rate_percent / Decimal("100")).to_integral_value(
            rounding=ROUND_HALF_UP
        )
    )
    return eligible_micro, bonus_micro


async def _safe_edit(message: Message, text: str, reply_markup=None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


async def _open_card_flow(message: Message, state: FSMContext, user_id: int) -> None:
    await state.clear()
    user = await db.get_user(user_id)
    promo = await db.get_promo_status()

    if not user:
        await state.set_state(RegistrationStates.full_name)
        await state.update_data(kyc_source="card")
        promo_nudge = ""
        if promo["is_open"]:
            promo_nudge = (
                f"🔥 <b>نفر {promo['next_rank']:,} از {promo['total']:,} نفر اول:</b> "
                "با تکمیل احراز هویت و ثبت سفارش، جایگاه شما برای دریافت <b>بونس ۱۰۰ دلاری رایگان</b> ثبت می‌شود "
                f"<i>(ظرفیت باقی‌مانده: {promo['remaining']:,} کارت)</i>.\n\n"
            )
        await message.answer(
            "<b>احراز هویت برای دریافت کارت دات‌وان پی</b>\n\n"
            f"{promo_nudge}"
            "برای ثبت سفارش کارت، ابتدا باید یک‌بار اطلاعات احراز هویت خود را تکمیل کنید (کمتر از ۱ دقیقه).\n\n"
            "<b>مرحله ۱ از ۵</b>\n"
            "لطفاً <b>نام و نام خانوادگی</b> خود را به صورت کامل وارد کنید:",
            reply_markup=cancel_kb(),
        )
        return

    await message.answer(
        build_card_description(promo, user=user),
        reply_markup=card_intro_kb(already_paid=user["card_status"] == "paid"),
    )


@router.message(F.text == BTN_CARD)
async def show_card_info(message: Message, state: FSMContext) -> None:
    await _open_card_flow(message, state, message.from_user.id)


@router.callback_query(F.data == "promo_open_card")
async def cb_promo_open_card(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _open_card_flow(callback.message, state, callback.from_user.id)


@router.callback_query(F.data == "card_back")
async def cb_card_back(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    user = await db.get_user(callback.from_user.id)
    promo = await db.get_promo_status()
    if isinstance(callback.message, Message) and user:
        await _safe_edit(
            callback.message,
            build_card_description(promo, user=user),
            reply_markup=card_intro_kb(already_paid=user["card_status"] == "paid"),
        )


@router.callback_query(F.data == "card_order")
async def cb_card_order(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return

    await callback.answer()
    balance_micro = await db.get_user_usd_balance_micro(callback.from_user.id)
    min_micro = config.required_usdt_micro
    promo = await db.get_promo_status()

    rank_notice = ""
    if user["card_status"] != "paid" and promo["is_open"]:
        rank_notice = (
            f"🔥 <b>جایگاه آماده ثبت برای شما: نفر {promo['next_rank']:,} از {promo['total']:,}</b>\n"
            f"با تکمیل پرداخت از موجودی، این جایگاه و <b>بونس ۱۰۰ دلاری</b> به نام شما قطعی می‌شود.\n\n"
        )

    if balance_micro < min_micro:
        shortfall = min_micro - balance_micro
        text = (
            "<b>💳 پرداخت سفارش کارت دات‌وان پی</b>\n\n"
            f"{rank_notice}"
            f"• <b>حداقل مبلغ مورد نیاز:</b> <b>${format_usd_micro(min_micro)}</b>\n"
            f"• <b>موجودی فعلی کیف پول شما:</b> <b>${format_usd_micro(balance_micro)}</b>\n"
            f"• <b>کسری موجودی:</b> <b>${format_usd_micro(shortfall)}</b>\n\n"
            "برای شارژ سریع و خودکار کیف پول خود با <b>USDT (BEP20)</b> یا <b>BNB</b> (با آدرس اختصاصی و بدون نیاز به ارسال TXID)، "
            "دکمه زیر را لمس کنید:"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💰 شارژ کیف پول (USDT / BNB)", callback_data="dep:open")],
                [InlineKeyboardButton(text="🔙 بازگشت به توضیحات کارت", callback_data="card_back")],
            ]
        )
    else:
        eligible_all, bonus_all = calculate_bonus_micro(balance_micro)
        bonus_preview = (
            f"\n🎁 <b>سود ۹٪ با خرید کل موجودی:</b> <b>+${format_usd_micro(bonus_all)}</b> "
            f"<i>(محاسبه‌شده روی ${format_usd_micro(eligible_all)})</i>"
            if bonus_all > 0
            else ""
        )
        text = (
            "<b>💳 تایید نهایی سفارش کارت دات‌وان پی</b>\n\n"
            f"{rank_notice}"
            f"• <b>موجودی آماده خرید شما:</b> <b>${format_usd_micro(balance_micro)}</b>"
            f"{bonus_preview}\n\n"
            "مبلغ مورد نظر برای شارژ کارت دات‌وان پی را انتخاب کنید:"
        )
        rows = [
            [
                InlineKeyboardButton(
                    text=f"✅ پرداخت با کل موجودی (${format_usd_micro(balance_micro)})",
                    callback_data="card_pay:all",
                )
            ]
        ]
        if balance_micro > min_micro:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"💵 پرداخت فقط مبلغ پایه (${format_usd_micro(min_micro)})",
                        callback_data="card_pay:base",
                    )
                ]
            )
        rows.append([InlineKeyboardButton(text="💰 افزایش موجودی بیشتر", callback_data="dep:open")])
        rows.append([InlineKeyboardButton(text="🔙 بازگشت", callback_data="card_back")])
        kb = InlineKeyboardMarkup(inline_keyboard=rows)

    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, text, reply_markup=kb)


@router.callback_query(F.data.in_({"card_pay:all", "card_pay:base"}))
async def cb_card_pay_from_balance(callback: CallbackQuery, bot: Bot) -> None:
    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user:
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return

    balance_micro = await db.get_user_usd_balance_micro(user_id)
    min_micro = config.required_usdt_micro
    spend_micro = min_micro if callback.data == "card_pay:base" else balance_micro

    if spend_micro < min_micro or balance_micro < spend_micro:
        await callback.answer("موجودی کیف پول شما کافی نیست؛ لطفاً ابتدا کیف پول را شارژ کنید.", show_alert=True)
        return

    eligible_micro, bonus_micro = calculate_bonus_micro(spend_micro)
    res = await db.purchase_card_from_balance(
        user_id=user_id,
        username=callback.from_user.username,
        spend_usd_micro=spend_micro,
        bonus_usd_micro=bonus_micro,
    )
    if not res["ok"]:
        await callback.answer("موجودی کافی نبود یا خطایی رخ داد. دوباره بررسی کنید.", show_alert=True)
        return

    await callback.answer("سفارش کارت با موفقیت ثبت شد!")
    promo_rank = res["promo_rank"]

    promo_confirm_line = ""
    if promo_rank <= config.promo_total_slots:
        promo_confirm_line = (
            f"🏆 <b>تبریک! جایگاه شما به‌عنوان نفر {promo_rank:,} از {config.promo_total_slots:,} نفر اول تثبیت شد</b> "
            "و هدیه <b>۱۰۰ دلاری (بونس ویژه)</b> به حساب کارت شما تعلق گرفت.\n"
        )

    bonus_line = ""
    if bonus_micro > 0:
        bonus_line = (
            f"🎁 <b>سود ۹٪ ثبت‌شده در پنل:</b> <b>${format_usd_micro(bonus_micro)}</b> "
            f"<i>(محاسبه‌شده روی ${format_usd_micro(eligible_micro)})</i>\n"
        )

    if isinstance(callback.message, Message):
        await _safe_edit(
            callback.message,
            "✅ <b>سفارش کارت دات‌وان پی شما با موفقیت تایید و ثبت شد!</b>\n\n"
            f"• <b>کد سفارش:</b> <code>{esc(res['order_ref'])}</code>\n"
            f"• <b>مبلغ پرداخت‌شده:</b> <code>${format_usd_micro(spend_micro)}</code>\n"
            f"• <b>باقیمانده کیف پول دلاری:</b> <code>${format_usd_micro(res['new_balance_micro'])}</code>\n\n"
            f"{promo_confirm_line}"
            f"💎 <b>موجودی دوتو (DOTO) معادل ${format_usd_micro(spend_micro)}</b> بلافاصله در حساب کاربری و کارت شما شارژ شد.\n"
            f"{bonus_line}"
            "جزئیات کامل دارایی شما در بخش <b>«👤 حساب کاربری و دارایی»</b> قابل مشاهده است.\n\n"
            "📞 <b>کارشناسان ما طی ۴۸ ساعت آینده جهت هماهنگی صدور و ارسال کارت دات‌وان پی با شما ارتباط خواهند گرفت.</b>",
        )

    username_str = f"@{esc(callback.from_user.username)}" if callback.from_user.username else "ندارد"
    direct_chat_link = f'<a href="tg://user?id={user_id}">پیام مستقیم به خریدار</a>'
    rank_label = (
        f"نفر {promo_rank:,} از {config.promo_total_slots:,} (شامل بونس ۱۰۰ دلاری)"
        if promo_rank <= config.promo_total_slots
        else f"نفر {promo_rank:,} (خارج از ظرفیت ۱۰٬۰۰۰ نفر)"
    )
    buyer_log = (
        "💰 <b>خریدار تاییدشده — کارت دات‌وان پی</b>\n"
        f"#خریدار_کارت  #کاربر_{user_id}\n"
        "──────────────\n"
        "<b>📊 خلاصه مالی خریدار:</b>\n"
        f"• <b>کد سفارش:</b> <code>{esc(res['order_ref'])}</code>\n"
        f"• <b>مبلغ این خرید:</b> <code>${format_usd_micro(spend_micro)}</code>\n"
        f"• <b>سود ۹٪ این خرید:</b> <code>${format_usd_micro(bonus_micro)}</code>\n"
        f"• <b>مجموع کل خریدهای این شخص:</b> <code>${res['total_spent']:.2f}</code> ({res['tx_count']} سفارش)\n"
        f"• <b>جایگاه طرح هدیه:</b> {rank_label}\n"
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
            logger.error("ارسال گزارش خرید کارت به کانال خریداران ناموفق بود: %s", exc)

    if not sent:
        for admin_id in config.admin_ids:
            try:
                await bot.send_message(admin_id, buyer_log, link_preview_options=LinkPreviewOptions(is_disabled=True))
            except Exception:
                pass