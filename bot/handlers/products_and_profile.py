from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.config import config
from bot.database import db
from bot.keyboards import BTN_MINER, BTN_PROFILE, BTN_SUPPORT
from bot.services.price_feed import format_usd_micro
from bot.services.sim_catalog import format_sim_number
from bot.utils import esc

router = Router()


@router.message(F.text == BTN_MINER)
async def handle_miner_coming_soon(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "<b>⛏️ ماینر دات‌وان</b>\n\nاین بخش در حال توسعه است و <b>به‌زودی</b> در دسترس قرار خواهد گرفت."
    )


@router.message(F.text == BTN_PROFILE)
async def handle_profile(message: Message, state: FSMContext) -> None:
    await state.clear()
    user_id = message.from_user.id
    user = await db.get_user(user_id)
    promo = await db.get_promo_status()
    wallet_usd_micro = await db.get_user_usd_balance_micro(user_id)

    if not user:
        promo_line = (
            f"\n🔥 <b>جایگاه فعلی شما برای بونس ۱۰۰ دلاری:</b> نفر {promo['next_rank']:,} از {promo['total']:,} "
            f"<i>(باقی‌مانده: {promo['remaining']:,} کارت)</i>\n"
            if promo["is_open"]
            else "\n"
        )
        await message.answer(
            "<b>👤 حساب کاربری و دارایی DotOne</b>\n\n"
            "• <b>وضعیت احراز هویت:</b> ⚪️ انجام نشده\n"
            "• <b>وضعیت کارت دات‌وان پی:</b> ⚪️ ثبت نشده\n"
            "──────────────\n"
            f"💵 <b>موجودی کیف پول دلاری:</b> <b>${format_usd_micro(wallet_usd_micro)}</b>\n"
            "💎 <b>دارایی ارز دوتو (DOTO):</b> معادل <b>0.00 USDT</b>\n"
            "🎁 <b>سود ۹٪ خرید بالای ۱۰۰ دلار:</b> <b>0.00 USDT</b>"
            f"{promo_line}\n"
            "برای ثبت احراز هویت، شارژ کیف پول و سفارش کارت یا سیم‌کارت از منوی پایین اقدام کنید."
        )
        return

    is_paid = user["card_status"] == "paid"
    card_status_text = "✅ فعال / در صف ارسال" if is_paid else "⚪️ ثبت نشده"
    balance = float(user.get("doto_usdt_balance") or 0.0)
    bonus = float(user.get("bonus_usdt") or 0.0)
    total_card_assets = balance + bonus

    if is_paid:
        rank = user.get("promo_rank")
        promo_line = (
            f"🏆 <b>جایگاه هدیه ۱۰۰ دلاری:</b> نفر {rank:,} از {promo['total']:,} (تثبیت‌شده ✅)\n"
            if rank and rank <= promo["total"]
            else ""
        )
    elif promo["is_open"]:
        promo_line = (
            f"🔥 <b>جایگاه آماده ثبت برای بونس ۱۰۰ دلاری:</b> نفر {promo['next_rank']:,} از {promo['total']:,} "
            f"<i>(ظرفیت باقی‌مانده: {promo['remaining']:,})</i>\n"
        )
    else:
        promo_line = ""

    user_sims = await db.get_user_sims(user_id)
    sims_block = ""
    if user_sims:
        sim_lines = "\n".join(
            f"• <code>{esc(format_sim_number(s['phone_number']))}</code> ({esc(s['tier_label'])})"
            for s in user_sims
        )
        sims_block = f"\n\n<b>📱 سیم‌کارت‌های ثبت‌شده شما ({len(user_sims)}):</b>\n<blockquote>{sim_lines}</blockquote>"

    await message.answer(
        "<b>👤 حساب کاربری و دارایی DotOne</b>\n\n"
        f"• <b>نام و نام خانوادگی:</b> {esc(user['full_name'])}\n"
        f"• <b>شماره همراه:</b> <code>{esc(user['phone'])}</code>\n"
        f"• <b>کد ملی:</b> <code>{esc(user['national_id'])}</code>\n"
        f"• <b>وضعیت کارت دات‌وان پی:</b> {card_status_text}\n"
        f"{promo_line}"
        "──────────────\n"
        f"💵 <b>موجودی کیف پول دلاری (آماده خرید):</b> <b>${format_usd_micro(wallet_usd_micro)}</b>\n"
        f"💎 <b>دارایی ارز دوتو (DOTO) روی کارت:</b> معادل <b>{balance:.2f} USDT</b>\n"
        f"🎁 <b>سود ۹٪ خرید بالای ۱۰۰ دلار:</b> <b>{bonus:.2f} USDT</b>\n"
        f"💰 <b>مجموع دارایی کارت:</b> معادل <b>{total_card_assets:.2f} USDT</b>"
        f"{sims_block}"
    )


@router.message(F.text == BTN_SUPPORT)
async def handle_support(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "<b>💬 پشتیبانی رسمی DotOne</b>\n\n"
        "برای پیگیری سفارش‌ها یا طرح سوال، با پشتیبانی در ارتباط باشید:\n"
        f"👉 {esc(config.support_username)}"
    )