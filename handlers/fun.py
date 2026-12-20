from __future__ import annotations

import hashlib
import io
import random
import re
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from core.image import render_caption, render_quote_card
from core.ui import COLOR_BASE, PaginatorView, cv2_card, cv2_err, embed, err_embed, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

_ROASTS = (
    "You bring everyone so much joy when you leave the voice call.",
    "You're the reason the gene pool needs a lifeguard.",
    "I'd agree with you, but then we'd both be wrong.",
    "You have the personality of an unseasoned boiled potato.",
    "Somewhere out there, a tree is tirelessly producing oxygen for you. Apologize to it.",
    "Your secrets are always safe with me. I never even listen when you talk.",
    "You're not stupid; you just have bad luck thinking.",
    "Light travels faster than sound, which is why you seemed bright until you typed.",
)


def _det_score(user_id: int, salt: str, mod: int) -> int:
    digest = hashlib.sha256(f"{salt}:{user_id}".encode()).digest()
    return int.from_bytes(digest[:2], "big") % mod


_EIGHT_BALL = (
    "It is certain.",
    "Without a doubt.",
    "Most likely.",
    "Outlook good.",
    "Ask again later.",
    "Cannot predict now.",
    "Don't count on it.",
    "My sources say no.",
    "Very doubtful.",
)


_UWU_LAUGHS = ("hwwhwha", "wawahah", "hwhwhw", "wahahah", "hwahwa", "nyahaha")
_LAUGH_RE = re.compile(r"\b(?:h[aei]h[aei][haei]*|a?ha(?:ha)+|he(?:he)+)\b", re.IGNORECASE)


