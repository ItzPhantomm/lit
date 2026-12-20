from __future__ import annotations

import asyncio
import datetime as dt
import html
import io
import json
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import watermark_line
from core.ui import COLOR_BASE, cv2_card, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

log = logging.getLogger("lit.music")

_MAX_UPLOAD = 24 * 1024 * 1024
_SAAVN_SEARCH = "https://jiosaavn-api-privatecvc2.vercel.app/search/songs"
_LRC_RE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)")

_FX_PRESETS = {
    "normal": [],
    "bass": ["equalizer=f=60:width_type=h:width=50:g=9", "equalizer=f=120:width_type=h:width=60:g=6"],
    "nightcore": ["asetrate=48000*1.22", "aresample=48000", "atempo=1.02"],
    "slowed": ["asetrate=48000*0.85", "aresample=48000", "aecho=0.8:0.88:60:0.4"],
    "vaporwave": ["asetrate=48000*0.8", "aresample=48000", "lowpass=f=3200"],
    "8d": ["apulsator=hz=0.125"],
}
_FX_LABELS = {
    "normal": "Normal",
    "bass": "Bass Boost",
    "nightcore": "Nightcore",
    "slowed": "Slowed + Reverb",
    "vaporwave": "Vaporwave",
    "8d": "8D Audio",
}

# Devanagari -> Hinglish (Latin letters only) tables
_DEVA_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
}
_DEVA_MATRAS = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
    "ं": "n", "ँ": "n", "ः": "h", "्": "",
}
_DEVA_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f",
    "ळ": "l", "।": ".", "॥": ".",
}
_DEVA_DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}


def _to_latin(text: str) -> str:
    """Transliterate Devanagari to Hinglish and strip non-Latin scripts."""
    if not any("\u0900" <= ch <= "\u097f" for ch in text):
        # Keep standard ASCII/Latin + common punctuation
        return re.sub(r"[^\x20-\x7e\u00c0-\u024f’‘“”—–…]+", "", text).strip()

    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        # Handle nukta digraphs
        if i + 1 < n and text[i + 1] == "\u093c" and (ch + "\u093c") in _DEVA_CONS:
            ch = ch + "\u093c"
            i += 1
        if ch in _DEVA_CONS:
            base = _DEVA_CONS[ch]
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt in _DEVA_MATRAS:
                out.append(base + _DEVA_MATRAS[nxt])
                i += 2
                continue
            # Drop inherent schwa at word end
            if nxt == "" or nxt.isspace() or not ("\u0900" <= nxt <= "\u097f"):
                out.append(base)
            else:
                out.append(base + "a")
        elif ch in _DEVA_VOWELS:
            out.append(_DEVA_VOWELS[ch])
        elif ch in _DEVA_MATRAS:
            out.append(_DEVA_MATRAS[ch])
        elif ch in _DEVA_DIGITS:
            out.append(_DEVA_DIGITS[ch])
        elif ch == "\u093c":
            pass
        else:
            out.append(ch)
        i += 1
    cleaned = "".join(out)
    cleaned = re.sub(r"[^\x20-\x7e\u00c0-\u024f’‘“”—–…]+", "", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _fmt_dur(sec: Any) -> str:
    try:
        total = max(0, int(float(sec)))
    except (TypeError, ValueError):
        return "—"
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _progress_bar(ratio: float, width: int = 14) -> str:
    pos = max(0, min(width - 1, round(max(0.0, min(1.0, ratio)) * (width - 1))))
    return "━" * pos + "●" + "─" * (width - pos - 1)


def _clean_text(val: Any) -> str:
    return html.unescape(str(val or "")).strip()


def _parse_lrc(lrc: str) -> list[tuple[float, str]]:
    lines: list[tuple[float, str]] = []
    for raw in lrc.splitlines():
        m = _LRC_RE.match(raw.strip())
        if not m:
            continue
        ts = int(m.group(1)) * 60 + float(m.group(2))
        txt = _to_latin(m.group(3).strip())
        if txt:
            lines.append((ts, txt))
    return sorted(lines, key=lambda x: x[0])


def _synced_window(lrc_lines: list[tuple[float, str]], elapsed: float) -> tuple[int, str]:
    if not lrc_lines:
        return -1, "-# No synced lyrics available for this track."
    idx = 0
    for i, (ts, _) in enumerate(lrc_lines):
        if ts <= elapsed:
            idx = i
        else:
            break
    start = max(0, idx - 2)
    end = min(len(lrc_lines), idx + 3)
    out: list[str] = []
    for i in range(start, end):
        line = trunc(lrc_lines[i][1], 95)
        if i == idx:
            out.append(f"**▸  {line}**")
        else:
            out.append(f"-# {line}")
    return idx, "\n".join(out)


def _build_af(preset: str, extras: list[str], volume: int) -> str:
    filters: list[str] = list(_FX_PRESETS.get(preset, []))
    if "extra_bass" in extras:
        filters.append("equalizer=f=55:width_type=h:width=45:g=10")
    if "vocal" in extras:
        filters.append("highpass=f=180,equalizer=f=2800:width_type=h:width=1000:g=4")
    if "echo" in extras:
        filters.append("aecho=0.8:0.85:55:0.35")
    if "norm" in extras:
        filters.append("loudnorm")
    vol = max(10, min(200, volume)) / 100.0
    if abs(vol - 1.0) > 0.01:
        filters.append(f"volume={vol:.2f}")
    return ",".join(filters)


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
                    "duration": float(item["duration"]) if item.get("duration") else None,
                    "language": _clean_text(item.get("language") or "—").title(),
                    "label": _clean_text(item.get("label") or "—"),
                    "plays": item.get("playCount"),
                    "thumb": thumb if str(thumb).startswith("http") else None,
                    "page_url": _clean_text(item.get("url") or ""),
                    "stream_url": dl_url,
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
                    "duration": float(obj["duration"]) if obj.get("duration") else None,
                    "language": "—",
                    "label": "YouTube",
                    "plays": obj.get("view_count"),
                    "thumb": thumb if str(thumb).startswith("http") else None,
                    "page_url": url,
                    "stream_url": "",
                    "download_url": "",
                    "quality": "bestaudio",
                    "provider": "youtube",
                }
            )
        return tracks
    except Exception:
        return []


