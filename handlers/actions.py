from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import discord
from discord import app_commands
from discord.ext import commands

from core.ui import COLOR_BASE, cv2_card, cv2_err

if TYPE_CHECKING:
    from core.bot import LitBot

# nekos.best v2 mapping -> fallback api.otakugifs.xyz reactions (both 100% free, no API key)
_NEKOS_MAP = {
    "kill": "shoot",
}

_OTAKU_MAP = {
    "kill": "punch",
    "bonk": "smack",
    "yeet": "punch",
    "baka": "mad",
    "shoot": "punch",
    "feed": "nom",
    "kick": "punch",
    "highfive": "clap",
    "lurk": "peek",
}


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class ActionsCog(commands.GroupCog, group_name="act", group_description="Anime roleplay & action GIFs"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    async def _fetch_gif(self, endpoint: str) -> tuple[str, str | None]:
        """Fetch an anime GIF URL (and optional anime title) from free keyless APIs."""
        nb_ep = _NEKOS_MAP.get(endpoint, endpoint)
        try:
            status, data = await self.bot.web.get_json(f"https://nekos.best/api/v2/{nb_ep}")
            if status == 200 and isinstance(data, dict) and data.get("results"):
                item = data["results"][0]
                return item["url"], item.get("anime_name")
        except Exception:
            pass

        otaku_ep = _OTAKU_MAP.get(endpoint, endpoint)
        status, data = await self.bot.web.get_json(
            "https://api.otakugifs.xyz/gif", params={"reaction": otaku_ep}
        )
        if status == 200 and isinstance(data, dict) and data.get("url"):
            return data["url"], None
        raise RuntimeError(f"Could not fetch anime GIF for `{endpoint}`.")

    async def _send_action(
        self,
        interaction: discord.Interaction,
        endpoint: str,
        verb: str,
        target: discord.User | None = None,
    ) -> None:
        if target is not None and target.id == interaction.user.id:
            text = f"**{interaction.user.display_name}** {verb} themselves"
        elif target is not None:
            text = f"**{interaction.user.display_name}** {verb} **{target.display_name}**"
        else:
            text = f"**{interaction.user.display_name}** {verb}"

        await interaction.response.defer()
        try:
            gif_url, anime = await self._fetch_gif(endpoint)
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(str(exc)), ephemeral=True)
            return

        await interaction.followup.send(
            view=cv2_card(
                None,
                text,
                gallery_url=gif_url,
                color=COLOR_BASE,
                footer=f"anime: {anime}" if anime else None,
            )
        )

    @app_commands.command(name="hug", description="Hug someone")
    async def hug(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "hug", "hugs", user)

    @app_commands.command(name="kiss", description="Kiss someone")
    async def kiss(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "kiss", "kisses", user)

    @app_commands.command(name="slap", description="Slap someone")
    async def slap(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "slap", "slaps", user)

    @app_commands.command(name="cuddle", description="Cuddle someone")
    async def cuddle(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "cuddle", "cuddles", user)

    @app_commands.command(name="kill", description="Wasted — kill someone")
    async def kill(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "kill", "eliminates", user)

    @app_commands.command(name="pat", description="Headpat someone")
    async def pat(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "pat", "pats", user)

    @app_commands.command(name="poke", description="Poke someone")
    async def poke(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "poke", "pokes", user)

    @app_commands.command(name="bite", description="Bite someone")
    async def bite(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "bite", "bites", user)

    @app_commands.command(name="bonk", description="Bonk / punch someone")
    async def bonk(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "punch", "bonks", user)

    @app_commands.command(name="kick", description="Kick someone")
    async def kick(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "kick", "kicks", user)

    @app_commands.command(name="tickle", description="Tickle someone")
    async def tickle(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "tickle", "tickles", user)

    @app_commands.command(name="highfive", description="High-five someone")
    async def highfive(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "highfive", "high-fives", user)

    @app_commands.command(name="handhold", description="Hold someone's hand")
    async def handhold(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "handhold", "holds hands with", user)

    @app_commands.command(name="yeet", description="Yeet someone")
    async def yeet(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "yeet", "yeets", user)

    @app_commands.command(name="baka", description="Call someone a baka")
    async def baka(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "baka", "calls a baka:", user)

    @app_commands.command(name="shoot", description="Shoot someone")
    async def shoot(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "shoot", "shoots", user)

    @app_commands.command(name="feed", description="Feed someone")
    async def feed(self, interaction: discord.Interaction, user: discord.User) -> None:
        await self._send_action(interaction, "feed", "feeds", user)

    @app_commands.command(name="wave", description="Wave at someone")
    async def wave(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await self._send_action(interaction, "wave", "waves at" if user else "waves", user)

    @app_commands.command(name="wink", description="Wink at someone")
    async def wink(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await self._send_action(interaction, "wink", "winks at" if user else "winks", user)

    @app_commands.command(name="stare", description="Stare at someone")
    async def stare(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await self._send_action(interaction, "stare", "stares at" if user else "stares", user)

    @app_commands.command(name="blush", description="Blush")
    async def blush(self, interaction: discord.Interaction) -> None:
        await self._send_action(interaction, "blush", "blushes")

    @app_commands.command(name="cry", description="Cry")
    async def cry(self, interaction: discord.Interaction) -> None:
        await self._send_action(interaction, "cry", "is crying")

    @app_commands.command(name="dance", description="Dance")
    async def dance(self, interaction: discord.Interaction) -> None:
        await self._send_action(interaction, "dance", "is dancing")

    @app_commands.command(name="smug", description="Smug reaction")
    async def smug(self, interaction: discord.Interaction) -> None:
        await self._send_action(interaction, "smug", "looks smug")

    @app_commands.command(name="mood", description="Send an anime reaction GIF")
    async def mood(
        self,
        interaction: discord.Interaction,
        reaction: Literal[
            "pout",
            "sleep",
            "laugh",
            "shrug",
            "think",
            "facepalm",
            "happy",
            "smile",
            "thumbsup",
            "bored",
            "nod",
            "nom",
            "nope",
            "yawn",
            "lurk",
        ],
    ) -> None:
        await self._send_action(interaction, reaction, f"({reaction})")


async def setup(bot: LitBot) -> None:
    await bot.add_cog(ActionsCog(bot))
