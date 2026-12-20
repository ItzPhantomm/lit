from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote, urlparse

import discord
from bs4 import BeautifulSoup
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw

from core.brand import watermark_line
from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err, trunc
from handlers.music import _InlineLyricsCard, _fetch_lyrics_bundle

if TYPE_CHECKING:
    from core.bot import LitBot

log = logging.getLogger("lit.social")

_LASTFM_API = "https://ws.audioscrobbler.com/2.0/"
_LASTFM_USER_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_LASTFM_IMG_SIZE_RE = re.compile(r"/i/u/(?:\d+x\d+|\d+s|ar0)/")
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_MAX_UPLOAD = 24 * 1024 * 1024
_REPOST_TIMEOUT = 60.0
_PCT_RE = re.compile(
    r"\[download\]\s+(\d+(?:\.\d+)?)%\s+of\s+~?(\S+)(?:\s+at\s+(\S+))?(?:\s+ETA\s+(\S+))?"
)

_PERIOD_LABELS = {
    "7day": "7 Days",
    "1month": "1 Month",
    "3month": "3 Months",
    "6month": "6 Months",
    "12month": "1 Year",
    "overall": "All Time",
}

_KIND_META = {
    "tracks": ("user.gettoptracks", "toptracks", "track", "Top Tracks"),
    "artists": ("user.gettopartists", "topartists", "artist", "Top Artists"),
    "albums": ("user.gettopalbums", "topalbums", "album", "Top Albums"),
}


def _lastfm_api_key() -> str:
    return os.getenv("LASTFM_API_KEY", "").strip()


def _valid_lastfm_user(username: str) -> str | None:
    clean = username.strip()
    if not _LASTFM_USER_RE.match(clean):
        return None
    return clean


def _upgrade_lastfm_art(url: str | None) -> str | None:
    if not url or not url.startswith(("http://", "https://")):
        return None
    if "2a96cbd8b46e442fc41c2b86b821562f" in url:
        return None
    if "lastfm.freetls.fastly.net" in url:
        return _LASTFM_IMG_SIZE_RE.sub("/i/u/300x300/", url)
    return url


def _fmt_dur(sec: Any) -> str:
    try:
        total = max(0, int(float(sec)))
    except (TypeError, ValueError):
        return "—"
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _fmt_count(val: Any) -> str:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return "—"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return f"{n:,}"


def _progress_bar(pct: float, width: int = 14) -> str:
    filled = max(0, min(width, round(max(0.0, min(100.0, pct)) / 100 * width)))
    return "▰" * filled + "▱" * (width - filled)


def _detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    if "tiktok.com" in host:
        return "TikTok"
    if "instagram.com" in host:
        return "Instagram Reels" if "/reel" in url.lower() else "Instagram"
    if host in ("x.com", "twitter.com", "vxtwitter.com", "fxtwitter.com"):
        return "X / Twitter"
    if "reddit.com" in host or host == "redd.it":
        return "Reddit"
    if "youtube.com" in host or host == "youtu.be":
        return "YouTube Shorts" if "/shorts/" in url.lower() else "YouTube"
    return host or "Video"


def _mock_text(text: str) -> str:
    out: list[str] = []
    upper = False
    for ch in text:
        if ch.isalpha():
            out.append(ch.upper() if upper else ch.lower())
            upper = not upper
        else:
            out.append(ch)
    return "".join(out)


def _ship_score(id_a: int, id_b: int) -> int:
    lo, hi = (id_a, id_b) if id_a <= id_b else (id_b, id_a)
    digest = hashlib.sha256(f"lit-ship:{lo}:{hi}".encode("ascii")).digest()
    return int.from_bytes(digest[:2], "big") % 101