async def _resolve_local_audio(bot: LitBot, track: dict[str, Any], tmpdir: str) -> str:
    """Download track to a local file so FFmpeg decodes/seeks reliably with zero HTTP silence."""
    dl_url = str(track.get("download_url") or "")
    if dl_url.startswith("http"):
        raw = await bot.web.get_bytes(dl_url, max_bytes=_MAX_UPLOAD)
        ext = "mp4" if dl_url.endswith(".mp4") else "m4a"
        out = Path(tmpdir) / f"audio.{ext}"
        out.write_bytes(raw)
        return str(out)

    target = str(track.get("page_url") or "")
    if not target or not shutil.which("yt-dlp"):
        raise RuntimeError("Could not resolve audio source.")
    out_tpl = str(Path(tmpdir) / "audio.%(ext)s")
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
    _, stderr = await asyncio.wait_for(proc.communicate(), timeout=45)
    files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
    if proc.returncode != 0 or not files:
        err = (stderr or b"").decode(errors="replace").strip()[-240:]
        raise RuntimeError(err or "Failed to fetch audio.")
    return str(max(files, key=lambda p: p.stat().st_size))


async def _fetch_lyrics_bundle(
    bot: LitBot, query: str
) -> tuple[str, str, list[tuple[float, str]], list[str]] | None:
    try:
        status, data = await bot.web.get_json("https://lrclib.net/api/search", params={"q": query})
    except Exception:
        return None
    if status != 200 or not isinstance(data, list) or not data:
        return None

    match = next((x for x in data if x.get("syncedLyrics")), None) or next(
        (x for x in data if x.get("plainLyrics")), None
    )
    if not match:
        return None

    synced = _parse_lrc(str(match.get("syncedLyrics") or ""))
    plain_raw = str(match.get("plainLyrics") or "").strip()
    if plain_raw:
        plain_latin = "\n".join(filter(None, (_to_latin(l) for l in plain_raw.splitlines())))
    elif synced:
        plain_latin = "\n".join(line for _, line in synced)
    else:
        plain_latin = ""

    pages: list[str] = []
    buf = ""
    for line in plain_latin.splitlines():
        if len(buf) + len(line) + 1 > 1200 and buf:
            pages.append(buf.strip())
            buf = line
        else:
            buf = f"{buf}\n{line}" if buf else line
    if buf.strip():
        pages.append(buf.strip())
    if not pages:
        pages = ["No lyrics text available."]
    return (
        _to_latin(str(match.get("trackName") or query)) or query,
        _to_latin(str(match.get("artistName") or "Unknown")) or "Unknown",
        synced,
        pages[:10],
    )