def _uwufy_text(text: str) -> str:
    out = _LAUGH_RE.sub(lambda _: random.choice(_UWU_LAUGHS), text)
    out = re.sub(r"\blmfao+\b", "wmfyao", out, flags=re.IGNORECASE)
    out = re.sub(r"\blmao+\b", "wmwao", out, flags=re.IGNORECASE)
    out = re.sub(r"\blol+\b", "wowo", out, flags=re.IGNORECASE)
    out = re.sub(r"\brofl+\b", "wofw", out, flags=re.IGNORECASE)
    out = out.replace("ove", "uv").replace("OVE", "UV")
    out = re.sub(r"th\b", "f", out)
    out = re.sub(r"TH\b", "F", out)
    out = out.replace("th", "d").replace("Th", "D").replace("TH", "D")
    out = re.sub(r"n([aeiou])", r"ny\1", out)
    out = re.sub(r"N([aeiou])", r"Ny\1", out)
    out = out.translate(str.maketrans("rlRL", "wwWW"))

    words = out.split(" ")
    for i, w in enumerate(words):
        if len(w) >= 4 and w[0].isalpha() and random.random() < 0.15:
            words[i] = f"{w[0]}-{w}"
    suffix = random.choice((" uwu", " owo", " >w<", " :3", " ^w^", " nya~"))
    return f"{' '.join(words)}{suffix}"


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class FunCog(commands.GroupCog, group_name="fun", group_description="Media, quotes & social"):

    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="quote", description="Render a minimalist quote card")
    async def quote(
        self,
        interaction: discord.Interaction,
        text: str,
        author: discord.User | None = None,
    ) -> None:
        await interaction.response.defer()
        target = author or interaction.user
        avatar_bytes: bytes | None = None
        try:
            avatar_bytes = await self.bot.web.get_bytes(target.display_avatar.with_size(256).url)
        except Exception:
            pass

        png = await render_quote_card(
            text=text,
            author_name=target.display_name,
            author_handle=target.name,
            avatar_bytes=avatar_bytes,
        )
        file = discord.File(io.BytesIO(png), filename="quote.png")
        await interaction.followup.send(file=file)

    @app_commands.command(name="avatar", description="Get a user's high-resolution avatar")
    async def avatar(
        self, interaction: discord.Interaction, user: discord.User | None = None
    ) -> None:
        target = user or interaction.user
        url = target.display_avatar.with_size(1024).url
        emb = embed(title=f"{target.display_name} — Avatar", description=f"[Open Full Size]({url})")
        emb.set_image(url=url)
        await interaction.response.send_message(embed=emb)

    @app_commands.command(name="banner", description="Get a user's profile banner")
    async def banner(
        self, interaction: discord.Interaction, user: discord.User | None = None
    ) -> None:
        target = user or interaction.user
        fetched = await self.bot.fetch_user(target.id)
        if not fetched.banner:
            await interaction.response.send_message(
                embed=err_embed(f"`{fetched.display_name}` has no profile banner."),
                ephemeral=True,
            )
            return
        url = fetched.banner.with_size(1024).url
        emb = embed(title=f"{fetched.display_name} — Banner", description=f"[Open Full Size]({url})")
        emb.set_image(url=url)
        await interaction.response.send_message(embed=emb)

    @app_commands.command(name="caption", description="Add meme caption text to an image")
    async def caption(
        self,
        interaction: discord.Interaction,
        image: discord.Attachment,
        top: str = "",
        bottom: str = "",
    ) -> None:
        if not (image.content_type or "").startswith("image/"):
            await interaction.response.send_message(
                embed=err_embed("Attachment must be an image."), ephemeral=True
            )
            return
        if not top.strip() and not bottom.strip():
            await interaction.response.send_message(
                embed=err_embed("Provide `top` and/or `bottom` text."), ephemeral=True
            )
            return

        await interaction.response.defer()
        raw = await image.read()
        png = await render_caption(raw, top_text=top, bottom_text=bottom)
        await interaction.followup.send(file=discord.File(io.BytesIO(png), filename="caption.png"))

    @app_commands.command(name="urban", description="Look up a term on Urban Dictionary")
    async def urban(self, interaction: discord.Interaction, term: str) -> None:
        await interaction.response.defer()
        status, data = await self.bot.web.get_json(
            "https://api.urbandictionary.com/v0/define", params={"term": term}
        )
        entries = data.get("list", []) if status == 200 else []
        if not entries:
            await interaction.followup.send(embed=err_embed(f"No definitions found for `{term}`."))
            return

        pages: list[discord.Embed] = []
        for entry in entries[:6]:
            defn = entry.get("definition", "").replace("[", "").replace("]", "")
            ex = entry.get("example", "").replace("[", "").replace("]", "")
            desc = trunc(defn, 1800)
            if ex:
                desc += f"\n\n*Example:*\n> {trunc(ex, 600)}"
            pages.append(
                embed(
                    title=entry.get("word", term),
                    description=desc,
                    footer=f"▲ {entry.get('thumbs_up', 0)}  ▼ {entry.get('thumbs_down', 0)}",
                )
            )
        view = PaginatorView(pages, interaction.user.id)
        await interaction.followup.send(embed=pages[0], view=view)

    @app_commands.command(name="8ball", description="Ask the magic 8-ball")
    async def eight_ball(self, interaction: discord.Interaction, question: str) -> None:
        answer = random.choice(_EIGHT_BALL)
        await interaction.response.send_message(
            view=cv2_card(None, f"**Q:** {trunc(question, 300)}\n**A:** {answer}", color=COLOR_BASE)
        )

    @app_commands.command(name="ship", description="Compute compatibility between two users")
    async def ship(
        self,
        interaction: discord.Interaction,
        user1: discord.User,
        user2: discord.User | None = None,
    ) -> None:
        u2 = user2 or interaction.user
        pair = sorted((user1.id, u2.id))
        digest = hashlib.sha256(f"{pair[0]}:{pair[1]}".encode()).digest()
        score = int.from_bytes(digest[:2], "big") % 101
        filled = round(score / 10)
        bar = "█" * filled + "░" * (10 - filled)
        await interaction.response.send_message(
            view=cv2_card(
                f"{user1.display_name} × {u2.display_name}",
                f"`[{bar}]` **{score}%**",
                color=COLOR_BASE,
            )
        )

    @app_commands.command(name="roast", description="Roast someone")
    async def roast(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        target = user or interaction.user
        await interaction.response.send_message(
            view=cv2_card(None, f"{target.mention} — {random.choice(_ROASTS)}", color=COLOR_BASE)
        )

    @app_commands.command(name="iq", description="Check someone's IQ")
    async def iq(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        target = user or interaction.user
        score = 45 + _det_score(target.id, "iq", 146)
        await interaction.response.send_message(
            view=cv2_card(None, f"**{target.display_name}**'s IQ is `{score}`", color=COLOR_BASE)
        )

    @app_commands.command(name="gayrate", description="Classic gayrate meter")
    async def gayrate(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await interaction.response.send_message(
            view=self._meter_view(user or interaction.user, "How Gay", "gayrate")
        )

    @app_commands.command(name="pp", description="Classic pp size meter")
    async def pp(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        target = user or interaction.user
        size = _det_score(target.id, "pp", 16)
        await interaction.response.send_message(
            view=cv2_card(None, f"**{target.display_name}**\n`8{'=' * size}D`", color=COLOR_BASE)
        )

    @app_commands.command(name="choose", description="Pick randomly from comma-separated options")
    async def choose(self, interaction: discord.Interaction, options: str) -> None:
        choices = [c.strip() for c in options.split(",") if c.strip()]
        if len(choices) < 2:
            await interaction.response.send_message(
                view=cv2_err("Provide at least 2 comma-separated options."), ephemeral=True
            )
            return
        await interaction.response.send_message(
            view=cv2_card(None, f"Chosen: **{random.choice(choices)}**", color=COLOR_BASE)
        )

    @app_commands.command(name="coinflip", description="Flip a coin")
    async def coinflip(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            view=cv2_card(None, f"Landed on **{random.choice(('Heads', 'Tails'))}**", color=COLOR_BASE)
        )

    @app_commands.command(name="roll", description="Roll a die")
    async def roll(self, interaction: discord.Interaction, sides: int = 6) -> None:
        sides = max(2, min(sides, 1000000))
        await interaction.response.send_message(
            view=cv2_card(None, f"Rolled **{random.randint(1, sides)}** (1–{sides})", color=COLOR_BASE)
        )

    @app_commands.command(name="mock", description="Convert text to aLtErNaTiNg cApS")
    async def mock(self, interaction: discord.Interaction, text: str) -> None:
        out = "".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(text))
        await interaction.response.send_message(trunc(out, 2000))

    @app_commands.command(name="emojify", description="Convert text to regional indicator emojis")
    async def emojify(self, interaction: discord.Interaction, text: str) -> None:
        out: list[str] = []
        for ch in text.lower():
            if "a" <= ch <= "z":
                out.append(f":regional_indicator_{ch}:")
            elif ch == " ":
                out.append("  ")
            else:
                out.append(ch)
        await interaction.response.send_message(trunc(" ".join(out), 2000))

    @app_commands.command(name="say", description="Make the bot say something")
    async def say(self, interaction: discord.Interaction, text: str) -> None:
        await interaction.response.send_message(
            trunc(text, 2000),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="uwufy", description="Convert text into uwu-speak")
    async def uwufy(self, interaction: discord.Interaction, text: str) -> None:
        await interaction.response.send_message(
            trunc(_uwufy_text(text), 2000),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    def _meter_view(self, target: discord.User, label: str, salt: str) -> discord.ui.LayoutView:
        pct = _det_score(target.id, salt, 101)
        filled = round(pct / 10)
        bar = "▰" * filled + "▱" * (10 - filled)
        return cv2_card(
            f"{target.display_name} — {label}",
            f"`{bar}` **{pct}%**",
            color=COLOR_BASE,
        )

    @app_commands.command(name="howgay", description="Check how gay someone is")
    async def howgay(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await interaction.response.send_message(
            view=self._meter_view(user or interaction.user, "How Gay", "gayrate")
        )

    @app_commands.command(name="howlesbian", description="Check how lesbian someone is")
    async def howlesbian(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await interaction.response.send_message(
            view=self._meter_view(user or interaction.user, "How Lesbian", "lesbian")
        )

    @app_commands.command(name="howstupid", description="Check how stupid someone is")
    async def howstupid(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await interaction.response.send_message(
            view=self._meter_view(user or interaction.user, "How Stupid", "stupid")
        )

    @app_commands.command(name="howgenius", description="Check how genius someone is")
    async def howgenius(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        await interaction.response.send_message(
            view=self._meter_view(user or interaction.user, "How Genius", "genius")
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(FunCog(bot))
