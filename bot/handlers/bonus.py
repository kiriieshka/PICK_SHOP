"""Bonus file delivery inside the existing PICK_SHOP bot."""
import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, ChatJoinRequest, ChatMemberUpdated,
    InlineKeyboardButton, InlineKeyboardMarkup, Message,
)

from config import ADMIN_IDS, BONUS_CHAT_ID
from bot.database import bonus as store
from bot.keyboards.admin import admin_menu
from bot.services.bonus_payload import copy_reference, send_payload

router = Router(name="subscriber_bonus")
log = logging.getLogger(__name__)
# Serialise simultaneous uploads; stripe delivery locks to avoid unbounded
# lock growth and duplicate sends from a join request + membership update.
_upload_lock = asyncio.Lock()
_send_locks = [asyncio.Lock() for _ in range(64)]
_resolved_targets = {}


class BonusUpload(StatesGroup):
    document = State()


def is_member(member):
    return member.status in {"creator", "administrator", "member"} or (
        member.status == "restricted" and member.is_member
    )


async def target_id(bot: Bot):
    if not BONUS_CHAT_ID:
        return None
    if BONUS_CHAT_ID.lstrip("-").isdigit():
        return int(BONUS_CHAT_ID)
    if bot.id not in _resolved_targets:
        chat = await bot.get_chat(BONUS_CHAT_ID)
        _resolved_targets[bot.id] = chat.id
    return _resolved_targets[bot.id]


async def checked_target(bot: Bot):
    chat_id = await target_id(bot)
    if chat_id is None:
        raise ValueError("Укажи BONUS_CHAT_ID в переменных окружения.")
    own = await bot.get_chat_member(chat_id, bot.id)
    if own.status != "administrator" or not getattr(own, "can_invite_users", False):
        raise ValueError(
            "Добавь бота администратором нужного канала/группы "
            "и разреши приглашать пользователей."
        )
    return chat_id


def receive_menu(invite_link):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Подписаться", url=invite_link)],
        [InlineKeyboardButton(text="🔄 Проверить подписку", callback_data="bonus:get")],
    ])


def upload_cancel_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Отмена", callback_data="bonus:cancel")]
    ])


@router.callback_query(F.data == "admin:bonus_upload")
async def upload_prompt(c: CallbackQuery, state: FSMContext, bot: Bot):
    if c.from_user.id not in ADMIN_IDS:
        await c.answer("Нет доступа.", show_alert=True)
        return
    if not isinstance(c.message, Message) or c.message.chat.type != "private":
        await c.answer("Открой /admin в личном чате с ботом.", show_alert=True)
        return
    current_state = await state.get_state()
    if current_state not in (None, BonusUpload.document.state):
        await c.answer("Сначала заверши текущее действие.", show_alert=True)
        return
    await c.answer()
    try:
        chat_id = await checked_target(bot)
        current = await store.get_bonus(bot.id, chat_id)
    except ValueError as exc:
        await c.message.answer(str(exc), reply_markup=admin_menu())
        return
    except Exception:
        log.exception("Failed to prepare bonus upload")
        await c.message.answer(
            "Не удалось проверить канал/группу или базу данных. Проверь BONUS_CHAT_ID и права бота.",
            reply_markup=admin_menu(),
        )
        return

    await state.set_state(BonusUpload.document)
    current_info = ""
    if current:
        current_info = (
            f"\n\nТекущий материал: {current['file_name']}\n"
            f"Ссылка для новых подписчиков: {current['invite_link']}"
        )
    await c.message.answer(
        "📎 Пришли файл или перешли одно готовое сообщение целиком.\n"
        "Текст, PDF, изображения, таблицы и оформление будут скопированы средствами Telegram.\n"
        "Новый материал заменит предыдущий для последующих выдач." + current_info,
        reply_markup=upload_cancel_menu(),
    )


@router.callback_query(F.data == "bonus:cancel")
async def upload_cancel_callback(c: CallbackQuery, state: FSMContext):
    if c.from_user.id not in ADMIN_IDS:
        await c.answer("Нет доступа.", show_alert=True)
        return
    if not isinstance(c.message, Message) or c.message.chat.type != "private":
        await c.answer()
        return
    if await state.get_state() == BonusUpload.document.state:
        await state.clear()
    await c.answer("Загрузка отменена.")
    await c.message.answer("Админ-панель", reply_markup=admin_menu())