class _AudioFXModal(discord.ui.Modal, title="Audio Effects"):
    def __init__(self, session: _GuildMusicSession) -> None:
        super().__init__(timeout=180)
        self.session = session

        self.preset_radio = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label=label, value=key, default=(session.preset == key))
                for key, label in _FX_LABELS.items()
            ]
        )
        self.extras_group = discord.ui.CheckboxGroup(
            required=False,
            options=[
                discord.CheckboxGroupOption(
                    label="Extra Bass (+10dB)", value="extra_bass", default=("extra_bass" in session.extras)
                ),
                discord.CheckboxGroupOption(
                    label="Vocal Clarity", value="vocal", default=("vocal" in session.extras)
                ),
                discord.CheckboxGroupOption(
                    label="Echo / Reverb", value="echo", default=("echo" in session.extras)
                ),
                discord.CheckboxGroupOption(
                    label="Normalize Volume", value="norm", default=("norm" in session.extras)
                ),
            ],
        )
        self.volume_in = discord.ui.TextInput(
            default=str(session.volume),
            placeholder="10–200 (default 100)",
            max_length=3,
            required=True,
        )

        self.add_item(discord.ui.Label(text="Preset", component=self.preset_radio))
        self.add_item(discord.ui.Label(text="Filters", component=self.extras_group))
        self.add_item(discord.ui.Label(text="Volume (%)", component=self.volume_in))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw_vol = self.volume_in.value.strip()
        if not raw_vol.isdigit() or not (10 <= int(raw_vol) <= 200):
            await interaction.response.send_message(
                view=cv2_err("Volume must be between `10` and `200`."), ephemeral=True
            )
            return
        self.session.preset = self.preset_radio.value or "normal"
        self.session.extras = list(self.extras_group.values or [])
        self.session.volume = int(raw_vol)
        await interaction.response.defer()
        await self.session.restart_with_fx()
        await self.session.refresh_all()


