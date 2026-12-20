from __future__ import annotations

import asyncio
import base64
import codecs
import colorsys
import datetime as dt
import io
import json
import logging
import random
import re
import time
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote, unquote

import discord
from asteval import Interpreter
from deep_translator import GoogleTranslator
from discord import app_commands
from discord.ext import commands, tasks

from core.brand import watermark_line
from core.image import render_color_swatch
from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err, embed, err_embed, ok_embed, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

log = logging.getLogger("lit.utility")

_DURATION_RE = re.compile(r"(\d+)\s*([smhdw])", re.IGNORECASE)
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(raw: str) -> int:
    """Parse strings like '10m', '2h30m', '1d' into seconds. Raises ValueError if invalid."""
    matches = _DURATION_RE.findall(raw.strip())
    if not matches or "".join(f"{n}{u}" for n, u in matches).lower() != re.sub(r"\s+", "", raw).lower():
        raise ValueError("Invalid duration. Examples: `10m`, `2h30m`, `1d`.")
    total = sum(int(n) * _UNITS[u.lower()] for n, u in matches)
    if total <= 0 or total > 365 * 86400:
        raise ValueError("Duration must be between 1s and 365d.")
    return total


def safe_eval(expr: str) -> str:
    """Evaluate a mathematical expression safely using asteval."""
    if len(expr) > 250:
        raise ValueError("Expression too long (max 250 chars).")
    aeval = Interpreter(minimal=True, usersyms={})
    result = aeval(expr, raise_errors=True)
    if aeval.error:
        raise ValueError(str(aeval.error[0].get_error()[1]))
    if result is None:
        raise ValueError("Expression returned no value.")
    return str(result)


def _format_age(created_at: dt.datetime) -> str:
    days = max(0, (dt.datetime.now(dt.timezone.utc) - created_at).days)
    years, rem = divmod(days, 365)
    months, days_left = divmod(rem, 30)
    parts: list[str] = []
    if years:
        parts.append(f"{years}y")
    if months:
        parts.append(f"{months}m")
    if days_left or not parts:
        parts.append(f"{days_left}d")
    return " ".join(parts)


class UserInfoView(discord.ui.View):
    def __init__(self, user: discord.User | discord.Member) -> None:
        super().__init__(timeout=120)
        self.add_item(discord.ui.Button(label="Avatar", url=user.display_avatar.with_size(1024).url))
        if getattr(user, "banner", None):
            self.add_item(discord.ui.Button(label="Banner", url=user.banner.with_size(1024).url))  # type: ignore[union-attr]
        self.add_item(discord.ui.Button(label="Profile", url=f"https://discord.com/users/{user.id}"))


def build_userinfo_embed(
    user: discord.User | discord.Member, member: discord.Member | None = None
) -> discord.Embed:
    created = int(user.created_at.timestamp())
    age = _format_age(user.created_at)
    flags = [f.name.replace("_", " ").title() for f in user.public_flags.all()]
    accent = user.accent_color.value if getattr(user, "accent_color", None) else 0x2B2D31
    kind = "System" if user.system else ("Bot" if user.bot else "User")

    emb = embed(color=accent)
    emb.set_author(
        name=f"{user.display_name} (@{user.name})",
        icon_url=user.display_avatar.with_size(128).url,
        url=f"https://discord.com/users/{user.id}",
    )
    emb.set_thumbnail(url=user.display_avatar.with_size(512).url)

    emb.add_field(
        name="Identity",
        value=f"**ID:** `{user.id}`\n**Type:** `{kind}`\n**Mention:** {user.mention}",
        inline=True,
    )
    emb.add_field(
        name="Account",
        value=f"**Created:** <t:{created}:D>\n**Relative:** <t:{created}:R>\n**Age:** `{age}`",
        inline=True,
    )
    emb.add_field(
        name="Badges",
        value=", ".join(f"`{b}`" for b in flags) if flags else "`None`",
        inline=False,
    )

    if member is not None:
        roles = [r for r in member.roles if not r.is_default()]
        top_role = roles[-1].mention if roles else "`None`"
        joined = int(member.joined_at.timestamp()) if member.joined_at else None
        srv_lines = [f"**Top Role:** {top_role}", f"**Roles:** `{len(roles)}`"]
        if member.nick:
            srv_lines.insert(0, f"**Nick:** `{member.nick}`")
        if joined:
            srv_lines.append(f"**Joined:** <t:{joined}:R>")
        if member.premium_since:
            srv_lines.append(f"**Booster:** <t:{int(member.premium_since.timestamp())}:R>")
        emb.add_field(name="Server Member", value="\n".join(srv_lines), inline=False)

    if getattr(user, "banner", None):
        emb.set_image(url=user.banner.with_size(1024).url)  # type: ignore[union-attr]
    return emb


