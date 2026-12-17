import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

HAS_AIOGRAM = importlib.util.find_spec("aiogram") is not None
if HAS_AIOGRAM:
    from bot.handlers import bonus


@unittest.skipUnless(HAS_AIOGRAM, "aiogram unavailable in test environment")
class BonusHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_join_delivers_before_approval(self):
        trace = []

        async def send(*args, **kwargs):
            trace.append("send")
            self.assertEqual(kwargs["chat_id"], 987)

        async def approve(*args, **kwargs):
            trace.append("approve")
            self.assertEqual(kwargs["user_id"], 123)

        doc = {"file_id": "doc", "version": 1, "invite_link": "link"}
        bot = SimpleNamespace(
            id=5, send_document=AsyncMock(side_effect=send),
            approve_chat_join_request=AsyncMock(side_effect=approve),
        )
        event = SimpleNamespace(
            chat=SimpleNamespace(id=-1001),
            from_user=SimpleNamespace(id=123, is_bot=False),
            user_chat_id=987,
            invite_link=SimpleNamespace(invite_link="link"),
        )
        with patch.object(bonus, "BONUS_CHAT_ID", "-1001"), \
             patch.object(bonus.store, "get_bonus", AsyncMock(return_value=doc)), \
             patch.object(bonus.store, "get_recipient", AsyncMock(return_value=None)), \
             patch.object(bonus.store, "mark_delivered", AsyncMock()):
            # Avoid cross-test loop binding of locks in this isolated test.
            await bonus.on_join_request(event, bot)
        self.assertEqual(trace, ["send", "approve"])

    async def test_unrelated_invite_not_processed(self):
        bot = SimpleNamespace(id=5, approve_chat_join_request=AsyncMock())
        event = SimpleNamespace(
            chat=SimpleNamespace(id=-1001),
            from_user=SimpleNamespace(id=123, is_bot=False),
            invite_link=SimpleNamespace(invite_link="other"),
        )
        with patch.object(bonus, "BONUS_CHAT_ID", "-1001"), \
             patch.object(bonus.store, "get_bonus", AsyncMock(return_value={"invite_link": "link"})):
            await bonus.on_join_request(event, bot)
        bot.approve_chat_join_request.assert_not_awaited()

    async def test_nonmember_cannot_retrieve_document(self):
        bot = SimpleNamespace(
            id=5,
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="left")),
            send_document=AsyncMock(),
        )
        message = SimpleNamespace(answer=AsyncMock())
        with patch.object(bonus, "BONUS_CHAT_ID", "-1001"), \
             patch.object(bonus.store, "get_bonus", AsyncMock(return_value={
                "invite_link": "https://t.me/+test", "file_id": "doc", "version": 1,
             })), patch.object(bonus.store, "request_bonus", AsyncMock()):
            await bonus.get_file(message, bot, 123)
        bot.send_document.assert_not_awaited()
        message.answer.assert_awaited_once()

    async def test_automatic_delivery_deduplicates(self):
        bot = SimpleNamespace(id=5, send_document=AsyncMock())
        with patch.object(bonus.store, "get_bonus", AsyncMock(return_value={
            "file_id": "doc", "version": 2,
        })), patch.object(bonus.store, "get_recipient", AsyncMock(return_value={
            "last_version": 2,
        })):
            self.assertTrue(await bonus.deliver(bot, -1001, 123, 123))
        bot.send_document.assert_not_awaited()
