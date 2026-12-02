"""
دکمه‌ی «لیست خرید‌ها»: کاملاً مستقل از پنل جوین اجباری.
هیچ چک عضویتی، هیچ گروهی، هیچ چیز خودکاری اینجا نیست — فقط یک یادداشتِ
تاریخ‌دار که خودِ ادمین دستی ثبت می‌کند (بازه‌ی روز، لینک گروه، اسم گروه، آیدی).

جریان افزودن: تاریخ (روز شروع/پایان از ماه جاری شمسی) → لینک گروه → آیدی مالک → اسم گروه → پیام نهایی.
هر دکمه‌ی ثبت‌شده در لیست، رنگش بر اساس گذشته/حال/آینده‌بودنِ بازه (نسبت به امروزِ شمسی) است
و بعد از ۳۰ روز از ساخت، خودکار حذف می‌شود (فقط حذف خودِ دکمه؛ ربطی به جوین اجباری ندارد).
"""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import jdatetime
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import bot as core

logger = logging.getLogger("forcejoin_bot.shoplist")

BTN_SHOPLIST = "🛍 لیست خرید‌ها"

TEHRAN_TZ = ZoneInfo("Asia/Tehran")
JALALI_MONTHS = jdatetime.date.j_months_fa  # ["فروردین", ..., "اسفند"]
ENTRY_TTL_DAYS = 30  # هر دکمه بعد از این مدت از لیست خودکار حذف می‌شود

# حالت «منتظر ورودی» ادمین حین ساخت یک آیتم تازه (user_id -> dict مراحل)
_FLOW: dict = {}


def clear_flow(user_id: int) -> None:
    _FLOW.pop(user_id, None)


def _today_jalali() -> jdatetime.date:
    return jdatetime.date.fromgregorian(date=datetime.now(TEHRAN_TZ).date())


def _month_name(month: int) -> str:
    return JALALI_MONTHS[month - 1]


# ---------------------------------------------------------------------------
# دیتابیس — جدول shopping_entries (migration_v4.sql)
# ---------------------------------------------------------------------------


async def _add_entry(data: dict) -> Optional[str]:
    def _run():
        core.supabase.table("shopping_entries").insert(data).execute()

    try:
        await asyncio.to_thread(_run)
        return None
    except Exception as exc:  # noqa: BLE001
        logger.error("خطای دیتابیس هنگام ثبت لیست خرید: %s", exc)
        return str(exc)


async def _list_entries() -> list:
    def _run():
        res = core.supabase.table("shopping_entries").select("*").order("id").execute()
        return res.data or []

    return await asyncio.to_thread(core._safe_db, _run, [])


async def _get_entry(entry_id: int) -> Optional[dict]:
    def _run():
        res = core.supabase.table("shopping_entries").select("*").eq("id", entry_id).execute()
        return res.data[0] if res.data else None

    return await asyncio.to_thread(core._safe_db, _run, None)


async def _delete_entry(entry_id: int) -> None:
    await asyncio.to_thread(
        core._safe_db, lambda: core.supabase.table("shopping_entries").delete().eq("id", entry_id).execute()
    )


async def sweep(bot) -> None:  # نام و امضا مطابق core.BACKGROUND_HOOKS
    """هر دکمه‌ی قدیمی‌تر از ENTRY_TTL_DAYS روز را حذف می‌کند."""
    entries = await _list_entries()
    if not entries:
        return
    cutoff = datetime.now(timezone.utc) - timedelta(days=ENTRY_TTL_DAYS)
    for entry in entries:
        created = core._parse_ts(entry.get("created_at"))
        if created is not None and created < cutoff:
            await _delete_entry(entry["id"])


# ---------------------------------------------------------------------------
# نمایش
# ---------------------------------------------------------------------------


def entry_label(entry: dict) -> str:
    m = _month_name(entry["jalali_month"])
    return f"{entry['start_day']} {m}_{entry['end_day']}{m}"


def entry_text(entry: dict) -> str:
    m = _month_name(entry["jalali_month"])
    return (
        f"<b>{entry['start_day']} {m} تا {entry['end_day']} {m} ✅️🫶🔒</b>\n\n"
        f"<blockquote><b>لینک گروه :</b> {html.escape(entry['group_link'])}\n\n"
        f"<b>اسم گروه :</b> {html.escape(entry['group_name'])}\n\n"
        f"<b>آیدی کاربر :</b>\n{html.escape(entry['owner_id'])}</blockquote>"
    )


def entry_style(entry: dict) -> str:
    """گذشته: قرمز (danger)، حال: آبی (primary)، آینده: سبز (success)."""
    today = _today_jalali()
    try:
        start = jdatetime.date(entry["jalali_year"], entry["jalali_month"], entry["start_day"])
        end = jdatetime.date(entry["jalali_year"], entry["jalali_month"], entry["end_day"])
    except ValueError:
        return "primary"
    if today > end:
        return "danger"
    if today < start:
        return "success"
    return "primary"


def menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("➕ افزودن", callback_data="shop_add", style="success")],
            [InlineKeyboardButton("📋 لیست", callback_data="shop_list", style="primary")],
            [InlineKeyboardButton("🔙 بازگشت", callback_data="menu_main")],
        ]
    )


