from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import BOT_NAME, OWNER_NAME, PROFILE_URL, watermark_line
from core.ui import COLOR_BASE, cv2_err, trunc
from core.updater import current_version

if TYPE_CHECKING:
    from core.bot import LitBot

_CATEGORY_META: dict[str, tuple[str, str]] = {
    "util": ("Utility", "Profiles, weather, dictionary, polls, reminders & dev tools"),
    "fun": ("Fun", "Quotes, captions, meters, roasts, uwufy & randomizers"),
    "act": ("Actions", "Anime GIF roleplay & reactions (free, keyless)"),
    "meme": ("Meme Lab", "Live effect studio, GIFs, captions & fake Discord msgs"),
    "eco": ("Economy", "Cross-server wallet, daily, work, gamble, mines & shop"),
    "fm": ("Last.fm", "Link account, now playing, top lists & 3x3 chart"),
    "tools": ("Tools", "OCR, hash, UUID, passgen modal, morse, binary & lookups"),
    "crypto": ("Crypto", "Prices, conversions, balances, tx lookup, fees & paylinks"),
    "media": ("Media", "Image search, reverse lookup & live yt-dlp downloader"),
    "music": ("Music", "VC player, live Hinglish/English synced lyrics & Audio FX"),
    "troll": ("Troll", "5x spam with repeat button & parody Nitro card"),
    "game": ("Games", "Interactive Mines, PvP Tic-Tac-Toe & RPS"),
    "ai": ("AI", "Chat memory, summarize, explain, imagine & /ai summary"),
    "osint": ("OSINT", "IP, DNS, WHOIS, GitHub, npm, PyPI, Roblox, MC & crawler"),
    "vault": ("Vault", "Personal tags, saved emotes, private notes, AFK & settings"),
    "account": ("Account", "Encrypted optional user-token manager & account stats"),
    "core": ("Bot & Meta", "About, help, credits, invite, changelog, repost & feedback"),
}


def _collect_commands(
    bot: LitBot,
) -> tuple[dict[str, list[tuple[str, str]]], list[tuple[str, str]]]:
    """Dynamically collect all synced app commands grouped by category + context menus."""
    grouped: dict[str, list[tuple[str, str]]] = {}
    ctx_menus: list[tuple[str, str]] = []

    def _walk_group(grp: app_commands.Group, prefix: str, out: list[tuple[str, str]]) -> None:
        for child in grp.commands:
            if isinstance(child, app_commands.Group):
                _walk_group(child, f"{prefix} {child.name}", out)
            else:
                out.append((f"/{prefix} {child.name}", child.description or "—"))

    for cmd in bot.tree.get_commands():
        if isinstance(cmd, app_commands.ContextMenu):
            kind = "Message" if cmd.type == discord.AppCommandType.message else "User"
            ctx_menus.append((cmd.name, kind))
        elif isinstance(cmd, app_commands.Group):
            items: list[tuple[str, str]] = []
            _walk_group(cmd, cmd.name, items)
            grouped[cmd.name] = sorted(items, key=lambda x: x[0])
        else:
            grouped.setdefault("core", []).append((f"/{cmd.name}", cmd.description or "—"))

    if "core" in grouped:
        grouped["core"].sort(key=lambda x: x[0])
    ctx_menus.sort(key=lambda x: (x[1], x[0]))
    return grouped, ctx_menus


