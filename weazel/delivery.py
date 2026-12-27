"""Post reports to management and notify reporters. Both are safe to retry."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from pathlib import Path

import discord

from .database import format_report_id
from .embeds import decision_embed, report_embed
from .views.review import review_view

log = logging.getLogger(__name__)


class Delivery:
    def __init__(self, bot):
        self.bot = bot
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def deliver(self, report_id: int) -> bool:
        async with self._locks[report_id]:
            try:
                return await self._deliver(report_id)
            except (discord.HTTPException, OSError, asyncio.TimeoutError):
                log.exception("Delivery of %s failed; will retry", format_report_id(report_id))
                return False

    async def _deliver(self, report_id: int) -> bool:
        db = self.bot.db
        report = await db.get_report(report_id)
        if not report or report["delivered"]:
            return bool(report)
        channel = await self.bot.secure_management_channel()
        if channel is None:
            return False  # never post into a channel that isn't private
        evidence = await db.get_evidence(report_id)
        rid = format_report_id(report_id)

        if report["message_id"]:
            message = channel.get_partial_message(report["message_id"])
        else:
            message = await channel.send(embed=report_embed(report, evidence),
                                         view=review_view(report_id, report["status"]))
            await db.set_report_message(report_id, message.id)

        # One file per message keeps every request under the upload limit.
        for item in evidence:
            if item["message_id"]:
                continue
            label = f"**{rid}** · {item['category']} evidence · `{item['filename']}`"
            path = Path(item["path"])
            reference = discord.MessageReference(message_id=message.id, channel_id=channel.id,
                                                 fail_if_not_exists=False)
            if not path.is_file():
                log.error("%s: evidence file missing: %s", rid, path)
                sent = await channel.send(f"⚠️ {label} is missing from server storage.", reference=reference)
            else:
                try:
                    sent = await channel.send(label, file=discord.File(path, filename=item["filename"]),
                                              reference=reference)
                except discord.HTTPException as exc:
                    if exc.status != 413 and exc.code != 40005:
                        raise
                    sent = await channel.send(
                        f"⚠️ {label} is too large for Discord. Saved on the server at `{path}`.",
                        reference=reference)
            await db.set_evidence_message(item["id"], sent.id)

        await db.mark_delivered(report_id)
        log.info("Delivered %s", rid)
        return True

    async def notify(self, report_id: int) -> None:
        async with self._locks[report_id]:
            report = await self.bot.db.get_report(report_id)
            if not report or not report["notify_pending"]:
                return
            rid = format_report_id(report_id)
            try:
                user = await self.bot.fetch_user(report["user_id"])
                await user.send(embed=decision_embed(report))
            except discord.Forbidden:
                # DMs closed: ping without revealing the decision publicly.
                try:
                    channel = await self.bot.get_text_channel(self.bot.config.reporter_channel_id)
                    await channel.send(
                        f"<@{report['user_id']}> there's an update on **{rid}**. "
                        "Run `/report_status` to see it.",
                        allowed_mentions=discord.AllowedMentions(users=True),
                    )
                except discord.HTTPException:
                    log.exception("%s: could not notify reporter", rid)
                    return
            except discord.NotFound:
                log.warning("%s: reporter account no longer exists", rid)
            except discord.HTTPException:
                log.exception("%s: notification failed; will retry", rid)
                return
            await self.bot.db.clear_notification(report_id)
