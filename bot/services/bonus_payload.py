"""Store a reusable Telegram message reference without a DB migration.

Legacy records still contain a Telegram document file_id. New records contain
a tagged reference to a bot-created preview message in an admin's private chat.
"""
COPY_PREFIX = "copy:"


def copy_reference(chat_id: int, message_id: int) -> str:
    if chat_id <= 0 or message_id <= 0:
        raise ValueError("A private chat ID and positive message ID are required")
    return f"{COPY_PREFIX}{chat_id}:{message_id}"


async def send_payload(bot, chat_id: int, stored_payload: str):
    """Use Telegram-native message copy, preserving its rich content, if possible."""
    if stored_payload.startswith(COPY_PREFIX):
        source_chat, source_message = stored_payload[len(COPY_PREFIX):].split(":")
        return await bot.copy_message(
            chat_id=chat_id,
            from_chat_id=int(source_chat),
            message_id=int(source_message),
        )

    # A document uploaded with the previous version keeps working.
    return await bot.send_document(
        chat_id=chat_id, document=stored_payload,
        caption="🏀 Твой полезный материал от BASKETBALL CHALLENGE!",
    )
