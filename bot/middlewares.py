import logging
from typing import Any, Awaitable, Callable
from aiogram import BaseMiddleware, Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import config
from bot.keyboards import force_join_kb

logger = logging.getLogger(__name__)

ALLOWED_STATUSES = {
    ChatMemberStatus.MEMBER,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.CREATOR,
}


async def is_user_subscribed(bot: Bot, user_id: int) -> bool:
    if not config.required_channel_id or user_id in config.admin_ids:
        return True
    try:
        member = await bot.get_chat_member(config.required_channel_id, user_id)
        return member.status in ALLOWED_STATUSES
    except TelegramAPIError as exc:
        logger.error("خطا در بررسی عضویت کانال (%s): %s", config.required_channel_id, exc)
        return False


class ForceJoinMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not config.required_channel_id:
            return await handler(event, data)

        user = getattr(event, "from_user", None)
        if user is None or user.id in config.admin_ids:
            return await handler(event, data)

        # اجازه عبور به دکمه بررسی مجدد عضویت
        if isinstance(event, CallbackQuery) and event.data == "check_subscription":
            return await handler(event, data)

        bot: Bot = data["bot"]
        if await is_user_subscribed(bot, user.id):
            return await handler(event, data)

        text = (
            "<b>عضویت در کانال رسمی DotOne</b>\n\n"
            "برای استفاده از خدمات <b>DotOne محصولات</b>، لطفاً ابتدا در کانال رسمی ما عضو شوید "
            "و سپس دکمه «بررسی مجدد» را بزنید."
        )
        kb = force_join_kb(config.required_channel_url)

        if isinstance(event, Message):
            await event.answer(text, reply_markup=kb)
        elif isinstance(event, CallbackQuery):
            await event.answer("ابتدا در کانال رسمی DotOne عضو شوید.", show_alert=True)
            if event.message:
                await event.message.answer(text, reply_markup=kb)
        return None
