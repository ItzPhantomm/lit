from __future__ import annotations

import platform
import time
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import (
    BOT_NAME,
    CO_OWNER_ID,
    CO_OWNER_NAME,
    CO_PROFILE_URL,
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


class _AboutMeView(discord.ui.LayoutView):
    def __init__(
        self,
        bot: LitBot,
        *,
        user_installs: int = 0,
        server_count: int = 0,
        member_count: int = 0,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.user_installs = user_installs
        self.server_count = server_count
        self.member_count = member_count
        self.tab = "overview"  # overview | features | system
        self._build()

    def _uptime(self) -> str:
        secs = max(0, int(time.time() - getattr(self.bot, "started_at", time.time())))
        d, rem = divmod(secs, 86400)
        h, rem = divmod(rem, 3600)
        m, s = divmod(rem, 60)
        parts: list[str] = []
        if d:
            parts.append(f"{d}d")
        if h:
            parts.append(f"{h}h")
        if m:
            parts.append(f"{m}m")
        parts.append(f"{s}s")
        return " ".join(parts)

    def _build(self) -> None:
        self.clear_items()
        ver = current_version()
        bot_name = self.bot.user.name if self.bot.user else BOT_NAME
        app_id = self.bot.application_id or (self.bot.user.id if self.bot.user else None)
        thumb = self.bot.user.display_avatar.with_size(256).url if self.bot.user else None
        lat = round(self.bot.latency * 1000) if self.bot.latency == self.bot.latency else 0
        verified = verify_brand_integrity()

        if self.tab == "overview":
            body = (
                f"Hey — I'm **{bot_name}**, a lightweight user-install app built to live everywhere you do: "
                f"*DMs, group chats, and servers.*\n\n"
                f"**Owners** — [{OWNER_NAME}]({PROFILE_URL}) & [{CO_OWNER_NAME}]({CO_PROFILE_URL})\n"
                f"**Reach** — **{self.user_installs:,}** users · **{self.server_count:,}** servers · **{self.member_count:,}** members\n"
                f"**Live** — **{self._uptime()}** uptime · **{lat}ms** ping · **{self.bot.synced_count}** global commands\n"
                f"-# v{ver} · integrity {'verified' if verified else 'mismatch'}"
            )
        elif self.tab == "features":
            body = (
                "**Everyday & Utility**\n"
                "-# Profiles, weather, dictionary, translate, colors, polls, reminders, QR & dev tools\n\n"
                "**Music & Media**\n"
                "-# Voice player with live Hinglish/English synced lyrics, Audio FX modal, Last.fm & yt-dlp repost\n\n"
                "**Fun, Economy & Tools**\n"
                "-# Meme Lab, cross-server wallet & Mines wagering, anime actions, crypto, OSINT crawler & OCR"
            )
        else:
            fp = brand_fingerprint()[:16]
            music_cog = self.bot.get_cog("MusicCog")
            active_vc = sum(
                1 for s in getattr(music_cog, "sessions", {}).values() if getattr(s, "vc", None) and s.vc.is_connected()
            )
            body = (
                f"**Runtime** — Python *{platform.python_version()}* · discord.py *{discord.__version__}*\n"
                f"**Host** — {platform.system()} {platform.release()}\n"
                f"**Storage** — SQLite WAL · **{active_vc}** active voice session{'s' if active_vc != 1 else ''}\n"
                f"**Modules** — **{len(self.bot.cogs)}** loaded · signature *{fp}*\n"
                f"-# Mobile online presence with rotating rich activity"
            )

        b_ov = discord.ui.Button(
            label="Overview",
            style=discord.ButtonStyle.primary if self.tab == "overview" else discord.ButtonStyle.secondary,
        )
        b_ft = discord.ui.Button(
            label="Features",
            style=discord.ButtonStyle.primary if self.tab == "features" else discord.ButtonStyle.secondary,
        )
        b_sy = discord.ui.Button(
            label="System",
            style=discord.ButtonStyle.primary if self.tab == "system" else discord.ButtonStyle.secondary,
        )
        b_ov.callback = self._switch("overview")  # type: ignore[method-assign]
        b_ft.callback = self._switch("features")  # type: ignore[method-assign]
        b_sy.callback = self._switch("system")  # type: ignore[method-assign]

        links = discord.ui.ActionRow(
            discord.ui.Button(label="GitHub", url="https://github.com/ItzPhantomm/lit"),
        )
        if app_id:
            links.add_item(
                discord.ui.Button(
                    label="Add to My Apps",
                    url=f"https://discord.com/oauth2/authorize?client_id={app_id}&integration_type=1&scope=applications.commands",
                )
            )

        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"### About {bot_name}"),
                discord.ui.TextDisplay(f"-# best user-install bot out there · v{ver}"),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb
            else discord.ui.TextDisplay(f"### About {bot_name}\n-# best user-install bot out there · v{ver}")
        )

        self.add_item(
            discord.ui.Container(
                header,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(body),
                discord.ui.ActionRow(b_ov, b_ft, b_sy),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("always here for yappers")),
                accent_color=COLOR_BASE,
            )
        )
        self.add_item(links)

    def _switch(self, tab: str):
        async def _cb(interaction: discord.Interaction) -> None:
            self.tab = tab
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb


