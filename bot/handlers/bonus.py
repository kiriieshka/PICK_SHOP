"""One bonus per primary channel. Require membership in every configured chat."""
import asyncio
import logging
from html import escape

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
from bot.database import bonus as store, stats
from bot.keyboards.admin import admin_menu
from bot.services.bonus_payload import copy_reference, send_payload

router = Router(name="subscriber_bonus")
log = logging.getLogger(__name__)
_upload_lock = asyncio.Lock()
_send_locks = [asyncio.Lock() for _ in range(64)]
_resolved_targets = {}


class BonusUpload(StatesGroup):
    document = State()


def is_member(member):
    return member.status in {"creator", "administrator", "member"} or (
        member.status == "restricted" and getattr(member, "is_member", False)
    )


def channels():
    return [s.strip() for s in BONUS_CHAT_ID.split(",") if s.strip()]


async def resolve(bot, ref):
    if ref.removeprefix("-").isdigit():
        return int(ref)
    key = (bot.id, ref.lower())
    if key not in _resolved_targets:
        _resolved_targets[key] = (await bot.get_chat(ref)).id
    return _resolved_targets[key]


async def target_id(bot: Bot):
    refs = channels()
    return await resolve(bot, refs[0]) if refs else None


async def targets(bot):
    result = {}
    for ref in channels():
        result.setdefault(await resolve(bot, ref), ref)
    if not result:
        raise ValueError("Укажи BONUS_CHAT_ID в переменных окружения.")
    return result


async def checked_target(bot: Bot):
    chats = await targets(bot)
    primary = next(iter(chats))
    for cid, ref in chats.items():
        own = await bot.get_chat_member(cid, bot.id)
        if own.status != "administrator":
            raise ValueError(f"Добавь бота администратором в {escape(ref)}.")
        if cid == primary and not getattr(own, "can_invite_users", False):
            raise ValueError("Разреши боту приглашать пользователей в первый канал.")
    return primary


async def extra_link(bot, cid):
    try:
        async with _upload_lock:
            url = await stats.link(bot.id, cid)
            if not url:
                url = await new_link(bot, cid)
                await stats.save_link(bot.id, cid, url)
            return url
    except Exception:
        log.exception("No tracked link for %s, using ordinary link", cid)
        return None


