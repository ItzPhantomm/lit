from __future__ import annotations

import asyncio
import datetime as dt
import json
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import watermark_line
from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

_MAX_UPLOAD = 24 * 1024 * 1024


def _fmt_dur(sec: Any) -> str:
    if not isinstance(sec, (int, float)):
        return "—"
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _progress_bar(ratio: float, width: int = 12) -> str:
    filled = max(0, min(width, round(ratio * width)))
    return "▰" * filled + "▱" * (width - filled)


class _LyricsView(discord.ui.LayoutView):
    def __init__(self, title: str, artist: str, pages: list[str], author_id: int) -> None:
        super().__init__(timeout=180)
        self.title = title
        self.artist = artist
        self.pages = pages
        self.author_id = author_id
        self.index = 0
        self._build()

    def _build(self) -> None:
        self.clear_items()
        prev_btn = discord.ui.Button(label="‹", style=discord.ButtonStyle.secondary, disabled=self.index <= 0)
        pos_btn = discord.ui.Button(
            label=f"{self.index + 1} / {len(self.pages)}", style=discord.ButtonStyle.secondary, disabled=True
        )
        next_btn = discord.ui.Button(
            label="›", style=discord.ButtonStyle.secondary, disabled=self.index >= len(self.pages) - 1
        )
        prev_btn.callback = self._on_prev  # type: ignore[method-assign]
        next_btn.callback = self._on_next  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {trunc(self.title, 120)}"),
                discord.ui.TextDisplay(f"-# {trunc(self.artist, 120)}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(self.pages[self.index]),
                discord.ui.ActionRow(prev_btn, pos_btn, next_btn),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("lrclib")),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your view."), ephemeral=True)
            return
        self.index = max(0, self.index - 1)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your view."), ephemeral=True)
            return
        self.index = min(len(self.pages) - 1, self.index + 1)
        self._build()
        await interaction.response.edit_message(view=self)


