import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot.services.bonus_payload import copy_reference, send_payload


class BonusPayloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_copy_preserves_message_and_does_not_override_caption(self):
        bot = SimpleNamespace(copy_message=AsyncMock(), send_document=AsyncMock())
        ref = copy_reference(123456, 95)
        await send_payload(bot, 987654, ref)
        bot.copy_message.assert_awaited_once_with(
            chat_id=987654, from_chat_id=123456, message_id=95,
        )
        bot.send_document.assert_not_awaited()

    async def test_old_file_id_still_delivers_document(self):
        bot = SimpleNamespace(copy_message=AsyncMock(), send_document=AsyncMock())
        await send_payload(bot, 987654, "old-file-id")
        bot.copy_message.assert_not_awaited()
        bot.send_document.assert_awaited_once_with(
            chat_id=987654, document="old-file-id",
            caption="🏀 Твой полезный материал от BASKETBALL CHALLENGE!",
        )

    async def test_reference_requires_private_chat_and_real_message_id(self):
        for chat, msg in ((-1001, 23), (123, 0), (0, 23)):
            with self.assertRaises(ValueError):
                copy_reference(chat, msg)