def _ship_name(name_a: str, name_b: str) -> str:
    a = name_a.strip() or "User"
    b = name_b.strip() or "User"
    cut_a = max(1, (len(a) + 1) // 2)
    cut_b = len(b) // 2
    return (a[:cut_a] + b[cut_b:]).strip() or a


def _ship_verdict(score: int) -> str:
    if score >= 90:
        return "Soulmates — basically married already."
    if score >= 75:
        return "Strong chemistry. Dangerous potential."
    if score >= 55:
        return "Solid vibe. Worth a coffee."
    if score >= 35:
        return "Mixed signals. Maybe just friends."
    if score >= 15:
        return "Awkward silence energy."
    return "Oil and water. Run."


def _key_missing_view(feature: str) -> discord.ui.LayoutView:
    return cv2_card(
        "Last.fm Setup Needed",
        (
            f"**{feature}** uses the official Last.fm API.\n"
            "Set `LASTFM_API_KEY` in the bot environment and restart.\n\n"
            "-# Get a free key at https://www.last.fm/api/account/create · "
            "`/fm np` already works without a key."
        ),
        color=COLOR_BASE,
        footer="last.fm",
    )


async def _fetch_lastfm_np_api(bot: LitBot, username: str, api_key: str) -> dict[str, Any]:
    status, data = await bot.web.get_json(
        _LASTFM_API,
        params={
            "method": "user.getrecenttracks",
            "user": username,
            "api_key": api_key,
            "format": "json",
            "limit": 1,
        },
    )
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"Last.fm API returned HTTP {status}.")
    if data.get("error"):
        raise RuntimeError(str(data.get("message") or f"Last.fm error {data['error']}."))

    tracks = (data.get("recenttracks") or {}).get("track") or []
    if isinstance(tracks, dict):
        tracks = [tracks]
    if not tracks:
        raise RuntimeError(f"No recent tracks found for `{username}`.")

    t = tracks[0]
    artist_obj = t.get("artist") or {}
    album_obj = t.get("album") or {}
    artist = artist_obj.get("#text") if isinstance(artist_obj, dict) else str(artist_obj)
    album = album_obj.get("#text") if isinstance(album_obj, dict) else str(album_obj)
    images = t.get("image") or []
    raw_img = images[-1].get("#text") if images and isinstance(images[-1], dict) else None
    attr = t.get("@attr") or {}
    now_playing = str(attr.get("nowplaying", "")).lower() == "true"
    date_obj = t.get("date") or {}
    played_at = date_obj.get("#text") if isinstance(date_obj, dict) else ""

    return {
        "username": username,
        "track": str(t.get("name") or "Unknown Track"),
        "artist": str(artist or "Unknown Artist"),
        "album": str(album or "").strip(),
        "url": str(t.get("url") or f"https://www.last.fm/user/{quote(username, safe='')}"),
        "image": _upgrade_lastfm_art(raw_img),
        "now_playing": now_playing,
        "timestamp": played_at,
        "source": "api",
    }


async def _fetch_lastfm_np_scrape(bot: LitBot, username: str) -> dict[str, Any]:
    enc = quote(username, safe="")
    urls = (
        f"https://www.last.fm/user/{enc}/partial/recenttracks",
        f"https://www.last.fm/user/{enc}",
    )
    html_text = ""
    last_status = 0

    for url in urls:
        try:
            async with bot.web.session.get(url, headers=_BROWSER_HEADERS) as resp:
                last_status = resp.status
                if resp.status == 404:
                    raise RuntimeError(f"Last.fm user `{username}` was not found.")
                if resp.status == 200:
                    html_text = await resp.text()
                    if "chartlist-row" in html_text:
                        break
        except RuntimeError:
            raise
        except Exception:
            continue

    if not html_text:
        raise RuntimeError(f"Could not fetch Last.fm profile (HTTP {last_status or 'ERR'}).")

    soup = BeautifulSoup(html_text, "html.parser")
    row = soup.select_one("tr.chartlist-row")
    if row is None:
        raise RuntimeError(f"No recent tracks found for `{username}` (profile may be private or empty).")

    row_classes = row.get("class") or []
    now_playing = (
        "chartlist-row--now-scrobbling" in row_classes
        or row.select_one(".chartlist-now-scrobbling") is not None
    )

    name_el = row.select_one(".chartlist-name a") or row.select_one(".chartlist-name")
    artist_el = row.select_one(".chartlist-artist a") or row.select_one(".chartlist-artist")
    album_el = row.select_one(".chartlist-album a") or row.select_one(".chartlist-album")
    img_el = row.select_one(".chartlist-image img")
    ts_el = row.select_one(".chartlist-timestamp span") or row.select_one(".chartlist-timestamp")

    track = name_el.get_text(strip=True) if name_el else "Unknown Track"
    artist = artist_el.get_text(strip=True) if artist_el else "Unknown Artist"
    album = album_el.get_text(strip=True) if album_el else ""

    href = name_el.get("href") if name_el and name_el.has_attr("href") else ""
    track_url = (
        f"https://www.last.fm{href}"
        if isinstance(href, str) and href.startswith("/")
        else (str(href) if str(href).startswith("http") else f"https://www.last.fm/user/{enc}")
    )

    raw_img = None
    if img_el:
        raw_img = img_el.get("src") or img_el.get("data-src")

    ts = ""
    if ts_el and not now_playing:
        ts = str(ts_el.get("title") or ts_el.get_text(strip=True) or "").strip()

    return {
        "username": username,
        "track": track,
        "artist": artist,
        "album": album,
        "url": track_url,
        "image": _upgrade_lastfm_art(str(raw_img) if raw_img else None),
        "now_playing": now_playing,
        "timestamp": ts,
        "source": "web",
    }