class _SearchModal(discord.ui.Modal, title="Search Commands"):
    def __init__(self, view: _HelpView) -> None:
        super().__init__(timeout=180)
        self.help_view = view
        self.query_in = discord.ui.TextInput(
            placeholder="e.g. lyrics, mines, ocr, translate, bitcoin",
            max_length=60,
            required=True,
        )
        self.add_item(
            discord.ui.Label(
                text="Keyword",
                description="Matches command names and descriptions.",
                component=self.query_in,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        q = self.query_in.value.strip().lower()
        matches: list[tuple[str, str]] = []
        for items in self.help_view.grouped.values():
            for name, desc in items:
                if q in name.lower() or q in desc.lower():
                    matches.append((name, desc))
        for name, kind in self.help_view.ctx_menus:
            if q in name.lower() or q in kind.lower():
                matches.append((f"Apps → {name}", f"{kind} context menu"))

        self.help_view.search_query = self.query_in.value.strip()
        self.help_view.search_results = matches[:18]
        self.help_view.mode = "search"
        self.help_view._build()
        await interaction.response.edit_message(view=self.help_view)


class _HelpView(discord.ui.LayoutView):
    def __init__(self, bot: LitBot, author_id: int, initial_cat: str | None = None) -> None:
        super().__init__(timeout=240)
        self.bot = bot
        self.author_id = author_id
        self.grouped, self.ctx_menus = _collect_commands(bot)
        self.ordered_cats = [k for k in _CATEGORY_META if k in self.grouped] + [
            k for k in sorted(self.grouped) if k not in _CATEGORY_META
        ]
        self.mode = "category" if (initial_cat and initial_cat in self.grouped) else "home"
        self.active_cat = initial_cat if initial_cat in self.grouped else (self.ordered_cats[0] if self.ordered_cats else "core")
        self.search_query = ""
        self.search_results: list[tuple[str, str]] = []
        self._build()

    def _total_slash(self) -> int:
        return sum(len(v) for v in self.grouped.values())

    def _build(self) -> None:
        self.clear_items()
        ver = current_version()
        bot_name = self.bot.user.name if self.bot.user else BOT_NAME
        thumb = self.bot.user.display_avatar.with_size(256).url if self.bot.user else None
        app_id = self.bot.application_id or (self.bot.user.id if self.bot.user else None)

        total_cmds = self._total_slash() + len(self.ctx_menus)

        if self.mode == "home":
            lines: list[str] = []
            for key in self.ordered_cats:
                label, summary = _CATEGORY_META.get(key, (key.title(), "Commands"))
                count = len(self.grouped[key])
                prefix = f"`/{key}`" if key != "core" else "`/`"
                lines.append(f"**{label}** · {prefix} (`{count}`) — {summary}")
            header_title = f"### {bot_name} · Command Guide"
            header_sub = f"-# v{ver} · {total_cmds} commands · works in DMs, group chats & servers"
            body = "\n".join(lines)
        elif self.mode == "context":
            msg_items = [f"• **{n}**" for n, k in self.ctx_menus if k == "Message"]
            usr_items = [f"• **{n}**" for n, k in self.ctx_menus if k == "User"]
            header_title = "### Context Menus (Right-Click → Apps)"
            header_sub = f"-# {len(self.ctx_menus)} actions · max allowed by Discord"
            body = (
                "**Message Actions**\n" + ("\n".join(msg_items) or "—")
                + "\n\n**User Actions**\n" + ("\n".join(usr_items) or "—")
            )
        elif self.mode == "search":
            header_title = f"### Search · `{trunc(self.search_query, 40)}`"
            header_sub = f"-# {len(self.search_results)} match{'es' if len(self.search_results) != 1 else ''}"
            if self.search_results:
                body = "\n".join(f"**`{n}`** — {trunc(d, 72)}" for n, d in self.search_results)
            else:
                body = "No commands matched that keyword. Try another search."
        else:
            label, summary = _CATEGORY_META.get(self.active_cat, (self.active_cat.title(), "Commands"))
            items = self.grouped.get(self.active_cat, [])
            header_title = f"### {label} · `{len(items)}`"
            header_sub = f"-# {summary}"
            body = "\n".join(f"**`{n}`** — {trunc(d, 72)}" for n, d in items) or "No commands."

        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"{header_title}\n{header_sub}"),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb and self.mode == "home"
            else discord.ui.TextDisplay(f"{header_title}\n{header_sub}")
        )

        # Category selector dropdown
        options = [
            discord.SelectOption(
                label=f"{_CATEGORY_META.get(k, (k.title(), ''))[0]} ({len(self.grouped[k])})",
                description=trunc(_CATEGORY_META.get(k, ("", "Commands"))[1], 90),
                value=k,
                default=(self.mode == "category" and k == self.active_cat),
            )
            for k in self.ordered_cats[:25]
        ]
        sel = discord.ui.Select(placeholder="Browse a category…", options=options)
        sel.callback = self._on_select  # type: ignore[method-assign]

        b_home = discord.ui.Button(
            label="All",
            style=discord.ButtonStyle.primary if self.mode == "home" else discord.ButtonStyle.secondary,
        )
        b_ctx = discord.ui.Button(
            label="Context Menus",
            style=discord.ButtonStyle.primary if self.mode == "context" else discord.ButtonStyle.secondary,
        )
        b_search = discord.ui.Button(label="Search", style=discord.ButtonStyle.secondary)
        b_home.callback = self._on_home  # type: ignore[method-assign]
        b_ctx.callback = self._on_ctx  # type: ignore[method-assign]
        b_search.callback = self._on_search  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                header,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(trunc(body, 3200)),
                discord.ui.ActionRow(sel),
                discord.ui.ActionRow(b_home, b_ctx, b_search),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(f"v{ver} · {total_cmds} cmds")),
                accent_color=COLOR_BASE,
            )
        )

        # External links outside the CV2 container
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
        self.add_item(links)

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Run `/help` to open your own command guide."), ephemeral=True
            )
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        self.active_cat = (interaction.data or {}).get("values", [self.active_cat])[0]
        self.mode = "category"
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_home(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        self.mode = "home"
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_ctx(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        self.mode = "context"
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_search(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.send_modal(_SearchModal(self))


class HelpCog(commands.Cog):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="help", description="Interactive command guide — browse categories or search")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def help_cmd(self, interaction: discord.Interaction, category: str | None = None) -> None:
        cat = category.strip().lower().lstrip("/") if category else None
        await interaction.response.send_message(view=_HelpView(self.bot, interaction.user.id, initial_cat=cat))

    @help_cmd.autocomplete("category")
    async def _cat_ac(
        self, _interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        cur = current.strip().lower()
        return [
            app_commands.Choice(name=f"{label} (/{key})", value=key)
            for key, (label, _) in _CATEGORY_META.items()
            if cur in key or cur in label.lower()
        ][:25]


async def setup(bot: LitBot) -> None:
    await bot.add_cog(HelpCog(bot))
