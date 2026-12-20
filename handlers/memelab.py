from __future__ import annotations

import asyncio
import datetime as dt
import io
import random
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from core.brand import watermark_line
from core.ui import COLOR_BASE, cv2_card, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

_MAX_IMAGE_BYTES = 12 * 1024 * 1024
_FONT_REGULAR = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
_FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

EffectName = Literal[
    "deepfry",
    "pixelate",
    "blur",
    "invert",
    "grayscale",
    "mirror",
    "wasted",
    "wanted",
    "demotivational",
    "speechbubble",
]

EFFECT_LIST: tuple[str, ...] = (
    "deepfry",
    "pixelate",
    "blur",
    "invert",
    "grayscale",
    "mirror",
    "wasted",
    "wanted",
    "demotivational",
    "speechbubble",
)

_EFFECT_LABELS: dict[str, tuple[str, str]] = {
    "deepfry": ("Deepfry", "Cranked saturation, sharpness & crunch"),
    "pixelate": ("Pixelate", "Low-res retro pixel blocks"),
    "blur": ("Blur", "Heavy Gaussian blur"),
    "invert": ("Invert", "Negative color inversion"),
    "grayscale": ("Grayscale", "Classic monochrome"),
    "mirror": ("Mirror", "Symmetric left-to-right reflection"),
    "wasted": ("Wasted", "GTA-style red WASTED overlay"),
    "wanted": ("Wanted", "Wild West sepia bounty poster"),
    "demotivational": ("Demotivational", "Black-bordered poster frame"),
    "speechbubble": ("Speech Bubble", "Transparent top bubble cutout"),
}

_DISCORD_THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    "dark": {
        "bg": (49, 51, 56),
        "text": (219, 222, 225),
        "name": (242, 243, 245),
        "muted": (148, 155, 164),
        "badge_bg": (88, 101, 242),
        "badge_fg": (255, 255, 255),
    },
    "midnight": {
        "bg": (15, 15, 18),
        "text": (220, 221, 222),
        "name": (255, 255, 255),
        "muted": (125, 130, 140),
        "badge_bg": (88, 101, 242),
        "badge_fg": (255, 255, 255),
    },
    "light": {
        "bg": (255, 255, 255),
        "text": (49, 51, 56),
        "name": (6, 6, 7),
        "muted": (92, 100, 112),
        "badge_bg": (88, 101, 242),
        "badge_fg": (255, 255, 255),
    },
}


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    primary = _FONT_BOLD if bold else _FONT_REGULAR
    fallback = _FONT_REGULAR if bold else _FONT_BOLD
    for path in (primary, fallback):
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _open_rgba(image_bytes: bytes, max_side: int = 1024) -> Image.Image:
    with Image.open(io.BytesIO(image_bytes)) as opened:
        img = ImageOps.exif_transpose(opened).convert("RGBA")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return img


def _open_rgb(image_bytes: bytes, max_side: int = 1024) -> Image.Image:
    rgba = _open_rgba(image_bytes, max_side=max_side)
    bg = Image.new("RGBA", rgba.size, (32, 34, 37, 255))
    return Image.alpha_composite(bg, rgba).convert("RGB")


def _save_png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _circular_rgba(img: Image.Image, size: int) -> Image.Image:
    fitted = ImageOps.fit(img.convert("RGBA"), (size, size), method=Image.Resampling.LANCZOS)
    scale = 2
    mask = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * scale - 1, size * scale - 1), fill=255)
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(fitted, (0, 0), mask)
    return out


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    width: int,
    y: int,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int] | tuple[int, int, int, int],
    *,
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int] | tuple[int, int, int, int] = (0, 0, 0),
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    tw = bbox[2] - bbox[0]
    x = (width - tw) // 2 - bbox[0]
    draw.text(
        (x, y),
        text,
        font=font,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=stroke_fill,
    )