async def _fetch_lastfm_np(bot: LitBot, username: str) -> dict[str, Any]:
    api_key = _lastfm_api_key()
    if api_key:
        try:
            return await _fetch_lastfm_np_api(bot, username, api_key)
        except Exception as exc:
            log.warning("Last.fm API failed for %s, falling back to HTML: %s", username, exc)
    return await _fetch_lastfm_np_scrape(bot, username)


async def _fetch_lastfm_top(
    bot: LitBot, username: str, kind: str, period: str, api_key: str, limit: int = 10
) -> list[dict[str, Any]]:
    method, root_key, item_key, _ = _KIND_META[kind]
    status, data = await bot.web.get_json(
        _LASTFM_API,
        params={
            "method": method,
            "user": username,
            "period": period,
            "limit": limit,
            "api_key": api_key,
            "format": "json",
        },
    )
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"Last.fm API returned HTTP {status}.")
    if data.get("error"):
        raise RuntimeError(str(data.get("message") or f"Last.fm error {data['error']}."))

    items = (data.get(root_key) or {}).get(item_key) or []
    if isinstance(items, dict):
        items = [items]
    return list(items)[:limit]


def _render_chart_grid(images_raw: list[bytes | None]) -> bytes:
    tile = 300
    cols = 3
    size = tile * cols
    canvas = Image.new("RGB", (size, size), (24, 24, 27))
    draw = ImageDraw.Draw(canvas)

    for idx in range(9):
        r, c = divmod(idx, cols)
        x0, y0 = c * tile, r * tile
        raw = images_raw[idx] if idx < len(images_raw) else None
        if raw:
            try:
                im = Image.open(io.BytesIO(raw)).convert("RGB")
                w, h = im.size
                side = min(w, h)
                left = (w - side) // 2
                top = (h - side) // 2
                im = im.crop((left, top, left + side, top + side)).resize(
                    (tile, tile), Image.Resampling.LANCZOS
                )
                canvas.paste(im, (x0, y0))
                continue
            except Exception:
                pass
        draw.rectangle((x0 + 4, y0 + 4, x0 + tile - 4, y0 + tile - 4), fill=(39, 39, 42))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


