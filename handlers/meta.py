from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import (
    BOT_NAME,
    OWNER_ID,
    OWNER_NAME,
    PROFILE_URL,
    brand_fingerprint,
    verify_brand_integrity,
    watermark_line,
)
from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err, trunc
from core.updater import current_version, load_releases

if TYPE_CHECKING:
    from core.bot import LitBot


def _fmt_date(raw: str) -> str:
    try:
        import datetime as dt

        return dt.date.fromisoformat(raw).strftime("%b %d, %Y")
    except Exception:
        return raw


class _ChangelogView(discord.ui.LayoutView):
    def __init__(self, releases: list[dict[str, Any]], active_ver: str) -> None:
        super().__init__(timeout=180)
        self.releases = releases
        self.active_ver = active_ver
        self.index = 0
        self._build()

    def _build(self) -> None:
        self.clear_items()
        rel = self.releases[self.index]
        ver = str(rel.get("version", "0.0.0"))
        date = _fmt_date(str(rel.get("date", "—")))
        title = str(rel.get("title", "Release"))
        changes = rel.get("changes") or []
        bullet_block = "\n".join(f"•  {c}" for c in changes) if changes else "No notes for this release."

        options = [
            discord.SelectOption(
                label=f"v{r.get('version')} — {trunc(str(r.get('title', 'Release')), 55)}",
                description=_fmt_date(str(r.get("date", ""))),
                value=str(i),
                default=(i == self.index),
            )
            for i, r in enumerate(self.releases[:25])
        ]
        select = discord.ui.Select(placeholder="Browse versions", options=options)
        select.callback = self._on_select  # type: ignore[method-assign]

        prev_btn = discord.ui.Button(label="‹", style=discord.ButtonStyle.secondary, disabled=self.index <= 0)
        pos_btn = discord.ui.Button(
            label=f"{self.index + 1} / {len(self.releases)}", style=discord.ButtonStyle.secondary, disabled=True
        )
        next_btn = discord.ui.Button(
            label="›", style=discord.ButtonStyle.secondary, disabled=self.index >= len(self.releases) - 1
        )
        prev_btn.callback = self._on_prev  # type: ignore[method-assign]
        next_btn.callback = self._on_next  # type: ignore[method-assign]

        tag = "current" if ver == self.active_ver else "older"
        nav = discord.ui.ActionRow(
            prev_btn,
            pos_btn,
            next_btn,
            discord.ui.Button(label="GitHub", url="https://github.com/ItzPhantomm/lit"),
        )
        container = discord.ui.Container(
            discord.ui.TextDisplay(f"### v{ver} — {title}\n-# {date}  ·  {tag}"),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(trunc(bullet_block, 3000)),
            discord.ui.ActionRow(select),
            nav,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(watermark_line(f"running v{self.active_ver}")),
            accent_color=COLOR_BASE,
        )
        self.add_item(container)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        raw = (interaction.data or {}).get("values", ["0"])[0]
        self.index = max(0, min(len(self.releases) - 1, int(raw)))
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        self.index = max(0, self.index - 1)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        self.index = min(len(self.releases) - 1, self.index + 1)
        self._build()
        await interaction.response.edit_message(view=self)


class MetaCog(commands.Cog):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="credit", description="Show the developer and binary integrity of lit")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def credit(self, interaction: discord.Interaction) -> None:
        verified = verify_brand_integrity()
        fp = brand_fingerprint()[:16]
        ver = current_version()
        body = (
            f"**Developer:** [{OWNER_NAME}]({PROFILE_URL}) (`{OWNER_ID}`)\n"
            f"**Bot:** `{BOT_NAME}` · `v{ver}`\n"
            f"**Binary Integrity:** `{'✓ verified' if verified else '✗ mismatch'}` · `{fp}`\n"
            f"**Stack:** `discord.py {discord.__version__}` · `Components V2` · `SQLite WAL`"
        )
        row = discord.ui.ActionRow(
            discord.ui.Button(label=f"{OWNER_NAME}'s Profile", url=PROFILE_URL),
        )
        thumb: str | None = None
        try:
            owner = self.bot.get_user(OWNER_ID) or await self.bot.fetch_user(OWNER_ID)
            thumb = owner.display_avatar.with_size(256).url
        except Exception:
            pass
        await interaction.response.send_message(
            view=cv2_card(
                f"{BOT_NAME} · Credits",
                body,
                color=COLOR_OK if verified else 0xE5484D,
                thumbnail_url=thumb,
                action_row=row,
                footer=f"v{ver}",
            )
        )

    @app_commands.command(name="invite", description="Get the invite link for this running lit instance")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def invite(self, interaction: discord.Interaction) -> None:
        app_id = self.bot.application_id or (self.bot.user.id if self.bot.user else None)
        if not app_id:
            await interaction.response.send_message(
                view=cv2_err("Bot application ID is not ready yet."), ephemeral=True
            )
            return

        user_install_url = (
            f"https://discord.com/oauth2/authorize?client_id={app_id}"
            f"&integration_type=1&scope=applications.commands"
        )
        guild_perms = discord.Permissions(
            view_channel=True,
            send_messages=True,
            send_messages_in_threads=True,
            embed_links=True,
            attach_files=True,
            read_message_history=True,
            use_external_emojis=True,
            use_external_stickers=True,
            connect=True,
            speak=True,
        ).value
        guild_install_url = (
            f"https://discord.com/oauth2/authorize?client_id={app_id}"
            f"&integration_type=0&scope=bot%20applications.commands&permissions={guild_perms}"
        )
        bot_name = self.bot.user.name if self.bot.user else BOT_NAME
        thumb = self.bot.user.display_avatar.with_size(256).url if self.bot.user else None
        row = discord.ui.ActionRow(
            discord.ui.Button(label="Add to My Apps", url=user_install_url),
            discord.ui.Button(label="Add to Server", url=guild_install_url),
        )
        body = (
            f"**Instance:** `{bot_name}` (`{app_id}`)\n"
            f"Install **{bot_name}** on your account to use commands in DMs, Group DMs, and any server."
        )
        await interaction.response.send_message(
            view=cv2_card(
                f"Invite {bot_name}",
                body,
                color=COLOR_OK,
                thumbnail_url=thumb,
                action_row=row,
                footer=f"client {app_id}",
            )
        )

    @app_commands.command(name="changelog", description="Browse version history and changelogs")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def changelog(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        releases: list[dict[str, Any]] = []
        if self.bot.config.update_api_url:
            try:
                status, data = await self.bot.web.get_json(
                    f"{self.bot.config.update_api_url}/api/changelog"
                )
                if status == 200 and isinstance(data, dict) and data.get("releases"):
                    releases = list(data["releases"])
            except Exception:
                pass
        if not releases:
            releases = load_releases()
        if not releases:
            await interaction.followup.send(view=cv2_err("No changelog entries found."), ephemeral=True)
            return
        await interaction.followup.send(view=_ChangelogView(releases, current_version()))


async def setup(bot: LitBot) -> None:
    await bot.add_cog(MetaCog(bot))
