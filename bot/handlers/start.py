from aiogram import Bot, F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database import db
from bot.handlers.card import _open_card_flow
from bot.keyboards import main_menu_kb
from bot.middlewares import is_user_subscribed
from bot.utils import esc

router = Router()


async def send_main_menu(message: Message, state: FSMContext, user_id: int) -> None:
    await state.clear()
    user = await db.get_user(user_id)
    promo = await db.get_promo_status()

    promo_banner = ""
    is_paid = bool(user and user.get("card_status") == "paid")

    if not is_paid and promo["is_open"]:
        promo_banner = (
            "\n\n🔥 <b>فرصت محدود هدیه ۱۰۰ دلاری کارت دات‌وان پی:</b>\n"
            f"شما در صورت ثبت سفارش همین الان، <b>نفر {promo['next_rank']:,} از {promo['total']:,} نفر اول</b> خواهید بود "
            f"و <b>۱۰۰ دلار شارژ هدیه رایگان</b> دریافت می‌کنید "
            f"<i>(تنها {promo['remaining']:,} ظرفیت تا پایان این طرح باقی مانده است)</i>."
        )

    if user:
        text = (
            f"سلام <b>{esc(user['full_name'])}</b> عزیز، به <b>DotOne محصولات</b> خوش آمدید."
            f"{promo_banner}\n\n"
            "از منوی پایین بخش مورد نظرتان را انتخاب کنید:"
        )
    else:
        text = (
            "به ربات رسمی <b>DotOne محصولات</b> خوش آمدید.\n"
            "عضویت شما با موفقیت تایید شد."
            f"{promo_banner}\n\n"
            "برای دریافت کارت و تثبیت جایگاه هدیه خود، از منوی پایین گزینه <b>«💳 کارت دات‌وان پی»</b> را انتخاب کنید:"
        )

    await message.answer(text, reply_markup=main_menu_kb())


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, state: FSMContext) -> None:
    if command.args == "card":
        await message.answer("به ربات رسمی <b>DotOne محصولات</b> خوش آمدید.", reply_markup=main_menu_kb())
        await _open_card_flow(message, state, message.from_user.id)
        return
    await send_main_menu(message, state, message.from_user.id)


@router.callback_query(F.data == "check_subscription")
async def cb_check_subscription(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    if not await is_user_subscribed(bot, callback.from_user.id):
        await callback.answer("هنوز عضویت شما در کانال تایید نشده است.", show_alert=True)
        return

    await callback.answer("عضویت شما تایید شد!")
    if isinstance(callback.message, Message):
        try:
            await callback.message.delete()
        except Exception:
            pass
        await send_main_menu(callback.message, state, callback.from_user.id)