class _NowPlayingView(discord.ui.LayoutView):
    def __init__(self, bot: LitBot, info: dict[str, Any], display_name: str) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.info = info
        self.display_name = display_name
        self._build()

    def _build(self) -> None:
        info = self.info
        status_label = "Now Playing" if info["now_playing"] else "Last Played"
        artist = trunc(info["artist"], 120)
        album = trunc(info["album"], 120) if info.get("album") else ""
        lines = [f"**{artist}**"]
        if album:
            lines.append(f"-# on *{album}*")
        if info.get("timestamp") and not info["now_playing"]:
            lines.append(f"-# {info['timestamp']}")

        title = trunc(info["track"], 140)
        body = "\n".join(lines)
        thumb = info.get("image")

        items: list[discord.ui.Item] = []
        if thumb:
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"### {title}"),
                    discord.ui.TextDisplay(body),
                    accessory=discord.ui.Thumbnail(thumb),
                )
            )
        else:
            items.append(discord.ui.TextDisplay(f"### {title}\n{body}"))

        btn_lyrics = discord.ui.Button(label="Lyrics", style=discord.ButtonStyle.primary)
        btn_lyrics.callback = self._on_lyrics  # type: ignore[method-assign]
        row = discord.ui.ActionRow(
            discord.ui.Button(label="Last.fm", url=info["url"]),
            btn_lyrics,
        )
        items.append(row)
        items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        items.append(
            discord.ui.TextDisplay(
                watermark_line(f"{status_label} · {self.display_name} ({info['username']})")
            )
        )
        self.add_item(discord.ui.Container(*items, accent_color=COLOR_BASE))

    async def _on_lyrics(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        q = f"{self.info['track']} {self.info['artist']}".strip()
        bundle = await _fetch_lyrics_bundle(self.bot, q)
        if not bundle:
            await interaction.followup.send(
                view=cv2_err(f"No lyrics found for `{trunc(q, 100)}`."), ephemeral=True
            )
            return
        await interaction.followup.send(
            view=_InlineLyricsCard(bundle[0], bundle[1], bundle[2], bundle[3])
        )


class _LastFmTopView(discord.ui.LayoutView):
    def __init__(
        self,
        bot: LitBot,
        username: str,
        kind: str,
        period: str,
        items: list[dict[str, Any]],
        author_id: int,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.username = username
        self.kind = kind
        self.period = period
        self.items_data = items
        self.author_id = author_id
        self._build()

    def _format_lines(self) -> str:
        if not self.items_data:
            return "-# No scrobbles recorded for this period."
        lines: list[str] = []
        for i, item in enumerate(self.items_data, start=1):
            name = trunc(str(item.get("name") or "Unknown"), 60)
            plays = _fmt_count(item.get("playcount"))
            url = str(item.get("url") or "")
            label = f"[{name}]({url})" if url.startswith("http") else f"**{name}**"
            if self.kind in ("tracks", "albums"):
                artist_obj = item.get("artist") or {}
                artist = artist_obj.get("name") if isinstance(artist_obj, dict) else str(artist_obj)
                artist_txt = f" — {trunc(str(artist), 35)}" if artist else ""
                lines.append(f"`{i:>2}.` {label}{artist_txt} · `{plays}`")
            else:
                lines.append(f"`{i:>2}.` {label} · `{plays}`")
        return "\n".join(lines)

    def _build(self) -> None:
        self.clear_items()
        heading = _KIND_META[self.kind][3]
        p_label = _PERIOD_LABELS.get(self.period, self.period)

        select = discord.ui.Select(
            placeholder=f"Period: {p_label}",
            options=[
                discord.SelectOption(label=lbl, value=val, default=(val == self.period))
                for val, lbl in _PERIOD_LABELS.items()
            ],
        )
        select.callback = self._on_period  # type: ignore[method-assign]

        profile_url = f"https://www.last.fm/user/{quote(self.username, safe='')}"
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {heading} · {self.username}\n-# {p_label}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(trunc(self._format_lines(), 3400)),
                discord.ui.ActionRow(select),
                discord.ui.ActionRow(discord.ui.Button(label="Last.fm Profile", url=profile_url)),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("last.fm")),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_period(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can change this period."), ephemeral=True
            )
            return
        api_key = _lastfm_api_key()
        if not api_key:
            await interaction.response.send_message(
                view=_key_missing_view("/fm top"), ephemeral=True
            )
            return
        new_period = str(interaction.data["values"][0])  # type: ignore[index]
        await interaction.response.defer()
        try:
            self.items_data = await _fetch_lastfm_top(
                self.bot, self.username, self.kind, new_period, api_key
            )
            self.period = new_period
            self._build()
            await interaction.edit_original_response(view=self)
        except Exception as exc:
            await interaction.followup.send(
                view=cv2_err(trunc(str(exc), 400)), ephemeral=True
            )


def _repost_status_view(
    platform: str, stage: str, detail: str, *, title: str | None = None, thumb: str | None = None
) -> discord.ui.LayoutView:
    return cv2_card(
        title or f"{platform} Repost",
        f"**{stage}**\n{detail}",
        color=COLOR_BASE,
        thumbnail_url=thumb,
        footer=f"repost · {platform.lower()}",
        timeout=None,
    )


async def _run_repost(interaction: discord.Interaction, url: str) -> None:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        await interaction.response.send_message(
            view=cv2_err("URL must start with `http://` or `https://`."), ephemeral=True
        )
        return
    if not shutil.which("yt-dlp"):
        await interaction.response.send_message(
            view=cv2_err("`yt-dlp` is not installed on this host."), ephemeral=True
        )
        return

    platform = _detect_platform(url)
    await interaction.response.send_message(
        view=_repost_status_view(platform, "◌ Fetching metadata…", f"`{trunc(url, 80)}`")
    )
    msg = await interaction.original_response()

    meta: dict[str, Any] = {}
    meta_title = f"{platform} Video"
    meta_thumb: str | None = None
    author = ""
    views: Any = None
    likes: Any = None
    duration: Any = None
    webpage_url = url

    start_t = time.monotonic()
    try:
        probe = await asyncio.create_subprocess_exec(
            "yt-dlp",
            "--no-playlist",
            "--dump-single-json",
            "--no-download",
            url,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        p_out, _ = await asyncio.wait_for(probe.communicate(), timeout=20)
        if probe.returncode == 0 and p_out:
            meta = json.loads(p_out.decode(errors="replace"))
            meta_title = trunc(str(meta.get("title") or meta_title), 120)
            thumb = str(meta.get("thumbnail") or "")
            meta_thumb = thumb if thumb.startswith("http") else None
            author = str(
                meta.get("uploader") or meta.get("creator") or meta.get("channel") or ""
            ).strip()
            views = meta.get("view_count")
            likes = meta.get("like_count")
            duration = meta.get("duration")
            wp = str(meta.get("webpage_url") or "")
            if wp.startswith("http"):
                webpage_url = wp
    except Exception:
        pass

    tmpdir = tempfile.mkdtemp(prefix="lit-repost-")
    try:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            "yt-dlp",
            "--no-playlist",
            "--newline",
            "--progress",
            "--max-filesize",
            "24M",
            "-f",
            "bv*[filesize<22M][ext=mp4]+ba[filesize<2M][ext=m4a]/b[filesize<24M][ext=mp4]/b[filesize<24M]/best",
            "--merge-output-format",
            "mp4",
            "-o",
            out_tpl,
            url,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        last_edit = 0.0
        last_line = ""
        assert proc.stdout is not None
        while True:
            if time.monotonic() - start_t > _REPOST_TIMEOUT:
                proc.kill()
                await proc.wait()
                await msg.edit(view=cv2_err("Repost timed out (60s limit)."))
                return
            try:
                raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=10)
            except asyncio.TimeoutError:
                continue
            if not raw_line:
                break
            line = raw_line.decode(errors="replace").strip()
            if not line:
                continue
            last_line = line
            m = _PCT_RE.search(line)
            now = time.monotonic()
            if m and now - last_edit >= 1.25:
                last_edit = now
                pct = float(m.group(1))
                total_sz = m.group(2)
                speed = m.group(3) or "—"
                detail = (
                    f"`{_progress_bar(pct)}` **{pct:.1f}%** of `{total_sz}`\n"
                    f"-# speed `{speed}`"
                )
                try:
                    await msg.edit(
                        view=_repost_status_view(
                            platform, "◌ Downloading…", detail, title=meta_title, thumb=meta_thumb
                        )
                    )
                except discord.HTTPException:
                    pass

        await proc.wait()
        files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
        if not files:
            hint = trunc(last_line, 220) or "Video may be private, unsupported, or exceed 24 MB."
            await msg.edit(view=cv2_err(f"Could not download video.\n-# {hint}"))
            return

        target = max(files, key=lambda p: p.stat().st_size)
        size = target.stat().st_size
        if size > _MAX_UPLOAD:
            await msg.edit(
                view=cv2_err(f"Video is `{size / (1024 * 1024):.1f} MB` (limit: 24 MB).")
            )
            return

        filename = f"repost{target.suffix or '.mp4'}"
        stats_parts: list[str] = []
        if author:
            stats_parts.append(f"**{trunc(author, 40)}**")
        if views is not None:
            stats_parts.append(f"`{_fmt_count(views)}` views")
        if likes is not None:
            stats_parts.append(f"`{_fmt_count(likes)}` likes")
        if duration is not None:
            stats_parts.append(f"`{_fmt_dur(duration)}`")
        stats_line = " · ".join(stats_parts) if stats_parts else f"`{size / (1024 * 1024):.2f} MB`"

        view = discord.ui.LayoutView(timeout=300)
        view.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {meta_title}\n-# {stats_line}"),
                discord.ui.File(f"attachment://{filename}"),
                discord.ui.ActionRow(discord.ui.Button(label="Source", url=webpage_url)),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(platform)),
                accent_color=COLOR_BASE,
            )
        )
        await msg.edit(
            view=view,
            attachments=[discord.File(str(target), filename=filename)],
        )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --- Extra Context Menus (1 message + 4 user = 5 total) ---