@router.message(BonusUpload.document, F.chat.type == "private", Command("cancel_file", "admin"))
async def upload_cancel_message(message: Message, state: FSMContext):
    await state.clear()
    if message.from_user.id in ADMIN_IDS:
        await message.answer("Загрузка отменена.", reply_markup=admin_menu())


async def upload_message(message: Message, state: FSMContext, bot: Bot):
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await state.clear()
        await message.answer("Нет доступа.")
        return
    if message.media_group_id:
        await message.answer(
            "Нужно одно готовое сообщение, а не альбом или несколько отдельных сообщений.",
            reply_markup=upload_cancel_menu(),
        )
        return
    if message.has_protected_content:
        await message.answer(
            "Telegram запрещает копировать это сообщение. Пришли разрешённый материал.",
            reply_markup=upload_cancel_menu(),
        )
        return
    if message.text and message.text.lstrip().startswith("/"):
        await message.answer(
            "Перешли готовое сообщение или нажми «Отмена».",
            reply_markup=upload_cancel_menu(),
        )
        return

    file_name = (
        message.document.file_name or "Документ"
        if message.document else "Оформленное сообщение"
    )
    try:
        async with _upload_lock:
            chat_id = await checked_target(bot)
            current = await store.get_bonus(bot.id, chat_id)
            link = current["invite_link"] if current else None

            # Copy the whole received message back to the admin first.
            # This acts as a visual preview and a bot-owned reusable source.
            # No parsing of rich-message internals or caption override.
            preview = await bot.copy_message(
                chat_id=message.chat.id,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
            )
            payload = copy_reference(message.chat.id, preview.message_id)

            if not link:
                invite = await bot.create_chat_invite_link(
                    chat_id=chat_id, name="PICK_SHOP: бонус",
                    creates_join_request=True,
                )
                link = invite.invite_link

            await store.save_bonus(bot.id, chat_id, payload, file_name, link)
    except Exception:
        log.exception("Failed to save bonus message")
        await message.answer(
            "Не удалось скопировать и сохранить сообщение. "
            "Проверь, что Telegram разрешает его копировать, и настройки канала/базы. "
            "Предыдущий материал не заменён. Можно повторить загрузку или нажать «Отмена».",
            reply_markup=upload_cancel_menu(),
        )
        return

    await state.clear()
    await message.answer(
        f"✅ Материал сохранён: {file_name}\n\n"
        "Сообщение выше — образец выдачи подписчикам. "
        "Не удаляй его из чата с ботом: это источник для копирования.\n\n"
        "Ссылка для автоматической выдачи новым подписчикам:\n"
        f"{link}\n\n"
        "Пользователь подаёт заявку — бот отправляет сохранённое сообщение в ЛС "
        "и принимает заявку. Старые подписчики могут написать /file в личном чате с ботом.",
        reply_markup=admin_menu(),
    )


async def deliver(bot, chat_id, user_id, private_chat_id, automatic=True):
    """Send the latest stored message or legacy document, without automatic duplicates."""
    lock = _send_locks[hash((bot.id, chat_id, user_id)) % len(_send_locks)]
    async with lock:
        current = await store.get_bonus(bot.id, chat_id)
        if not current:
            return False
        previous = await store.get_recipient(bot.id, chat_id, user_id)
        if automatic and previous and previous["last_version"] >= current["version"]:
            return True

        try:
            await send_payload(bot, private_chat_id, current["file_id"])
        except TelegramAPIError as exc:
            log.warning("Bonus delivery failed for user %s: %s", user_id, type(exc).__name__)
            return False
        await store.mark_delivered(bot.id, chat_id, user_id, current["version"])
        return True


@router.message(F.chat.type == "private", Command("file"))
@router.message(F.chat.type == "private", CommandStart(deep_link=True, magic=F.args == "bonus"))
async def get_file_command(message: Message, bot: Bot):
    await get_file(message, bot, message.from_user.id)


@router.callback_query(F.data == "bonus:get")
async def get_file_callback(c: CallbackQuery, bot: Bot):
    await c.answer()
    if isinstance(c.message, Message) and c.message.chat.type == "private":
        await get_file(c.message, bot, c.from_user.id)


