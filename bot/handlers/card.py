from decimal import Decimal, ROUND_HALF_UP
import logging
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message

from bot.config import config
from bot.database import db
from bot.keyboards import (
    BTN_CARD,
    MAIN_MENU_BUTTONS,
    cancel_kb,
    card_intro_kb,
    main_menu_kb,
    payment_wait_kb,
)
from bot.services.blockchain import verify_bsc_usdt_transaction
from bot.states import CardPaymentStates, RegistrationStates
from bot.utils import esc, extract_tx_hash

logger = logging.getLogger(__name__)
router = Router()

NETWORK_DISPLAY = "BSC (BEP20)"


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
        f"• حداقل واریز برای صدور کارت <b>{config.required_usdt} تتر (USDT)</b> روی شبکه <b>{NETWORK_DISPLAY}</b> است "
        "و می‌توانید مبالغ بالاتری نیز واریز کنید.\n"
        "• تمام مبلغ پرداختی شما بلافاصله در قالب کوین دوتو (DOTO) در کارت شما شارژ می‌شود.\n"
        f"• <b>سود ویژه {config.bonus_rate_percent}٪ برای خریدهای بالای {config.required_usdt} دلار:</b> "
        "با خرید بالاتر از مبلغ پایه، پنل کاربری شما ۹ درصد سود دریافت می‌کند "
        "<i>(برای مثال با ۱٬۰۰۰ دلار خرید، ۹۰ دلار سود می‌کنید)</i>."
    )


def calculate_bonus(amount_usdt: Decimal) -> tuple[Decimal, Decimal]:
    """بازگرداندن (مبلغ مشمول سود، مبلغ سود ۹ درصد)."""
    if amount_usdt < config.bonus_min_usdt:
        return Decimal("0"), Decimal("0")

    eligible_base = (
        amount_usdt - config.required_usdt
        if config.bonus_deduct_base
        else amount_usdt
    )
    if eligible_base <= 0:
        return Decimal("0"), Decimal("0")

    bonus = ((eligible_base * config.bonus_rate_percent) / Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return eligible_base.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), bonus


