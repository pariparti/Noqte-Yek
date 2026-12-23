import logging
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from bot.config import config
from bot.database import db
from bot.keyboards import (
    BTN_CANCEL,
    BTN_SKIP_POSTAL,
    cancel_kb,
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
    user = await db.get_user(message.from_user.id)
    if user:
        await message.answer("عملیات لغو شد.", reply_markup=main_menu_kb())
    else:
        await message.answer(
            "فرآیند احراز هویت لغو شد.\n"
            "هر زمان آماده بودید دستور /start را ارسال کنید.",
            reply_markup=ReplyKeyboardRemove(),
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
    await callback.answer()
    await state.clear()
    await state.set_state(RegistrationStates.full_name)
    if callback.message:
        await callback.message.answer(
            "<b>مرحله ۱ از ۵</b>\nلطفاً <b>نام و نام خانوادگی</b> خود را وارد کنید:",
            reply_markup=cancel_kb(),
        )


@router.callback_query(RegistrationStates.confirm, F.data == "reg_confirm")
async def confirm_registration(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if "full_name" not in data:
        await callback.answer("نشست منقضی شده است. لطفاً /start بزنید.", show_alert=True)
        await state.clear()
        return

    await db.upsert_user(
        user_id=callback.from_user.id,
        username=callback.from_user.username,
        full_name=data["full_name"],
        phone=data["phone"],
        national_id=data["national_id"],
        address=data["address"],
        postal_code=data.get("postal_code"),
    )
    await state.clear()
    await callback.answer("احراز هویت شما با موفقیت انجام شد!")

    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer(
            "✅ <b>ثبت‌نام و احراز هویت شما تکمیل شد.</b>\n\n"
            "از منوی زیر محصول مورد نظر خود را انتخاب کنید:",
            reply_markup=main_menu_kb(),
        )

    # اطلاع‌رسانی به ادمین‌ها
    admin_text = (
        "🆕 <b>ثبت‌نام کاربر جدید در DotOne</b>\n\n"
        f"• <b>نام:</b> {esc(data['full_name'])}\n"
        f"• <b>یوزرنیم:</b> @{esc(callback.from_user.username) if callback.from_user.username else 'ندارد'}\n"
        f"• <b>آیدی عددی:</b> <code>{callback.from_user.id}</code>\n"
        f"• <b>موبایل:</b> <code>{esc(data['phone'])}</code>\n"
        f"• <b>کد ملی:</b> <code>{esc(data['national_id'])}</code>\n"
        f"• <b>آدرس:</b> {esc(data['address'])}\n"
        f"• <b>کد پستی:</b> {esc(data.get('postal_code')) or 'ثبت نشده'}"
    )
    for admin_id in config.admin_ids:
        try:
            await bot.send_message(admin_id, admin_text)
        except Exception as exc:
            logger.warning("ارسال پیام به ادمین %s ناموفق بود: %s", admin_id, exc)
