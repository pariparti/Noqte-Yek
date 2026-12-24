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
    NETWORK_LABELS,
    cancel_kb,
    card_intro_kb,
    main_menu_kb,
    network_select_kb,
    payment_wait_kb,
)
from bot.services.blockchain import verify_usdt_transaction
from bot.states import CardPaymentStates, RegistrationStates
from bot.utils import esc, extract_tx_hash

logger = logging.getLogger(__name__)
router = Router()

CARD_DESCRIPTION = (
    "<b>💳 کارت بانکی دات‌وان پی (Dot-One Pay)</b>\n\n"
    "کارت‌های دات‌وان پی به ماینرهای دات‌وان متصل می‌شوند تا برای شما <b>دوتو (DOTO)</b> استخراج کنند. "
    "هنگام خرید در هر فروشگاهی، تنها به میزان همان خرید، دوتو به‌صورت خودکار به ریال تبدیل می‌شود.\n"
    "<i>«دوتو استخراج کنید، ریال خرج کنید.»</i>\n\n"
    "📌 <b>شرایط دریافت و شارژ کارت:</b>\n"
    f"برای دریافت کارت، مبلغ <b>{config.required_usdt} تتر (USDT)</b> به عنوان شارژ اولیه واریز می‌شود. "
    f"<b>تمام مبلغ {config.required_usdt} تتر پرداختی شما بلافاصله در قالب ارز دوتو (DOTO) در کارت شما شارژ خواهد شد.</b>"
)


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

    available = list(config.wallets.keys())
    if not available:
        await callback.answer("کیف پول‌های واریز هنوز تنظیم نشده‌اند.", show_alert=True)
        return

    await callback.answer()
    if isinstance(callback.message, Message):
        await _safe_edit(
            callback.message,
            "<b>انتخاب شبکه واریز تتر (USDT)</b>\n\n"
            f"مبلغ قابل واریز: <b>{config.required_usdt} USDT</b>\n"
            "لطفاً شبکه‌ای که قصد انتقال تتر از طریق آن را دارید انتخاب کنید:",
            reply_markup=network_select_kb(available),
        )


@router.callback_query(F.data.startswith("net:"))
async def cb_select_network(callback: CallbackQuery, state: FSMContext) -> None:
    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("ابتدا باید احراز هویت خود را تکمیل کنید.", show_alert=True)
        return

    network = callback.data.split(":", 1)[1]
    wallet = config.wallets.get(network)
    if not wallet:
        await callback.answer("این شبکه در دسترس نیست.", show_alert=True)
        return

    await state.set_state(CardPaymentStates.waiting_tx_hash)
    await state.update_data(network=network)
    await callback.answer()

    label = NETWORK_LABELS.get(network, network)
    text = (
        f"<b>اطلاعات واریز — {esc(label)}</b>\n\n"
        f"• <b>مبلغ دقیق دریافتی:</b> <code>{config.required_usdt}</code> USDT\n"
        f"• <b>آدرس کیف پول (برای کپی لمس کنید):</b>\n"
        f"<code>{esc(wallet)}</code>\n\n"
        "⚠️ <b>نکات مهم:</b>\n"
        "۱) کارمزد برداشت صرافی را جداگانه در نظر بگیرید تا دقیقاً "
        f"<b>{config.required_usdt} USDT</b> به کیف پول بنشیند.\n"
        "۲) پس از واریز، <b>کد پیگیری تراکنش (TXID / Hash)</b> یا لینک تراکنش را همین‌جا ارسال کنید تا سیستم به‌صورت خودکار آن را تایید کند."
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
            "فرآیند پرداخت لغو شد. هر زمان مایل بودید مجدداً از منو اقدام کنید.",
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

    data = await state.get_data()
    network = data.get("network")
    if not network:
        await state.clear()
        return

    tx_hash = extract_tx_hash(message.text, network)
    if not tx_hash:
        await message.answer(
            "فرمت کد تراکنش (TXID) برای شبکه "
            f"<b>{esc(network)}</b> معتبر نیست. لطفاً هش ۶۴ کاراکتری تراکنش یا لینک آن را ارسال کنید."
        )
        return

    if await db.is_tx_used(tx_hash):
        await message.answer("این تراکنش قبلاً در سیستم ثبت و استفاده شده است.")
        return

    status_msg = await message.answer("⏳ در حال استعلام خودکار تراکنش از بلاک‌چین...")
    result = await verify_usdt_transaction(network, tx_hash)

    if not result.ok:
        await _safe_edit(status_msg, f"❌ {esc(result.message)}")
        return

    recorded = await db.record_verified_payment(
        user_id=message.from_user.id,
        tx_hash=tx_hash,
        network=network,
        amount_usdt=float(result.amount),
    )
    if not recorded:
        await _safe_edit(status_msg, "این تراکنش قبلاً ثبت شده است.")
        return

    await state.clear()
    user = await db.get_user(message.from_user.id)

    await _safe_edit(
        status_msg,
        "✅ <b>تراکنش شما با موفقیت تایید شد!</b>\n\n"
        f"• <b>شبکه:</b> {esc(network)}\n"
        f"• <b>مبلغ تاییدشده:</b> {result.amount:.2f} USDT\n"
        f"• <b>کد تراکنش:</b> <code>{esc(tx_hash)}</code>\n\n"
        f"💎 <b>موجودی دوتو (DOTO) معادل {result.amount:.2f} تتر</b> در حساب کاربری و کارت شما شارژ شد "
        "و هم‌اکنون در بخش «حساب کاربری و دارایی» قابل مشاهده است.\n\n"
        "سفارش صدور و ارسال کارت <b>Dot-One Pay</b> شما ثبت شد و همکاران ما جهت هماهنگی ارسال با شما در ارتباط خواهند بود.",
    )

    if user:
        username_str = f"@{esc(user['username'])}" if user.get("username") else "ندارد"
        order_log = (
            "💰 <b>ثبت خرید جدید — کارت Dot-One Pay</b>\n"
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
            f"• <b>محصول:</b> کارت بانکی دات‌وان پی\n"
            f"• <b>مبلغ واریزی:</b> <code>{result.amount:.2f}</code> USDT\n"
            f"• <b>شبکه:</b> {esc(network)}\n"
            f"• <b>TXID:</b> <code>{esc(tx_hash)}</code>"
        )

        sent_to_channel = False
        if config.orders_channel_id:
            try:
                await bot.send_message(config.orders_channel_id, order_log)
                sent_to_channel = True
            except Exception as exc:
                logger.error("ارسال گزارش خرید به کانال اطلاعات (%s) ناموفق بود: %s", config.orders_channel_id, exc)

        if not sent_to_channel:
            for admin_id in config.admin_ids:
                try:
                    await bot.send_message(admin_id, order_log)
                except Exception as exc:
                    logger.warning("ارسال گزارش خرید به ادمین %s ناموفق بود: %s", admin_id, exc)