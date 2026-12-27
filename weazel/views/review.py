"""Approve / Reject / Under Review. DynamicItem keeps them working after restarts."""
from __future__ import annotations

import logging

import discord

from ..database import format_report_id
from ..embeds import report_embed

log = logging.getLogger(__name__)

ACTIONS = {
    "approve": ("Approve", "Approved", discord.ButtonStyle.success),
    "reject": ("Reject", "Rejected", discord.ButtonStyle.danger),
    "review": ("Under Review", "Under Review", discord.ButtonStyle.primary),
}


def is_manager(user, role_ids: frozenset[int]) -> bool:
    return any(role.id in role_ids for role in getattr(user, "roles", []))


async def apply_status(interaction: discord.Interaction, report_id: int, status: str,
                       reason: str | None = None) -> None:
    bot, rid = interaction.client, format_report_id(report_id)
    await interaction.response.defer(ephemeral=True, thinking=True)
    changed = await bot.db.change_status(
        report_id, status, interaction.user.id, str(interaction.user), reason)
    report = await bot.db.get_report(report_id)
    if not report:
        return await interaction.followup.send("That report isn't in the database.", ephemeral=True)

    if report["message_id"]:  # also repairs a stale card when nothing changed
        try:
            channel = await bot.get_text_channel(bot.config.management_channel_id)
            await channel.get_partial_message(report["message_id"]).edit(
                embed=report_embed(report, await bot.db.get_evidence(report_id)),
                view=review_view(report_id, report["status"]))
        except discord.HTTPException:
            log.exception("%s: could not update the report card", rid)

    if not changed:
        return await interaction.followup.send(f"{rid} is already **{report['status']}**.", ephemeral=True)
    log.info("%s -> %s by %s (%s)", rid, status, interaction.user, interaction.user.id)
    await interaction.followup.send(f"{rid} marked **{status}**.", ephemeral=True)
    await bot.delivery.notify(report_id)


class RejectModal(discord.ui.Modal, title="Reject report"):
    def __init__(self, report_id: int):
        super().__init__()
        self.report_id = report_id
        self.reason = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False,
                                           max_length=400)
        self.add_item(discord.ui.Label(text="Reason (sent to the reporter)", component=self.reason))

    async def on_submit(self, interaction: discord.Interaction):
        if not is_manager(interaction.user, interaction.client.config.management_role_ids):
            return await interaction.response.send_message("Not authorised.", ephemeral=True)
        await apply_status(interaction, self.report_id, "Rejected", self.reason.value.strip() or None)

    async def on_error(self, interaction, error) -> None:
        log.error("Reject modal failed", exc_info=error)


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"wn:(?P<action>approve|reject|review):(?P<id>[0-9]+)"):
    def __init__(self, action: str, report_id: int, disabled: bool = False):
        label, _, style = ACTIONS[action]
        super().__init__(discord.ui.Button(label=label, style=style, disabled=disabled,
                                           custom_id=f"wn:{action}:{report_id}"))
        self.action, self.report_id = action, report_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        config = interaction.client.config
        if (interaction.channel_id != config.management_channel_id
                or not is_manager(interaction.user, config.management_role_ids)):
            return await interaction.response.send_message(
                "You aren't authorised to review reports.", ephemeral=True)
        try:
            if self.action == "reject":
                await interaction.response.send_modal(RejectModal(self.report_id))
            else:
                await apply_status(interaction, self.report_id, ACTIONS[self.action][1])
        except Exception:
            log.exception("Review button failed for %s", format_report_id(self.report_id))
            send = (interaction.followup.send if interaction.response.is_done()
                    else interaction.response.send_message)
            await send("Something went wrong. Check the bot log.", ephemeral=True)


def review_view(report_id: int, status: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    final = status in ("Approved", "Rejected")
    for action in ACTIONS:
        disabled = final or (action == "review" and status == "Under Review")
        view.add_item(ReviewButton(action, report_id, disabled))
    return view
