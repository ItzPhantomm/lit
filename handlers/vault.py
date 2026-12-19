from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import discord
from discord import app_commands
from discord.ext import commands

from core.ui import embed, err_embed, ok_embed, trunc

if TYPE_CHECKING:
    from core.bot import LitBot


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class VaultCog(commands.GroupCog, group_name="vault", group_description="Personal tags, emotes, notes & settings"):

    tag = app_commands.Group(name="tag", description="Personal saved snippets & tags")
    emote = app_commands.Group(name="emote", description="Personal Nitro-style emotes & stickers")
    note = app_commands.Group(name="note", description="Private personal notes")

    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    # --- Tags ---

    @tag.command(name="save", description="Save or overwrite a personal tag")
    async def tag_save(self, interaction: discord.Interaction, name: str, content: str) -> None:
        await self.bot.db.save_tag(interaction.user.id, name.strip(), content)
        await interaction.response.send_message(
            embed=ok_embed("Tag Saved", f"`{name.strip().lower()}`"), ephemeral=True
        )

    @tag.command(name="get", description="Send a saved tag into the current chat")
    async def tag_get(
        self, interaction: discord.Interaction, name: str, private: bool = False
    ) -> None:
        content = await self.bot.db.get_tag(interaction.user.id, name.strip())
        if content is None:
            await interaction.response.send_message(
                embed=err_embed(f"Tag `{name}` not found."), ephemeral=True
            )
            return
        await interaction.response.send_message(trunc(content, 2000), ephemeral=private)

    @tag.command(name="list", description="List your saved tags")
    async def tag_list(self, interaction: discord.Interaction) -> None:
        names = await self.bot.db.list_tags(interaction.user.id)
        body = ", ".join(f"`{n}`" for n in names) if names else "No tags saved."
        await interaction.response.send_message(
            embed=embed(title="Your Tags", description=trunc(body, 3900)), ephemeral=True
        )

    @tag.command(name="delete", description="Delete a saved tag")
    async def tag_delete(self, interaction: discord.Interaction, name: str) -> None:
        deleted = await self.bot.db.delete_tag(interaction.user.id, name.strip())
        if not deleted:
            await interaction.response.send_message(
                embed=err_embed(f"Tag `{name}` not found."), ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=ok_embed("Tag Deleted", f"`{name.strip().lower()}`"), ephemeral=True
        )

    # --- Emotes ---

    @emote.command(name="add", description="Save an image/GIF URL as a personal emote or sticker")
    async def emote_add(
        self,
        interaction: discord.Interaction,
        name: str,
        url: str,
        kind: Literal["emoji", "sticker"] = "emoji",
    ) -> None:
        if not url.startswith(("http://", "https://")):
            await interaction.response.send_message(
                embed=err_embed("URL must start with `http://` or `https://`."), ephemeral=True
            )
            return
        await self.bot.db.save_emote(interaction.user.id, name.strip(), url.strip(), kind)
        await interaction.response.send_message(
            embed=ok_embed("Emote Saved", f"`{name.strip().lower()}` ({kind})"), ephemeral=True
        )

    @emote.command(name="send", description="Send a saved emote/sticker into chat")
    async def emote_send(self, interaction: discord.Interaction, name: str) -> None:
        row = await self.bot.db.get_emote(interaction.user.id, name.strip())
        if row is None:
            await interaction.response.send_message(
                embed=err_embed(f"Emote `{name}` not found."), ephemeral=True
            )
            return
        emb = embed()
        emb.set_image(url=row["url"])
        await interaction.response.send_message(embed=emb)

    @emote.command(name="list", description="List your saved emotes")
    async def emote_list(self, interaction: discord.Interaction) -> None:
        rows = await self.bot.db.list_emotes(interaction.user.id)
        body = "\n".join(f"• `{r['name']}` ({r['kind']})" for r in rows) if rows else "No emotes saved."
        await interaction.response.send_message(
            embed=embed(title="Your Emotes", description=trunc(body, 3900)), ephemeral=True
        )

    @emote.command(name="delete", description="Delete a saved emote")
    async def emote_delete(self, interaction: discord.Interaction, name: str) -> None:
        deleted = await self.bot.db.delete_emote(interaction.user.id, name.strip())
        if not deleted:
            await interaction.response.send_message(
                embed=err_embed(f"Emote `{name}` not found."), ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=ok_embed("Emote Deleted", f"`{name.strip().lower()}`"), ephemeral=True
        )

    # --- Notes ---

    @note.command(name="add", description="Save a private note")
    async def note_add(self, interaction: discord.Interaction, title: str, content: str) -> None:
        nid = await self.bot.db.add_note(interaction.user.id, title.strip(), content)
        await interaction.response.send_message(
            embed=ok_embed("Note Saved", f"`#{nid}` — {title.strip()}"), ephemeral=True
        )

    @note.command(name="list", description="List your private notes")
    async def note_list(self, interaction: discord.Interaction) -> None:
        rows = await self.bot.db.list_notes(interaction.user.id)
        body = (
            "\n".join(f"`#{r['id']}` **{r['title']}** (<t:{r['updated_at']}:R>)" for r in rows)
            if rows
            else "No notes saved."
        )
        await interaction.response.send_message(
            embed=embed(title="Your Notes", description=trunc(body, 3900)), ephemeral=True
        )

    @note.command(name="view", description="View a private note by ID")
    async def note_view(self, interaction: discord.Interaction, note_id: int) -> None:
        row = await self.bot.db.get_note(interaction.user.id, note_id)
        if row is None:
            await interaction.response.send_message(
                embed=err_embed(f"Note `#{note_id}` not found."), ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=embed(title=f"#{row['id']} — {row['title']}", description=trunc(row["content"], 3900)),
            ephemeral=True,
        )

    @note.command(name="delete", description="Delete a private note by ID")
    async def note_delete(self, interaction: discord.Interaction, note_id: int) -> None:
        deleted = await self.bot.db.delete_note(interaction.user.id, note_id)
        if not deleted:
            await interaction.response.send_message(
                embed=err_embed(f"Note `#{note_id}` not found."), ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=ok_embed("Note Deleted", f"`#{note_id}`"), ephemeral=True
        )

    # --- AFK & Settings ---

    @app_commands.command(name="afk", description="Set or clear your personal AFK status")
    async def afk(self, interaction: discord.Interaction, message: str | None = None) -> None:
        if message is None:
            await self.bot.db.set_afk(interaction.user.id, None)
            await interaction.response.send_message(
                embed=ok_embed("AFK Cleared"), ephemeral=True
            )
            return
        ts = await self.bot.db.set_afk(interaction.user.id, message.strip())
        await interaction.response.send_message(
            embed=ok_embed("AFK Set", f"{message.strip()}\nSince <t:{ts}:R>"), ephemeral=True
        )

    @app_commands.command(name="settings", description="Configure your personal lit preferences")
    async def settings(
        self,
        interaction: discord.Interaction,
        ephemeral_default: bool | None = None,
        ai_system_prompt: str | None = None,
    ) -> None:
        if ephemeral_default is not None or ai_system_prompt is not None:
            updated = await self.bot.db.upsert_settings(
                interaction.user.id,
                ephemeral_default=ephemeral_default,
                ai_system_prompt=ai_system_prompt if ai_system_prompt is not None else ...,  # type: ignore[arg-type]
            )
        else:
            updated = await self.bot.db.get_settings(interaction.user.id)

        lines = [
            f"**Ephemeral Default:** `{updated['ephemeral_default']}`",
            f"**AI System Prompt:** `{updated['ai_system_prompt'] or 'Default'}`",
            f"**AFK:** `{updated['afk_message'] or 'Off'}`",
        ]
        await interaction.response.send_message(
            embed=embed(title="Personal Settings", description="\n".join(lines)), ephemeral=True
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(VaultCog(bot))
