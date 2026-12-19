from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote

import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image

from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

_MAX_UPLOAD = 24 * 1024 * 1024
_PCT_RE = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%\s+of\s+~?(\S+)(?:\s+at\s+(\S+))?(?:\s+ETA\s+(\S+))?")


def _progress_bar(pct: float, width: int = 14) -> str:
    filled = max(0, min(width, round(pct / 100 * width)))
    return "▰" * filled + "▱" * (width - filled)


def _status_view(
    stage: str,
    detail: str,
    *,
    title: str = "Media Downloader",
    thumbnail_url: str | None = None,
    color: int = COLOR_BASE,
) -> discord.ui.LayoutView:
    return cv2_card(
        title,
        f"**{stage}**\n{detail}",
        color=color,
        thumbnail_url=thumbnail_url,
        footer="yt-dlp",
        timeout=None,
    )


def _inspect_image_sync(raw: bytes) -> dict[str, object]:
    img = Image.open(io.BytesIO(raw))
    w, h = img.size
    rgb = img.convert("RGB").resize((1, 1)).getpixel((0, 0))
    hex_col = f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}" if isinstance(rgb, tuple) else "—"
    has_exif = bool(img.getexif())
    from math import gcd

    g = gcd(w, h) if w and h else 1
    return {
        "format": img.format or "UNKNOWN",
        "mode": img.mode,
        "width": w,
        "height": h,
        "ratio": f"{w // g}:{h // g}",
        "dominant": hex_col,
        "has_exif": has_exif,
        "bytes": len(raw),
    }


