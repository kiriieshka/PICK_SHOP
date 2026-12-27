from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def admin_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data="stats:day")],
        [InlineKeyboardButton(
            text="🔑 Сгенерировать ключ",
            callback_data="admin:generate",
        )],
        [InlineKeyboardButton(
            text="📎 Загрузить файл",
            callback_data="admin:bonus_upload",
        )],
    ])
