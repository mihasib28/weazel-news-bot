from __future__ import annotations

import discord
from discord.utils import escape_markdown

from .database import format_report_id

COLOURS = {"Pending": 0xF1C40F, "Under Review": 0x3498DB, "Approved": 0x2ECC71, "Rejected": 0xE74C3C}
BRAND = 0xC8102E


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def clean(text: str, limit: int) -> str:
    return clip(escape_markdown(text), limit)


def panel_embed() -> discord.Embed:
    return discord.Embed(
        title="📰 Weazel News · Reporter Desk",
        description=(
            "Got a story? Press **Submit a Report**.\n\n"
            "**1.** Fill in your details and the story.\n"
            "**2.** Upload evidence, or paste links for large videos.\n\n"
            "You'll be notified when management decides."
        ),
        colour=BRAND,
    )


def report_embed(report, evidence) -> discord.Embed:
    rid = format_report_id(report["id"])
    embed = discord.Embed(
        title=clean(report["title"], 256),
        description=clean(report["description"], 3500),
        colour=COLOURS[report["status"]],
    )
    embed.set_author(name=f"Weazel News · {rid}")
    embed.add_field(name="Reporter", value=clean(report["reporter_name"], 200))
    embed.add_field(name="In-game Name", value=clean(report["ingame_name"], 200))
    embed.add_field(name="CID", value=clean(report["cid"], 100))
    embed.add_field(
        name="Discord",
        value=f"<@{report['user_id']}>\n{clean(report['username'], 100)}\n`{report['user_id']}`",
    )
    embed.add_field(name="Submitted", value=f"<t:{report['submitted_at']}:F>")
    counts = {c: sum(e["category"] == c for e in evidence) for c in ("image", "video", "additional")}
    embed.add_field(
        name="Evidence files",
        value=f"Images: {counts['image']}\nVideos: {counts['video']}\nAdditional: {counts['additional']}",
    )
    if report["links"]:
        embed.add_field(name="Links", value=clip(report["links"], 1000), inline=False)
    status = f"**{report['status']}**"
    if report["handled_by"]:
        status += f" by <@{report['handled_by']}> <t:{report['handled_at']}:f>"
    embed.add_field(name="Status", value=status, inline=False)
    if report["reason"]:
        embed.add_field(name="Reason", value=clean(report["reason"], 500), inline=False)
    return embed


def decision_embed(report) -> discord.Embed:
    embed = discord.Embed(
        title=f"Report {format_report_id(report['id'])} {report['status'].lower()}",
        description=clean(report["title"], 300),
        colour=COLOURS[report["status"]],
    )
    if report["reason"]:
        embed.add_field(name="Reason", value=clean(report["reason"], 500))
    return embed