class _GuildMusicSession:
    def __init__(self, bot: LitBot, guild_id: int) -> None:
        self.bot = bot
        self.guild_id = guild_id
        self.vc: discord.VoiceClient | None = None
        self.queue: list[dict[str, Any]] = []
        self.current: dict[str, Any] | None = None
        self.local_file: str | None = None
        self._tmpdir: str | None = None
        self.player_msg: discord.Message | None = None
        self.lyrics_msg: discord.Message | None = None
        self.started_at = 0.0
        self.paused_at: float | None = None
        self.seek_offset = 0.0
        self.preset = "normal"
        self.extras: list[str] = []
        self.volume = 100
        self.synced_lyrics: list[tuple[float, str]] = []
        self.plain_pages: list[str] = []
        self.lyrics_mode = "sync"  # sync | full
        self.lyrics_page = 0
        self._last_lyric_idx = -999
        self._ticker: asyncio.Task[None] | None = None
        self._suppress_after = False

    def elapsed(self) -> float:
        if not self.current:
            return 0.0
        if self.paused_at is not None:
            return max(0.0, self.seek_offset + (self.paused_at - self.started_at))
        return max(0.0, self.seek_offset + (time.monotonic() - self.started_at))

    def _cleanup_tmp(self) -> None:
        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None
        self.local_file = None

    def _make_source(self, filepath: str, start_sec: float = 0.0) -> discord.FFmpegPCMAudio:
        before = f"-ss {start_sec:.1f}" if start_sec > 1.0 else None
        af = _build_af(self.preset, self.extras, self.volume)
        opts = f'-vn -af "{af}"' if af else "-vn"
        return discord.FFmpegPCMAudio(filepath, before_options=before, options=opts)

    async def start_track(self, track: dict[str, Any], *, seek: float = 0.0) -> None:
        if not self.vc or not self.vc.is_connected():
            log.warning("start_track called with disconnected vc (guild=%s)", self.guild_id)
            return

        if not discord.opus.is_loaded():
            discord.opus._load_default()

        self.current = track
        self.seek_offset = seek
        self.paused_at = None
        self._last_lyric_idx = -999

        if seek == 0.0 or not self.local_file or not Path(self.local_file).exists():
            self._cleanup_tmp()
            self._tmpdir = tempfile.mkdtemp(prefix="lit-vc-")
            self.local_file = await _resolve_local_audio(self.bot, track, self._tmpdir)
            self.synced_lyrics = []
            self.plain_pages = []
            self.lyrics_page = 0
            q = f"{track.get('title', '')} {track.get('artist', '')}".strip()
            bundle = await _fetch_lyrics_bundle(self.bot, q)
            if bundle:
                _, _, self.synced_lyrics, self.plain_pages = bundle

        source = self._make_source(self.local_file, start_sec=seek)
        self.started_at = time.monotonic()

        self._suppress_after = True
        if self.vc.is_playing() or self.vc.is_paused():
            self.vc.stop()
        self._suppress_after = False

        def _after(err: Exception | None) -> None:
            if err:
                log.error("Voice playback error (guild=%s): %s", self.guild_id, err)
            if self._suppress_after:
                return
            self.bot.loop.create_task(self._on_track_end())

        conn = getattr(self.vc, "_connection", None)
        if getattr(conn, "dave_protocol_version", 0) > 0 and not getattr(conn, "can_encrypt", False):
            for _ in range(20):
                await asyncio.sleep(0.1)
                if getattr(conn, "can_encrypt", False) or not self.vc or not self.vc.is_connected():
                    break

        self.vc.play(source, after=_after)
        me_voice = self.vc.guild.me.voice if self.vc.guild and self.vc.guild.me else None
        perms = self.vc.channel.permissions_for(self.vc.guild.me) if self.vc.channel and self.vc.guild and self.vc.guild.me else None
        dave_sess = getattr(conn, "dave_session", None)
        log.info(
            "Playing '%s' in guild=%s (seek=%.1fs, af=%s, playing=%s, speak=%s, mute=%s, self_mute=%s, suppress=%s, dave_proto=%s, dave_ready=%s, can_enc=%s, mode=%s)",
            track.get("title"),
            self.guild_id,
            seek,
            _build_af(self.preset, self.extras, self.volume) or "none",
            self.vc.is_playing(),
            perms.speak if perms else None,
            me_voice.mute if me_voice else None,
            me_voice.self_mute if me_voice else None,
            me_voice.suppress if me_voice else None,
            getattr(conn, "dave_protocol_version", None),
            getattr(dave_sess, "ready", None) if dave_sess else None,
            getattr(conn, "can_encrypt", None),
            getattr(conn, "mode", None),
        )
        self._ensure_ticker()
        await self.refresh_all()

    async def restart_with_fx(self) -> None:
        if not self.current or not self.vc or not self.vc.is_connected():
            return
        await self.start_track(self.current, seek=self.elapsed())

    async def _on_track_end(self) -> None:
        if self.queue:
            nxt = self.queue.pop(0)
            try:
                await self.start_track(nxt)
            except Exception as exc:
                log.exception("Failed advancing queue: %s", exc)
                await self._on_track_end()
        else:
            self.current = None
            self._cleanup_tmp()
            await self.refresh_all()

    def _ensure_ticker(self) -> None:
        if self._ticker is None or self._ticker.done():
            self._ticker = self.bot.loop.create_task(self._tick_loop())

    async def _tick_loop(self) -> None:
        last_player_edit = 0.0
        disconnected_since: float | None = None
        while self.current and self.vc:
            await asyncio.sleep(1.5)
            if not self.vc.is_connected():
                if disconnected_since is None:
                    disconnected_since = time.monotonic()
                elif time.monotonic() - disconnected_since > 15.0:
                    log.warning("Tick loop stopping after 15s disconnected (guild=%s)", self.guild_id)
                    break
                continue
            disconnected_since = None
            if self.paused_at is not None:
                continue
            now = time.monotonic()
            if self.lyrics_msg and self.lyrics_mode == "sync" and self.synced_lyrics:
                idx, _ = _synced_window(self.synced_lyrics, self.elapsed())
                if idx != self._last_lyric_idx:
                    self._last_lyric_idx = idx
                    try:
                        await self.lyrics_msg.edit(view=_LiveLyricsMenuView(self))
                    except discord.NotFound:
                        log.info("Lyrics message deleted; clearing lyrics_msg (guild=%s)", self.guild_id)
                        self.lyrics_msg = None
                    except discord.HTTPException as exc:
                        log.warning("Lyrics edit failed (guild=%s): %s %s", self.guild_id, exc.status, exc.text)
                    except Exception:
                        log.exception("Unexpected error editing lyrics_msg (guild=%s)", self.guild_id)
            if self.player_msg and (now - last_player_edit >= 3.0):
                last_player_edit = now
                try:
                    await self.player_msg.edit(view=_PlayerCardView(self))
                except discord.NotFound:
                    log.info("Player message deleted; clearing player_msg (guild=%s)", self.guild_id)
                    self.player_msg = None
                except discord.HTTPException as exc:
                    log.warning("Player edit failed (guild=%s): %s %s", self.guild_id, exc.status, exc.text)
                except Exception:
                    log.exception("Unexpected error editing player_msg (guild=%s)", self.guild_id)

    async def refresh_all(self) -> None:
        if self.player_msg:
            try:
                await self.player_msg.edit(view=_PlayerCardView(self))
            except discord.HTTPException:
                pass
        if self.lyrics_msg:
            try:
                await self.lyrics_msg.edit(view=_LiveLyricsMenuView(self))
            except discord.HTTPException:
                pass

    async def stop_all(self) -> None:
        self._suppress_after = True
        self.queue.clear()
        self.current = None
        if self._ticker and not self._ticker.done():
            self._ticker.cancel()
        if self.vc and self.vc.is_connected():
            await self.vc.disconnect(force=True)
        self.vc = None
        self._cleanup_tmp()
        await self.refresh_all()


