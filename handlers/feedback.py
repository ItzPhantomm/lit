from __future__ import annotations

import os
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import BOT_NAME, OWNER_IDS, OWNER_NAME, PROFILE_URL, watermark_line
from core.ui import COLOR_BASE, COLOR_ERR, COLOR_OK, cv2_card, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

FEEDBACK_CHANNEL_ID = int(os.getenv("FEEDBACK_CHANNEL_ID", "1583784373977747559"))

_KIND_LABELS = {
    "suggestion": "Suggestion",
    "bug": "Bug Report",
    "feedback": "Feedback",
}


def _can_review(interaction: discord.Interaction) -> bool:
    if interaction.user.id in OWNER_IDS:
        return True
    if isinstance(interaction.user, discord.Member):
        perms = interaction.user.guild_permissions
        return perms.manage_guild or perms.administrator
    return False


def _build_decision_dm(
    kind: str,
    title: str,
    item_id: int,
    decision: str,
    note: str | None,
) -> discord.ui.LayoutView:
    label = _KIND_LABELS.get(kind, "Submission")
    if decision == "accepted":
        heading = f"### Your {label.lower()} was accepted!"
        sub = (
            f"-# Thanks for helping improve **{BOT_NAME}** — we liked this one and will be adding it shortly.\n"
            f"-# **Item:** `#{item_id}` · **{trunc(title, 100)}**\n"
            f"-# **Status:** Accepted"
        )
        wm = f"accepted · #{item_id}"
        accent = COLOR_OK
    else:
        heading = f"### Update on your {label.lower()}"
        sub = (
            f"-# Thanks for taking the time to share this with **{BOT_NAME}**.\n"
            f"-# **Item:** `#{item_id}` · **{trunc(title, 100)}**\n"
            f"-# **Status:** Not planned for now"
        )
        wm = f"declined · #{item_id}"
        accent = COLOR_BASE

    if note:
        sub += f"\n-# **Note:** {trunc(note, 300)}"
    footer_note = (
        "-# Feel free to check `/changelog` for upcoming releases or send another idea anytime."
    )

    row = discord.ui.ActionRow(
        discord.ui.Button(label="GitHub", url="https://github.com/ItzPhantomm/lit"),
        discord.ui.Button(label=f"by {OWNER_NAME}", url=PROFILE_URL),
    )
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(heading),
            discord.ui.TextDisplay(sub),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(footer_note),
            row,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(watermark_line(wm)),
            accent_color=accent,
        )
    )
    return view


