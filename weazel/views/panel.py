"""The permanent button and the two-step submission flow."""
from __future__ import annotations

import logging
import shutil
import time

import discord

from ..database import DuplicateReport, format_report_id
from ..evidence import EvidenceError, parse_links, save_uploads

log = logging.getLogger(__name__)

FIELDS = (
    # key, label, max length, style
    ("reporter_name", "Reporter Name", 80, discord.TextStyle.short),
    ("ingame_name", "In-game Name", 80, discord.TextStyle.short),
    ("cid", "CID", 32, discord.TextStyle.short),
    ("title", "News Title", 150, discord.TextStyle.short),
    ("description", "News Description", 3000, discord.TextStyle.paragraph),
)


async def reply(interaction: discord.Interaction, text: str, **kwargs) -> None:
    send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await send(text, ephemeral=True, **kwargs)


class SafeView(discord.ui.View):
    async def on_error(self, interaction, error, item) -> None:
        log.error("View error (%s)", item, exc_info=error)
        await reply(interaction, "Something went wrong. Please try again.")


class SafeModal(discord.ui.Modal):
    async def on_error(self, interaction, error) -> None:
        log.error("Modal error", exc_info=error)
        await reply(interaction, "Something went wrong. Your draft is saved, so please try again.")


class PanelView(SafeView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Submit a Report", emoji="📰", style=discord.ButtonStyle.danger,
                       custom_id="wn:panel:submit")
    async def submit(self, interaction: discord.Interaction, button: discord.ui.Button):
        draft = await interaction.client.db.get_draft(interaction.user.id)
        await interaction.response.send_modal(StoryModal(draft))


class StoryModal(SafeModal, title="Weazel News Report (Step 1 of 2)"):
    def __init__(self, draft=None):
        super().__init__()
        self.inputs: dict[str, discord.ui.TextInput] = {}
        for key, label, length, style in FIELDS:
            text = discord.ui.TextInput(max_length=length, style=style,
                                        default=draft[key] if draft else None)
            self.inputs[key] = text
            self.add_item(discord.ui.Label(text=label, component=text))

    async def on_submit(self, interaction: discord.Interaction):
        data = {key: item.value.strip() for key, item in self.inputs.items()}
        if not all(data.values()):
            return await reply(interaction, "Fields can't be blank. Press Submit a Report again.")
        db = interaction.client.db
        await db.save_draft(interaction.user.id, data)
        duplicate = await db.find_duplicate(data["title"], data["description"])
        if duplicate:
            return await reply(
                interaction, f"This story was already submitted as **{format_report_id(duplicate)}**.")
        await reply(interaction, "Step 1 saved. Now add your evidence.", view=DraftView())


class DraftView(SafeView):
    """Persistent: the draft is looked up by whoever clicks."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Upload Evidence", emoji="📎", style=discord.ButtonStyle.primary,
                       custom_id="wn:draft:upload")
    async def upload(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await interaction.client.db.get_draft(interaction.user.id):
            return await reply(interaction, "No draft found. Press Submit a Report to start.")
        await interaction.response.send_modal(EvidenceModal())

    @discord.ui.button(label="Discard", style=discord.ButtonStyle.secondary, custom_id="wn:draft:discard")
    async def discard(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.client.db.delete_draft(interaction.user.id)
        await interaction.response.edit_message(content="Draft discarded.", view=None)


class EvidenceModal(SafeModal, title="Evidence (Step 2 of 2)"):
    def __init__(self):
        super().__init__()
        self.images = discord.ui.FileUpload(required=False, min_values=0, max_values=5)
        self.videos = discord.ui.FileUpload(required=False, min_values=0, max_values=3)
        self.extra = discord.ui.FileUpload(required=False, min_values=0, max_values=5)
        self.links = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False,
                                          max_length=1000, placeholder="https://…")
        for text, hint, component in (
            ("Image Evidence", "Up to 5 images", self.images),
            ("Video Footage", "Up to 3 videos; use a link if too large", self.videos),
            ("Additional Evidence", "Up to 5 other files", self.extra),
            ("Evidence Links", "One URL per line", self.links),
        ):
            self.add_item(discord.ui.Label(text=text, description=hint, component=component))

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        bot, user = interaction.client, interaction.user
        async with bot.user_locks[user.id]:  # blocks double submissions
            draft = await bot.db.get_draft(user.id)
            if not draft:
                return await reply(interaction, "That draft was already submitted or discarded.")
            staging = None
            try:
                links = parse_links(self.links.value)
                uploads = {"image": self.images.values, "video": self.videos.values,
                           "additional": self.extra.values}
                if not links and not any(uploads.values()):
                    raise EvidenceError("Attach at least one file or paste at least one link.")
                staging, files = await save_uploads(uploads, bot.config.evidence_dir,
                                                    interaction.filesize_limit)
                report_id = await bot.db.create_report(
                    user.id, str(user), dict(draft), links, files, int(time.time()))
            except EvidenceError as exc:
                return await reply(interaction, f"⚠️ {exc}", view=DraftView())
            except DuplicateReport as exc:
                shutil.rmtree(staging, ignore_errors=True)
                return await reply(
                    interaction,
                    f"Duplicate: this story or one of its files is already in **{exc}**.",
                    view=DraftView())
            except Exception:
                if staging:
                    shutil.rmtree(staging, ignore_errors=True)
                raise

        rid = format_report_id(report_id)
        final = bot.config.evidence_dir / rid
        try:
            if final.exists():  # left over from an old database
                final = bot.config.evidence_dir / f"{rid}-{staging.name[-8:]}"
            staging.rename(final)
            await bot.db.set_evidence_path(report_id, str(staging), str(final))
        except OSError:
            log.exception("%s: could not rename evidence folder", rid)

        if await bot.delivery.deliver(report_id):
            await reply(interaction, f"✅ Submitted as **{rid}**.")
        else:
            await reply(interaction, f"✅ Saved as **{rid}**. Delivery to management is delayed "
                                     "and will retry automatically. Don't resubmit.")
