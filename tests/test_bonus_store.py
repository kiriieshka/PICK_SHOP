import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot.database import bonus


class BonusStoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.mode = patch.object(bonus, "DB_ENABLED", False)
        self.path = patch.object(bonus, "LOCAL_DB", Path(self.temp.name) / "bonus.sqlite3")
        self.mode.start()
        self.path.start()
        self.addCleanup(self.mode.stop)
        self.addCleanup(self.path.stop)
        await bonus.init_bonus()

    async def test_empty_storage(self):
        self.assertIsNone(await bonus.get_bonus(1, -1001))
        self.assertIsNone(await bonus.get_recipient(1, -1001, 23))

    async def test_replace_file_and_keep_version(self):
        await bonus.save_bonus(1, -1001, "doc1", "one.pdf", "https://t.me/+one")
        first = await bonus.get_bonus(1, -1001)
        self.assertEqual(first["version"], 1)
        await bonus.save_bonus(1, -1001, "doc2", "two.zip", "https://t.me/+one")
        second = await bonus.get_bonus(1, -1001)
        self.assertEqual((second["file_id"], second["version"]), ("doc2", 2))
        self.assertEqual(second["invite_link"], first["invite_link"])

    async def test_renew_link_does_not_change_version(self):
        await bonus.save_bonus(1, -1001, "doc1", "one", "old")
        await bonus.replace_invite_link(1, -1001, "new")
        row = await bonus.get_bonus(1, -1001)
        self.assertEqual((row["invite_link"], row["version"]), ("new", 1))

    async def test_no_cross_bot_or_channel_leak(self):
        await bonus.save_bonus(1, -1001, "doc1", "one", "link")
        self.assertIsNone(await bonus.get_bonus(2, -1001))
        self.assertIsNone(await bonus.get_bonus(1, -1002))

    async def test_request_and_delivery_history(self):
        await bonus.request_bonus(1, -1001, 23)
        row = await bonus.get_recipient(1, -1001, 23)
        self.assertEqual((row["requested"], row["last_version"]), (1, 0))
        await bonus.mark_delivered(1, -1001, 23, 2)
        await bonus.mark_delivered(1, -1001, 23, 1)
        await bonus.request_bonus(1, -1001, 23)
        row = await bonus.get_recipient(1, -1001, 23)
        self.assertEqual((row["requested"], row["last_version"]), (1, 2))
        await bonus.mark_delivered(1, -1001, 24, 1)
        row = await bonus.get_recipient(1, -1001, 24)
        self.assertEqual((row["requested"], row["last_version"]), (0, 1))
        self.assertIsNone(await bonus.get_recipient(2, -1001, 23))

    async def test_copy_reference_persists_without_schema_change(self):
        from bot.services.bonus_payload import copy_reference
        ref = copy_reference(12345, 99)
        await bonus.save_bonus(1, -1001, "old-file", "old", "link")
        await bonus.save_bonus(1, -1001, ref, "Оформленное сообщение", "link")
        row = await bonus.get_bonus(1, -1001)
        self.assertEqual((row["file_id"], row["version"], row["invite_link"]), (ref, 2, "link"))