class _ImageSearchView(discord.ui.LayoutView):
    def __init__(self, results: list[dict[str, str]], query: str, author_id: int) -> None:
        super().__init__(timeout=180)
        self.results = results
        self.query = query
        self.author_id = author_id
        self.index = 0
        self._build()

    def _build(self) -> None:
        self.clear_items()
        item = self.results[self.index]
        total = len(self.results)
        title = trunc(item.get("title") or self.query, 120)
        source = item.get("source") or "web"

        prev_btn = discord.ui.Button(label="‹", style=discord.ButtonStyle.secondary, disabled=self.index <= 0)
        page_btn = discord.ui.Button(
            label=f"{self.index + 1} / {total}", style=discord.ButtonStyle.secondary, disabled=True
        )
        next_btn = discord.ui.Button(
            label="›", style=discord.ButtonStyle.secondary, disabled=self.index >= total - 1
        )
        prev_btn.callback = self._on_prev  # type: ignore[method-assign]
        next_btn.callback = self._on_next  # type: ignore[method-assign]

        row = discord.ui.ActionRow(prev_btn, page_btn, next_btn)
        if item.get("page_url", "").startswith("http"):
            row.add_item(discord.ui.Button(label="Source", url=item["page_url"]))

        container = discord.ui.Container(
            discord.ui.TextDisplay(f"### {title}"),
            discord.ui.MediaGallery(discord.MediaGalleryItem(item["url"])),
            row,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(
                f"-# {source} · {self.query} · made by [ylemn](https://discord.com/users/1449235608022286347)"
            ),
            accent_color=COLOR_BASE,
        )
        self.add_item(container)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can control this gallery."), ephemeral=True
            )
            return False
        return True

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        if not await self._check(interaction):
            return
        self.index = max(0, self.index - 1)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        if not await self._check(interaction):
            return
        self.index = min(len(self.results) - 1, self.index + 1)
        self._build()
        await interaction.response.edit_message(view=self)


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class MediaCog(commands.GroupCog, group_name="media", group_description="Image search, lookup & downloader"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    async def _search_images(self, query: str) -> list[dict[str, str]]:
        results: list[dict[str, str]] = []
        try:
            status, data = await self.bot.web.get_json(
                "https://api.openverse.org/v1/images/",
                params={"q": query, "page_size": 10},
            )
            if status == 200 and isinstance(data, dict):
                for r in data.get("results", []):
                    u = r.get("url", "")
                    if u.startswith(("http://", "https://")):
                        results.append(
                            {
                                "title": r.get("title") or query,
                                "url": u,
                                "page_url": r.get("foreign_landing_url") or u,
                                "source": r.get("source") or "openverse",
                            }
                        )
        except Exception:
            pass

        if results:
            return results

        status, data = await self.bot.web.get_json(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": query,
                "gsrnamespace": 6,
                "gsrlimit": 10,
                "prop": "imageinfo",
                "iiprop": "url|mime",
                "format": "json",
            },
        )
        if status == 200 and isinstance(data, dict):
            for page in (data.get("query", {}).get("pages") or {}).values():
                info = (page.get("imageinfo") or [{}])[0]
                mime = info.get("mime", "")
                u = info.get("url", "")
                if mime.startswith("image/") and u.startswith("http"):
                    results.append(
                        {
                            "title": page.get("title", "").removeprefix("File:") or query,
                            "url": u,
                            "page_url": info.get("descriptionurl") or u,
                            "source": "wikimedia",
                        }
                    )
        return results

    @app_commands.command(name="img", description="Search for images with an interactive gallery")
    async def img(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        results = await self._search_images(query)
        if not results:
            await interaction.followup.send(
                view=cv2_err(f"No images found for `{query}`."), ephemeral=True
            )
            return
        await interaction.followup.send(view=_ImageSearchView(results, query, interaction.user.id))

    @app_commands.command(name="imglookup", description="Reverse image lookup & metadata inspector")
    async def imglookup(
        self,
        interaction: discord.Interaction,
        image: discord.Attachment | None = None,
        url: str | None = None,
    ) -> None:
        if image is None and not url:
            await interaction.response.send_message(
                view=cv2_err("Provide an attached `image` or an image `url`."), ephemeral=True
            )
            return
        target_url = image.url if image else (url or "").strip()
        if not target_url.startswith(("http://", "https://")):
            await interaction.response.send_message(
                view=cv2_err("URL must start with `http://` or `https://`."), ephemeral=True
            )
            return

        await interaction.response.defer()
        meta_block = f"**Source:** [Open Image]({target_url})"
        try:
            raw = await image.read() if image else await self.bot.web.get_bytes(target_url, max_bytes=12 * 1024 * 1024)
            info = await asyncio.to_thread(_inspect_image_sync, raw)
            meta_block = (
                f"**Format:** `{info['format']}` · **Mode:** `{info['mode']}`\n"
                f"**Resolution:** `{info['width']}×{info['height']}` (`{info['ratio']}`)\n"
                f"**Size:** `{info['bytes'] / 1024:.1f} KB` · **Dominant:** `{info['dominant']}` · **EXIF:** `{'Yes' if info['has_exif'] else 'No'}`"
            )
        except Exception:
            pass

        enc = quote(target_url, safe="")
        row = discord.ui.ActionRow(
            discord.ui.Button(label="Google Lens", url=f"https://lens.google.com/uploadbyurl?url={enc}"),
            discord.ui.Button(label="Yandex", url=f"https://yandex.com/images/search?rpt=imageview&url={enc}"),
            discord.ui.Button(label="TinEye", url=f"https://tineye.com/search?url={enc}"),
            discord.ui.Button(label="SauceNAO", url=f"https://saucenao.com/search.php?url={enc}"),
        )
        view = cv2_card(
            "Image Lookup",
            meta_block,
            thumbnail_url=target_url,
            action_row=row,
            color=COLOR_BASE,
        )
        await interaction.followup.send(view=view)

    @app_commands.command(name="dl", description="Download video or audio from a link with live progress")
    async def dl(
        self,
        interaction: discord.Interaction,
        url: str,
        audio_only: bool = False,
    ) -> None:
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

        await interaction.response.send_message(
            view=_status_view("◌ Extracting URL…", f"`{trunc(url, 80)}`")
        )
        msg = await interaction.original_response()

        meta_title = "Media Downloader"
        meta_thumb: str | None = None
        meta_uploader = ""
        meta_duration = ""

        # Step 1: Probe metadata cleanly before downloading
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
                info = json.loads(p_out.decode(errors="replace"))
                meta_title = trunc(str(info.get("title") or "Media"), 100)
                meta_thumb = info.get("thumbnail") if str(info.get("thumbnail", "")).startswith("http") else None
                meta_uploader = str(info.get("uploader") or info.get("channel") or "")
                dur = info.get("duration")
                if isinstance(dur, (int, float)):
                    m, s = divmod(int(dur), 60)
                    h, m = divmod(m, 60)
                    meta_duration = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
                sub = " · ".join(x for x in (meta_uploader, meta_duration, "mp3" if audio_only else "mp4") if x)
                await msg.edit(
                    view=_status_view(
                        "◌ Starting download…",
                        f"`{_progress_bar(0)}` **0.0%** · {sub or 'preparing stream'}",
                        title=meta_title,
                        thumbnail_url=meta_thumb,
                    )
                )
        except Exception:
            pass

        tmpdir = tempfile.mkdtemp(prefix="lit-dl-")
        try:
            out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
            if audio_only:
                cmd = [
                    "yt-dlp",
                    "--no-playlist",
                    "--newline",
                    "--progress",
                    "--max-filesize",
                    "24M",
                    "-x",
                    "--audio-format",
                    "mp3",
                    "-o",
                    out_tpl,
                    url,
                ]
            else:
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
            start_t = time.monotonic()

            assert proc.stdout is not None
            while True:
                if time.monotonic() - start_t > 75:
                    proc.kill()
                    await msg.edit(view=cv2_err("Download timed out (75s limit)."))
                    return
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode(errors="replace").strip()
                if not line:
                    continue
                last_line = line

                m = _PCT_RE.search(line)
                now = time.monotonic()
                if m and (now - last_edit >= 1.25):
                    last_edit = now
                    pct = float(m.group(1))
                    total_sz = m.group(2)
                    speed = m.group(3) or "—"
                    eta = m.group(4) or "—"
                    detail = f"`{_progress_bar(pct)}` **{pct:.1f}%** of `{total_sz}`\n-# speed `{speed}` · eta `{eta}`"
                    try:
                        await msg.edit(
                            view=_status_view(
                                "◌ Downloading…",
                                detail,
                                title=meta_title,
                                thumbnail_url=meta_thumb,
                            )
                        )
                    except discord.HTTPException:
                        pass
                elif ("[Merger]" in line or "[ExtractAudio]" in line) and (now - last_edit >= 1.0):
                    last_edit = now
                    try:
                        await msg.edit(
                            view=_status_view(
                                "◌ Processing media…",
                                "`ffmpeg` merging / encoding stream",
                                title=meta_title,
                                thumbnail_url=meta_thumb,
                            )
                        )
                    except discord.HTTPException:
                        pass

            await proc.wait()
            if proc.returncode != 0:
                await msg.edit(view=cv2_err(trunc(last_line or "Download failed.", 400)))
                return

            files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
            if not files:
                await msg.edit(view=cv2_err("File exceeded 24 MB limit or no media extracted."))
                return

            media_path = max(files, key=lambda p: p.stat().st_size)
            size = media_path.stat().st_size
            if size > _MAX_UPLOAD:
                await msg.edit(
                    view=cv2_err(f"Downloaded file is `{size / (1024*1024):.1f} MB` (exceeds 24 MB limit).")
                )
                return

            try:
                await msg.edit(
                    view=_status_view(
                        "◌ Uploading to Discord…",
                        f"`{_progress_bar(100)}` **100%** · `{size / (1024*1024):.2f} MB`",
                        title=meta_title,
                        thumbnail_url=meta_thumb,
                        color=COLOR_OK,
                    )
                )
            except discord.HTTPException:
                pass

            filename = f"lit.{media_path.suffix.lstrip('.') or 'mp4'}"
            file = discord.File(str(media_path), filename=filename)
            info_line = " · ".join(
                x for x in (meta_uploader, meta_duration, f"{size / (1024*1024):.2f} MB") if x
            )
            layout = discord.ui.LayoutView(timeout=None)
            layout.add_item(
                discord.ui.Container(
                    discord.ui.TextDisplay(f"### {meta_title}"),
                    discord.ui.File(f"attachment://{filename}"),
                    discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                    discord.ui.TextDisplay(
                        f"-# {info_line} · [source]({url}) · made by [ylemn](https://discord.com/users/1449235608022286347)"
                    ),
                    accent_color=COLOR_OK,
                )
            )
            await msg.edit(view=layout, attachments=[file])
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)


async def setup(bot: LitBot) -> None:
    await bot.add_cog(MediaCog(bot))