class MetaCog(commands.Cog):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="aboutme", description="Meet lit — interactive overview, features & system stats")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def aboutme(self, interaction: discord.Interaction) -> None:
        user_installs = 0
        server_count = len(self.bot.guilds)
        member_count = sum(g.member_count or 0 for g in self.bot.guilds)
        try:
            info = await self.bot.application_info()
            user_installs = info.approximate_user_install_count or 0
            server_count = max(server_count, info.approximate_guild_count or 0)
        except discord.HTTPException:
            pass
        await interaction.response.send_message(
            view=_AboutMeView(
                self.bot,
                user_installs=user_installs,
                server_count=server_count,
                member_count=member_count,
            )
        )

    @app_commands.command(name="credit", description="Meet the owners and developers behind lit")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def credit(self, interaction: discord.Interaction) -> None:
        verified = verify_brand_integrity()
        fp = brand_fingerprint()[:16]
        ver = current_version()

        owner_line = f"**[{OWNER_NAME}]({PROFILE_URL})** — *Creator & Lead Developer*\n-# {OWNER_ID}"
        co_owner_line = f"**[{CO_OWNER_NAME}]({CO_PROFILE_URL})** — *Co-Owner*\n-# {CO_OWNER_ID}"
        meta_line = (
            f"**{BOT_NAME}** v{ver} · *{'integrity verified' if verified else 'integrity mismatch'}*\n"
            f"-# Powered by discord.py {discord.__version__}, Components V2 & SQLite WAL · {fp}"
        )

        thumb: str | None = None
        try:
            owner = self.bot.get_user(OWNER_ID) or await self.bot.fetch_user(OWNER_ID)
            thumb = owner.display_avatar.with_size(256).url
        except Exception:
            pass

        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"### {BOT_NAME} · Credits"),
                discord.ui.TextDisplay("-# Built with care, zero clutter."),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb
            else discord.ui.TextDisplay(f"### {BOT_NAME} · Credits\n-# Built with care, zero clutter.")
        )

        view = discord.ui.LayoutView(timeout=180)
        view.add_item(
            discord.ui.Container(
                header,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(f"{owner_line}\n\n{co_owner_line}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(meta_line),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(f"v{ver}")),
                accent_color=COLOR_BASE if verified else 0xE5484D,
            )
        )
        links = discord.ui.ActionRow(
            discord.ui.Button(label=OWNER_NAME, url=PROFILE_URL),
            discord.ui.Button(label=CO_OWNER_NAME, url=CO_PROFILE_URL),
            discord.ui.Button(label="GitHub", url="https://github.com/ItzPhantomm/lit"),
        )
        view.add_item(links)
        await interaction.response.send_message(view=view)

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
