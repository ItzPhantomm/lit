import io

import pytest
from PIL import Image, ImageDraw

from handlers.memelab import (
    EFFECT_LIST,
    MemeLabCog,
    _DiscordMsgModal,
    _FxStudioView,
    render_caption,
    render_discord_msg,
    render_fx,
    render_spin_gif,
    render_triggered_gif,
)


def _sample_png(size: tuple[int, int] = (320, 240), mode: str = "RGB") -> bytes:
    w, h = size
    img = Image.new(mode, size, (40, 120, 200) if mode == "RGB" else (40, 120, 200, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, w // 2, h // 2), fill=(220, 70, 50))
    draw.ellipse((w // 3, h // 3, w - 1, h - 1), fill=(240, 210, 60))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.parametrize("effect", EFFECT_LIST)
def test_render_fx_all_effects(effect: str):
    raw = _sample_png()
    out = render_fx(raw, effect)
    img = Image.open(io.BytesIO(out))
    assert img.format == "PNG"
    assert img.width > 0 and img.height > 0

    if effect == "speechbubble":
        assert img.mode == "RGBA"
        assert img.getpixel((img.width // 2, 0))[3] == 0
    elif effect == "grayscale":
        r, g, b = img.convert("RGB").getpixel((img.width // 2, img.height // 2))
        assert r == g == b
    elif effect == "invert":
        solid = Image.new("RGB", (64, 64), (10, 20, 30))
        sbuf = io.BytesIO()
        solid.save(sbuf, format="PNG")
        inv = Image.open(io.BytesIO(render_fx(sbuf.getvalue(), "invert"))).convert("RGB")
        assert inv.getpixel((32, 32)) == (245, 235, 225)
    elif effect == "wanted":
        assert img.width == 540
    elif effect == "demotivational":
        assert img.width > 320 and img.height > 240


def test_render_fx_unknown_effect():
    with pytest.raises(ValueError, match="Unknown effect"):
        render_fx(_sample_png(), "does_not_exist")


def test_render_caption():
    raw = _sample_png((400, 300), mode="RGBA")
    out = render_caption(
        raw,
        top_text="when the build passes on the first try",
        bottom_text="and nobody knows why",
    )
    img = Image.open(io.BytesIO(out))
    assert img.format == "PNG"
    assert img.size == (400, 300)

    # Top-only and bottom-only both work
    assert Image.open(io.BytesIO(render_caption(raw, top_text="only top"))).format == "PNG"
    assert Image.open(io.BytesIO(render_caption(raw, bottom_text="only bottom"))).format == "PNG"


def test_render_spin_gif():
    raw = _sample_png((256, 256))
    gif = render_spin_gif(raw, size=192, frames=16, duration_ms=40)
    img = Image.open(io.BytesIO(gif))
    assert img.format == "GIF"
    assert getattr(img, "is_animated", False) is True
    assert img.n_frames == 16
    assert img.size == (192, 192)
    assert "transparency" in img.info


def test_render_triggered_gif():
    raw = _sample_png((256, 256))
    gif = render_triggered_gif(raw, size=192, frames=10, duration_ms=45)
    img = Image.open(io.BytesIO(gif))
    assert img.format == "GIF"
    assert getattr(img, "is_animated", False) is True
    assert img.n_frames == 10
    assert img.size == (192, 192)

    img.seek(0)
    f0 = img.convert("RGB").tobytes()
    img.seek(1)
    f1 = img.convert("RGB").tobytes()
    assert f0 != f1


@pytest.mark.parametrize("theme", ["dark", "midnight", "light"])
def test_render_discord_msg_themes(theme: str):
    raw = _sample_png((128, 128))
    out = render_discord_msg(
        "Hello from memelab!",
        "Phantom",
        raw,
        timestamp="Today at 4:20 PM",
        theme=theme,
        is_bot=True,
    )
    img = Image.open(io.BytesIO(out))
    assert img.format == "PNG"
    assert img.width == 960
    assert img.height >= 132

    bg = img.getpixel((5, 5))
    if theme == "light":
        assert bg[0] > 240
    elif theme == "midnight":
        assert bg[0] < 25
    else:
        assert 35 <= bg[0] <= 65


def test_render_discord_msg_edge_cases():
    # No avatar, empty text
    short = Image.open(io.BytesIO(render_discord_msg("", "User", None, is_bot=False)))
    assert short.format == "PNG"
    assert short.width == 960

    # Corrupt avatar bytes should fall back cleanly
    corrupt = Image.open(
        io.BytesIO(render_discord_msg("Still works", "User", b"not-an-image", theme="unknown"))
    )
    assert corrupt.format == "PNG"

    # Multiline long text increases height
    long_text = " ".join(["supercalifragilisticexpialidocious"] * 25) + "\nsecond line\nthird line"
    tall = Image.open(io.BytesIO(render_discord_msg(long_text, "LongUser", None)))
    assert tall.height > short.height


def test_tiny_image_boundaries():
    tiny = _sample_png((16, 16))
    for effect in EFFECT_LIST:
        img = Image.open(io.BytesIO(render_fx(tiny, effect)))
        assert img.format == "PNG"
    assert Image.open(io.BytesIO(render_spin_gif(tiny, size=64, frames=4))).n_frames == 4
    assert Image.open(io.BytesIO(render_triggered_gif(tiny, size=64, frames=4))).n_frames == 4
    assert Image.open(io.BytesIO(render_caption(tiny, top_text="hi"))).format == "PNG"


async def test_cog_and_ui_registration():
    cog = MemeLabCog(bot=None)  # type: ignore[arg-type]
    sub_names = {cmd.name for cmd in cog.app_command.commands}
    assert sub_names == {"fx", "spin", "triggered", "caption", "discordmsg"}
    assert cog.app_command.allowed_installs.guild is True
    assert cog.app_command.allowed_installs.user is True
    assert cog.app_command.allowed_contexts.guild is True
    assert cog.app_command.allowed_contexts.dm_channel is True
    assert cog.app_command.allowed_contexts.private_channel is True

    view = _FxStudioView(_sample_png((100, 100)), "deepfry", author_id=1, source_label="test.png")
    assert len(view.children) == 1

    class _DummyUser:
        display_name = "Tester"

    modal = _DiscordMsgModal(_DummyUser())  # type: ignore[arg-type]
    assert len(modal.children) == 4
