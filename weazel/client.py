from __future__ import annotations

import asyncio
import logging
from collections import defaultdict

import discord
from discord import app_commands
from discord.ext import tasks

from .commands import COMMANDS
from .config import Config
from .database import Database
from .delivery import Delivery
from .embeds import panel_embed
from .views.panel import DraftView, PanelView
from .views.review import ReviewButton

log = logging.getLogger(__name__)


class WeazelBot(discord.Client):
    def __init__(self, config: Config):
        # No privileged intents needed.
        super().__init__(intents=discord.Intents(guilds=True, guild_messages=True),
                         allowed_mentions=discord.AllowedMentions.none())
        self.config = config
        self.db = Database(config.database_url)
        self.delivery = Delivery(self)
        self.tree = app_commands.CommandTree(self)
        self.user_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._panel_lock = asyncio.Lock()

    async def setup_hook(self) -> None:
        await self.db.connect()
        self.config.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.add_view(PanelView())
        self.add_view(DraftView())
        self.add_dynamic_items(ReviewButton)
        for command in COMMANDS:
            self.tree.add_command(command)
        self.retry_loop.start()

    async def close(self) -> None:
        self.retry_loop.cancel()
        await super().close()
        await self.db.close()

    async def get_text_channel(self, channel_id: int) -> discord.TextChannel:
        channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError(f"Channel {channel_id} is not a text channel")
        return channel

    async def secure_management_channel(self) -> discord.TextChannel | None:
        """Return the management channel only if @everyone cannot view it."""
        try:
            channel = await self.get_text_channel(self.config.management_channel_id)
            everyone = channel.guild.default_role
            if self.config.lock_management_channel and channel.permissions_for(everyone).view_channel:
                await self._lock_channel(channel)
                channel = await self.fetch_channel(channel.id)
            if channel.permissions_for(channel.guild.default_role).view_channel:
                log.error("Management channel is visible to @everyone; holding reports. "
                          "Make it private (see README).")
                return None
            return channel
        except (discord.HTTPException, RuntimeError):
            log.exception("Management channel unavailable")
            return None

    async def _lock_channel(self, channel: discord.TextChannel) -> None:
        guild = channel.guild
        allow = discord.PermissionOverwrite(view_channel=True, read_message_history=True)
        try:
            # Grant access first so the bot can't lock itself out.
            await channel.set_permissions(guild.me, overwrite=discord.PermissionOverwrite(
                view_channel=True, send_messages=True, embed_links=True,
                attach_files=True, read_message_history=True))
            for role_id in self.config.management_role_ids:
                role = guild.get_role(role_id)
                if role:
                    await channel.set_permissions(role, overwrite=allow)
                else:
                    log.warning("Management role %s not found", role_id)
            hidden = channel.overwrites_for(guild.default_role)
            hidden.view_channel = False
            await channel.set_permissions(guild.default_role, overwrite=hidden)
            log.info("Management channel locked")
        except discord.Forbidden:
            log.error("Missing permission to lock the management channel")

    async def ensure_panel(self) -> None:
        async with self._panel_lock:
            channel = await self.get_text_channel(self.config.reporter_channel_id)
            stored = await self.db.get_setting("panel_message_id")
            if stored:
                try:
                    await channel.get_partial_message(int(stored)).edit(
                        embed=panel_embed(), view=PanelView())
                    return
                except discord.NotFound:
                    pass
            message = await channel.send(embed=panel_embed(), view=PanelView())
            await self.db.set_setting("panel_message_id", str(message.id))
            log.info("Posted the submission panel")

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s)", self.user, self.user.id)
        try:
            await self.ensure_panel()
        except (discord.HTTPException, RuntimeError):
            log.exception("Could not restore the panel; check channel ID and permissions")
        channel = await self.secure_management_channel()
        if channel:
            try:
                self.tree.copy_global_to(guild=channel.guild)
                await self.tree.sync(guild=channel.guild)
            except discord.HTTPException:
                log.exception("Slash command sync failed")
            for target, overwrite in channel.overwrites.items():
                if (overwrite.view_channel and target.id != self.user.id
                        and target.id not in self.config.management_role_ids):
                    log.warning("'%s' can also view the management channel", target)

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if payload.channel_id == self.config.reporter_channel_id:
            if str(payload.message_id) == await self.db.get_setting("panel_message_id"):
                try:
                    await self.ensure_panel()
                except discord.HTTPException:
                    log.exception("Could not repost the panel")

    @tasks.loop(minutes=2)
    async def retry_loop(self) -> None:
        try:
            for report_id in await self.db.undelivered():
                # Skip reports younger than a few seconds: their submit handler is still moving files.
                report = await self.db.get_report(report_id)
                if discord.utils.utcnow().timestamp() - report["submitted_at"] > 30:
                    await self.delivery.deliver(report_id)
            for report_id in await self.db.pending_notifications():
                await self.delivery.notify(report_id)
        except Exception:
            log.exception("Retry loop error")

    @retry_loop.before_loop
    async def before_retry(self) -> None:
        await self.wait_until_ready()