async def receive_menu(bot, missing, primary, link):
    rows = []
    for cid, ref in missing.items():
        label = ref
        url = link if cid == primary else await extra_link(bot, cid)
        if ref.startswith("@"):
            url = url or "https://t.me/" + ref[1:]
        else:
            chat = await bot.get_chat(cid)
            label = chat.title or ref
            if not url:
                url = ("https://t.me/" + chat.username if chat.username
                       else getattr(chat, "invite_link", None))
        if not url:
            raise ValueError(f"Нет ссылки для канала {cid}")
        rows.append([InlineKeyboardButton(text="➕ " + label[:50], url=url)])
    rows.append([InlineKeyboardButton(text="🔄 Проверить подписку", callback_data="bonus:get")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
    if await state.get_state() not in (None, BonusUpload.document.state):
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
        await c.message.answer("Проверь BONUS_CHAT_ID, права бота и базу данных.",
                               reply_markup=admin_menu())
        return
    await state.set_state(BonusUpload.document)
    info = ""
    if current:
        info = (f"\n\nТекущий материал: {escape(current['file_name'])}\n"
                f"Ссылка первого канала: {current['invite_link']}")
    await c.message.answer(
        "📎 Пришли файл или перешли одно готовое сообщение целиком. "
        "Оно заменит предыдущий материал для последующих выдач." + info,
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


async def new_link(bot, chat_id):
    invite = await bot.create_chat_invite_link(
        chat_id=chat_id, name="PICK_SHOP: бонус", creates_join_request=True,
    )
    return invite.invite_link


async def upload_message(message: Message, state: FSMContext, bot: Bot):
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await state.clear()
        await message.answer("Нет доступа.")
        return
    if message.media_group_id or message.has_protected_content or (
        message.text and message.text.lstrip().startswith("/")
    ):
        await message.answer("Пришли одно сообщение без защиты от копирования, "
                             "без команды или альбома.", reply_markup=upload_cancel_menu())
        return
    file_name = ((message.document.file_name or "Документ")
                 if message.document else "Оформленное сообщение")
    try:
        async with _upload_lock:
            chat_id = await checked_target(bot)
            current = await store.get_bonus(bot.id, chat_id)
            link = current["invite_link"] if current else None
            preview = await bot.copy_message(
                chat_id=message.chat.id, from_chat_id=message.chat.id,
                message_id=message.message_id,
            )
            payload = copy_reference(message.chat.id, preview.message_id)
            link = link or await new_link(bot, chat_id)
            await store.save_bonus(bot.id, chat_id, payload, file_name, link)
    except Exception:
        log.exception("Failed to save bonus message")
        await message.answer("Не удалось сохранить сообщение. Проверь права бота, "
                             "доступ к каналам и базе данных.", reply_markup=upload_cancel_menu())
        return
    await state.clear()
    await message.answer(
        f"✅ Материал сохранён: {escape(file_name)}\n\n"
        "Не удаляй сообщение выше. Бот копирует его для подписчиков.\n\n"
        f"Ссылка первого канала для заявок:\n{link}\n\n"
        "Для получения материала после подписки на все каналы отправь /file боту.",
        reply_markup=admin_menu(),
    )


async def deliver(bot, chat_id, user_id, private_chat_id, automatic=True, prompt=None):
    """All delivery paths check live membership inside the same user lock."""
    lock = _send_locks[hash((bot.id, chat_id, user_id)) % len(_send_locks)]
    async with lock:
        chats = await targets(bot)
        if chat_id != next(iter(chats)):
            return False
        current = await store.get_bonus(bot.id, chat_id)
        if not current:
            return False
        previous = await store.get_recipient(bot.id, chat_id, user_id)
        if automatic and previous and (previous["last_version"] or 0) >= current["version"]:
            return True
        missing = {}
        for cid, ref in chats.items():
            try:
                member = await bot.get_chat_member(cid, user_id)
            except TelegramAPIError as exc:
                log.error("BONUS: channel=%s id=%s getChatMember failed: %s", ref, cid, exc)
                if prompt is not None:
                    if user_id in ADMIN_IDS:
                        await prompt.answer(
                            f"Ошибка проверки {escape(ref)} ({cid}): {escape(str(exc))}. "
                            "Проверь права бота через /bonus_check."
                        )
                    else:
                        await prompt.answer("Бот временно не может проверить подписку. Попробуй позже.")
                return False
            if not is_member(member):
                missing[cid] = ref
        if missing:
            if prompt:
                menu = await receive_menu(bot, missing, chat_id, current["invite_link"])
                await prompt.answer("Подпишись на все каналы ниже и нажми «Проверить подписку».",
                                    reply_markup=menu)
            return False
        try:
            await send_payload(bot, private_chat_id, current["file_id"])
        except TelegramAPIError as exc:
            log.warning("Bonus delivery failed for %s: %s", user_id, type(exc).__name__)
            if prompt:
                await prompt.answer("Не удалось отправить файл. Попробуй /file позже.")
            return False
        await stats.activity(bot.id, user_id, delivered=True)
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
        if chat_id is None or not await store.get_bonus(bot.id, chat_id):
            await message.answer("Материал ещё не загружен. Попробуй позже.")
            return
        await store.request_bonus(bot.id, chat_id, user_id)
        await deliver(bot, chat_id, user_id, user_id, automatic=False, prompt=message)
    except Exception:
        log.exception("Failed to check bonus subscription")
        await message.answer("Не удалось проверить подписку. Попробуй позже.")


@router.message(F.chat.type == "private", Command("bonus_check"))
async def check_channels(message: Message, bot: Bot):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("Нет доступа.")
        return
    refs = channels()
    if not refs:
        await message.answer("BONUS_CHAT_ID пуст.")
        return
    for ref in refs:
        try:
            cid = await resolve(bot, ref)
            own = await bot.get_chat_member(cid, bot.id)
            if own.status != "administrator":
                result = "❌ Бот не администратор. Назначь его администратором канала."
            else:
                await bot.get_chat_member(cid, message.from_user.id)
                result = "✅ Проверка участников доступна."
                if not getattr(own, "can_invite_users", False):
                    result += " Для статистики разреши боту приглашать пользователей."
        except TelegramAPIError as exc:
            result = "❌ " + escape(str(exc))
        await message.answer(f"{escape(ref)} — {result}")


@router.message(F.chat.type == "private", Command("bonus_new_link"))
async def renew_link(message: Message, bot: Bot):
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
            link = await new_link(bot, chat_id)
            await store.replace_invite_link(bot.id, chat_id, link)
            try:
                await bot.revoke_chat_invite_link(chat_id=chat_id, invite_link=current["invite_link"])
            except TelegramAPIError:
                log.warning("Could not revoke previous bonus link")
        await message.answer(f"Новая ссылка первого канала:\n{link}\nЗамени ссылку в публикациях.",
                             reply_markup=admin_menu())
    except Exception:
        log.exception("Failed to renew bonus link")
        await message.answer("Не удалось создать ссылку. Проверь настройки и права бота.")


router.message.register(upload_message, BonusUpload.document, F.chat.type == "private")


@router.chat_join_request()
async def on_join_request(event: ChatJoinRequest, bot: Bot):
    if not event.invite_link or event.from_user.is_bot:
        return
    try:
        primary = await target_id(bot)
        if primary is None:
            return
        if event.chat.id != primary:
            cid = event.chat.id
            if cid not in await targets(bot) or await stats.link(bot.id, cid) != event.invite_link.invite_link:
                return
            uid = event.from_user.id
            if await bot.approve_chat_join_request(chat_id=cid, user_id=uid):
                await stats.membership(bot.id, cid, uid, True)
                recipient = await store.get_recipient(bot.id, primary, uid)
                if recipient and recipient["requested"]:
                    await deliver(bot, primary, uid, uid)
            return
        current = await store.get_bonus(bot.id, primary)
        if not current or event.invite_link.invite_link != current["invite_link"]:
            return
        uid = event.from_user.id
        # The temporary DM window closes on approval. Never send the payload here.
        try:
            await store.request_bonus(bot.id, primary, uid)
            username = (await bot.me()).username
            button = InlineKeyboardButton(text="Получить бонус",
                                          url=f"https://t.me/{username}?start=bonus")
            await bot.send_message(
                event.user_chat_id,
                "После одобрения заявки нажми «Получить бонус» и запусти бота "
                "или отправь /file. Бот проверит подписки на все каналы.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
            )
        except Exception:
            log.exception("Could not prepare bonus reminder")
        if await bot.approve_chat_join_request(chat_id=primary, user_id=uid):
            await stats.membership(bot.id, primary, uid, True)
            await deliver(bot, primary, uid, uid)
    except Exception:
        log.exception("Failed to process bonus join request")


@router.chat_member()
async def on_join(event: ChatMemberUpdated, bot: Bot):
    if not channels() or event.new_chat_member.user.is_bot:
        return
    if is_member(event.old_chat_member) == is_member(event.new_chat_member):
        return
    try:
        chats = await targets(bot)
        if event.chat.id not in chats:
            return
        primary = next(iter(chats))
        uid = event.new_chat_member.user.id
        cid = event.chat.id
        if not is_member(event.new_chat_member):
            await stats.membership(bot.id, cid, uid, False)
            return
        if event.invite_link:
            try:
                if cid == primary:
                    current = await store.get_bonus(bot.id, primary)
                    expected = current and current["invite_link"]
                else:
                    expected = await stats.link(bot.id, cid)
                if expected and event.invite_link.invite_link == expected:
                    await stats.membership(bot.id, cid, uid, True, event.date)
            except Exception:
                log.exception("Could not match invite link")
        recipient = await store.get_recipient(bot.id, primary, uid)
        if recipient and recipient["requested"]:
            await deliver(bot, primary, uid, uid)
    except Exception:
        log.exception("Failed to deliver bonus after subscription")
