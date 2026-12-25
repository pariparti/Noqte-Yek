from decimal import Decimal, ROUND_HALF_UP
import logging
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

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

CARD_DESCRIPTION = (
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
    "🔥 <b>هدیه ویژه ۱۰٬۰۰۰ نفر اول (بونس ۱۰۰ دلاری):</b>\n"
    "۱۰٬۰۰۰ نفر اولی که کارت دات‌وان پی را تهیه می‌کنند، یک <b>جایزه (بونس) ۱۰۰ دلاری</b> دریافت می‌کنند که "
    "مستقیماً در حساب کارتشان شارژ می‌شود. این هدیه فقط مخصوص ۱۰٬۰۰۰ نفر اول است و پس از تکمیل ظرفیت، "
    "دیگر شارژ هدیه ۱۰۰ دلاری برای کارت‌های جدید فعال نخواهد بود.\n\n"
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

    if not user:
        await state.set_state(RegistrationStates.full_name)
        await state.update_data(kyc_source="card")
        await message.answer(
            "<b>احراز هویت برای دریافت کارت دات‌وان پی</b>\n\n"
            "برای ثبت سفارش کارت، ابتدا باید یک‌بار اطلاعات احراز هویت خود را تکمیل کنید (کمتر از ۱ دقیقه).\n\n"
            "<b>مرحله ۱ از ۵</b>\n"
            "لطفاً <b>نام و نام خانوادگی</b> خود را به صورت کامل وارد کنید:",
            reply_markup=cancel_kb(),
        )
        return

    await message.answer(
        CARD_DESCRIPTION,
        reply_markup=card_intro_kb(already_paid=user["card_status"] == "paid"),
    )


@router.callback_query(F.data == "card_back")
async def cb_card_back(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    user = await db.get_user(callback.from_user.id)
    if isinstance(callback.message, Message) and user:
        await _safe_edit(
            callback.message,
            CARD_DESCRIPTION,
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

    await state.set_state(CardPaymentStates.waiting_tx_hash)
    await callback.answer()

    text = (
        f"<b>🌐 اطلاعات واریز تتر (USDT) — شبکه {NETWORK_DISPLAY}</b>\n\n"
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

    recorded = await db.record_verified_payment(
        user_id=message.from_user.id,
        tx_hash=tx_hash,
        network=NETWORK_DISPLAY,
        amount_usdt=float(result.amount),
        bonus_usdt=float(bonus_usdt),
    )
    if not recorded:
        await _safe_edit(status_msg, "این تراکنش قبلاً ثبت شده است.")
        return

    await state.clear()
    user = await db.get_user(message.from_user.id)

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
        f"💎 <b>موجودی دوتو (DOTO) معادل {result.amount:.2f} تتر</b> بلافاصله در حساب کاربری و کارت شما شارژ شد.\n"
        f"{bonus_line}"
        "جزئیات کامل دارایی شما در بخش <b>«👤 حساب کاربری و دارایی»</b> قابل مشاهده است.\n\n"
        "📞 <b>کارشناسان ما طی ۴۸ ساعت آینده جهت هماهنگی صدور و ارسال کارت دات‌وان پی با شما ارتباط خواهند گرفت.</b>",
    )

    if user:
        username_str = f"@{esc(user['username'])}" if user.get("username") else "ندارد"
        bonus_log_line = (
            f"• <b>سود ۹٪ پنل:</b> <code>{bonus_usdt:.2f}</code> USDT (روی {eligible_base:.2f} USDT)\n"
            if bonus_usdt > 0
            else "• <b>سود ۹٪ پنل:</b> <code>0.00</code> USDT\n"
        )
        order_log = (
            "💰 <b>ثبت خرید جدید — کارت DotOne Pay</b>\n"
            f"#خرید_کارت  #کاربر_{user['user_id']}\n"
            "──────────────\n"
            "<b>👤 مشخصات خریدار:</b>\n"
            f"• <b>نام و نام خانوادگی:</b> {esc(user['full_name'])}\n"
            f"• <b>یوزرنیم:</b> {username_str}\n"
            f"• <b>آیدی عددی:</b> <code>{user['user_id']}</code>\n"
            f"• <b>شماره همراه:</b> <code>{esc(user['phone'])}</code>\n"
            f"• <b>کد ملی:</b> <code>{esc(user['national_id'])}</code>\n"
            f"• <b>آدرس منزل:</b> {esc(user['address'])}\n"
            f"• <b>کد پستی:</b> {esc(user['postal_code']) or 'ثبت نشده'}\n"
            "──────────────\n"
            "<b>💳 اطلاعات تراکنش تاییدشده:</b>\n"
            "• <b>محصول:</b> کارت بانکی دات‌وان پی\n"
            f"• <b>شبکه:</b> {NETWORK_DISPLAY}\n"
            f"• <b>مبلغ واریزی:</b> <code>{result.amount:.2f}</code> USDT\n"
            f"{bonus_log_line}"
            f"• <b>TXID:</b> <code>{esc(tx_hash)}</code>"
        )

        sent_to_channel = False
        if config.orders_channel_id:
            try:
                await bot.send_message(config.orders_channel_id, order_log)
                sent_to_channel = True
            except Exception as exc:
                logger.error(
                    "ارسال گزارش خرید به کانال اطلاعات (%s) ناموفق بود: %s",
                    config.orders_channel_id,
                    exc,
                )

        if not sent_to_channel:
            for admin_id in config.admin_ids:
                try:
                    await bot.send_message(admin_id, order_log)
                except Exception as exc:
                    logger.warning("ارسال گزارش خرید به ادمین %s ناموفق بود: %s", admin_id, exc)