async def get_file(message: Message, bot: Bot, user_id: int):
    try:
        chat_id = await target_id(bot)
        current = await store.get_bonus(bot.id, chat_id) if chat_id is not None else None
        if not current:
            await message.answer("Материал ещё не загружен. Попробуй позже.")
            return
        await store.request_bonus(bot.id, chat_id, user_id)
        membership = await bot.get_chat_member(chat_id, user_id)
        if not is_member(membership):
            await message.answer(
                "Подпишись на канал, чтобы получить полезный файл. "
                "Если вступаешь по кнопке ниже, бот пришлёт его автоматически.",
                reply_markup=receive_menu(current["invite_link"]),
            )
            return
        delivered = await deliver(bot, chat_id, user_id, user_id, automatic=False)
        if not delivered:
            await message.answer("Не удалось отправить файл. Попробуй /file позже.")
    except Exception:
        log.exception("Failed to check bonus subscription")
        await message.answer("Не удалось проверить подписку. Попробуй позже.")


@router.message(F.chat.type == "private", Command("bonus_new_link"))
async def renew_link(message: Message, bot: Bot):
    """Explicit admin-only recovery if the dedicated link was revoked."""
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("Нет доступа.")
        return
    try:
        async with _upload_lock:
            chat_id = await checked_target(bot)
            current = await store.get_bonus(bot.id, chat_id)
            if not current:
                await message.answer("Сначала загрузи файл через /admin.")
                return
            invite = await bot.create_chat_invite_link(
                chat_id=chat_id, name="PICK_SHOP: бонус", creates_join_request=True,
            )
            await store.replace_invite_link(bot.id, chat_id, invite.invite_link)
            try:
                await bot.revoke_chat_invite_link(
                    chat_id=chat_id, invite_link=current["invite_link"],
                )
            except TelegramAPIError:
                log.warning("Previous bonus link could not be revoked; it may already be revoked.")
        await message.answer(
            f"Новая ссылка для автоматической выдачи:\n{invite.invite_link}\n"
            "Замени старую ссылку в публикациях.",
            reply_markup=admin_menu(),
        )
    except Exception:
        log.exception("Failed to renew bonus link")
        await message.answer("Не удалось создать новую ссылку. Проверь настройки и права бота.")


# Register the state catch-all after command handlers. It accepts rich
# messages even when the installed aiogram version does not expose a
# dedicated rich_message content filter; copyMessage needs only the IDs.
router.message.register(upload_message, BonusUpload.document, F.chat.type == "private")


@router.chat_join_request()
async def on_join_request(event: ChatJoinRequest, bot: Bot):
    # A dedicated invite link is the user's explicit request for the file.
    # Do not automatically approve other invitations or unrelated chats.
    if not BONUS_CHAT_ID or event.from_user.is_bot:
        return
    try:
        chat_id = await target_id(bot)
        if event.chat.id != chat_id or not event.invite_link:
            return
        current = await store.get_bonus(bot.id, chat_id)
        if not current or event.invite_link.invite_link != current["invite_link"]:
            return

        # Telegram's special chat ID can be used only before the request
        # is processed, normally within five minutes after the request.
        # If delivery fails, still accept the user and offer /file as fallback.
        try:
            await deliver(bot, chat_id, event.from_user.id, event.user_chat_id)
        except Exception:
            log.exception("Bonus delivery bookkeeping failed")

        await bot.approve_chat_join_request(chat_id=chat_id, user_id=event.from_user.id)
    except Exception:
        log.exception("Failed to process bonus join request")


@router.chat_member()
async def on_join(event: ChatMemberUpdated, bot: Bot):
    # For ordinary joins, only contact users who explicitly requested /file
    # beforehand. Telegram does not allow cold DMs to all channel members.
    if not BONUS_CHAT_ID or event.new_chat_member.user.is_bot:
        return
    if is_member(event.old_chat_member) or not is_member(event.new_chat_member):
        return
    try:
        chat_id = await target_id(bot)
        if event.chat.id != chat_id:
            return
        uid = event.new_chat_member.user.id
        recipient = await store.get_recipient(bot.id, chat_id, uid)
        if recipient and recipient["requested"] and is_member(
            await bot.get_chat_member(chat_id, uid)
        ):
            await deliver(bot, chat_id, uid, uid)
    except Exception:
        log.exception("Failed to deliver bonus after subscription")