class _PollView(discord.ui.LayoutView):
    def __init__(
        self,
        question: str,
        options: list[str],
        author: discord.User | discord.Member,
        *,
        multi: bool = False,
        anonymous: bool = False,
    ) -> None:
        super().__init__(timeout=None)
        self.question = question
        self.options = options[:5]
        self.author_id = author.id
        self.author_name = author.display_name
        self.multi = multi
        self.anonymous = anonymous
        self.votes: dict[int, set[int]] = {}
        self.closed = False
        self._build()

    def _build(self) -> None:
        self.clear_items()
        counts = [sum(1 for picks in self.votes.values() if i in picks) for i in range(len(self.options))]
        total_votes = sum(counts)
        voters = len(self.votes)

        lines: list[str] = []
        for i, opt in enumerate(self.options):
            c = counts[i]
            pct = (c / total_votes * 100) if total_votes else 0.0
            filled = round(pct / 10)
            bar = "▰" * filled + "▱" * (10 - filled)
            lines.append(f"**{i + 1}.** {trunc(opt, 80)}\n`{bar}` **{pct:.0f}%** (`{c}`)")

        row = discord.ui.ActionRow()
        for i in range(len(self.options)):
            btn = discord.ui.Button(label=str(i + 1), style=discord.ButtonStyle.secondary, disabled=self.closed)
            btn.callback = self._make_vote(i)  # type: ignore[method-assign]
            row.add_item(btn)

        mode_txt = "multi" if self.multi else "single"
        anon_txt = " · anon" if self.anonymous else ""
        status_txt = "closed" if self.closed else f"{mode_txt}{anon_txt}"
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {trunc(self.question, 160)}"),
                discord.ui.TextDisplay("\n\n".join(lines)),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(f"{voters} voters · {status_txt} · by {self.author_name}")),
                accent_color=COLOR_OK if self.closed else COLOR_BASE,
            )
        )

    def _make_vote(self, idx: int):
        async def _cb(interaction: discord.Interaction) -> None:
            uid = interaction.user.id
            picks = self.votes.setdefault(uid, set())
            if idx in picks:
                picks.remove(idx)
                if not picks:
                    del self.votes[uid]
            else:
                if not self.multi:
                    picks.clear()
                picks.add(idx)
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb


class _PollModal(discord.ui.Modal, title="Create Poll"):
    def __init__(self) -> None:
        super().__init__(timeout=180)
        self.question_in = discord.ui.TextInput(
            placeholder="What should we do tonight?", max_length=160, required=True
        )
        self.options_in = discord.ui.TextInput(
            placeholder="One option per line (2–5 options)",
            style=discord.TextStyle.paragraph,
            max_length=500,
            required=True,
        )
        self.mode_radio = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="Single choice", value="single", default=True),
                discord.RadioGroupOption(label="Multiple choice", value="multi"),
            ]
        )
        self.anon_check = discord.ui.Checkbox(default=False)

        self.add_item(discord.ui.Label(text="Question", component=self.question_in))
        self.add_item(discord.ui.Label(text="Options (one per line)", component=self.options_in))
        self.add_item(discord.ui.Label(text="Voting mode", component=self.mode_radio))
        self.add_item(discord.ui.Label(text="Anonymous badge", component=self.anon_check))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        opts = [line.strip() for line in self.options_in.value.splitlines() if line.strip()][:5]
        if len(opts) < 2:
            await interaction.response.send_message(
                view=cv2_err("Provide at least 2 options (one per line)."), ephemeral=True
            )
            return
        multi = self.mode_radio.value == "multi"
        await interaction.response.send_message(
            view=_PollView(
                self.question_in.value.strip(),
                opts,
                interaction.user,
                multi=multi,
                anonymous=bool(self.anon_check.value),
            )
        )


