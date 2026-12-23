from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database import db
from bot.keyboards import cancel_kb, main_menu_kb
from bot.middlewares import is_user_subscribed
from bot.states import RegistrationStates
from bot.utils import esc

router = Router()


async def send_onboarding_or_menu(message: Message, state: FSMContext, user_id: int) -> None:
    await state.clear()
    user = await db.get_user(user_id)

    if user:
        await message.answer(
            f"سلام <b>{esc(user['full_name'])}</b> عزیز، به <b>DotOne محصولات</b> خوش آمدید.\n\n"
            "از منوی زیر بخش مورد نظرتان را انتخاب کنید:",
            reply_markup=main_menu_kb(),
        )
        return

    await state.set_state(RegistrationStates.full_name)
    await message.answer(
        "به ربات رسمی <b>DotOne محصولات</b> خوش آمدید.\n\n"
        "برای دسترسی به خدمات و سفارش محصولات، ابتدا احراز هویت کوتاه شما انجام می‌شود (کمتر از ۱ دقیقه).\n\n"
        "<b>مرحله ۱ از ۵</b>\n"
        "لطفاً <b>نام و نام خانوادگی</b> خود را به صورت کامل وارد کنید:",
        reply_markup=cancel_kb(),
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await send_onboarding_or_menu(message, state, message.from_user.id)


@router.callback_query(F.data == "check_subscription")
async def cb_check_subscription(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    if not await is_user_subscribed(bot, callback.from_user.id):
        await callback.answer("هنوز عضویت شما در کانال تایید نشده است.", show_alert=True)
        return

    await callback.answer("عضویت شما تایید شد!")
    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            pass
        await send_onboarding_or_menu(callback.message, state, callback.from_user.id)
