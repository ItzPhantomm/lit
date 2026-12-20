from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.brand import BOT_NAME, OWNER_NAME, PROFILE_URL, watermark_line
from core.ui import COLOR_BASE

if TYPE_CHECKING:
    from core.bot import LitBot


def _cmd_ref(cmd_ids: dict[str, int], name: str) -> str:
    root = name.split()[0]
    cid = cmd_ids.get(root)
    return f"</{name}:{cid}>" if cid else f"`/{name}`"


def build_welcome_view(bot: LitBot) -> discord.ui.LayoutView:
    ids = getattr(bot, "command_ids", {})
    app_id = bot.application_id or (bot.user.id if bot.user else None)
    thumb = bot.user.display_avatar.with_size(256).url if bot.user else None

    quickstart = (
        f"### Welcome to **{BOT_NAME}**!\n"
        f"-# Thanks for adding **{BOT_NAME}** — you can use it anywhere with slash commands: DMs, group chats, and servers.\n"
        f"-# **Quickstart**:\n"
        f"-# {_cmd_ref(ids, 'music play')} — Play music in VC with live synced lyrics & audio FX\n"
        f"-# {_cmd_ref(ids, 'util userinfo')} — Inspect profiles, weather, colors, polls & more\n"
        f"-# {_cmd_ref(ids, 'media dl')} — Grab video or audio from links with live progress\n"
        f"-# {_cmd_ref(ids, 'vault settings')} — Save personal tags, notes & custom emotes\n"
        f"-# {_cmd_ref(ids, 'changelog')} — Browse what's new in every update"
    )
    extras = (
        "### Good to know\n"
        f"-# **lit** is built with care and kept lightweight — no ads, no clutter, no spam.\n"
        f"-# Want to check who made it or invite it to a server? Run {_cmd_ref(ids, 'credit')} or {_cmd_ref(ids, 'invite')}.\n"
        f"-# Hope it makes your Discord a little nicer today."
    )

    header: discord.ui.Item = (
        discord.ui.Section(
            discord.ui.TextDisplay(quickstart),
            accessory=discord.ui.Thumbnail(thumb),
        )
        if thumb
        else discord.ui.TextDisplay(quickstart)
    )

    row = discord.ui.ActionRow(
        discord.ui.Button(label="GitHub", url="https://github.com/ItzPhantomm/lit"),
        discord.ui.Button(label=f"by {OWNER_NAME}", url=PROFILE_URL),
    )
    if app_id:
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
        row.add_item(
            discord.ui.Button(
                label="Add to Server",
                url=(
                    f"https://discord.com/oauth2/authorize?client_id={app_id}"
                    f"&integration_type=0&scope=bot%20applications.commands&permissions={guild_perms}"
                ),
            )
        )

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            header,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(extras),
            row,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(watermark_line("welcome")),
            accent_color=COLOR_BASE,
        )
    )
    return view


def build_goodbye_view(bot: LitBot) -> discord.ui.LayoutView:
    app_id = bot.application_id or (bot.user.id if bot.user else None)
    body = (
        f"### Sorry to see you go from **{BOT_NAME}**\n"
        f"-# Looks like you removed **{BOT_NAME}** — no hard feelings at all, thanks for giving it a try.\n"
        f"-# If you ever want it back in your DMs, group chats, or server, the door is always open.\n"
        f"-# Your personal saved tags & notes stay untouched until you ask to clear them."
    )
    row = discord.ui.ActionRow(
        discord.ui.Button(label="GitHub", url="https://github.com/ItzPhantomm/lit"),
    )
    if app_id:
        row.add_item(
            discord.ui.Button(
                label="Add Back Anytime",
                url=(
                    f"https://discord.com/oauth2/authorize?client_id={app_id}"
                    f"&integration_type=1&scope=applications.commands"
                ),
            )
        )
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(body),
            row,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(watermark_line("goodbye")),
            accent_color=COLOR_BASE,
        )
    )
    return view