class _WeatherView(discord.ui.LayoutView):
    def __init__(self, city_title: str, data: dict[str, Any]) -> None:
        super().__init__(timeout=180)
        self.city_title = city_title
        self.data = data
        self.tab = "current"  # current | forecast | details
        self._build()

    def _build(self) -> None:
        self.clear_items()
        cur = (self.data.get("current_condition") or [{}])[0]
        desc = ((cur.get("weatherDesc") or [{}])[0]).get("value") or "—"
        if self.tab == "current":
            body = (
                f"**Condition:** {desc}\n"
                f"**Temp:** `{cur.get('temp_C')}°C` (`{cur.get('temp_F')}°F`) · Feels `{cur.get('FeelsLikeC')}°C`\n"
                f"**Humidity:** `{cur.get('humidity')}%` · **Wind:** `{cur.get('windspeedKmph')} km/h` (`{cur.get('winddir16Point', '—')}`)"
            )
        elif self.tab == "forecast":
            days = self.data.get("weather") or []
            lines: list[str] = []
            for d in days[:3]:
                date = d.get("date", "—")
                hi = d.get("maxtempC", "—")
                lo = d.get("mintempC", "—")
                hourly = d.get("hourly") or []
                rain = max((int(h.get("chanceofrain", 0)) for h in hourly), default=0)
                wdesc = ((hourly[len(hourly) // 2].get("weatherDesc") or [{}])[0]).get("value") if hourly else "—"
                lines.append(f"**{date}** — `{lo}°C` → `{hi}°C` · rain `{rain}%` · {wdesc}")
            body = "\n".join(lines) or "No forecast available."
        else:
            astro = ((self.data.get("weather") or [{}])[0].get("astronomy") or [{}])[0]
            body = (
                f"**UV Index:** `{cur.get('uvIndex', '—')}` · **Cloud Cover:** `{cur.get('cloudcover', '—')}%`\n"
                f"**Visibility:** `{cur.get('visibility', '—')} km` · **Pressure:** `{cur.get('pressure', '—')} hPa`\n"
                f"**Sunrise:** `{astro.get('sunrise', '—')}` · **Sunset:** `{astro.get('sunset', '—')}`"
            )

        b_cur = discord.ui.Button(
            label="Current",
            style=discord.ButtonStyle.primary if self.tab == "current" else discord.ButtonStyle.secondary,
        )
        b_for = discord.ui.Button(
            label="3-Day",
            style=discord.ButtonStyle.primary if self.tab == "forecast" else discord.ButtonStyle.secondary,
        )
        b_det = discord.ui.Button(
            label="Details",
            style=discord.ButtonStyle.primary if self.tab == "details" else discord.ButtonStyle.secondary,
        )
        b_cur.callback = self._switch("current")  # type: ignore[method-assign]
        b_for.callback = self._switch("forecast")  # type: ignore[method-assign]
        b_det.callback = self._switch("details")  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### Weather — {self.city_title}"),
                discord.ui.TextDisplay(body),
                discord.ui.ActionRow(b_cur, b_for, b_det),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("wttr.in")),
                accent_color=COLOR_BASE,
            )
        )

    def _switch(self, tab: str):
        async def _cb(interaction: discord.Interaction) -> None:
            self.tab = tab
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb


