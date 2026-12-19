from __future__ import annotations

import asyncio
import io
from typing import TYPE_CHECKING

import discord
from deep_translator import GoogleTranslator
from discord import app_commands
from discord.ext import commands

from core.image import render_quote_card
from core.ui import embed, err_embed, ok_embed, trunc
from handlers.ai import AICog
from handlers.utility import UserInfoView, build_userinfo_embed

if TYPE_CHECKING:
    from core.bot import LitBot


@app_commands.context_menu(name="Quote Message")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_quote_message(interaction: discord.Interaction, message: discord.Message) -> None:
    if not message.content.strip():
        await interaction.response.send_message(
            embed=err_embed("Message has no text content to quote."), ephemeral=True
        )
        return
    await interaction.response.defer()
    bot: LitBot = interaction.client  # type: ignore[assignment]
    avatar_bytes: bytes | None = None
    try:
        avatar_bytes = await bot.web.get_bytes(message.author.display_avatar.with_size(256).url)
    except Exception:
        pass
    png = await render_quote_card(
        text=message.clean_content,
        author_name=message.author.display_name,
        author_handle=message.author.name,
        avatar_bytes=avatar_bytes,
        timestamp_label=message.created_at.strftime("%Y-%m-%d"),
    )
    await interaction.followup.send(file=discord.File(io.BytesIO(png), filename="quote.png"))


@app_commands.context_menu(name="Translate Message")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_translate_message(interaction: discord.Interaction, message: discord.Message) -> None:
    if not message.content.strip():
        await interaction.response.send_message(
            embed=err_embed("Message has no text content to translate."), ephemeral=True
        )
        return
    await interaction.response.defer(ephemeral=True)
    translated = await asyncio.to_thread(
        lambda: GoogleTranslator(source="auto", target="en").translate(message.clean_content)
    )
    await interaction.followup.send(
        embed=embed(title="Translation → `en`", description=trunc(translated, 3900)),
        ephemeral=True,
    )


@app_commands.context_menu(name="Summarize Message")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_summarize_message(interaction: discord.Interaction, message: discord.Message) -> None:
    if not message.content.strip():
        await interaction.response.send_message(
            embed=err_embed("Message has no text content to summarize."), ephemeral=True
        )
        return
    await interaction.response.defer(ephemeral=True)
    bot: LitBot = interaction.client  # type: ignore[assignment]
    ai_cog = bot.get_cog("AICog")
    if not isinstance(ai_cog, AICog):
        await interaction.followup.send(embed=err_embed("AI module is not loaded."), ephemeral=True)
        return
    reply = await ai_cog.complete(
        [
            {"role": "system", "content": "Summarize concisely in bullet points."},
            {"role": "user", "content": message.clean_content},
        ]
    )
    await interaction.followup.send(
        embed=embed(title="Summary", description=trunc(reply, 4000)), ephemeral=True
    )


@app_commands.context_menu(name="Save to Vault")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_save_to_vault(interaction: discord.Interaction, message: discord.Message) -> None:
    bot: LitBot = interaction.client  # type: ignore[assignment]
    title = f"From {message.author.display_name}"
    body = f"{message.clean_content}\n\n[Jump to Message]({message.jump_url})"
    nid = await bot.db.add_note(interaction.user.id, title, body)
    await interaction.response.send_message(
        embed=ok_embed("Saved to Vault", f"Note `#{nid}` created."), ephemeral=True
    )


@app_commands.context_menu(name="User Info")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_user_info(interaction: discord.Interaction, user: discord.User) -> None:
    bot: LitBot = interaction.client  # type: ignore[assignment]
    member = user if isinstance(user, discord.Member) else (
        interaction.guild.get_member(user.id) if interaction.guild else None
    )
    try:
        fetched = await bot.fetch_user(user.id)
    except discord.HTTPException:
        fetched = user
    await interaction.response.send_message(
        embed=build_userinfo_embed(fetched, member),
        view=UserInfoView(fetched),
        ephemeral=True,
    )


class ContextCog(commands.Cog):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot
        self._menus = (
            ctx_quote_message,
            ctx_translate_message,
            ctx_summarize_message,
            ctx_save_to_vault,
            ctx_user_info,
        )
        for menu in self._menus:
            self.bot.tree.add_command(menu)

    async def cog_unload(self) -> None:
        for menu in self._menus:
            self.bot.tree.remove_command(menu.name, type=menu.type)


async def setup(bot: LitBot) -> None:
    await bot.add_cog(ContextCog(bot))
