import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

from aiogram.types import Message
from bot.database import bonus as store, stats
from bot.handlers import bonus, stats as handlers


class Statistics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(store, "LOCAL_DB", Path(folder) / "test.db"))
        self.enterContext(patch.object(store, "DB_ENABLED", False))
        self.enterContext(patch.object(bonus, "BONUS_CHAT_ID", "-1,-2"))
        await store.init_bonus()
        await stats.init_stats()
        await store.save_bonus(1, -1, "doc", "test", "primary")

    async def test_periods(self):
        now = datetime(2026, 2, 1, 21, tzinfo=timezone.utc)
        self.assertEqual(stats.today(now), 20260202)
        for day, uid in [("2025-12-31", 1), ("2026-01-02", 2),
                         ("2026-02-01", 3), ("2026-02-01", 4)]:
            await stats.activity(1, uid, at=datetime.fromisoformat(day).replace(tzinfo=timezone.utc))
        for uid in (4, 4):
            await stats.activity(1, uid, at=now)
            await stats.activity(1, uid, delivered=True, at=now)
        await stats.activity(1, 5, delivered=True, at=now)
        await stats.activity(2, 8, at=now)
        for period, visitors in zip(("day", "month", "year"), (1, 2, 3)):
            counts, _ = await stats.report(1, period, [], now)
            self.assertEqual(counts, dict(visitors=visitors, recipients=2, both=1))

    async def test_links_and_joins(self):
        bot = Obj(id=1, create_chat_invite_link=AsyncMock(return_value=Obj(invite_link="extra")))
        self.assertEqual(await bonus.extra_link(bot, -2), "extra")
        self.assertEqual(await bonus.extra_link(bot, -2), "extra")
        bot.create_chat_invite_link.assert_awaited_once()
        async def change(cid, uid, link, old="left", new="member"):
            await bonus.on_join(Obj(chat=Obj(id=cid), date=datetime.now(stats.MSK),
                invite_link=Obj(invite_link=link) if link else None,
                old_chat_member=Obj(status=old),
                new_chat_member=Obj(status=new, user=Obj(id=uid, is_bot=False))), bot)
        await change(-1, 7, "primary")
        await change(-2, 7, "extra")
        await change(-2, 8, "wrong")
        await change(-2, 9, None)
        await change(-2, 10, "extra", "member", "administrator")
        await change(-2, 11, None, "member", "left")
        await change(-2, 11, "extra")
        await change(-2, 7, "extra")
        _, joins = await stats.report(1, "day", [-1, -2])
        self.assertEqual(joins, dict(total=1, c0=1, c1=1))

    async def test_request(self):
        await stats.save_link(1, -2, "extra")
        event = Obj(chat=Obj(id=-2), from_user=Obj(id=7, is_bot=False),
                    invite_link=Obj(invite_link="extra"))
        bot = Obj(id=1, approve_chat_join_request=AsyncMock(side_effect=[False, True]))
        for expected in [0, 1]:
            await bonus.on_join_request(event, bot)
            _, joins = await stats.report(1, "day", [-2])
            self.assertEqual(joins["total"], expected)

    async def test_visit_and_admin(self):
        msg = Message.model_validate(dict(message_id=1, date=datetime.now(stats.MSK),
            chat=dict(id=42, type="private"), **{"from":dict(id=42, is_bot=False, first_name="A")}))
        bot = Obj(id=1)
        await handlers.track(AsyncMock(), msg, {"bot": bot})
        c = Obj(message=msg, from_user=msg.from_user, data="stats:day", answer=AsyncMock())
        with patch.object(Message, "edit_text", new_callable=AsyncMock) as edit:
            with patch.object(handlers, "ADMIN_IDS", set()):
                await handlers.show(c, bot)
                edit.assert_not_awaited()
            with patch.object(handlers, "ADMIN_IDS", {42}):
                await handlers.show(c, bot)
                self.assertIn("Заходили в бота — 1", edit.await_args.args[0])

    async def test_polling_routes(self):
        from aiogram import Bot, Dispatcher
        from aiogram.types import Update
        dp = Dispatcher()
        dp.message.outer_middleware(handlers.track)
        dp.callback_query.outer_middleware(handlers.track)
        dp.include_router(handlers.router)
        bot = Bot("1:dummy")
        self.addAsyncCleanup(bot.session.close)
        user = dict(id=42, is_bot=False, first_name="A")
        message = dict(message_id=1, date=datetime.now(stats.MSK),
                       chat=dict(id=42, type="private"), **{"from":user})
        await dp.feed_update(bot, Update(update_id=1, message=message))
        callback = dict(id="1", chat_instance="1", data="stats:month",
                        message=message, **{"from":user})
        with patch.object(handlers, "ADMIN_IDS", {42}), \
             patch.object(handlers.CallbackQuery, "answer", new_callable=AsyncMock), \
             patch.object(Message, "edit_text", new_callable=AsyncMock) as edit:
            await dp.feed_update(bot, Update(update_id=2, callback_query=callback))
            self.assertIn("Заходили в бота — 1", edit.await_args.args[0])