def _wrap_px(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        while draw.textlength(current, font=font) > max_width and len(current) > 1:
            cut = max(1, int(len(current) * max_width / max(draw.textlength(current, font=font), 1)))
            while cut > 1 and draw.textlength(current[:cut], font=font) > max_width:
                cut -= 1
            lines.append(current[:cut])
            current = current[cut:]
        lines.append(current)
    return lines


def _fx_deepfry(img: Image.Image) -> Image.Image:
    w, h = img.size
    small = img.resize((max(16, int(w * 0.72)), max(16, int(h * 0.72))), Image.Resampling.BILINEAR)
    crisp = small.resize((w, h), Image.Resampling.NEAREST)
    crisp = ImageEnhance.Color(crisp).enhance(3.6)
    crisp = ImageEnhance.Contrast(crisp).enhance(2.4)
    crisp = ImageEnhance.Sharpness(crisp).enhance(4.5)
    tint = Image.new("RGB", (w, h), (255, 110, 20))
    crisp = Image.blend(crisp, tint, 0.14)
    buf = io.BytesIO()
    crisp.save(buf, format="JPEG", quality=8)
    buf.seek(0)
    with Image.open(buf) as crunchy:
        return crunchy.convert("RGB")


def _fx_pixelate(img: Image.Image) -> Image.Image:
    w, h = img.size
    pw = max(12, min(48, w // 10))
    ph = max(12, int(pw * h / max(w, 1)))
    return img.resize((pw, ph), Image.Resampling.BILINEAR).resize((w, h), Image.Resampling.NEAREST)


def _fx_wasted(img: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(img).convert("RGBA")
    gray = ImageEnhance.Brightness(gray).enhance(0.75)
    gray = ImageEnhance.Contrast(gray).enhance(1.2)
    w, h = gray.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    band_h = max(44, h // 4)
    band_y = (h - band_h) // 2
    od.rectangle((0, band_y, w, band_y + band_h), fill=(0, 0, 0, 155))
    font_size = max(24, min(band_h - 14, int(w * 0.15)))
    font = _load_font(font_size, bold=True)
    bbox = od.textbbox((0, 0), "WASTED", font=font)
    ty = band_y + (band_h - (bbox[3] - bbox[1])) // 2 - bbox[1]
    _draw_centered_text(
        od,
        "WASTED",
        w,
        ty,
        font,
        (215, 38, 46, 255),
        stroke_width=max(2, font_size // 18),
        stroke_fill=(0, 0, 0, 230),
    )
    return Image.alpha_composite(gray, overlay).convert("RGB")


def _fx_wanted(img: Image.Image) -> Image.Image:
    inner_w = 420
    ratio = inner_w / max(img.width, 1)
    inner_h = max(200, min(520, int(img.height * ratio)))
    photo = ImageOps.fit(img, (inner_w, inner_h), method=Image.Resampling.LANCZOS)
    gray = ImageOps.grayscale(photo)
    sepia = ImageOps.colorize(gray, black=(44, 28, 16), white=(242, 224, 188))

    cw, ch = 540, inner_h + 250
    canvas = Image.new("RGB", (cw, ch), (226, 201, 156))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((14, 14, cw - 14, ch - 14), outline=(72, 46, 24), width=5)
    draw.rectangle((24, 24, cw - 24, ch - 24), outline=(112, 76, 42), width=2)

    _draw_centered_text(draw, "WANTED", cw, 38, _load_font(62, bold=True), (58, 34, 18))
    px, py = (cw - inner_w) // 2, 118
    canvas.paste(sepia, (px, py))
    draw.rectangle((px - 3, py - 3, px + inner_w + 3, py + inner_h + 3), outline=(58, 34, 18), width=3)

    _draw_centered_text(draw, "DEAD OR ALIVE", cw, py + inner_h + 22, _load_font(28, bold=True), (58, 34, 18))
    _draw_centered_text(draw, "$10,000 REWARD", cw, py + inner_h + 62, _load_font(24, bold=True), (112, 34, 22))
    return canvas


def _fx_demotivational(img: Image.Image) -> Image.Image:
    inner_w = min(640, max(280, img.width))
    inner_h = max(180, int(img.height * (inner_w / max(img.width, 1))))
    photo = img.resize((inner_w, inner_h), Image.Resampling.LANCZOS)

    pad_x, top_pad, bottom_pad = 64, 52, 142
    cw, ch = inner_w + pad_x * 2, inner_h + top_pad + bottom_pad
    canvas = Image.new("RGB", (cw, ch), (8, 8, 10))
    draw = ImageDraw.Draw(canvas)
    canvas.paste(photo, (pad_x, top_pad))
    draw.rectangle(
        (pad_x - 6, top_pad - 6, pad_x + inner_w + 6, top_pad + inner_h + 6),
        outline=(235, 235, 235),
        width=2,
    )
    _draw_centered_text(draw, "BRUH", cw, top_pad + inner_h + 24, _load_font(44, bold=True), (245, 245, 245))
    _draw_centered_text(
        draw, "no context required", cw, top_pad + inner_h + 82, _load_font(20, bold=False), (185, 190, 198)
    )
    return canvas


def _fx_speechbubble(rgba: Image.Image) -> Image.Image:
    w, h = rgba.size
    mask = Image.new("L", (w, h), 255)
    md = ImageDraw.Draw(mask)
    band_h = max(28, int(h * 0.22))
    md.rectangle((0, 0, w, band_h // 2), fill=0)
    md.ellipse((-int(w * 0.08), -band_h, int(w * 1.08), band_h), fill=0)
    tail_x = int(w * 0.26)
    tail_w = max(24, int(w * 0.14))
    md.polygon(
        [(tail_x, band_h - 6), (tail_x + tail_w, band_h - 6), (tail_x - tail_w // 5, int(band_h * 1.48))],
        fill=0,
    )
    out = rgba.copy()
    alpha = out.getchannel("A")
    combined = Image.composite(alpha, Image.new("L", (w, h), 0), mask)
    out.putalpha(combined)
    return out


def render_fx(image_bytes: bytes, effect: str) -> bytes:
    key = effect.lower().strip()
    if key not in EFFECT_LIST:
        raise ValueError(f"Unknown effect: {effect}")
    if key == "speechbubble":
        return _save_png(_fx_speechbubble(_open_rgba(image_bytes, max_side=800)))

    rgb = _open_rgb(image_bytes, max_side=800)
    if key == "deepfry":
        out = _fx_deepfry(rgb)
    elif key == "pixelate":
        out = _fx_pixelate(rgb)
    elif key == "blur":
        radius = max(3, min(rgb.size) // 28)
        out = rgb.filter(ImageFilter.GaussianBlur(radius=radius))
    elif key == "invert":
        out = ImageOps.invert(rgb)
    elif key == "grayscale":
        out = ImageOps.grayscale(rgb).convert("RGB")
    elif key == "mirror":
        w, h = rgb.size
        left = rgb.crop((0, 0, w // 2, h))
        out = rgb.copy()
        out.paste(ImageOps.mirror(left), (w - left.width, 0))
    elif key == "wasted":
        out = _fx_wasted(rgb)
    elif key == "wanted":
        out = _fx_wanted(rgb)
    else:
        out = _fx_demotivational(rgb)
    return _save_png(out)


def render_caption(image_bytes: bytes, top_text: str = "", bottom_text: str = "") -> bytes:
    img = _open_rgb(image_bytes, max_side=1024)
    w, h = img.size
    draw = ImageDraw.Draw(img)
    font_size = max(22, int(w * 0.075))
    font = _load_font(font_size, bold=True)
    stroke_w = max(2, font_size // 12)

    def draw_block(text: str, *, bottom: bool) -> None:
        cleaned = text.strip().upper()
        if not cleaned:
            return
        max_chars = max(10, int(w / (font_size * 0.62)))
        lines = textwrap.wrap(cleaned, width=max_chars) or [cleaned]
        line_h = font_size + max(6, font_size // 6)
        total_h = len(lines) * line_h
        y = (h - total_h - max(12, h // 32)) if bottom else max(12, h // 32)
        for line in lines:
            _draw_centered_text(
                draw,
                line,
                w,
                y,
                font,
                (255, 255, 255),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0),
            )
            y += line_h

    draw_block(top_text, bottom=False)
    draw_block(bottom_text, bottom=True)
    return _save_png(img)


def _rgba_to_gif_frame(rgba: Image.Image) -> Image.Image:
    alpha = rgba.getchannel("A")
    pal = rgba.convert("RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=255)
    mask = Image.eval(alpha, lambda a: 255 if a <= 128 else 0)
    pal.paste(255, mask)
    return pal


def render_spin_gif(
    image_bytes: bytes,
    size: int = 256,
    frames: int = 24,
    duration_ms: int = 40,
) -> bytes:
    base = _circular_rgba(_open_rgba(image_bytes, max_side=512), size)
    gif_frames: list[Image.Image] = []
    for i in range(max(2, frames)):
        angle = -i * (360.0 / max(2, frames))
        rotated = base.rotate(angle, resample=Image.Resampling.BICUBIC)
        gif_frames.append(_rgba_to_gif_frame(rotated))
    out = io.BytesIO()
    gif_frames[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=duration_ms,
        loop=0,
        transparency=255,
        disposal=2,
        optimize=False,
    )
    return out.getvalue()


def render_triggered_gif(
    image_bytes: bytes,
    size: int = 256,
    frames: int = 12,
    duration_ms: int = 45,
) -> bytes:
    banner_h = max(36, size // 5)
    pad = max(10, size // 18)
    src = ImageOps.fit(
        _open_rgb(image_bytes, max_side=512),
        (size + pad * 2, size + pad * 2),
        method=Image.Resampling.LANCZOS,
    )
    red_overlay = Image.new("RGB", src.size, (220, 20, 20))
    tinted = Image.blend(src, red_overlay, 0.32)

    banner_w = size + pad * 2
    banner = Image.new("RGB", (banner_w, banner_h + pad), (215, 34, 42))
    bd = ImageDraw.Draw(banner)
    font_size = max(18, int(banner_h * 0.62))
    font = _load_font(font_size, bold=True)
    bbox = bd.textbbox((0, 0), "TRIGGERED", font=font)
    ty = (banner_h - (bbox[3] - bbox[1])) // 2 - bbox[1] + pad // 2
    _draw_centered_text(bd, "TRIGGERED", banner_w, ty, font, (255, 255, 255))

    rng = random.Random(42)
    gif_frames: list[Image.Image] = []
    for _ in range(max(2, frames)):
        dx = rng.randint(0, pad * 2)
        dy = rng.randint(0, pad * 2)
        frame = tinted.crop((dx, dy, dx + size, dy + size))
        bx = rng.randint(0, pad * 2)
        by = rng.randint(0, pad)
        strip = banner.crop((bx, by, bx + size, by + banner_h))
        frame.paste(strip, (0, size - banner_h))
        gif_frames.append(frame.convert("P", palette=Image.Palette.ADAPTIVE, colors=256))

    out = io.BytesIO()
    gif_frames[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=duration_ms,
        loop=0,
        disposal=2,
        optimize=False,
    )
    return out.getvalue()


def render_discord_msg(
    text: str,
    display_name: str,
    avatar_bytes: bytes | None = None,
    *,
    timestamp: str = "Today at 12:00 PM",
    theme: str = "dark",
    is_bot: bool = False,
) -> bytes:
    pal = _DISCORD_THEMES.get(theme.lower().strip(), _DISCORD_THEMES["dark"])
    width = 960
    pad_x = 36
    pad_y = 28
    av_size = 80
    gap = 28
    text_x = pad_x + av_size + gap
    max_text_w = width - text_x - pad_x

    font_name = _load_font(28, bold=True)
    font_body = _load_font(26, bold=False)
    font_time = _load_font(20, bold=False)
    font_badge = _load_font(16, bold=True)

    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    clean_text = (text or " ").strip() or " "
    lines = _wrap_px(probe, clean_text, font_body, max_text_w)[:18]
    line_h = 36
    header_h = 40
    body_h = len(lines) * line_h
    height = max(pad_y * 2 + av_size, pad_y * 2 + header_h + body_h)

    img = Image.new("RGB", (width, height), pal["bg"])
    draw = ImageDraw.Draw(img)

    if avatar_bytes:
        try:
            av = _circular_rgba(_open_rgba(avatar_bytes, max_side=256), av_size)
            img.paste(av, (pad_x, pad_y), av)
        except Exception:
            draw.ellipse((pad_x, pad_y, pad_x + av_size, pad_y + av_size), fill=(88, 101, 242))
    else:
        draw.ellipse((pad_x, pad_y, pad_x + av_size, pad_y + av_size), fill=(88, 101, 242))
        initial = (display_name[:1] or "?").upper()
        ib = draw.textbbox((0, 0), initial, font=font_name)
        iw, ih = ib[2] - ib[0], ib[3] - ib[1]
        draw.text(
            (pad_x + (av_size - iw) // 2 - ib[0], pad_y + (av_size - ih) // 2 - ib[1]),
            initial,
            font=font_name,
            fill=(255, 255, 255),
        )

    safe_name = trunc(display_name.strip() or "User", 32)
    draw.text((text_x, pad_y + 2), safe_name, font=font_name, fill=pal["name"])
    cursor_x = int(text_x + draw.textlength(safe_name, font=font_name) + 12)

    if is_bot:
        badge_label = "APP"
        bw = int(draw.textlength(badge_label, font=font_badge)) + 16
        bh = 24
        by = pad_y + 6
        draw.rounded_rectangle((cursor_x, by, cursor_x + bw, by + bh), radius=6, fill=pal["badge_bg"])
        bb = draw.textbbox((0, 0), badge_label, font=font_badge)
        draw.text(
            (cursor_x + (bw - (bb[2] - bb[0])) // 2 - bb[0], by + (bh - (bb[3] - bb[1])) // 2 - bb[1]),
            badge_label,
            font=font_badge,
            fill=pal["badge_fg"],
        )
        cursor_x += bw + 12

    if timestamp.strip():
        draw.text((cursor_x, pad_y + 9), trunc(timestamp.strip(), 32), font=font_time, fill=pal["muted"])

    y = pad_y + header_h + 4
    for line in lines:
        draw.text((text_x, y), line, font=font_body, fill=pal["text"])
        y += line_h

    return _save_png(img)


async def _fetch_source_bytes(
    image: discord.Attachment | None,
    user: discord.User | discord.Member | None,
    fallback: discord.User | discord.Member,
) -> tuple[bytes, str]:
    if image is not None:
        ctype = (image.content_type or "").lower()
        if ctype and not ctype.startswith("image/"):
            raise ValueError("Attachment must be an image.")
        if image.size and image.size > _MAX_IMAGE_BYTES:
            raise ValueError("Image is too large (max 12 MB).")
        return await image.read(), image.filename
    target = user or fallback
    asset = target.display_avatar.with_size(512)
    return await asset.read(), target.display_name


class _FxStudioView(discord.ui.LayoutView):
    def __init__(self, image_bytes: bytes, effect: str, author_id: int, source_label: str) -> None:
        super().__init__(timeout=180)
        self.image_bytes = image_bytes
        self.effect = effect
        self.author_id = author_id
        self.source_label = source_label
        self._build()

    def _build(self) -> None:
        self.clear_items()
        options = [
            discord.SelectOption(
                label=label,
                value=key,
                description=desc,
                default=(key == self.effect),
            )
            for key, (label, desc) in _EFFECT_LABELS.items()
        ]
        select = discord.ui.Select(placeholder="Switch effect…", options=options)
        select.callback = self._on_select  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"**FX Studio** · `{self.effect}`\n-# {trunc(self.source_label, 48)}"
                ),
                discord.ui.MediaGallery(
                    discord.MediaGalleryItem(f"attachment://meme_{self.effect}.png")
                ),
                discord.ui.ActionRow(select),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line(f"fx · {self.effect}")),
                accent_color=COLOR_BASE,
            )
        )

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can switch effects."), ephemeral=True
            )
            return
        select = next(
            (
                child
                for container in self.children
                for item in getattr(container, "children", ())
                if isinstance(item, discord.ui.ActionRow)
                for child in item.children
                if isinstance(child, discord.ui.Select)
            ),
            None,
        )
        if select is None or not select.values:
            return
        chosen = select.values[0]
        await interaction.response.defer()
        try:
            png = await asyncio.to_thread(render_fx, self.image_bytes, chosen)
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Render failed: `{exc}`"), ephemeral=True)
            return
        self.effect = chosen
        self._build()
        file = discord.File(io.BytesIO(png), filename=f"meme_{chosen}.png")
        await interaction.edit_original_response(view=self, attachments=[file])


class _DiscordMsgModal(discord.ui.Modal, title="Fake Discord Message"):
    def __init__(
        self,
        target: discord.User | discord.Member,
        image: discord.Attachment | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.target = target
        self.image = image

        self.message_in = discord.ui.TextInput(
            placeholder="Type the message content…",
            style=discord.TextStyle.paragraph,
            max_length=500,
            required=True,
        )
        self.timestamp_in = discord.ui.TextInput(
            placeholder="Optional (e.g. Today at 3:42 PM)",
            max_length=32,
            required=False,
        )
        self.theme_radio = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="Dark", value="dark", default=True),
                discord.RadioGroupOption(label="Midnight", value="midnight"),
                discord.RadioGroupOption(label="Light", value="light"),
            ]
        )
        self.bot_check = discord.ui.Checkbox(default=False)

        self.add_item(discord.ui.Label(text="Message", component=self.message_in))
        self.add_item(discord.ui.Label(text="Timestamp", component=self.timestamp_in))
        self.add_item(discord.ui.Label(text="Theme", component=self.theme_radio))
        self.add_item(discord.ui.Label(text="Show APP/Bot tag", component=self.bot_check))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        theme = self.theme_radio.value or "dark"
        is_bot = bool(self.bot_check.value)
        ts = self.timestamp_in.value.strip() or dt.datetime.now(dt.UTC).strftime("Today at %H:%M UTC")
        text = self.message_in.value.strip()

        try:
            avatar_bytes, _ = await _fetch_source_bytes(self.image, self.target, interaction.user)
        except ValueError as exc:
            await interaction.followup.send(view=cv2_err(str(exc)), ephemeral=True)
            return
        except Exception:
            avatar_bytes = None

        png = await asyncio.to_thread(
            render_discord_msg,
            text,
            self.target.display_name,
            avatar_bytes,
            timestamp=ts,
            theme=theme,
            is_bot=is_bot,
        )
        file = discord.File(io.BytesIO(png), filename="discordmsg.png")
        await interaction.followup.send(
            view=cv2_card(
                None,
                gallery_url="attachment://discordmsg.png",
                color=COLOR_BASE,
                footer=f"discordmsg · {theme}",
            ),
            file=file,
        )


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class MemeLabCog(commands.GroupCog, group_name="meme", group_description="Image effects, GIFs & fake Discord message"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="fx", description="Interactive image effect studio")
    @app_commands.describe(effect="Starting effect", image="Image to edit", user="User avatar to edit")
    async def fx(
        self,
        interaction: discord.Interaction,
        effect: EffectName = "deepfry",
        image: discord.Attachment | None = None,
        user: discord.User | None = None,
    ) -> None:
        await interaction.response.defer()
        try:
            raw, label = await _fetch_source_bytes(image, user, interaction.user)
            png = await asyncio.to_thread(render_fx, raw, effect)
        except ValueError as exc:
            await interaction.followup.send(view=cv2_err(str(exc)), ephemeral=True)
            return
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Could not process image: `{exc}`"), ephemeral=True)
            return

        view = _FxStudioView(raw, effect, interaction.user.id, label)
        file = discord.File(io.BytesIO(png), filename=f"meme_{effect}.png")
        await interaction.followup.send(view=view, file=file)

    @app_commands.command(name="spin", description="Generate a spinning circular GIF")
    @app_commands.describe(image="Image to spin", user="User avatar to spin")
    async def spin(
        self,
        interaction: discord.Interaction,
        image: discord.Attachment | None = None,
        user: discord.User | None = None,
    ) -> None:
        await interaction.response.defer()
        try:
            raw, _ = await _fetch_source_bytes(image, user, interaction.user)
            gif = await asyncio.to_thread(render_spin_gif, raw)
        except ValueError as exc:
            await interaction.followup.send(view=cv2_err(str(exc)), ephemeral=True)
            return
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Could not process image: `{exc}`"), ephemeral=True)
            return

        file = discord.File(io.BytesIO(gif), filename="spin.gif")
        await interaction.followup.send(
            view=cv2_card(None, gallery_url="attachment://spin.gif", color=COLOR_BASE, footer="spin"),
            file=file,
        )

    @app_commands.command(name="triggered", description="Generate a shaking red TRIGGERED GIF")
    @app_commands.describe(image="Image to trigger", user="User avatar to trigger")
    async def triggered(
        self,
        interaction: discord.Interaction,
        image: discord.Attachment | None = None,
        user: discord.User | None = None,
    ) -> None:
        await interaction.response.defer()
        try:
            raw, _ = await _fetch_source_bytes(image, user, interaction.user)
            gif = await asyncio.to_thread(render_triggered_gif, raw)
        except ValueError as exc:
            await interaction.followup.send(view=cv2_err(str(exc)), ephemeral=True)
            return
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Could not process image: `{exc}`"), ephemeral=True)
            return

        file = discord.File(io.BytesIO(gif), filename="triggered.gif")
        await interaction.followup.send(
            view=cv2_card(
                None,
                gallery_url="attachment://triggered.gif",
                color=COLOR_BASE,
                footer="triggered",
            ),
            file=file,
        )

    @app_commands.command(name="caption", description="Add classic Impact-style top/bottom caption text")
    @app_commands.describe(
        top="Top caption text",
        bottom="Bottom caption text",
        image="Image to caption",
        user="User avatar to caption",
    )
    async def caption(
        self,
        interaction: discord.Interaction,
        top: str = "",
        bottom: str = "",
        image: discord.Attachment | None = None,
        user: discord.User | None = None,
    ) -> None:
        if not top.strip() and not bottom.strip():
            await interaction.response.send_message(
                view=cv2_err("Provide at least `top` or `bottom` caption text."), ephemeral=True
            )
            return
        await interaction.response.defer()
        try:
            raw, _ = await _fetch_source_bytes(image, user, interaction.user)
            png = await asyncio.to_thread(render_caption, raw, top, bottom)
        except ValueError as exc:
            await interaction.followup.send(view=cv2_err(str(exc)), ephemeral=True)
            return
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Could not process image: `{exc}`"), ephemeral=True)
            return

        file = discord.File(io.BytesIO(png), filename="caption.png")
        await interaction.followup.send(
            view=cv2_card(None, gallery_url="attachment://caption.png", color=COLOR_BASE, footer="caption"),
            file=file,
        )

    @app_commands.command(name="discordmsg", description="Render a realistic fake Discord message")
    @app_commands.describe(user="Target user (defaults to you)", image="Optional custom avatar image")
    async def discordmsg(
        self,
        interaction: discord.Interaction,
        user: discord.User | None = None,
        image: discord.Attachment | None = None,
    ) -> None:
        target = user or interaction.user
        await interaction.response.send_modal(_DiscordMsgModal(target, image=image))


async def setup(bot: LitBot) -> None:
    await bot.add_cog(MemeLabCog(bot))