class _DefineView(discord.ui.LayoutView):
    def __init__(self, word: str, entry: dict[str, Any]) -> None:
        super().__init__(timeout=180)
        self.word = word
        self.entry = entry
        self.tab = "defs"  # defs | extra
        self._build()

    def _build(self) -> None:
        self.clear_items()
        phonetic = self.entry.get("phonetic") or ""
        audio_url = next(
            (p.get("audio") for p in (self.entry.get("phonetics") or []) if p.get("audio")),
            None,
        )

        if self.tab == "defs":
            blocks: list[str] = []
            for meaning in self.entry.get("meanings", [])[:3]:
                pos = meaning.get("partOfSpeech", "")
                for d in meaning.get("definitions", [])[:2]:
                    blocks.append(f"**{pos}** — {d.get('definition', '')}")
            body = trunc("\n".join(blocks) or "No definitions.", 3000)
        else:
            examples: list[str] = []
            syns: list[str] = []
            for meaning in self.entry.get("meanings", [])[:3]:
                syns.extend(meaning.get("synonyms") or [])
                for d in meaning.get("definitions", []):
                    if d.get("example") and len(examples) < 3:
                        examples.append(f"• *\"{d['example']}\"*")
            parts: list[str] = []
            if examples:
                parts.append("**Examples**\n" + "\n".join(examples))
            if syns:
                dedup = list(dict.fromkeys(syns))[:10]
                parts.append("**Synonyms**\n" + ", ".join(f"`{s}`" for s in dedup))
            body = "\n\n".join(parts) or "No examples or synonyms available."

        b_def = discord.ui.Button(
            label="Definitions",
            style=discord.ButtonStyle.primary if self.tab == "defs" else discord.ButtonStyle.secondary,
        )
        b_ext = discord.ui.Button(
            label="Examples & Synonyms",
            style=discord.ButtonStyle.primary if self.tab == "extra" else discord.ButtonStyle.secondary,
        )
        b_def.callback = self._switch("defs")  # type: ignore[method-assign]
        b_ext.callback = self._switch("extra")  # type: ignore[method-assign]
        row = discord.ui.ActionRow(b_def, b_ext)
        if audio_url:
            row.add_item(discord.ui.Button(label="Audio", url=audio_url))

        title = f"{self.entry.get('word', self.word)} {phonetic}".strip()
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {title}"),
                discord.ui.TextDisplay(body),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("dictionaryapi.dev")),
                accent_color=COLOR_BASE,
            )
        )

    def _switch(self, tab: str):
        async def _cb(interaction: discord.Interaction) -> None:
            self.tab = tab
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class UtilityCog(commands.GroupCog, group_name="util", group_description="Core utilities & tools"):

    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    async def cog_unload(self) -> None:
        if self._reminder_loop.is_running():
            self._reminder_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if not self._reminder_loop.is_running():
            self._reminder_loop.start()

    @tasks.loop(seconds=15)
    async def _reminder_loop(self) -> None:
        due = await self.bot.db.get_due_reminders()
        for row in due:
            try:
                user = self.bot.get_user(row["user_id"]) or await self.bot.fetch_user(row["user_id"])
                emb = embed(
                    title="Reminder",
                    description=row["message"],
                    footer=f"Reminder #{row['id']}",
                )
                emb.timestamp = dt.datetime.fromtimestamp(row["created_at"], tz=dt.timezone.utc)
                await user.send(embed=emb)
            except discord.HTTPException:
                log.warning("Could not DM reminder #%s to user %s", row["id"], row["user_id"])
            finally:
                await self.bot.db.mark_reminder_delivered(row["id"])

    @app_commands.command(name="userinfo", description="Inspect a user's profile and metadata")
    async def userinfo(
        self,
        interaction: discord.Interaction,
        user: discord.User | None = None,
        private: bool = False,
    ) -> None:
        target = user or interaction.user
        member = target if isinstance(target, discord.Member) else (
            interaction.guild.get_member(target.id) if interaction.guild else None
        )
        try:
            fetched = await self.bot.fetch_user(target.id)
        except discord.HTTPException:
            fetched = target
        await interaction.response.send_message(
            embed=build_userinfo_embed(fetched, member),
            view=UserInfoView(fetched),
            ephemeral=private,
        )

    @app_commands.command(name="inviteinfo", description="Inspect a Discord server invite")
    async def inviteinfo(
        self, interaction: discord.Interaction, invite: str, private: bool = False
    ) -> None:
        code = invite.strip().rstrip("/").split("/")[-1]
        try:
            inv = await self.bot.fetch_invite(code, with_counts=True)
        except discord.NotFound:
            await interaction.response.send_message(embed=err_embed("Invite not found or expired."), ephemeral=True)
            return

        guild = inv.guild
        name = guild.name if guild else "Group DM / Unknown"
        lines = [f"**Code:** `{inv.code}`"]
        if inv.approximate_member_count is not None:
            lines.append(
                f"**Members:** `{inv.approximate_member_count:,}` "
                f"(`{inv.approximate_presence_count or 0:,}` online)"
            )
        if guild and getattr(guild, "description", None):
            lines.append(f"**Description:** {trunc(guild.description, 300)}")
        if guild and getattr(guild, "features", None):
            lines.append(f"**Features:** `{', '.join(guild.features[:8])}`")

        await interaction.response.send_message(
            view=cv2_card(
                name,
                "\n".join(lines),
                thumbnail_url=guild.icon.url if guild and guild.icon else None,
                color=COLOR_BASE,
            ),
            ephemeral=private,
        )

    @app_commands.command(name="timestamp", description="Generate Discord dynamic timestamps")
    async def timestamp(
        self,
        interaction: discord.Interaction,
        when: str = "now",
        style: Literal["f", "F", "d", "D", "t", "T", "R"] = "R",
    ) -> None:
        raw = when.strip().lower()
        now = int(time.time())
        if raw in ("now", ""):
            ts = now
        elif raw.startswith("+") or raw.startswith("in "):
            ts = now + parse_duration(raw.removeprefix("+").removeprefix("in ").strip())
        elif raw.isdigit():
            ts = int(raw)
        else:
            try:
                parsed = dt.datetime.fromisoformat(when.strip())
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=dt.timezone.utc)
                ts = int(parsed.timestamp())
            except ValueError as exc:
                raise ValueError("Use `now`, `+2h`, unix epoch, or ISO `YYYY-MM-DD HH:MM`.") from exc

        tag = f"<t:{ts}:{style}>"
        await interaction.response.send_message(
            view=cv2_card("Timestamp", f"{tag}\n```text\n{tag}\n```\nUnix: `{ts}`", color=COLOR_BASE)
        )

    @app_commands.command(name="translate", description="Translate text to another language")
    async def translate(
        self,
        interaction: discord.Interaction,
        text: str,
        target: str = "en",
        private: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=private)
        translated = await asyncio.to_thread(
            lambda: GoogleTranslator(source="auto", target=target.lower()).translate(text)
        )
        await interaction.followup.send(
            view=cv2_card(f"Translation → `{target.lower()}`", trunc(translated, 3400), color=COLOR_BASE),
            ephemeral=private,
        )

    @app_commands.command(name="calc", description="Evaluate a mathematical expression")
    async def calc(self, interaction: discord.Interaction, expression: str) -> None:
        result = safe_eval(expression)
        await interaction.response.send_message(
            view=cv2_card(None, f"```text\n{expression} = {result}\n```", color=COLOR_BASE)
        )

    @app_commands.command(name="remind", description="Set a personal DM reminder")
    async def remind(
        self, interaction: discord.Interaction, duration: str, message: str
    ) -> None:
        seconds = parse_duration(duration)
        remind_at = int(time.time()) + seconds
        rid = await self.bot.db.add_reminder(interaction.user.id, message, remind_at)
        await interaction.response.send_message(
            view=cv2_card(
                "Reminder Scheduled",
                f"I'll DM you <t:{remind_at}:R> (<t:{remind_at}:t>).\n> {trunc(message, 500)}",
                color=COLOR_OK,
                footer=f"ID #{rid}",
            ),
            ephemeral=True,
        )

    @app_commands.command(name="color", description="Preview a hex color or generate a random one")
    async def color(self, interaction: discord.Interaction, hex_code: str | None = None) -> None:
        if hex_code is None:
            r, g, b = random.randint(0, 255), random.randint(0, 255), random.randint(0, 255)
        else:
            cleaned = hex_code.strip().lstrip("#")
            if len(cleaned) == 3:
                cleaned = "".join(c * 2 for c in cleaned)
            if not re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
                await interaction.response.send_message(
                    embed=err_embed("Provide a valid 3 or 6-digit hex color (e.g. `#2b2d31`)."),
                    ephemeral=True,
                )
                return
            r, g, b = int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)

        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        hex_str = f"#{r:02X}{g:02X}{b:02X}"
        png = await render_color_swatch(r, g, b)
        file = discord.File(io.BytesIO(png), filename="swatch.png")
        emb = embed(
            title=hex_str,
            description=(
                f"**RGB:** `{r}, {g}, {b}`\n"
                f"**HSL:** `{round(h * 360)}°, {round(s * 100)}%, {round(l * 100)}%`"
            ),
            color=(r << 16) + (g << 8) + b,
        )
        emb.set_thumbnail(url="attachment://swatch.png")
        await interaction.response.send_message(embed=emb, file=file)

    @app_commands.command(name="qr", description="Generate a QR code for text or a URL")
    async def qr(self, interaction: discord.Interaction, text: str) -> None:
        await interaction.response.defer()
        url = f"https://api.qrserver.com/v1/create-qr-code/?size=360x360&data={quote(text)}"
        raw = await self.bot.web.get_bytes(url)
        await interaction.followup.send(file=discord.File(io.BytesIO(raw), filename="qr.png"))

    @app_commands.command(name="weather", description="Live weather with interactive 3-day forecast & details")
    async def weather(self, interaction: discord.Interaction, city: str) -> None:
        await interaction.response.defer()
        status, data = await self.bot.web.get_json(f"https://wttr.in/{quote(city)}", params={"format": "j1"})
        if status != 200 or not isinstance(data, dict) or not data.get("current_condition"):
            await interaction.followup.send(view=cv2_err(f"Weather not found for `{city}`."), ephemeral=True)
            return
        area = (data.get("nearest_area") or [{}])[0]
        name = ((area.get("areaName") or [{}])[0]).get("value") or city
        country = ((area.get("country") or [{}])[0]).get("value") or ""
        title = f"{name}, {country}".strip(", ")
        await interaction.followup.send(view=_WeatherView(title, data))

    @app_commands.command(name="define", description="English dictionary with examples, synonyms & audio")
    async def define(self, interaction: discord.Interaction, word: str) -> None:
        await interaction.response.defer()
        status, data = await self.bot.web.get_json(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(word.strip())}"
        )
        if status != 200 or not isinstance(data, list) or not data:
            await interaction.followup.send(view=cv2_err(f"No definition found for `{word}`."), ephemeral=True)
            return
        await interaction.followup.send(view=_DefineView(word, data[0]))

    @app_commands.command(name="poll", description="Create an interactive CV2 poll using a modal form")
    async def poll(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_PollModal())

    @app_commands.command(name="encode", description="Encode or decode text (base64, hex, url, rot13)")
    async def encode(
        self,
        interaction: discord.Interaction,
        mode: Literal["b64_enc", "b64_dec", "hex_enc", "hex_dec", "url_enc", "url_dec", "rot13"],
        text: str,
        private: bool = False,
    ) -> None:
        try:
            if mode == "b64_enc":
                out = base64.b64encode(text.encode("utf-8")).decode("ascii")
            elif mode == "b64_dec":
                out = base64.b64decode(text.encode("ascii")).decode("utf-8")
            elif mode == "hex_enc":
                out = text.encode("utf-8").hex()
            elif mode == "hex_dec":
                out = bytes.fromhex(text.strip()).decode("utf-8")
            elif mode == "url_enc":
                out = quote(text, safe="")
            elif mode == "url_dec":
                out = unquote(text)
            else:
                out = codecs.encode(text, "rot_13")
        except Exception as exc:
            await interaction.response.send_message(view=cv2_err(f"Transform failed: `{exc}`"), ephemeral=True)
            return
        await interaction.response.send_message(
            view=cv2_card(f"Transform · `{mode}`", f"```text\n{trunc(out, 3200)}\n```", color=COLOR_BASE),
            ephemeral=private,
        )

    @app_commands.command(name="json", description="Validate and pretty-print JSON")
    async def json_fmt(
        self, interaction: discord.Interaction, raw: str, private: bool = True
    ) -> None:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            await interaction.response.send_message(view=cv2_err(f"Invalid JSON: `{exc}`"), ephemeral=True)
            return
        pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
        await interaction.response.send_message(
            view=cv2_card("JSON · Valid", f"```json\n{trunc(pretty, 3200)}\n```", color=COLOR_OK),
            ephemeral=private,
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(UtilityCog(bot))