class _PlayerCardView(discord.ui.LayoutView):
    def __init__(self, session: _GuildMusicSession) -> None:
        super().__init__(timeout=None)
        self.session = session
        self._build()

    def _build(self) -> None:
        s = self.session
        if not s.current:
            self.add_item(
                discord.ui.Container(
                    discord.ui.TextDisplay("### Music\n-# Queue finished."),
                    discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                    discord.ui.TextDisplay(watermark_line()),
                    accent_color=COLOR_BASE,
                )
            )
            return

        t = s.current
        title = trunc(str(t.get("title") or "Track"), 100)
        artist = str(t.get("artist") or "Unknown")
        dur = float(t["duration"]) if t.get("duration") else 0.0
        el = min(s.elapsed(), dur) if dur else s.elapsed()
        bar = _progress_bar(el / dur) if dur else _progress_bar(0.0)
        icon = "⏸" if s.paused_at is not None else "▶"
        fx = _FX_LABELS.get(s.preset, "Normal")
        if s.extras:
            fx += f" +{len(s.extras)}"

        rem = max(0.0, dur - el) if dur else 0.0
        time_line = f"{icon} `{_fmt_dur(el)}` `{bar}` `{_fmt_dur(dur)}`  `-{_fmt_dur(rem)}`" if dur else f"{icon} `{_fmt_dur(el)}` `{bar}` `live`"
        meta = f"**{artist}**\n{time_line}\n-# {fx} · {s.volume}% · {len(s.queue)} queued"
        thumb = t.get("thumb")
        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"### {title}"),
                discord.ui.TextDisplay(meta),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb
            else discord.ui.TextDisplay(f"### {title}\n{meta}")
        )

        b_pause = discord.ui.Button(
            label="Resume" if s.paused_at is not None else "Pause",
            style=discord.ButtonStyle.secondary,
        )
        b_skip = discord.ui.Button(label="Skip", style=discord.ButtonStyle.secondary)
        b_stop = discord.ui.Button(label="Stop", style=discord.ButtonStyle.secondary)
        b_fx = discord.ui.Button(label="FX", style=discord.ButtonStyle.secondary)
        b_lyr = discord.ui.Button(label="Lyrics", style=discord.ButtonStyle.primary)

        b_pause.callback = self._on_pause  # type: ignore[method-assign]
        b_skip.callback = self._on_skip  # type: ignore[method-assign]
        b_stop.callback = self._on_stop  # type: ignore[method-assign]
        b_fx.callback = self._on_fx  # type: ignore[method-assign]
        b_lyr.callback = self._on_open_lyrics  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                header,
                discord.ui.ActionRow(b_pause, b_skip, b_stop, b_fx, b_lyr),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line()),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_pause(self, interaction: discord.Interaction) -> None:
        vc = self.session.vc
        if not vc:
            return
        if vc.is_playing():
            vc.pause()
            self.session.paused_at = time.monotonic()
        elif vc.is_paused():
            if self.session.paused_at is not None:
                self.session.seek_offset += self.session.paused_at - self.session.started_at
            self.session.started_at = time.monotonic()
            self.session.paused_at = None
            vc.resume()
        await interaction.response.edit_message(view=_PlayerCardView(self.session))

    async def _on_skip(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self.session._on_track_end()

    async def _on_stop(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self.session.stop_all()

    async def _on_fx(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_AudioFXModal(self.session))

    async def _on_open_lyrics(self, interaction: discord.Interaction) -> None:
        self.session.lyrics_mode = "sync" if self.session.synced_lyrics else "full"
        self.session.lyrics_page = 0
        self.session._last_lyric_idx = -999
        await interaction.response.send_message(view=_LiveLyricsMenuView(self.session))
        self.session.lyrics_msg = await interaction.original_response()
        self.session._ensure_ticker()


class _LiveLyricsMenuView(discord.ui.LayoutView):
    def __init__(self, session: _GuildMusicSession) -> None:
        super().__init__(timeout=None)
        self.session = session
        self._build()

    def _build(self) -> None:
        s = self.session
        if not s.current:
            self.add_item(
                discord.ui.Container(
                    discord.ui.TextDisplay("### Lyrics\n-# Nothing playing."),
                    discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                    discord.ui.TextDisplay(watermark_line()),
                    accent_color=COLOR_BASE,
                )
            )
            return

        t = s.current
        title = trunc(str(t.get("title") or "Track"), 100)
        artist = str(t.get("artist") or "Unknown")

        if s.lyrics_mode == "sync" and s.synced_lyrics:
            _, body = _synced_window(s.synced_lyrics, s.elapsed())
            sub = "live sync"
        else:
            body = s.plain_pages[s.lyrics_page] if s.plain_pages else "No lyrics found for this track."
            sub = f"full · {s.lyrics_page + 1}/{max(1, len(s.plain_pages))}"

        b_toggle = discord.ui.Button(
            label="Full Lyrics" if s.lyrics_mode == "sync" else "Live Sync",
            style=discord.ButtonStyle.secondary,
            disabled=not s.synced_lyrics,
        )
        b_toggle.callback = self._on_toggle  # type: ignore[method-assign]
        row = discord.ui.ActionRow(b_toggle)
        if s.lyrics_mode == "full" and len(s.plain_pages) > 1:
            bp = discord.ui.Button(
                label="‹", style=discord.ButtonStyle.secondary, disabled=s.lyrics_page <= 0
            )
            bn = discord.ui.Button(
                label="›",
                style=discord.ButtonStyle.secondary,
                disabled=s.lyrics_page >= len(s.plain_pages) - 1,
            )
            bp.callback = self._on_page(-1)  # type: ignore[method-assign]
            bn.callback = self._on_page(1)  # type: ignore[method-assign]
            row.add_item(bp)
            row.add_item(bn)

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {title}\n-# {artist} · {sub}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(trunc(body, 2200)),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line()),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        self.session.lyrics_mode = "full" if self.session.lyrics_mode == "sync" else "sync"
        self.session.lyrics_page = 0
        self.session._last_lyric_idx = -999
        await interaction.response.edit_message(view=_LiveLyricsMenuView(self.session))

    def _on_page(self, delta: int):
        async def _cb(interaction: discord.Interaction) -> None:
            self.session.lyrics_page = max(
                0, min(len(self.session.plain_pages) - 1, self.session.lyrics_page + delta)
            )
            await interaction.response.edit_message(view=_LiveLyricsMenuView(self.session))

        return _cb


class _InlineLyricsCard(discord.ui.LayoutView):
    def __init__(
        self, title: str, artist: str, synced: list[tuple[float, str]], pages: list[str]
    ) -> None:
        super().__init__(timeout=300)
        self.title = title
        self.artist = artist
        self.synced = synced
        self.pages = pages
        self.mode = "sync" if synced else "full"
        self.page = 0
        self.started_at = time.monotonic()
        self._build()

    def _build(self) -> None:
        self.clear_items()
        if self.mode == "sync" and self.synced:
            _, body = _synced_window(self.synced, time.monotonic() - self.started_at)
            sub = "synced"
        else:
            body = self.pages[self.page] if self.pages else "No lyrics found."
            sub = f"{self.page + 1}/{max(1, len(self.pages))}"

        b_toggle = discord.ui.Button(
            label="Full Lyrics" if self.mode == "sync" else "Live View",
            style=discord.ButtonStyle.secondary,
            disabled=not self.synced,
        )
        b_toggle.callback = self._on_toggle  # type: ignore[method-assign]
        row = discord.ui.ActionRow(b_toggle)
        if self.mode == "full" and len(self.pages) > 1:
            bp = discord.ui.Button(label="‹", style=discord.ButtonStyle.secondary, disabled=self.page <= 0)
            bn = discord.ui.Button(
                label="›", style=discord.ButtonStyle.secondary, disabled=self.page >= len(self.pages) - 1
            )
            bp.callback = self._on_page(-1)  # type: ignore[method-assign]
            bn.callback = self._on_page(1)  # type: ignore[method-assign]
            row.add_item(bp)
            row.add_item(bn)

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {trunc(self.title, 120)}\n-# {trunc(self.artist, 120)} · {sub}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(trunc(body, 2200)),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line()),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        self.mode = "full" if self.mode == "sync" else "sync"
        self.page = 0
        self._build()
        await interaction.response.edit_message(view=self)

    def _on_page(self, delta: int):
        async def _cb(interaction: discord.Interaction) -> None:
            self.page = max(0, min(len(self.pages) - 1, self.page + delta))
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb


class _AudioFileFallbackView(discord.ui.LayoutView):
    def __init__(
        self, bot: LitBot, track: dict[str, Any], filename: str, size: int, note: str | None = None
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.track = track
        self.filename = filename
        self.size = size
        self.note = note
        self._build()

    def _build(self) -> None:
        t = self.track
        title = trunc(str(t.get("title") or "Track"), 100)
        artist = str(t.get("artist") or "Unknown")
        dur = _fmt_dur(t.get("duration"))
        summary = f"**{artist}** · `{dur}` · `{self.size / (1024*1024):.2f} MB`"
        if self.note:
            summary += f"\n-# {self.note}"

        thumb = t.get("thumb")
        header: discord.ui.Item = (
            discord.ui.Section(
                discord.ui.TextDisplay(f"### {title}"),
                discord.ui.TextDisplay(summary),
                accessory=discord.ui.Thumbnail(thumb),
            )
            if thumb
            else discord.ui.TextDisplay(f"### {title}\n{summary}")
        )
        b_lyr = discord.ui.Button(label="Lyrics", style=discord.ButtonStyle.primary)
        b_lyr.callback = self._on_lyrics  # type: ignore[method-assign]
        row = discord.ui.ActionRow(b_lyr)
        if str(t.get("page_url", "")).startswith("http"):
            row.add_item(discord.ui.Button(label="Open", url=str(t["page_url"])))

        self.add_item(
            discord.ui.Container(
                header,
                discord.ui.File(f"attachment://{self.filename}"),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line()),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_lyrics(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        q = f"{self.track.get('title', '')} {self.track.get('artist', '')}".strip()
        bundle = await _fetch_lyrics_bundle(self.bot, q)
        if not bundle:
            await interaction.followup.send(view=cv2_err(f"No lyrics found for `{q}`."), ephemeral=True)
            return
        await interaction.followup.send(
            view=_InlineLyricsCard(bundle[0], bundle[1], bundle[2], bundle[3])
        )


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class MusicCog(commands.GroupCog, group_name="music", group_description="Voice player, synced lyrics & FX"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot
        self.sessions: dict[int, _GuildMusicSession] = {}

    def _session(self, guild_id: int) -> _GuildMusicSession:
        sess = self.sessions.get(guild_id)
        if not sess:
            sess = _GuildMusicSession(self.bot, guild_id)
            self.sessions[guild_id] = sess
        return sess

    async def _send_file_fallback(
        self, interaction: discord.Interaction, track: dict[str, Any], note: str | None = None
    ) -> None:
        tmpdir = tempfile.mkdtemp(prefix="lit-mus-")
        try:
            fp = await _resolve_local_audio(self.bot, track, tmpdir)
            size = Path(fp).stat().st_size
            fn = f"lit-track.{Path(fp).suffix.lstrip('.') or 'm4a'}"
            view = _AudioFileFallbackView(self.bot, track, fn, size, note=note)
            await interaction.followup.send(view=view, file=discord.File(fp, filename=fn))
        except Exception as exc:
            log.error("Fallback audio failed: %s", exc)
            await interaction.followup.send(view=cv2_err(f"Could not fetch audio: `{exc}`"), ephemeral=True)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    @app_commands.command(name="play", description="Play a song in VC with live lyrics & audio FX")
    async def play(self, interaction: discord.Interaction, query_or_url: str) -> None:
        await interaction.response.defer()
        if query_or_url.startswith(("http://", "https://")):
            track: dict[str, Any] = {
                "title": query_or_url,
                "artist": "Link",
                "duration": None,
                "quality": "bestaudio",
                "page_url": query_or_url,
                "stream_url": "",
                "download_url": "",
                "provider": "yt-dlp",
            }
        else:
            tracks = await _fetch_saavn_tracks(self.bot, query_or_url, limit=1)
            if not tracks:
                tracks = await _fetch_ytdlp_tracks(query_or_url, limit=1)
            if not tracks:
                await interaction.followup.send(
                    view=cv2_err(f"No song found for `{query_or_url}`."), ephemeral=True
                )
                return
            track = tracks[0]

        guild = interaction.guild
        member = interaction.user if isinstance(interaction.user, discord.Member) else (
            guild.get_member(interaction.user.id) if guild else None
        )
        vc_target = member.voice.channel if member and member.voice else None

        if guild and vc_target:
            sess = self._session(guild.id)
            try:
                if not discord.opus.is_loaded():
                    discord.opus._load_default()
                if sess.vc is None or not sess.vc.is_connected():
                    sess.vc = await vc_target.connect(self_deaf=True, timeout=15.0)
                elif sess.vc.channel != vc_target:
                    await sess.vc.move_to(vc_target)
            except Exception as exc:
                log.exception("VC connect failed (guild=%s): %s", guild.id, exc)
                await self._send_file_fallback(
                    interaction, track, note="Could not join VC — playing inline audio instead."
                )
                return

            if sess.current and (sess.vc.is_playing() or sess.vc.is_paused()):
                sess.queue.append(track)
                await sess.refresh_all()
                await interaction.followup.send(
                    view=cv2_card(
                        "Queued",
                        f"**{track['title']}** — {track['artist']} (`#{len(sess.queue)}`)",
                        color=COLOR_BASE,
                    ),
                    ephemeral=True,
                )
                return

            msg = await interaction.followup.send(
                view=cv2_card(track["title"], f"-# Preparing audio…", color=COLOR_BASE)
            )
            sess.player_msg = msg
            try:
                await sess.start_track(track)
            except Exception as exc:
                log.exception("start_track failed: %s", exc)
                await msg.edit(view=cv2_err(f"Playback failed: `{exc}`"))
            return

        has_token = bool(await self.bot.db.get_user_token(interaction.user.id))
        note = (
            "Inline audio (bot isn't in a VC here)."
            if has_token
            else "Join a VC in a server with lit for live voice + FX."
        )
        await self._send_file_fallback(interaction, track, note=note)

    @app_commands.command(name="fx", description="Audio effects & volume customization")
    async def fx(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or interaction.guild.id not in self.sessions:
            await interaction.response.send_message(view=cv2_err("Nothing playing here."), ephemeral=True)
            return
        sess = self.sessions[interaction.guild.id]
        if not sess.current:
            await interaction.response.send_message(view=cv2_err("Nothing playing right now."), ephemeral=True)
            return
        await interaction.response.send_modal(_AudioFXModal(sess))

    @app_commands.command(name="stop", description="Stop playback and leave voice")
    async def stop(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or interaction.guild.id not in self.sessions:
            await interaction.response.send_message(view=cv2_err("Not in a voice channel."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await self.sessions[interaction.guild.id].stop_all()
        await interaction.followup.send(view=cv2_card("Stopped", "Left the voice channel.", color=COLOR_BASE), ephemeral=True)

    @app_commands.command(name="lyrics", description="Synced & full lyrics (English / Hinglish)")
    async def lyrics(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        bundle = await _fetch_lyrics_bundle(self.bot, query)
        if not bundle:
            await interaction.followup.send(view=cv2_err(f"No lyrics found for `{query}`."), ephemeral=True)
            return
        await interaction.followup.send(
            view=_InlineLyricsCard(bundle[0], bundle[1], bundle[2], bundle[3])
        )

    @app_commands.command(name="now", description="Show a user's currently playing Spotify track")
    async def now(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        target = user or interaction.user
        member = target if isinstance(target, discord.Member) else (
            interaction.guild.get_member(target.id) if interaction.guild else None
        )
        if member is None:
            await interaction.response.send_message(
                view=cv2_err("Spotify presence is only visible in a server with lit."),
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
                color=COLOR_BASE,
                footer=member.display_name,
            )
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(MusicCog(bot))
