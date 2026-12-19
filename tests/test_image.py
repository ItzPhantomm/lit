import io

from PIL import Image

from core.image import render_caption, render_quote_card


async def test_render_quote_card():
    png = await render_quote_card(
        text="Simplicity is prerequisite for reliability.",
        author_name="Edsger Dijkstra",
        author_handle="dijkstra",
        avatar_bytes=None,
        timestamp_label="2026-12-17",
    )
    img = Image.open(io.BytesIO(png))
    assert img.format == "PNG"
    assert img.size == (1000, 440)


async def test_render_caption():
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), (40, 80, 120)).save(buf, format="PNG")
    png = await render_caption(buf.getvalue(), top_text="top text", bottom_text="bottom text")
    img = Image.open(io.BytesIO(png))
    assert img.format == "PNG"
    assert img.size == (400, 300)