class _DecisionModal(discord.ui.Modal):
    def __init__(self, review_view: _ReviewView, decision: str) -> None:
        title = "Accept Submission" if decision == "accepted" else "Decline Submission"
        super().__init__(title=title, timeout=180)
        self.review_view = review_view
        self.decision = decision

        placeholder = (
            "Optional note (e.g. Coming in the next update)"
            if decision == "accepted"
            else "Optional reason for declining"
        )
        self.note_in = discord.ui.TextInput(
            placeholder=placeholder,
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=400,
        )
        self.notify_check = discord.ui.Checkbox(default=review_view.allow_dm)

        self.add_item(
            discord.ui.Label(text="Message to submitter", component=self.note_in)
        )
        self.add_item(
            discord.ui.Label(text="Send DM notification", component=self.notify_check)
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        note = self.note_in.value.strip() or None
        rv = self.review_view
        rv.status = self.decision
        rv.reviewer_name = interaction.user.display_name
        rv.reviewer_note = note
        await rv.bot.db.set_feedback_status(rv.item_id, self.decision, note)

        rv._build()
        await interaction.response.edit_message(view=rv)

        if self.notify_check.value:
            try:
                user = rv.bot.get_user(rv.submitter_id) or await rv.bot.fetch_user(rv.submitter_id)
                dm_view = _build_decision_dm(rv.kind, rv.title, rv.item_id, self.decision, note)
                await user.send(view=dm_view)
            except discord.HTTPException:
                pass


class _ReviewView(discord.ui.LayoutView):
    def __init__(
        self,
        bot: LitBot,
        item_id: int,
        submitter: discord.User | discord.Member,
        kind: str,
        title: str,
        details: str,
        allow_dm: bool,
    ) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.item_id = item_id
        self.submitter_id = submitter.id
        self.submitter_name = submitter.display_name
        self.submitter_handle = submitter.name
        self.submitter_avatar = submitter.display_avatar.with_size(256).url
        self.kind = kind
        self.title = title
        self.details = details
        self.allow_dm = allow_dm
        self.status = "pending"  # pending | reviewing | accepted | declined
        self.reviewer_name: str | None = None
        self.reviewer_note: str | None = None
        self._build()

    def _build(self) -> None:
        self.clear_items()
        label = _KIND_LABELS.get(self.kind, "Submission")
        status_map = {
            "pending": ("Pending", COLOR_BASE),
            "reviewing": ("Under Review", COLOR_BASE),
            "accepted": ("Accepted", COLOR_OK),
            "declined": ("Declined", COLOR_ERR),
        }
        status_txt, accent = status_map.get(self.status, ("Pending", COLOR_BASE))
        closed = self.status in ("accepted", "declined")

        meta = (
            f"### {label} `#{self.item_id}`\n"
            f"-# from **{self.submitter_name}** (@{self.submitter_handle} · `{self.submitter_id}`) · `{status_txt}`"
        )
        header = discord.ui.Section(
            discord.ui.TextDisplay(meta),
            accessory=discord.ui.Thumbnail(self.submitter_avatar),
        )
        body = f"**{trunc(self.title, 120)}**\n{trunc(self.details, 1800)}"
        items: list[discord.ui.Item] = [
            header,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(body),
        ]

        if self.reviewer_name:
            rev_line = f"-# Reviewed by **{self.reviewer_name}**"
            if self.reviewer_note:
                rev_line += f" — {trunc(self.reviewer_note, 250)}"
            items.append(discord.ui.TextDisplay(rev_line))

        b_acc = discord.ui.Button(
            label="Accept", style=discord.ButtonStyle.success, disabled=closed
        )
        b_rev = discord.ui.Button(
            label="In Review",
            style=discord.ButtonStyle.secondary,
            disabled=closed or self.status == "reviewing",
        )
        b_dec = discord.ui.Button(
            label="Decline", style=discord.ButtonStyle.danger, disabled=closed
        )
        b_acc.callback = self._on_accept  # type: ignore[method-assign]
        b_rev.callback = self._on_review  # type: ignore[method-assign]
        b_dec.callback = self._on_decline  # type: ignore[method-assign]
        items.append(discord.ui.ActionRow(b_acc, b_rev, b_dec))
        items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        items.append(
            discord.ui.TextDisplay(
                watermark_line(f"dm notify {'on' if self.allow_dm else 'off'}")
            )
        )
        self.add_item(discord.ui.Container(*items, accent_color=accent))

    async def _on_accept(self, interaction: discord.Interaction) -> None:
        if not _can_review(interaction):
            await interaction.response.send_message(
                view=cv2_err("Only the bot owner or server managers can review submissions."),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(_DecisionModal(self, "accepted"))

    async def _on_decline(self, interaction: discord.Interaction) -> None:
        if not _can_review(interaction):
            await interaction.response.send_message(
                view=cv2_err("Only the bot owner or server managers can review submissions."),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(_DecisionModal(self, "declined"))

    async def _on_review(self, interaction: discord.Interaction) -> None:
        if not _can_review(interaction):
            await interaction.response.send_message(
                view=cv2_err("Only the bot owner or server managers can review submissions."),
                ephemeral=True,
            )
            return
        self.status = "reviewing"
        self.reviewer_name = interaction.user.display_name
        await self.bot.db.set_feedback_status(self.item_id, "reviewing", None)
        self._build()
        await interaction.response.edit_message(view=self)


class _FeedbackModal(discord.ui.Modal, title="Send Feedback or Suggestion"):
    def __init__(self, bot: LitBot, default_kind: str = "suggestion") -> None:
        super().__init__(timeout=180)
        self.bot = bot

        self.kind_radio = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(
                    label="Suggestion", value="suggestion", default=(default_kind == "suggestion")
                ),
                discord.RadioGroupOption(
                    label="Bug Report", value="bug", default=(default_kind == "bug")
                ),
                discord.RadioGroupOption(
                    label="General Feedback", value="feedback", default=(default_kind == "feedback")
                ),
            ]
        )
        self.title_in = discord.ui.TextInput(
            placeholder="Short summary (e.g. Add playlist import)",
            max_length=100,
            required=True,
        )
        self.details_in = discord.ui.TextInput(
            placeholder="Describe your idea, bug steps, or feedback clearly.",
            style=discord.TextStyle.paragraph,
            max_length=1500,
            required=True,
        )
        self.dm_check = discord.ui.Checkbox(default=True)

        self.add_item(discord.ui.Label(text="Category", component=self.kind_radio))
        self.add_item(discord.ui.Label(text="Title", component=self.title_in))
        self.add_item(discord.ui.Label(text="Details", component=self.details_in))
        self.add_item(
            discord.ui.Label(
                text="Notify me in DMs",
                description="Get a DM when your submission is accepted or declined.",
                component=self.dm_check,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        kind = self.kind_radio.value or "suggestion"
        title = self.title_in.value.strip()
        details = self.details_in.value.strip()
        allow_dm = bool(self.dm_check.value)

        await interaction.response.defer(ephemeral=True)
        channel = self.bot.get_channel(FEEDBACK_CHANNEL_ID)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(FEEDBACK_CHANNEL_ID)
            except discord.HTTPException:
                await interaction.followup.send(
                    view=cv2_err("Submission channel is currently unavailable."), ephemeral=True
                )
                return

        if not isinstance(channel, discord.abc.Messageable):
            await interaction.followup.send(
                view=cv2_err("Configured submission channel cannot receive messages."),
                ephemeral=True,
            )
            return

        item_id = await self.bot.db.add_feedback(
            interaction.user.id, kind, title, details, allow_dm
        )
        review_view = _ReviewView(
            self.bot, item_id, interaction.user, kind, title, details, allow_dm
        )
        try:
            await channel.send(view=review_view)
        except discord.HTTPException as exc:
            await interaction.followup.send(
                view=cv2_err(f"Could not forward submission: `{exc}`"), ephemeral=True
            )
            return

        label = _KIND_LABELS.get(kind, "Submission")
        dm_note = "You'll get a DM once reviewed." if allow_dm else "DM notifications off."
        await interaction.followup.send(
            view=cv2_card(
                f"{label} Sent `#{item_id}`",
                f"**{trunc(title, 100)}**\n-# Thanks for helping shape **{BOT_NAME}** · {dm_note}",
                color=COLOR_OK,
                footer=f"#{item_id}",
            ),
            ephemeral=True,
        )


class FeedbackCog(commands.Cog):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="suggest", description="Suggest a new feature or improvement for lit")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def suggest(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_FeedbackModal(self.bot, default_kind="suggestion"))

    @app_commands.command(name="feedback", description="Send feedback, bug reports, or suggestions")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def feedback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_FeedbackModal(self.bot, default_kind="feedback"))


async def setup(bot: LitBot) -> None:
    await bot.add_cog(FeedbackCog(bot))
