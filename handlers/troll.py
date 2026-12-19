from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Literal

import discord
from discord import app_commands
from discord.ext import commands

from core.ui import COLOR_BASE, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

_SPAM_COUNT = 5


class _SpamControlView(discord.ui.LayoutView):
    def __init__(self, message: str, author_id: int) -> None:
        super().__init__(timeout=180)
        self.message = message
        self.author_id = author_id
        self.runs = 1

        btn = discord.ui.Button(label="Repeat 5×", style=discord.ButtonStyle.secondary)
        btn.callback = self._on_repeat  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"Sent **{_SPAM_COUNT}×** (`run #{self.runs}`)"),
                discord.ui.ActionRow(btn),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay("-# made by [ylemn](https://discord.com/users/1449235608022286347)"),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_repeat(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can repeat this."), ephemeral=True
            )
            return
        await interaction.response.defer()
        self.runs += 1
        for _ in range(_SPAM_COUNT):
            await interaction.followup.send(
                trunc(self.message, 2000),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await asyncio.sleep(0.25)

        btn = discord.ui.Button(label="Repeat 5×", style=discord.ButtonStyle.secondary)
        btn.callback = self._on_repeat  # type: ignore[method-assign]
        self.clear_items()
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"Sent **{_SPAM_COUNT}×** (`run #{self.runs}`)"),
                discord.ui.ActionRow(btn),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay("-# made by [ylemn](https://discord.com/users/1449235608022286347)"),
                accent_color=COLOR_BASE,
            )
        )
        await interaction.followup.send(view=self)


class _FakeNitroView(discord.ui.LayoutView):
    def __init__(self, plan: str, sender: discord.User | discord.Member) -> None:
        super().__init__(timeout=300)
        code = secrets.token_urlsafe(12)
        claim = discord.ui.Button(label="Accept", style=discord.ButtonStyle.success)
        claim.callback = self._on_claim  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### A wild gift appears!"),
                discord.ui.TextDisplay(
                    f"**{sender.display_name}** gifted you **Discord Nitro {plan}** for **1 month**!\n"
                    f"-# `discord.gift/{code}` · expires in 48 hours"
                ),
                discord.ui.ActionRow(claim),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay("-# parody · made by [ylemn](https://discord.com/users/1449235608022286347)"),
                accent_color=0x5865F2,
            )
        )

    async def _on_claim(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "Claimed? Nah — you just got trolled.\n-# fake nitro card by lit",
            ephemeral=True,
        )


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class TrollCog(commands.GroupCog, group_name="troll", group_description="Troll & prank commands"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="spam", description="Send a message 5 times with a Repeat button")
    @app_commands.checks.cooldown(1, 10.0, key=lambda i: i.user.id)
    async def spam(self, interaction: discord.Interaction, message: str) -> None:
        await interaction.response.defer()
        clean = trunc(message, 2000)
        for _ in range(_SPAM_COUNT):
            await interaction.followup.send(
                clean,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await asyncio.sleep(0.25)
        await interaction.followup.send(view=_SpamControlView(clean, interaction.user.id))

    @app_commands.command(name="nitro", description="Drop a fake Nitro gift card")
    async def nitro(
        self,
        interaction: discord.Interaction,
        plan: Literal["Boost", "Classic", "Basic"] = "Boost",
    ) -> None:
        await interaction.response.send_message(view=_FakeNitroView(plan, interaction.user))


async def setup(bot: LitBot) -> None:
    await bot.add_cog(TrollCog(bot))