def list_kb(entries: list) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(entry_label(e), callback_data=f"shop_view_{e['id']}", style=entry_style(e))]
        for e in entries
    ]
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="shop_menu")])
    return InlineKeyboardMarkup(rows)


def back_kb(callback_data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=callback_data)]])


# ---------------------------------------------------------------------------
# ورودی از reply keyboard پنل
# ---------------------------------------------------------------------------


async def on_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    clear_flow(update.effective_user.id)
    await update.effective_message.reply_text(
        "🛍 <b>لیست خرید‌ها</b>", parse_mode=ParseMode.HTML, reply_markup=menu_kb()
    )


# ---------------------------------------------------------------------------
# دکمه‌های اینلاین (callback_data با پیشوند shop_)
# ---------------------------------------------------------------------------


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = query.from_user.id
    if not core.is_admin(user_id):
        await query.answer("شما ادمین ربات نیستید.", show_alert=True)
        return
    await query.answer()
    data = query.data

    if data != "shop_add":
        clear_flow(user_id)

    if data == "shop_menu":
        await query.edit_message_text("🛍 <b>لیست خرید‌ها</b>", parse_mode=ParseMode.HTML, reply_markup=menu_kb())

    elif data == "shop_add":
        _FLOW[user_id] = {"step": "dates"}
        await query.edit_message_text(
            "📅 <b>بازه‌ی تاریخ را بفرست.</b>\n\n"
            "روز شروع و روز پایان را با فاصله بفرست (هر دو از ماه جاری شمسی)، مثلاً:\n"
            "<code>10 12</code>\n\n"
            "یعنی از روز ۱۰ تا روز ۱۲. ماه و سال خودکار از تاریخ شمسی امروز گرفته می‌شود.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_kb("shop_menu"),
        )

    elif data == "shop_list":
        entries = await _list_entries()
        if not entries:
            await query.edit_message_text("هیچ موردی ثبت نشده است.", reply_markup=back_kb("shop_menu"))
        else:
            await query.edit_message_text(
                "یکی از موارد زیر را انتخاب کنید:", reply_markup=list_kb(entries)
            )

    elif data.startswith("shop_view_"):
        entry_id = int(data.split("_")[-1])
        entry = await _get_entry(entry_id)
        if not entry:
            await query.edit_message_text("این مورد دیگر وجود ندارد.", reply_markup=back_kb("shop_list"))
            return
        await query.edit_message_text(
            entry_text(entry), parse_mode=ParseMode.HTML, reply_markup=back_kb("shop_list")
        )


# ---------------------------------------------------------------------------
# مراحل متنیِ افزودن (تاریخ → لینک → آیدی → اسم)
# ---------------------------------------------------------------------------


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """True یعنی پیام مصرف شد (ادمین وسط مراحل افزودن بود)."""
    user_id = update.effective_user.id
    flow = _FLOW.get(user_id)
    message = update.effective_message
    if not flow or not message or not message.text:
        return False
    text = message.text.strip()
    step = flow["step"]

    if step == "dates":
        parts = text.translate(core._PERSIAN_DIGITS).split()
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            await message.reply_text(
                "❌ <b>فرمت نامعتبر است.</b> دو عدد با فاصله بفرست، مثلاً <code>10 12</code>.",
                parse_mode=ParseMode.HTML,
                reply_markup=back_kb("shop_menu"),
            )
            return True
        start_day, end_day = int(parts[0]), int(parts[1])
        if not (1 <= start_day <= 31 and 1 <= end_day <= 31):
            await message.reply_text(
                "❌ روز باید بین ۱ تا ۳۱ باشد.", reply_markup=back_kb("shop_menu")
            )
            return True
        today = _today_jalali()
        flow.update(
            step="link",
            start_day=start_day,
            end_day=end_day,
            jalali_month=today.month,
            jalali_year=today.year,
        )
        await message.reply_text(
            "🔗 <b>حالا لینک گروه کاربر را بفرست.</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_kb("shop_menu"),
        )
        return True

    if step == "link":
        flow["group_link"] = text
        flow["step"] = "owner"
        await message.reply_text(
            "🆔 <b>آیدی مالک گروه را بفرست.</b> (مثلاً <code>@username</code>)",
            parse_mode=ParseMode.HTML,
            reply_markup=back_kb("shop_menu"),
        )
        return True

    if step == "owner":
        flow["owner_id"] = text
        flow["step"] = "name"
        await message.reply_text(
            "✏️ <b>اسم گروه را بفرست.</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_kb("shop_menu"),
        )
        return True

    if step == "name":
        entry = {
            "start_day": flow["start_day"],
            "end_day": flow["end_day"],
            "jalali_month": flow["jalali_month"],
            "jalali_year": flow["jalali_year"],
            "group_link": flow["group_link"],
            "owner_id": flow["owner_id"],
            "group_name": text,
        }
        clear_flow(user_id)
        err = await _add_entry(entry)
        if err:
            await message.reply_text(
                f"❌ ذخیره نشد:\n<code>{html.escape(err[:200])}</code>", parse_mode=ParseMode.HTML
            )
            return True
        await message.reply_text(entry_text(entry), parse_mode=ParseMode.HTML, reply_markup=core._admin_kb())
        return True

    return False
