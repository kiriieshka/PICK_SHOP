import logging
from datetime import datetime

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.database import stats
from bot.handlers import bonus
from bot.keyboards.admin import admin_menu
from config import ADMIN_IDS

router = Router(name="statistics")
periods = {"day": "День", "month": "Месяц", "year": "Год"}


async def track(handler, event, data):
    message = event.message if isinstance(event, CallbackQuery) else event
    user = event.from_user
    if (isinstance(message, Message) and message.chat.type == "private"
            and user and not user.is_bot):
        await stats.activity(data["bot"].id, user.id,
                             at=event.date if isinstance(event, Message) else None)
    return await handler(event, data)


@router.callback_query(F.data.startswith("stats:"))
async def show(c: CallbackQuery, bot):
    if (c.from_user.id not in ADMIN_IDS or not isinstance(c.message, Message)
            or c.message.chat.type != "private"):
        return await c.answer("Нет доступа.", show_alert=True)
    period = c.data.split(":")[-1]
    if period == "back":
        await c.answer()
        return await c.message.edit_text("👨‍💼 Админ-панель", reply_markup=admin_menu())
    if period not in periods:
        return await c.answer()
    now = datetime.now(stats.MSK)
    try:
        channels = await bonus.targets(bot) if bonus.channels() else {}
        counts, joins = await stats.report(bot.id, period, channels, now)
    except Exception:
        logging.exception("Statistics unavailable")
        return await c.answer("Не удалось собрать отчёт. Проверь /bonus_check и базу.",
                              show_alert=True)
    await c.answer()
    date = now.strftime({"day": "%d.%m.%Y", "month": "%m.%Y", "year": "%Y"}[period])
    n, received = counts["visitors"], counts["both"]
    rate = f"{received/n:.1%}" if n else "—"
    lines = [f"📊 {date} · МСК", "", f"👤 Заходили в бота — {n}",
             f"📎 Из них получили методичку — {received} ({rate})",
             f"Всего получателей с учётом автовыдачи — {counts['recipients']}",
             "", f"🔗 Вступили по ссылкам бота — {joins['total']} чел."]
    for i, ref in enumerate(channels.values()):
        lines.append(f"• {ref} — {joins[f'c{i}']}")
    lines += ["", "Итог включает все каналы без повторов. Визит — сообщение или нажатие кнопки в личке."]
    menu = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=("✓ " if key == period else "") + label,
                              callback_data="stats:" + key) for key, label in periods.items()],
        [InlineKeyboardButton(text="◀️ В админку", callback_data="stats:back")],
    ])
    try:
        await c.message.edit_text("\n".join(lines), reply_markup=menu)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            raise