async def _safe_edit(message: Message, text: str, reply_markup=None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.message(F.text == BTN_CARD)
async def show_card_info(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await db.get_user(message.from_user.id)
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

    wallet = config.wallet_bep20
    if not wallet:
        await callback.answer("آدرس کیف پول BSC (BEP20) هنوز تنظیم نشده است.", show_alert=True)
        return

    promo = await db.get_promo_status()
    await state.set_state(CardPaymentStates.waiting_tx_hash)
    await callback.answer()

    rank_notice = ""
    if user["card_status"] != "paid" and promo["is_open"]:
        rank_notice = (
            f"🔥 <b>جایگاه آماده ثبت برای شما: نفر {promo['next_rank']:,} از {promo['total']:,}</b>\n"
            f"با تکمیل واریز و ارسال کد تراکنش، این جایگاه و <b>بونس ۱۰۰ دلاری</b> به نام شما قطعی می‌شود "
            f"<i>(ظرفیت باقی‌مانده: {promo['remaining']:,} کارت)</i>.\n\n"
        )

    text = (
        f"<b>🌐 اطلاعات واریز تتر (USDT) — شبکه {NETWORK_DISPLAY}</b>\n\n"
        f"{rank_notice}"
        f"• <b>حداقل مبلغ واریز:</b> <code>{config.required_usdt}</code> USDT <i>(امکان واریز مبالغ بالاتر وجود دارد)</i>\n"
        f"• <b>شبکه انتقال (الزامی):</b> <code>{NETWORK_DISPLAY}</code>\n"
        "• <b>آدرس کیف پول (برای کپی لمس کنید):</b>\n"
        f"<code>{esc(wallet)}</code>\n\n"
        f"🎁 <b>سود ویژه {config.bonus_rate_percent}٪:</b> با واریز مبالغ بالاتر از مبلغ پایه، سود ۹٪ در پنل کاربری شما ثبت می‌شود "
        "<i>(برای مثال در خرید ۱٬۰۰۰ دلاری، ۹۰ دلار سود می‌کنید)</i>.\n\n"
        "⚠️ <b>نکات مهم قبل از واریز:</b>\n"
        f"۱) انتقال را <b>فقط روی شبکه {NETWORK_DISPLAY}</b> انجام دهید و کارمزد برداشت صرافی را جداگانه در نظر بگیرید.\n"
        "۲) پس از تکمیل واریز، <b>کد پیگیری تراکنش (TXID / Hash)</b> یا لینک BscScan را همین‌جا ارسال کنید تا سیستم به‌صورت خودکار آن را تایید کند."
    )
    if isinstance(callback.message, Message):
        await _safe_edit(callback.message, text, reply_markup=payment_wait_kb())


@router.callback_query(F.data == "card_cancel")
async def cb_card_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("فرآیند پرداخت لغو شد.")
    if isinstance(callback.message, Message):
        await _safe_edit(
            callback.message,
            "فرآیند پرداخت لغو شد. هر زمان مایل بودید مجدداً از منوی پایین اقدام کنید.",
        )


@router.message(CardPaymentStates.waiting_tx_hash)
async def process_tx_hash(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.text:
        await message.answer("لطفاً شناسه تراکنش (TXID) را به صورت متن ارسال کنید.")
        return

    if message.text in MAIN_MENU_BUTTONS:
        await state.clear()
        await message.answer(
            "فرآیند بررسی تراکنش لغو شد. لطفاً گزینه مورد نظر خود را دوباره لمس کنید.",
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

    status_msg = await message.answer(f"⏳ در حال استعلام خودکار تراکنش از شبکه {NETWORK_DISPLAY}...")
    result = await verify_bsc_usdt_transaction(tx_hash)

    if not result.ok:
        await _safe_edit(status_msg, f"❌ {esc(result.message)}")
        return

    eligible_base, bonus_usdt = calculate_bonus(result.amount)

    payment_info = await db.record_verified_payment(
        user_id=message.from_user.id,
        username=message.from_user.username,
        tx_hash=tx_hash,
        network=NETWORK_DISPLAY,
        amount_usdt=float(result.amount),
        bonus_usdt=float(bonus_usdt),
    )
    if not payment_info:
        await _safe_edit(status_msg, "این تراکنش قبلاً ثبت شده یا اطلاعات احراز هویت یافت نشد.")
        return

    await state.clear()
    user = await db.get_user(message.from_user.id)
    promo_rank = payment_info["promo_rank"]

    promo_confirm_line = ""
    if promo_rank <= config.promo_total_slots:
        promo_confirm_line = (
            f"🏆 <b>تبریک! جایگاه شما به‌عنوان نفر {promo_rank:,} از {config.promo_total_slots:,} نفر اول تثبیت شد</b> "
            "و هدیه <b>۱۰۰ دلاری (بونس ویژه)</b> به حساب کارت شما تعلق گرفت.\n"
        )

    bonus_line = ""
    if bonus_usdt > 0:
        bonus_line = (
            f"🎁 <b>سود ۹٪ ثبت‌شده در پنل:</b> <b>{bonus_usdt:.2f} USDT</b> "
            f"<i>(محاسبه‌شده روی {eligible_base:.2f} دلار)</i>\n"
        )

    await _safe_edit(
        status_msg,
        "✅ <b>تراکنش شما با موفقیت تایید شد!</b>\n\n"
        f"• <b>شبکه:</b> {NETWORK_DISPLAY}\n"
        f"• <b>مبلغ تاییدشده:</b> <code>{result.amount:.2f}</code> USDT\n"
        f"• <b>کد تراکنش:</b> <code>{esc(tx_hash)}</code>\n\n"
        f"{promo_confirm_line}"
        f"💎 <b>موجودی دوتو (DOTO) معادل {result.amount:.2f} تتر</b> بلافاصله در حساب کاربری و کارت شما شارژ شد.\n"
        f"{bonus_line}"
        "جزئیات کامل دارایی شما در بخش <b>«👤 حساب کاربری و دارایی»</b> قابل مشاهده است.\n\n"
        "📞 <b>کارشناسان ما طی ۴۸ ساعت آینده جهت هماهنگی صدور و ارسال کارت دات‌وان پی با شما ارتباط خواهند گرفت.</b>",
    )

    if user:
        username_str = f"@{esc(user['username'])}" if user.get("username") else "ندارد"
        direct_chat_link = f'<a href="tg://user?id={user["user_id"]}">پیام مستقیم به خریدار</a>'
        rank_label = (
            f"نفر {promo_rank:,} از {config.promo_total_slots:,} (شامل بونس ۱۰۰ دلاری)"
            if promo_rank <= config.promo_total_slots
            else f"نفر {promo_rank:,} (خارج از ظرفیت ۱۰٬۰۰۰ نفر)"
        )
        bonus_log_line = (
            f"• <b>سود ۹٪ این خرید:</b> <code>{bonus_usdt:.2f}</code> USDT (روی {eligible_base:.2f} USDT)\n"
            if bonus_usdt > 0
            else "• <b>سود ۹٪ این خرید:</b> <code>0.00</code> USDT\n"
        )

        # ارسال اختصاصی به کانال «خریداران» (کاملاً جدا از کانال دیتا)
        buyer_log = (
            "💰 <b>خریدار تاییدشده — کارت دات‌وان پی</b>\n"
            f"#خریدار_کارت  #کاربر_{user['user_id']}\n"
            "──────────────\n"
            "<b>📊 خلاصه مالی خریدار:</b>\n"
            f"• <b>مبلغ این خرید:</b> <code>{result.amount:.2f}</code> USDT\n"
            f"{bonus_log_line}"
            f"• <b>مجموع کل خریدهای این شخص:</b> <code>{payment_info['total_spent']:.2f}</code> USDT "
            f"({payment_info['tx_count']} تراکنش)\n"
            f"• <b>مجموع کل سود ۹٪ پنل:</b> <code>{payment_info['total_bonus']:.2f}</code> USDT\n"
            f"• <b>جایگاه طرح هدیه:</b> {rank_label}\n"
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

        sent_to_buyers_channel = False
        if config.buyers_channel_id:
            try:
                await bot.send_message(
                    config.buyers_channel_id,
                    buyer_log,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
                sent_to_buyers_channel = True
            except Exception as exc:
                logger.error(
                    "ارسال گزارش به کانال خریداران (%s) ناموفق بود: %s",
                    config.buyers_channel_id,
                    exc,
                )

        # در صورت تنظیم نبودن یا خطای کانال خریداران، فقط به ادمین‌ها ارسال می‌شود (هرگز با کانال دیتا قاطی نمی‌شود)
        if not sent_to_buyers_channel:
            for admin_id in config.admin_ids:
                try:
                    await bot.send_message(
                        admin_id,
                        buyer_log,
                        link_preview_options=LinkPreviewOptions(is_disabled=True),
                    )
                except Exception as exc:
                    logger.warning("ارسال گزارش خرید به ادمین %s ناموفق بود: %s", admin_id, exc)