@app_commands.context_menu(name="Mock Text")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_mock_text(interaction: discord.Interaction, message: discord.Message) -> None:
    content = message.clean_content.strip()
    if not content:
        await interaction.response.send_message(
            view=cv2_err("Message has no text content to mock."), ephemeral=True
        )
        return
    mocked = _mock_text(trunc(content, 1900))
    await interaction.response.send_message(
        view=cv2_card("Mock Text", mocked, color=COLOR_BASE, footer=message.author.display_name),
        ephemeral=True,
    )


@app_commands.context_menu(name="Avatar")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_avatar(interaction: discord.Interaction, user: discord.User) -> None:
    avatar_url = user.display_avatar.with_size(1024).url
    row = discord.ui.ActionRow(discord.ui.Button(label="Open Avatar", url=avatar_url))
    await interaction.response.send_message(
        view=cv2_card(
            f"{user.display_name}'s Avatar",
            gallery_url=avatar_url,
            action_row=row,
            color=COLOR_BASE,
            footer=f"@{user.name}",
        )
    )


@app_commands.context_menu(name="Banner")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_banner(interaction: discord.Interaction, user: discord.User) -> None:
    await interaction.response.defer()
    bot: LitBot = interaction.client  # type: ignore[assignment]
    try:
        fetched = await bot.fetch_user(user.id)
    except discord.HTTPException:
        fetched = user
    if fetched.banner is None:
        await interaction.followup.send(
            view=cv2_err(f"**{user.display_name}** does not have a profile banner."),
            ephemeral=True,
        )
        return
    banner_url = fetched.banner.with_size(1024).url
    row = discord.ui.ActionRow(discord.ui.Button(label="Open Banner", url=banner_url))
    await interaction.followup.send(
        view=cv2_card(
            f"{user.display_name}'s Banner",
            gallery_url=banner_url,
            action_row=row,
            color=COLOR_BASE,
            footer=f"@{user.name}",
        )
    )


