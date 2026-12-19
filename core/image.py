from __future__ import annotations

import asyncio
import io
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

FONT_REGULAR_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]
FONT_BOLD_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def _load_font(paths: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in paths:
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def _render_quote_sync(
    text: str,
    author_name: str,
    author_handle: str,
    avatar_bytes: bytes | None,
    timestamp_label: str = "",
) -> bytes:
    width, height = 1000, 440
    bg = Image.new("RGB", (width, height), (18, 19, 22))
    draw = ImageDraw.Draw(bg)

    # Subtle left accent bar & inner card border
    draw.rounded_rectangle(
        [(24, 24), (width - 24, height - 24)],
        radius=20,
        fill=(27, 29, 34),
        outline=(48, 52, 60),
        width=2,
    )

    # Avatar (circular) on the left
    avatar_size = 156
    avatar_x, avatar_y = 64, (height - avatar_size) // 2
    if avatar_bytes:
        try:
            av = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            av = ImageOps.fit(av, (avatar_size, avatar_size), method=Image.Resampling.LANCZOS)
            mask = Image.new("L", (avatar_size, avatar_size), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, avatar_size, avatar_size), fill=255)
            bg.paste(av, (avatar_x, avatar_y), mask)
        except Exception:
            draw.ellipse(
                (avatar_x, avatar_y, avatar_x + avatar_size, avatar_y + avatar_size),
                fill=(45, 49, 58),
            )
    else:
        draw.ellipse(
            (avatar_x, avatar_y, avatar_x + avatar_size, avatar_y + avatar_size),
            fill=(45, 49, 58),
        )

    font_quote = _load_font(FONT_REGULAR_PATHS, 28)
    font_name = _load_font(FONT_BOLD_PATHS, 22)
    font_meta = _load_font(FONT_REGULAR_PATHS, 17)

    text_x = avatar_x + avatar_size + 44
    max_text_width = width - text_x - 64

    wrapped_lines: list[str] = []
    for paragraph in text.strip().splitlines() or [""]:
        wrapped_lines.extend(textwrap.wrap(paragraph, width=38) or [""])
    wrapped_lines = wrapped_lines[:6]
    if len(wrapped_lines) == 6 and len(text) > 220:
        wrapped_lines[-1] = wrapped_lines[-1][:35].rstrip() + "…"

    quote_body = "\n".join(wrapped_lines)
    # Vertically center quote + attribution block
    line_height = 38
    block_h = len(wrapped_lines) * line_height + 64
    start_y = max(56, (height - block_h) // 2)

    draw.multiline_text(
        (text_x, start_y),
        f"“{quote_body}”",
        font=font_quote,
        fill=(242, 244, 248),
        spacing=10,
    )

    attr_y = start_y + len(wrapped_lines) * line_height + 24
    draw.text((text_x, attr_y), f"— {author_name}", font=font_name, fill=(215, 220, 228))
    meta = f"@{author_handle}" + (f"  ·  {timestamp_label}" if timestamp_label else "")
    draw.text((text_x, attr_y + 28), meta, font=font_meta, fill=(132, 139, 154))

    # Keep max width guard implicit via wrap
    _ = max_text_width

    out = io.BytesIO()
    bg.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _render_caption_sync(image_bytes: bytes, top_text: str, bottom_text: str) -> bytes:
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    w, h = img.size
    if w > 1200:
        ratio = 1200 / w
        img = img.resize((1200, int(h * ratio)), Image.Resampling.LANCZOS)
        w, h = img.size

    draw = ImageDraw.Draw(img)
    font_size = max(24, int(w * 0.065))
    font = _load_font(FONT_BOLD_PATHS, font_size)

    def draw_outlined(text: str, y_pos: int, anchor_bottom: bool = False) -> None:
        lines = textwrap.wrap(text.upper(), width=max(12, int(w / (font_size * 0.62))))
        total_h = len(lines) * (font_size + 6)
        y = (h - total_h - 18) if anchor_bottom else y_pos
        stroke_w = max(2, font_size // 12)
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            tw = bbox[2] - bbox[0]
            x = (w - tw) // 2
            draw.text(
                (x, y),
                line,
                font=font,
                fill=(255, 255, 255),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0),
            )
            y += font_size + 6

    if top_text.strip():
        draw_outlined(top_text.strip(), 16, anchor_bottom=False)
    if bottom_text.strip():
        draw_outlined(bottom_text.strip(), 0, anchor_bottom=True)

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


async def render_quote_card(
    text: str,
    author_name: str,
    author_handle: str,
    avatar_bytes: bytes | None,
    timestamp_label: str = "",
) -> bytes:
    return await asyncio.to_thread(
        _render_quote_sync, text, author_name, author_handle, avatar_bytes, timestamp_label
    )


async def render_caption(image_bytes: bytes, top_text: str = "", bottom_text: str = "") -> bytes:
    return await asyncio.to_thread(_render_caption_sync, image_bytes, top_text, bottom_text)


def _render_swatch_sync(r: int, g: int, b: int) -> bytes:
    img = Image.new("RGB", (240, 120), (r, g, b))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


async def render_color_swatch(r: int, g: int, b: int) -> bytes:
    return await asyncio.to_thread(_render_swatch_sync, r, g, b)
