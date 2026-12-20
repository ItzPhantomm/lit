from __future__ import annotations

import asyncio
import datetime as dt
import html
import io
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
_SAAVN_SEARCH = "https://jiosaavn-api-privatecvc2.vercel.app/search/songs"


def _fmt_dur(sec: Any) -> str:
    try:
        total = int(float(sec))
    except (TypeError, ValueError):
        return "—"
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _progress_bar(ratio: float, width: int = 12) -> str:
    filled = max(0, min(width, round(ratio * width)))
    return "▰" * filled + "▱" * (width - filled)


def _clean_text(val: Any) -> str:
    return html.unescape(str(val or "")).strip()


async def _fetch_saavn_tracks(bot: LitBot, query: str, limit: int = 5) -> list[dict[str, Any]]:
    try:
        status, data = await bot.web.get_json(_SAAVN_SEARCH, params={"query": query, "limit": limit})
        if status != 200 or not isinstance(data, dict):
            return []
        raw_results = (data.get("data") or {}).get("results") or []
        tracks: list[dict[str, Any]] = []
        for item in raw_results[:limit]:
            dls = item.get("downloadUrl") or []
            imgs = item.get("image") or []
            dl_url = dls[-1].get("link") if dls else ""
            dl_quality = dls[-1].get("quality") if dls else ""
            thumb = imgs[-1].get("link") if imgs else ""
            if not dl_url:
                continue
            album_obj = item.get("album") or {}
            tracks.append(
                {
                    "title": _clean_text(item.get("name") or "Track"),
                    "artist": _clean_text(item.get("primaryArtists") or "Unknown"),
                    "album": _clean_text(album_obj.get("name") or "Single"),
                    "year": _clean_text(item.get("year") or "—"),
                    "duration": item.get("duration"),
                    "language": _clean_text(item.get("language") or "—").title(),
                    "label": _clean_text(item.get("label") or "—"),
                    "plays": item.get("playCount"),
                    "explicit": bool(int(item.get("explicitContent") or 0))
                    if str(item.get("explicitContent", "")).isdigit()
                    else False,
                    "thumb": thumb if str(thumb).startswith("http") else None,
                    "page_url": _clean_text(item.get("url") or ""),
                    "download_url": dl_url,
                    "quality": dl_quality or "320kbps",
                    "provider": "saavn",
                }
            )
        return tracks
    except Exception:
        return []