@app_commands.context_menu(name="Ship")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_ship(interaction: discord.Interaction, user: discord.User) -> None:
    caller = interaction.user
    score = _ship_score(caller.id, user.id)
    s_name = _ship_name(caller.display_name, user.display_name)
    body = (
        f"**{caller.display_name}** × **{user.display_name}**\n"
        f"`{_progress_bar(score, width=16)}` **{score}%**\n"
        f"-# {_ship_verdict(score)}"
    )
    await interaction.response.send_message(
        view=cv2_card(
            f"Ship · {s_name}",
            body,
            thumbnail_url=user.display_avatar.with_size(256).url,
            color=COLOR_BASE,
            footer="compatibility",
        )
    )


@app_commands.context_menu(name="Hug")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_hug(interaction: discord.Interaction, user: discord.User) -> None:
    await interaction.response.defer()
    bot: LitBot = interaction.client  # type: ignore[assignment]
    gif_url: str | None = None

    try:
        status, data = await bot.web.get_json("https://nekos.best/api/v2/hug")
        if status == 200 and isinstance(data, dict):
            results = data.get("results") or []
            if results and isinstance(results[0], dict):
                cand = str(results[0].get("url") or "")
                if cand.startswith("http"):
                    gif_url = cand
    except Exception:
        pass

    if not gif_url:
        try:
            status, data = await bot.web.get_json(
                "https://api.otakugifs.xyz/gif", params={"reaction": "hug"}
            )
            if status == 200 and isinstance(data, dict):
                cand = str(data.get("url") or "")
                if cand.startswith("http"):
                    gif_url = cand
        except Exception:
            pass

    if not gif_url:
        await interaction.followup.send(
            view=cv2_err("Could not fetch a hug GIF right now."), ephemeral=True
        )
        return

    await interaction.followup.send(
        view=cv2_card(
            f"{interaction.user.display_name} hugs {user.display_name}",
            gallery_url=gif_url,
            color=COLOR_BASE,
            footer="hug",
        )
    )