class _MusicSearchView(discord.ui.LayoutView):
    def __init__(self, bot: LitBot, tracks: list[dict[str, Any]], query: str, author_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.tracks = tracks
        self.query = query
        self.author_id = author_id
        self.index = 0
        self._build()

    def _build(self) -> None:
        self.clear_items()
        t = self.tracks[self.index]
        title = trunc(str(t.get("title") or "Track"), 100)
        uploader = str(t.get("uploader") or t.get("channel") or "—")
        dur = _fmt_dur(t.get("duration"))
        url = str(t.get("webpage_url") or t.get("url") or "")
        thumb = t.get("thumbnail") if str(t.get("thumbnail", "")).startswith("http") else None

        options = [
            discord.SelectOption(
                label=trunc(str(tr.get("title") or "Track"), 90),
                description=f"{trunc(str(tr.get('uploader') or ''), 45)} · {_fmt_dur(tr.get('duration'))}",
                value=str(i),
                default=(i == self.index),
            )
            for i, tr in enumerate(self.tracks[:5])
        ]
        sel = discord.ui.Select(placeholder="Switch track…", options=options)
        sel.callback = self._on_select  # type: ignore[method-assign]

        dl_btn = discord.ui.Button(label="Download MP3", style=discord.ButtonStyle.primary)
        dl_btn.callback = self._on_dl  # type: ignore[method-assign]

        row = discord.ui.ActionRow(dl_btn)
        if url.startswith("http"):
            row.add_item(discord.ui.Button(label="Open Link", url=url))

        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"### {title}"),
                discord.ui.TextDisplay(f"**Artist:** {uploader}\n**Duration:** `{dur}`"),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb
            else discord.ui.TextDisplay(f"### {title}\n**Artist:** {uploader} · **Duration:** `{dur}`")
        )
        self.add_item(
            discord.ui.Container(
                header,
                discord.ui.ActionRow(sel),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(f"search: {self.query}")),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your view."), ephemeral=True)
            return
        self.index = int((interaction.data or {}).get("values", ["0"])[0])
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_dl(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your view."), ephemeral=True)
            return
        t = self.tracks[self.index]
        url = str(t.get("webpage_url") or t.get("url") or "")
        if not url.startswith("http") or not shutil.which("yt-dlp"):
            await interaction.response.send_message(view=cv2_err("Track unavailable."), ephemeral=True)
            return
        await interaction.response.defer()
        await _send_mp3(interaction, url, str(t.get("title") or "Track"))


async def _send_mp3(interaction: discord.Interaction, target: str, title_hint: str) -> None:
    tmpdir = tempfile.mkdtemp(prefix="lit-mus-")
    try:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        proc = await asyncio.create_subprocess_exec(
            "yt-dlp",
            "--no-playlist",
            "--max-filesize",
            "24M",
            "-x",
            "--audio-format",
            "mp3",
            "-o",
            out_tpl,
            target,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        except asyncio.TimeoutError:
            proc.kill()
            await interaction.followup.send(view=cv2_err("Download timed out (60s)."), ephemeral=True)
            return

        if proc.returncode != 0:
            await interaction.followup.send(
                view=cv2_err(trunc((stderr or b"").decode(errors="replace")[-300:], 300)),
                ephemeral=True,
            )
            return
        files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
        if not files:
            await interaction.followup.send(view=cv2_err("No audio file extracted (or >24 MB)."), ephemeral=True)
            return
        audio = max(files, key=lambda p: p.stat().st_size)
        size = audio.stat().st_size
        if size > _MAX_UPLOAD:
            await interaction.followup.send(view=cv2_err("File exceeds 24 MB Discord limit."), ephemeral=True)
            return
        file = discord.File(str(audio), filename="track.mp3")
        layout = discord.ui.LayoutView(timeout=None)
        layout.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {trunc(title_hint, 100)}"),
                discord.ui.File("attachment://track.mp3"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(f"{size / (1024*1024):.2f} MB · mp3")),
                accent_color=COLOR_OK,
            )
        )
        await interaction.followup.send(view=layout, file=file)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class MusicCog(commands.GroupCog, group_name="music", group_description="Track search, lyrics, MP3 & Spotify"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="search", description="Search music tracks with interactive MP3 download")
    async def search(self, interaction: discord.Interaction, query: str) -> None:
        if not shutil.which("yt-dlp"):
            await interaction.response.send_message(view=cv2_err("`yt-dlp` is not installed."), ephemeral=True)
            return
        await interaction.response.defer()
        proc = await asyncio.create_subprocess_exec(
            "yt-dlp",
            "--flat-playlist",
            "--dump-json",
            f"ytsearch5:{query}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=25)
        tracks: list[dict[str, Any]] = []
        for line in (stdout or b"").decode(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if not obj.get("webpage_url") and obj.get("url"):
                    obj["webpage_url"] = obj["url"]
                if not obj.get("thumbnail") and obj.get("id"):
                    obj["thumbnail"] = f"https://i.ytimg.com/vi/{obj['id']}/hqdefault.jpg"
                tracks.append(obj)
            except Exception:
                continue
        if not tracks:
            await interaction.followup.send(view=cv2_err(f"No results for `{query}`."), ephemeral=True)
            return
        await interaction.followup.send(view=_MusicSearchView(self.bot, tracks, query, interaction.user.id))

    @app_commands.command(name="play", description="Download a song as MP3 from a query or URL")
    async def play(self, interaction: discord.Interaction, query_or_url: str) -> None:
        if not shutil.which("yt-dlp"):
            await interaction.response.send_message(view=cv2_err("`yt-dlp` is not installed."), ephemeral=True)
            return
        await interaction.response.defer()
        target = query_or_url if query_or_url.startswith(("http://", "https://")) else f"ytsearch1:{query_or_url}"
        await _send_mp3(interaction, target, query_or_url)

    @app_commands.command(name="lyrics", description="Fetch song lyrics (free, keyless)")
    async def lyrics(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        status, data = await self.bot.web.get_json(
            "https://lrclib.net/api/search", params={"q": query}
        )
        if status != 200 or not isinstance(data, list) or not data:
            await interaction.followup.send(view=cv2_err(f"No lyrics found for `{query}`."), ephemeral=True)
            return
        match = next((x for x in data if x.get("plainLyrics")), None)
        if not match:
            await interaction.followup.send(view=cv2_err(f"No plain lyrics found for `{query}`."), ephemeral=True)
            return
        raw_lyrics = str(match["plainLyrics"]).strip()
        chunks: list[str] = []
        buf = ""
        for para in raw_lyrics.split("\n\n"):
            if len(buf) + len(para) + 2 > 1600 and buf:
                chunks.append(buf.strip())
                buf = para
            else:
                buf = f"{buf}\n\n{para}" if buf else para
        if buf.strip():
            chunks.append(buf.strip())
        await interaction.followup.send(
            view=_LyricsView(
                str(match.get("trackName") or query),
                str(match.get("artistName") or "Unknown"),
                chunks[:10],
                interaction.user.id,
            )
        )

    @app_commands.command(name="now", description="Show a user's currently playing Spotify track")
    async def now(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        target = user or interaction.user
        member = target if isinstance(target, discord.Member) else (
            interaction.guild.get_member(target.id) if interaction.guild else None
        )
        if member is None:
            await interaction.response.send_message(
                view=cv2_err("Spotify presence is only visible in a server where lit is a member."),
                ephemeral=True,
            )
            return
        sp = next((a for a in member.activities if isinstance(a, discord.Spotify)), None)
        if sp is None:
            await interaction.response.send_message(
                view=cv2_err(f"`{member.display_name}` isn't playing Spotify right now."),
                ephemeral=True,
            )
            return
        elapsed = (dt.datetime.now(dt.timezone.utc) - sp.start).total_seconds()
        total = max(1.0, sp.duration.total_seconds())
        bar = _progress_bar(elapsed / total)
        body = (
            f"**Artist:** {', '.join(sp.artists)}\n"
            f"**Album:** {sp.album}\n"
            f"`{_fmt_dur(elapsed)}` `{bar}` `{_fmt_dur(total)}`"
        )
        row = discord.ui.ActionRow(discord.ui.Button(label="Open on Spotify", url=sp.track_url))
        await interaction.response.send_message(
            view=cv2_card(
                sp.title,
                body,
                thumbnail_url=sp.album_cover_url,
                action_row=row,
                color=0x1DB954,
                footer=f"listening · {member.display_name}",
            )
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(MusicCog(bot))