async def _fetch_ytdlp_tracks(query: str, limit: int = 5) -> list[dict[str, Any]]:
    if not shutil.which("yt-dlp"):
        return []
    try:
        proc = await asyncio.create_subprocess_exec(
            "yt-dlp",
            "--flat-playlist",
            "--dump-json",
            f"ytsearch{limit}:{query}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
        tracks: list[dict[str, Any]] = []
        for line in (stdout or b"").decode(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            url = obj.get("webpage_url") or obj.get("url") or ""
            if not url:
                continue
            thumb = obj.get("thumbnail") or (
                f"https://i.ytimg.com/vi/{obj['id']}/hqdefault.jpg" if obj.get("id") else None
            )
            tracks.append(
                {
                    "title": str(obj.get("title") or "Track"),
                    "artist": str(obj.get("uploader") or obj.get("channel") or "YouTube"),
                    "album": "YouTube",
                    "year": "—",
                    "duration": obj.get("duration"),
                    "language": "—",
                    "label": "YouTube",
                    "plays": obj.get("view_count"),
                    "explicit": False,
                    "thumb": thumb if str(thumb).startswith("http") else None,
                    "page_url": url,
                    "download_url": "",
                    "quality": "bestaudio",
                    "provider": "youtube",
                }
            )
        return tracks
    except Exception:
        return []


async def _fetch_lyrics_pages(bot: LitBot, query: str) -> tuple[str, str, list[str]] | None:
    status, data = await bot.web.get_json("https://lrclib.net/api/search", params={"q": query})
    if status != 200 or not isinstance(data, list) or not data:
        return None
    match = next((x for x in data if x.get("plainLyrics")), None)
    if not match:
        return None
    raw = str(match["plainLyrics"]).strip()
    pages: list[str] = []
    buf = ""
    for para in raw.split("\n\n"):
        if len(buf) + len(para) + 2 > 1600 and buf:
            pages.append(buf.strip())
            buf = para
        else:
            buf = f"{buf}\n\n{para}" if buf else para
    if buf.strip():
        pages.append(buf.strip())
    return (
        str(match.get("trackName") or query),
        str(match.get("artistName") or "Unknown"),
        pages[:10],
    )


async def _send_track_audio(
    bot: LitBot,
    interaction: discord.Interaction,
    track: dict[str, Any],
) -> None:
    title = trunc(str(track.get("title") or "Track"), 90)
    artist = str(track.get("artist") or "Unknown")
    dur = _fmt_dur(track.get("duration"))
    thumb = track.get("thumb")
    quality = str(track.get("quality") or "audio")
    page_url = str(track.get("page_url") or "")
    dl_url = str(track.get("download_url") or "")

    # Fast path: direct 320kbps CDN stream (typically < 1s)
    if dl_url.startswith("http"):
        try:
            raw = await bot.web.get_bytes(dl_url, max_bytes=_MAX_UPLOAD)
            ext = "m4a" if dl_url.endswith((".mp4", ".m4a")) else "mp3"
            filename = f"lit-track.{ext}"
            file = discord.File(io.BytesIO(raw), filename=filename)
            view = _AudioPlayerView(bot, track, filename, len(raw), interaction.user.id)
            await interaction.followup.send(view=view, file=file)
            return
        except Exception:
            pass

    # Fallback: yt-dlp bestaudio (no slow re-encode when already m4a/mp3/webm)
    target = page_url or f"ytsearch1:{title} {artist}"
    if not shutil.which("yt-dlp"):
        await interaction.followup.send(view=cv2_err("Could not fetch audio stream."), ephemeral=True)
        return

    tmpdir = tempfile.mkdtemp(prefix="lit-mus-")
    try:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        proc = await asyncio.create_subprocess_exec(
            "yt-dlp",
            "--no-playlist",
            "--max-filesize",
            "24M",
            "-f",
            "bestaudio[ext=m4a][filesize<24M]/bestaudio[filesize<24M]/best[filesize<24M]",
            "-o",
            out_tpl,
            target,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=45)
        except asyncio.TimeoutError:
            proc.kill()
            await interaction.followup.send(view=cv2_err("Audio download timed out (45s)."), ephemeral=True)
            return

        files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
        if proc.returncode != 0 or not files:
            err = trunc((stderr or b"").decode(errors="replace")[-300:], 300)
            await interaction.followup.send(view=cv2_err(err or "No audio extracted."), ephemeral=True)
            return
        audio = max(files, key=lambda p: p.stat().st_size)
        size = audio.stat().st_size
        if size > _MAX_UPLOAD:
            await interaction.followup.send(view=cv2_err("Audio exceeds 24 MB Discord limit."), ephemeral=True)
            return
        ext = audio.suffix.lstrip(".") or "m4a"
        filename = f"lit-track.{ext}"
        file = discord.File(str(audio), filename=filename)
        view = _AudioPlayerView(bot, track, filename, size, interaction.user.id)
        await interaction.followup.send(view=view, file=file)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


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


class _AudioPlayerView(discord.ui.LayoutView):
    def __init__(
        self, bot: LitBot, track: dict[str, Any], filename: str, size: int, author_id: int
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.track = track
        self.filename = filename
        self.size = size
        self.author_id = author_id
        self.expanded = False
        self._build()

    def _build(self) -> None:
        self.clear_items()
        t = self.track
        title = trunc(str(t.get("title") or "Track"), 100)
        artist = str(t.get("artist") or "Unknown")
        dur = _fmt_dur(t.get("duration"))
        quality = str(t.get("quality") or "audio")
        thumb = t.get("thumb")
        page_url = str(t.get("page_url") or "")

        summary = f"**{artist}**  ·  `{dur}`  ·  `{quality}`  ·  `{self.size / (1024*1024):.2f} MB`"
        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"### {title}"),
                discord.ui.TextDisplay(summary),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb
            else discord.ui.TextDisplay(f"### {title}\n{summary}")
        )

        items: list[discord.ui.Item] = [
            header,
            discord.ui.File(f"attachment://{self.filename}"),
        ]
        if self.expanded:
            plays = f"`{int(t['plays']):,}`" if isinstance(t.get("plays"), (int, float)) else "`—`"
            items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            items.append(
                discord.ui.TextDisplay(
                    f"**Album:** {t.get('album', '—')}  ·  **Year:** `{t.get('year', '—')}`\n"
                    f"**Language:** `{t.get('language', '—')}`  ·  **Plays:** {plays}\n"
                    f"**Label:** {t.get('label', '—')}  ·  **Explicit:** `{'Yes' if t.get('explicit') else 'No'}`"
                )
            )

        lyrics_btn = discord.ui.Button(label="Lyrics", style=discord.ButtonStyle.secondary)
        info_btn = discord.ui.Button(
            label="Less Info" if self.expanded else "More Info",
            style=discord.ButtonStyle.secondary,
        )
        lyrics_btn.callback = self._on_lyrics  # type: ignore[method-assign]
        info_btn.callback = self._on_toggle  # type: ignore[method-assign]

        row = discord.ui.ActionRow(lyrics_btn, info_btn)
        if page_url.startswith("http"):
            row.add_item(discord.ui.Button(label="Open", url=page_url))
        items.append(row)
        items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        items.append(discord.ui.TextDisplay(watermark_line(str(t.get("provider") or "audio"))))

        self.add_item(discord.ui.Container(*items, accent_color=COLOR_OK))

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        self.expanded = not self.expanded
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_lyrics(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        q = f"{self.track.get('title', '')} {self.track.get('artist', '')}".strip()
        res = await _fetch_lyrics_pages(self.bot, q)
        if not res:
            await interaction.followup.send(view=cv2_err(f"No lyrics found for `{q}`."), ephemeral=True)
            return
        await interaction.followup.send(
            view=_LyricsView(res[0], res[1], res[2], interaction.user.id), ephemeral=True
        )


class _MusicSearchView(discord.ui.LayoutView):
    def __init__(self, bot: LitBot, tracks: list[dict[str, Any]], query: str, author_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.tracks = tracks
        self.query = query
        self.author_id = author_id
        self.index = 0
        self.expanded = False
        self._build()

    def _build(self) -> None:
        self.clear_items()
        t = self.tracks[self.index]
        title = trunc(str(t.get("title") or "Track"), 100)
        artist = str(t.get("artist") or "Unknown")
        dur = _fmt_dur(t.get("duration"))
        url = str(t.get("page_url") or "")
        thumb = t.get("thumb")

        options = [
            discord.SelectOption(
                label=trunc(str(tr.get("title") or "Track"), 90),
                description=f"{trunc(str(tr.get('artist') or ''), 45)} · {_fmt_dur(tr.get('duration'))}",
                value=str(i),
                default=(i == self.index),
            )
            for i, tr in enumerate(self.tracks[:5])
        ]
        sel = discord.ui.Select(placeholder="Switch track…", options=options)
        sel.callback = self._on_select  # type: ignore[method-assign]

        play_btn = discord.ui.Button(label="Play / Send", style=discord.ButtonStyle.primary)
        lyrics_btn = discord.ui.Button(label="Lyrics", style=discord.ButtonStyle.secondary)
        info_btn = discord.ui.Button(
            label="Less Info" if self.expanded else "More Info",
            style=discord.ButtonStyle.secondary,
        )
        play_btn.callback = self._on_play  # type: ignore[method-assign]
        lyrics_btn.callback = self._on_lyrics  # type: ignore[method-assign]
        info_btn.callback = self._on_toggle  # type: ignore[method-assign]

        row = discord.ui.ActionRow(play_btn, lyrics_btn, info_btn)
        if url.startswith("http"):
            row.add_item(discord.ui.Button(label="Open", url=url))

        summary = f"**{artist}**\n`{dur}`  ·  `{t.get('quality', 'audio')}`  ·  `{t.get('provider', 'saavn')}`"
        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"### {title}"),
                discord.ui.TextDisplay(summary),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb
            else discord.ui.TextDisplay(f"### {title}\n{summary}")
        )

        items: list[discord.ui.Item] = [header]
        if self.expanded:
            plays = f"`{int(t['plays']):,}`" if isinstance(t.get("plays"), (int, float)) else "`—`"
            items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            items.append(
                discord.ui.TextDisplay(
                    f"**Album:** {t.get('album', '—')}  ·  **Year:** `{t.get('year', '—')}`\n"
                    f"**Language:** `{t.get('language', '—')}`  ·  **Plays:** {plays}\n"
                    f"**Label:** {t.get('label', '—')}"
                )
            )
        items.extend(
            [
                discord.ui.ActionRow(sel),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(f"search: {self.query}")),
            ]
        )
        self.add_item(discord.ui.Container(*items, accent_color=COLOR_BASE))

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your view."), ephemeral=True)
            return
        self.index = int((interaction.data or {}).get("values", ["0"])[0])
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        self.expanded = not self.expanded
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_play(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your view."), ephemeral=True)
            return
        await interaction.response.defer()
        await _send_track_audio(self.bot, interaction, self.tracks[self.index])

    async def _on_lyrics(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        t = self.tracks[self.index]
        q = f"{t.get('title', '')} {t.get('artist', '')}".strip()
        res = await _fetch_lyrics_pages(self.bot, q)
        if not res:
            await interaction.followup.send(view=cv2_err(f"No lyrics found for `{q}`."), ephemeral=True)
            return
        await interaction.followup.send(
            view=_LyricsView(res[0], res[1], res[2], interaction.user.id), ephemeral=True
        )


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class MusicCog(commands.GroupCog, group_name="music", group_description="Fast music player, search, lyrics & Spotify"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="search", description="Fast music search with 320kbps player, lyrics & details")
    async def search(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        tracks = await _fetch_saavn_tracks(self.bot, query, limit=5)
        if not tracks:
            tracks = await _fetch_ytdlp_tracks(query, limit=5)
        if not tracks:
            await interaction.followup.send(view=cv2_err(f"No results for `{query}`."), ephemeral=True)
            return
        await interaction.followup.send(view=_MusicSearchView(self.bot, tracks, query, interaction.user.id))

    @app_commands.command(name="play", description="Instantly play/send a song (320kbps fast API or URL)")
    async def play(self, interaction: discord.Interaction, query_or_url: str) -> None:
        await interaction.response.defer()
        if query_or_url.startswith(("http://", "https://")):
            track = {
                "title": query_or_url,
                "artist": "Link",
                "duration": None,
                "quality": "bestaudio",
                "page_url": query_or_url,
                "download_url": "",
                "provider": "yt-dlp",
            }
            await _send_track_audio(self.bot, interaction, track)
            return

        tracks = await _fetch_saavn_tracks(self.bot, query_or_url, limit=1)
        if not tracks:
            tracks = await _fetch_ytdlp_tracks(query_or_url, limit=1)
        if not tracks:
            await interaction.followup.send(
                view=cv2_err(f"No song found for `{query_or_url}`."), ephemeral=True
            )
            return
        await _send_track_audio(self.bot, interaction, tracks[0])

    @app_commands.command(name="lyrics", description="Fetch song lyrics (free, keyless)")
    async def lyrics(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        res = await _fetch_lyrics_pages(self.bot, query)
        if not res:
            await interaction.followup.send(view=cv2_err(f"No lyrics found for `{query}`."), ephemeral=True)
            return
        await interaction.followup.send(
            view=_LyricsView(res[0], res[1], res[2], interaction.user.id)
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