class SocialCog(commands.Cog):
    """Last.fm integration, social video reposts & extra context menus."""

    fm = app_commands.Group(
        name="fm",
        description="Last.fm now playing, top lists & 3×3 collage charts",
        allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
        allowed_contexts=app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        ),
    )

    def __init__(self, bot: LitBot) -> None:
        self.bot = bot
        self._menus = (
            ctx_mock_text,
            ctx_avatar,
            ctx_banner,
            ctx_ship,
            ctx_hug,
        )
        for menu in self._menus:
            self.bot.tree.add_command(menu)

    async def cog_unload(self) -> None:
        for menu in self._menus:
            self.bot.tree.remove_command(menu.name, type=menu.type)

    async def _resolve_lastfm(
        self, interaction: discord.Interaction, target: discord.User | None
    ) -> tuple[str | None, discord.abc.User]:
        who = target or interaction.user
        username = await self.bot.db.get_lastfm(who.id)
        return username, who

    @fm.command(name="link", description="Link your Last.fm account")
    async def fm_link(self, interaction: discord.Interaction, username: str) -> None:
        clean = _valid_lastfm_user(username)
        if not clean:
            await interaction.response.send_message(
                view=cv2_err("Invalid Last.fm username. Use letters, numbers, `_`, or `-`."),
                ephemeral=True,
            )
            return
        await self.bot.db.set_lastfm(interaction.user.id, clean)
        url = f"https://www.last.fm/user/{quote(clean, safe='')}"
        await interaction.response.send_message(
            view=cv2_card(
                "Last.fm Linked",
                f"Linked your account to **`{clean}`**.",
                color=COLOR_OK,
                action_row=discord.ui.ActionRow(discord.ui.Button(label="Open Profile", url=url)),
                footer="last.fm",
            ),
            ephemeral=True,
        )

    @fm.command(name="unlink", description="Unlink your Last.fm account")
    async def fm_unlink(self, interaction: discord.Interaction) -> None:
        removed = await self.bot.db.delete_lastfm(interaction.user.id)
        if not removed:
            await interaction.response.send_message(
                view=cv2_err("No Last.fm account is currently linked."), ephemeral=True
            )
            return
        await interaction.response.send_message(
            view=cv2_card("Last.fm Unlinked", "Your Last.fm link has been removed.", color=COLOR_OK),
            ephemeral=True,
        )

    @fm.command(name="np", description="Show your (or a user's) now playing / last played track")
    async def fm_np(
        self, interaction: discord.Interaction, user: discord.User | None = None
    ) -> None:
        username, who = await self._resolve_lastfm(interaction, user)
        if not username:
            msg = (
                "Link your account first with `/fm link <username>`."
                if who.id == interaction.user.id
                else f"**{who.display_name}** has not linked a Last.fm account."
            )
            await interaction.response.send_message(view=cv2_err(msg), ephemeral=True)
            return

        await interaction.response.defer()
        try:
            info = await _fetch_lastfm_np(self.bot, username)
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(trunc(str(exc), 400)), ephemeral=True)
            return
        await interaction.followup.send(view=_NowPlayingView(self.bot, info, who.display_name))

    @fm.command(name="top", description="Show top tracks, artists, or albums from Last.fm")
    async def fm_top(
        self,
        interaction: discord.Interaction,
        kind: Literal["tracks", "artists", "albums"] = "tracks",
        period: Literal["7day", "1month", "overall"] = "7day",
        user: discord.User | None = None,
    ) -> None:
        api_key = _lastfm_api_key()
        if not api_key:
            await interaction.response.send_message(
                view=_key_missing_view("/fm top"), ephemeral=True
            )
            return

        username, who = await self._resolve_lastfm(interaction, user)
        if not username:
            msg = (
                "Link your account first with `/fm link <username>`."
                if who.id == interaction.user.id
                else f"**{who.display_name}** has not linked a Last.fm account."
            )
            await interaction.response.send_message(view=cv2_err(msg), ephemeral=True)
            return

        await interaction.response.defer()
        try:
            items = await _fetch_lastfm_top(self.bot, username, kind, period, api_key)
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(trunc(str(exc), 400)), ephemeral=True)
            return
        await interaction.followup.send(
            view=_LastFmTopView(self.bot, username, kind, period, items, interaction.user.id)
        )

    @fm.command(name="chart", description="Render a 3×3 album cover collage from Last.fm")
    async def fm_chart(
        self,
        interaction: discord.Interaction,
        period: Literal["7day", "1month", "overall"] = "7day",
        user: discord.User | None = None,
    ) -> None:
        api_key = _lastfm_api_key()
        if not api_key:
            await interaction.response.send_message(
                view=_key_missing_view("/fm chart"), ephemeral=True
            )
            return

        username, who = await self._resolve_lastfm(interaction, user)
        if not username:
            msg = (
                "Link your account first with `/fm link <username>`."
                if who.id == interaction.user.id
                else f"**{who.display_name}** has not linked a Last.fm account."
            )
            await interaction.response.send_message(view=cv2_err(msg), ephemeral=True)
            return

        await interaction.response.defer()
        try:
            albums = await _fetch_lastfm_top(self.bot, username, "albums", period, api_key, limit=9)
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(trunc(str(exc), 400)), ephemeral=True)
            return

        if not albums:
            await interaction.followup.send(
                view=cv2_err(f"No top albums found for `{username}` in this period."),
                ephemeral=True,
            )
            return

        async def _dl(url: str | None) -> bytes | None:
            if not url:
                return None
            try:
                return await self.bot.web.get_bytes(url, max_bytes=4 * 1024 * 1024)
            except Exception:
                return None

        img_urls: list[str | None] = []
        for alb in albums[:9]:
            imgs = alb.get("image") or []
            raw_url = imgs[-1].get("#text") if imgs and isinstance(imgs[-1], dict) else None
            img_urls.append(_upgrade_lastfm_art(raw_url))

        raw_images = await asyncio.gather(*(_dl(u) for u in img_urls))
        png_bytes = await asyncio.to_thread(_render_chart_grid, list(raw_images))

        p_label = _PERIOD_LABELS.get(period, period)
        profile_url = f"https://www.last.fm/user/{quote(username, safe='')}"
        view = cv2_card(
            f"3×3 Chart · {username}",
            f"-# {p_label}",
            gallery_url="attachment://chart.png",
            action_row=discord.ui.ActionRow(discord.ui.Button(label="Last.fm", url=profile_url)),
            color=COLOR_BASE,
            footer=who.display_name,
        )
        await interaction.followup.send(
            view=view,
            file=discord.File(io.BytesIO(png_bytes), filename="chart.png"),
        )

    @app_commands.command(
        name="repost",
        description="Repost a video from TikTok, Instagram Reels, X, Reddit, or YouTube Shorts",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def repost(self, interaction: discord.Interaction, url: str) -> None:
        await _run_repost(interaction, url)


async def setup(bot: LitBot) -> None:
    await bot.add_cog(SocialCog(bot))
