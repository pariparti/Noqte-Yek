import logging
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from bot.config import config
from bot.database import db
from bot.handlers.card import CARD_DESCRIPTION
from bot.keyboards import (
    BTN_CANCEL,
    BTN_SKIP_POSTAL,
    cancel_kb,
    card_intro_kb,
    confirm_registration_kb,
    main_menu_kb,
    phone_request_kb,
    postal_code_kb,
)
from bot.states import RegistrationStates
from bot.utils import (
    esc,
    normalize_iran_phone,
    validate_full_name,
    validate_iran_national_id,
    validate_iran_postal_code,
)

logger = logging.getLogger(__name__)
router = Router()


@router.message(RegistrationStates.full_name, F.text == BTN_CANCEL)
@router.message(RegistrationStates.phone, F.text == BTN_CANCEL)
@router.message(RegistrationStates.national_id, F.text == BTN_CANCEL)
@router.message(RegistrationStates.address, F.text == BTN_CANCEL)
@router.message(RegistrationStates.postal_code, F.text == BTN_CANCEL)
async def cancel_registration(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "فرآیند احراز هویت لغو شد. از منوی پایین می‌توانید بخش مورد نظرتان را انتخاب کنید:",
        reply_markup=main_menu_kb(),
    )


@router.message(RegistrationStates.full_name)
async def process_full_name(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("لطفاً نام و نام خانوادگی را به صورت متن ارسال کنید.")
        return

    full_name = validate_full_name(message.text)
    if not full_name:
        await message.answer("لطفاً نام و نام خانوادگی معتبر وارد کنید (مثلاً: علی رضایی).")
        return

    await state.update_data(full_name=full_name)
    await state.set_state(RegistrationStates.phone)
    await message.answer(
        "<b>مرحله ۲ از ۵</b>\n"
        "لطفاً <b>شماره همراه</b> خود را با دکمه زیر ارسال کنید یا به صورت دستی وارد نمایید (مثال: 09123456789):",
        reply_markup=phone_request_kb(),
    )


@router.message(RegistrationStates.phone)
async def process_phone(message: Message, state: FSMContext) -> None:
    raw_phone: str | None = None

    if message.contact:
        if message.contact.user_id and message.contact.user_id != message.from_user.id:
            await message.answer("لطفاً فقط شماره همراه متعلق به حساب تلگرام خودتان را ارسال کنید.")
            return
        raw_phone = message.contact.phone_number
    elif message.text:
        raw_phone = message.text

    phone = normalize_iran_phone(raw_phone) if raw_phone else None
    if not phone:
        await message.answer("شماره همراه معتبر نیست. لطفاً از دکمه زیر استفاده کنید یا شماره را با فرمت 09123456789 وارد کنید.")
        return

    await state.update_data(phone=phone)
    await state.set_state(RegistrationStates.national_id)
    await message.answer(
        "<b>مرحله ۳ از ۵</b>\n"
        "لطفاً <b>کد ملی ۱۰ رقمی</b> خود را وارد کنید:",
        reply_markup=cancel_kb(),
    )


@router.message(RegistrationStates.national_id)
async def process_national_id(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("لطفاً کد ملی ۱۰ رقمی را به صورت عددی وارد کنید.")
        return

    national_id = validate_iran_national_id(message.text)
    if not national_id:
        await message.answer("کد ملی واردشده نامعتبر است. لطفاً دقت کرده و ۱۰ رقم صحیح را ارسال کنید.")
        return

    await state.update_data(national_id=national_id)
    await state.set_state(RegistrationStates.address)
    await message.answer(
        "<b>مرحله ۴ از ۵</b>\n"
        "لطفاً <b>آدرس دقیق منزل</b> خود (استان، شهر، خیابان، پلاک و واحد) را وارد کنید:",
        reply_markup=cancel_kb(),
    )


@router.message(RegistrationStates.address)
async def process_address(message: Message, state: FSMContext) -> None:
    if not message.text or len(message.text.strip()) < 10:
        await message.answer("آدرس خیلی کوتاه است. لطفاً آدرس کامل محل سکونت را وارد کنید.")
        return

    await state.update_data(address=message.text.strip())
    await state.set_state(RegistrationStates.postal_code)
    await message.answer(
        "<b>مرحله ۵ از ۵ (اختیاری)</b>\n"
        "در صورت تمایل <b>کد پستی ۱۰ رقمی</b> خود را وارد کنید، یا دکمه «رد کردن» را بزنید:",
        reply_markup=postal_code_kb(),
    )


@router.message(RegistrationStates.postal_code)
async def process_postal_code(message: Message, state: FSMContext) -> None:
    postal_code: str | None = None

    if message.text and message.text.strip() == BTN_SKIP_POSTAL:
        postal_code = None
    elif message.text:
        postal_code = validate_iran_postal_code(message.text)
        if not postal_code:
            await message.answer("کد پستی باید ۱۰ رقم باشد. مجدداً وارد کنید یا دکمه «رد کردن» را بزنید.")
            return
    else:
        await message.answer("لطفاً کد پستی ۱۰ رقمی وارد کنید یا دکمه «رد کردن» را بزنید.")
        return

    await state.update_data(postal_code=postal_code)
    data = await state.get_data()
    await state.set_state(RegistrationStates.confirm)

    summary = (
        "<b>بررسی و تایید اطلاعات احراز هویت</b>\n\n"
        f"• <b>نام و نام خانوادگی:</b> {esc(data['full_name'])}\n"
        f"• <b>شماره همراه:</b> <code>{esc(data['phone'])}</code>\n"
        f"• <b>کد ملی:</b> <code>{esc(data['national_id'])}</code>\n"
        f"• <b>آدرس منزل:</b> {esc(data['address'])}\n"
        f"• <b>کد پستی:</b> {esc(postal_code) if postal_code else 'ثبت نشده'}\n\n"
        "در صورت صحت اطلاعات، گزینه تایید را بزنید:"
    )
    await message.answer("اطلاعات دریافت شد.", reply_markup=ReplyKeyboardRemove())
    await message.answer(summary, reply_markup=confirm_registration_kb())


@router.callback_query(RegistrationStates.confirm, F.data == "reg_restart")
async def restart_registration(callback: CallbackQuery, state: FSMContext) -> None:
    prev_data = await state.get_data()
    kyc_source = prev_data.get("kyc_source", "card")

    await callback.answer()
    await state.clear()
    await state.set_state(RegistrationStates.full_name)
    await state.update_data(kyc_source=kyc_source)

    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await callback.message.answer(
            "<b>مرحله ۱ از ۵</b>\nلطفاً <b>نام و نام خانوادگی</b> خود را وارد کنید:",
            reply_markup=cancel_kb(),
        )


@router.callback_query(RegistrationStates.confirm, F.data == "reg_confirm")
async def confirm_registration(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if "full_name" not in data:
        await callback.answer("این فرم قبلاً ثبت یا منقضی شده است.", show_alert=True)
        await state.clear()
        return

    # پاک‌سازی فوری State برای جلوگیری از ثبت تکراری هنگام دوبار کلیک سریع
    await state.clear()

    await db.upsert_user(
        user_id=callback.from_user.id,
        username=callback.from_user.username,
        full_name=data["full_name"],
        phone=data["phone"],
        national_id=data["national_id"],
        address=data["address"],
        postal_code=data.get("postal_code"),
    )
    await callback.answer("احراز هویت شما با موفقیت ثبت شد!")

    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await callback.message.answer(
            "✅ <b>احراز هویت شما با موفقیت انجام و ذخیره شد.</b>",
            reply_markup=main_menu_kb(),
        )
        if data.get("kyc_source") == "card":
            await callback.message.answer(
                CARD_DESCRIPTION,
                reply_markup=card_intro_kb(already_paid=False),
            )

    # ذخیره مرتب پرونده احراز هویت در کانال خصوصی اطلاعات
    username_str = f"@{esc(callback.from_user.username)}" if callback.from_user.username else "ندارد"
    kyc_log = (
        "🗂 <b>پرونده احراز هویت کاربر — DotOne</b>\n"
        f"#احراز_هویت  #کاربر_{callback.from_user.id}\n"
        "──────────────\n"
        f"• <b>نام و نام خانوادگی:</b> {esc(data['full_name'])}\n"
        f"• <b>یوزرنیم:</b> {username_str}\n"
        f"• <b>آیدی عددی:</b> <code>{callback.from_user.id}</code>\n"
        f"• <b>شماره همراه:</b> <code>{esc(data['phone'])}</code>\n"
        f"• <b>کد ملی:</b> <code>{esc(data['national_id'])}</code>\n"
        f"• <b>آدرس منزل:</b> {esc(data['address'])}\n"
        f"• <b>کد پستی:</b> {esc(data.get('postal_code')) or 'ثبت نشده'}"
    )

    sent_to_channel = False
    if config.data_channel_id:
        try:
            await bot.send_message(config.data_channel_id, kyc_log)
            sent_to_channel = True
        except Exception as exc:
            logger.error("ارسال پرونده احراز هویت به کانال اطلاعات (%s) ناموفق بود: %s", config.data_channel_id, exc)

    if not sent_to_channel:
        for admin_id in config.admin_ids:
            try:
                await bot.send_message(admin_id, kyc_log)
            except Exception as exc:
                logger.warning("ارسال پرونده احراز به ادمین %s ناموفق بود: %s", admin_id, exc)
