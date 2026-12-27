from __future__ import annotations

import discord
from discord import app_commands

from .database import format_report_id
from .views.review import is_manager


@app_commands.command(description="Show your recent Weazel News reports")
@app_commands.guild_only()
async def report_status(interaction: discord.Interaction):
    rows = await interaction.client.db.user_reports(interaction.user.id)
    lines = []
    for r in rows:
        title = discord.utils.escape_markdown(r["title"][:60])
        lines.append(f"**{format_report_id(r['id'])}** · {r['status']} · {title}")
    await interaction.response.send_message("\n".join(lines) or "You have no reports yet.",
                                            ephemeral=True)


@app_commands.command(description="Management: show the status history of a report")
@app_commands.describe(number="The number in the report ID, e.g. 12 for WN-0012")
@app_commands.guild_only()
async def report_history(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
    if not is_manager(interaction.user, interaction.client.config.management_role_ids):
        return await interaction.response.send_message("Not authorised.", ephemeral=True)
    rows = await interaction.client.db.get_history(number)
    lines = [f"<t:{r['changed_at']}:f> · **{r['new_status']}** by <@{r['actor_id']}>" for r in rows]
    await interaction.response.send_message(
        f"**{format_report_id(number)}**\n" + "\n".join(lines) if lines else "No such report.",
        ephemeral=True)


COMMANDS = (report_status, report_history)
