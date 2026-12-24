from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.config import config

BTN_CARD = "💳 کارت دات‌وان پی"
BTN_SIM = "📱 سیم‌کارت دات‌وان"
BTN_MINER = "⛏️ ماینر دات‌وان"
BTN_PROFILE = "👤 حساب کاربری و دارایی"
BTN_SUPPORT = "💬 پشتیبانی"
BTN_CANCEL = "❌ انصراف"
BTN_SKIP_POSTAL = "⏭ رد کردن (اختیاری)"

MAIN_MENU_BUTTONS = {BTN_CARD, BTN_SIM, BTN_MINER, BTN_PROFILE, BTN_SUPPORT}

NETWORK_LABELS = {
    "TRC20": "🌐 شبکه TRC20 (Tron)",
    "BEP20": "🌐 شبکه BEP20 (BNB Smart Chain)",
    "POLYGON": "🌐 شبکه Polygon (USDT)",
}


def force_join_kb(channel_url: str) -> InlineKeyboardMarkup:
    rows = []
    if channel_url:
        rows.append([InlineKeyboardButton(text="📢 عضویت در کانال DotOne", url=channel_url)])
    rows.append([InlineKeyboardButton(text="✅ عضو شدم (بررسی مجدد)", callback_data="check_subscription")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_CARD)],
            [KeyboardButton(text=BTN_SIM), KeyboardButton(text=BTN_MINER)],
            [KeyboardButton(text=BTN_PROFILE), KeyboardButton(text=BTN_SUPPORT)],
        ],
        resize_keyboard=True,
        input_field_placeholder="یک گزینه را انتخاب کنید...",
    )


def phone_request_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📱 ارسال خودکار شماره همراه من", request_contact=True)],
            [KeyboardButton(text=BTN_CANCEL)],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_CANCEL)]],
        resize_keyboard=True,
    )


def postal_code_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_SKIP_POSTAL)],
            [KeyboardButton(text=BTN_CANCEL)],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def confirm_registration_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ تایید و ثبت نهایی", callback_data="reg_confirm")],
            [InlineKeyboardButton(text="✏️ ویرایش مجدد اطلاعات", callback_data="reg_restart")],
        ]
    )


def card_intro_kb(already_paid: bool) -> InlineKeyboardMarkup:
    amount = config.required_usdt
    btn_text = (
        f"➕ شارژ مجدد / ثبت سفارش جدید ({amount} USDT)"
        if already_paid
        else f"💳 درخواست و فعال‌سازی کارت ({amount} USDT)"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=btn_text, callback_data="card_order")],
        ]
    )


def network_select_kb(available_networks: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=NETWORK_LABELS.get(net, net), callback_data=f"net:{net}")]
        for net in available_networks
    ]
    rows.append([InlineKeyboardButton(text="🔙 بازگشت", callback_data="card_back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def payment_wait_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔄 تغییر شبکه واریز", callback_data="card_order")],
            [InlineKeyboardButton(text="❌ انصراف", callback_data="card_cancel")],
        ]
    )