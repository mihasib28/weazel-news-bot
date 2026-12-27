import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord

from weazel.client import WeazelBot
from weazel.config import Config
from weazel.database import Database, DuplicateReport, format_report_id
from weazel.delivery import Delivery
from weazel.embeds import report_embed
from weazel.evidence import EvidenceError, parse_links, save_uploads
from weazel.views.panel import DraftView, EvidenceModal, PanelView, StoryModal
from weazel.views.review import ReviewButton, is_manager, review_view

DATA = dict(reporter_name="Jane", ingame_name="Jane Doe", cid="ABC123",
            title="Bank heist", description="Robbers hit Fleeca.")


def upload(name, content=b"x", fail=False):
    read = AsyncMock(return_value=content)
    if fail:
        read.side_effect = discord.HTTPException(MagicMock(status=500, reason="x"), "boom")
    return NS(filename=name, size=len(content), read=read)


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        database_url = os.getenv("TEST_DATABASE_URL")
        if not database_url:
            self.skipTest("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = Database(database_url)
        await self.db.connect()

    async def asyncTearDown(self):
        await self.db.close()
        self.tmp.cleanup()

    async def make(self, data=DATA, files=()):
        return await self.db.create_report(1, "jane", data, "https://a.co/v", list(files), 1700000000)

    async def test_ids_and_duplicates(self):
        first = await self.make()
        self.assertEqual(format_report_id(first), "WN-0001")
        with self.assertRaises(DuplicateReport):
            await self.make({**DATA, "title": "  BANK   heist "})
        await self.db.change_status(first, "Rejected", 9, "boss")
        self.assertEqual(await self.make(), 2)  # resubmission after rejection

    async def test_concurrent_duplicate(self):
        results = await asyncio.gather(self.make(), self.make(), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, DuplicateReport) for r in results), 1)

    async def test_same_file_is_duplicate(self):
        item = dict(category="image", filename="a.png", path="a", size=1, sha256="abc")
        await self.make(files=[item])
        with self.assertRaises(DuplicateReport):
            await self.make({**DATA, "title": "Other"}, [item])

    async def test_status_rules_and_history(self):
        rid = await self.make()
        self.assertTrue(await self.db.change_status(rid, "Under Review", 9, "boss"))
        self.assertFalse(await self.db.change_status(rid, "Under Review", 9, "boss"))
        self.assertTrue(await self.db.change_status(rid, "Approved", 8, "chief"))
        self.assertFalse(await self.db.change_status(rid, "Rejected", 9, "boss"))
        self.assertEqual((await self.db.get_report(rid))["handled_by"], 8)
        self.assertEqual(len(await self.db.get_history(rid)), 3)
        self.assertEqual(await self.db.pending_notifications(), [rid])

    async def test_evidence(self):
        staging, files = await save_uploads({"image": [upload("../a b.PNG")]}, self.root, 100)
        self.assertEqual(Path(files[0]["path"]).parent, staging)
        for bad in ({"image": [upload("a.exe")]}, {"video": [upload("a.mp4", b"x" * 101)]}):
            with self.assertRaises(EvidenceError):
                await save_uploads(bad, self.root, 100)
        before = len(list(self.root.glob("staging-*")))
        with self.assertRaises(EvidenceError):
            await save_uploads({"image": [upload("a.png"), upload("b.png", fail=True)]}, self.root, 100)
        self.assertEqual(len(list(self.root.glob("staging-*"))), before)
        with self.assertRaises(EvidenceError):
            parse_links("javascript:alert(1)")

    async def test_delivery_retries_without_reposting(self):
        path = self.root / "a.png"
        path.write_bytes(b"x")
        rid = await self.make(files=[dict(category="image", filename="a.png", path=str(path),
                                          size=1, sha256="h")])
        channel = MagicMock(id=5)
        error = discord.HTTPException(MagicMock(status=500, reason="x"), "boom")
        channel.send = AsyncMock(side_effect=[NS(id=100), error, NS(id=101)])
        channel.get_partial_message.return_value = NS(id=100)
        bot = NS(db=self.db, secure_management_channel=AsyncMock(return_value=channel))
        delivery = Delivery(bot)
        self.assertFalse(await delivery.deliver(rid))
        self.assertTrue(await delivery.deliver(rid))
        self.assertEqual(channel.send.await_count, 3)
        self.assertEqual(await self.db.undelivered(), [])

    async def test_exposed_channel_holds_report(self):
        rid = await self.make()
        delivery = Delivery(NS(db=self.db, secure_management_channel=AsyncMock(return_value=None)))
        self.assertFalse(await delivery.deliver(rid))
        self.assertEqual(await self.db.undelivered(), [rid])

    async def test_closed_dms_fall_back(self):
        rid = await self.make()
        await self.db.change_status(rid, "Approved", 9, "boss")
        user = NS(send=AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no")))
        channel = NS(send=AsyncMock())
        bot = NS(db=self.db, fetch_user=AsyncMock(return_value=user), config=NS(reporter_channel_id=1),
                 get_text_channel=AsyncMock(return_value=channel))
        await Delivery(bot).notify(rid)
        channel.send.assert_awaited_once()
        self.assertEqual(await self.db.pending_notifications(), [])

    async def test_components_and_limits(self):
        self.assertTrue(PanelView().is_persistent())
        self.assertTrue(DraftView().is_persistent())
        self.assertTrue(review_view(1, "Pending").is_persistent())
        self.assertEqual(len(StoryModal().to_dict()["components"]), 5)
        self.assertEqual(len(EvidenceModal().to_dict()["components"]), 4)
        match = ReviewButton.__discord_ui_compiled_template__.fullmatch("wn:approve:12345")
        self.assertEqual(match["id"], "12345")
        rid = await self.make({k: "*" * n for k, n in
                               zip(DATA, (80, 80, 32, 150, 3000))})
        await self.db.change_status(rid, "Rejected", 9, "boss", "_" * 400)
        embed = report_embed(await self.db.get_report(rid), [])
        self.assertLessEqual(len(embed), 6000)
        self.assertTrue(all(len(f.value) <= 1024 for f in embed.fields))

    async def test_submit_flow_end_to_end(self):
        await self.db.save_draft(1, DATA)
        delivery = NS(deliver=AsyncMock(return_value=True))
        bot = NS(db=self.db, delivery=delivery, user_locks={1: asyncio.Lock()},
                 config=NS(evidence_dir=self.root / "ev"))
        user = MagicMock(id=1)
        user.__str__.return_value = "jane"
        interaction = NS(client=bot, user=user, filesize_limit=100,
                         response=MagicMock(defer=AsyncMock(), is_done=lambda: True),
                         followup=NS(send=AsyncMock()))
        modal = EvidenceModal()
        modal.images._values = [upload("a.png")]
        await modal.on_submit(interaction)
        delivery.deliver.assert_awaited_once_with(1)
        self.assertIn("WN-0001", interaction.followup.send.await_args.args[0])
        path = Path((await self.db.get_evidence(1))[0]["path"])
        self.assertEqual(path.parent.name, "WN-0001")
        self.assertTrue(path.is_file())
        await modal.on_submit(interaction)  # second click: draft already consumed
        delivery.deliver.assert_awaited_once()

    async def test_startup_registers_persistent_components(self):
        config = Config("t", 1, 2, frozenset({3}), True, os.environ["TEST_DATABASE_URL"],
                        self.root / "ev", self.root / "logs")
        bot = WeazelBot(config)
        async with bot:
            await bot.setup_hook()
            self.assertEqual(len(bot.persistent_views), 2)
            self.assertEqual(len(bot.tree.get_commands()), 2)

    def test_roles(self):
        self.assertTrue(is_manager(NS(roles=[NS(id=2)]), frozenset({2})))
        self.assertFalse(is_manager(NS(roles=[NS(id=3)]), frozenset({2})))
        self.assertFalse(is_manager(NS(), frozenset({2})))


if __name__ == "__main__":
    unittest.main()
