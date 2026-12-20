from __future__ import annotations

import hashlib
import html
import math
import os
import re
import secrets
import string
import uuid
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from core.brand import watermark_line
from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

_MORSE_MAP: dict[str, str] = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.",
    "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..",
    "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "'": ".----.", "!": "-.-.--",
    "/": "-..-.", "(": "-.--.", ")": "-.--.-", "&": ".-...", ":": "---...",
    ";": "-.-.-.", "=": "-...-", "+": ".-.-.", "-": "-....-", "_": "..--.-",
    '"': ".-..-.", "$": "...-..-", "@": ".--.-.",
}
_MORSE_REV: dict[str, str] = {v: k for k, v in _MORSE_MAP.items()}

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_NL_RE = re.compile(r"\n{3,}")

_ANILIST_QUERY = """
query ($search: String) {
  Media(search: $search, type: ANIME) {
    title { romaji english }
    siteUrl
    averageScore
    meanScore
    episodes
    duration
    status
    format
    season
    seasonYear
    source
    popularity
    genres
    description(asHtml: false)
    coverImage { large medium }
    studios(isMain: true) { nodes { name } }
  }
}
"""

_CHARSETS: dict[str, tuple[str, str]] = {
    "upper": ("Uppercase", string.ascii_uppercase),
    "lower": ("Lowercase", string.ascii_lowercase),
    "digits": ("Digits", string.digits),
    "symbols": ("Symbols", "!@#$%^&*()-_=+[]{};:,.?/~"),
}


def _strip_html(raw: str | None) -> str:
    if not raw:
        return "No synopsis available."
    text = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    text = _HTML_TAG_RE.sub("", text)
    text = html.unescape(text)
    return _MULTI_NL_RE.sub("\n\n", text).strip() or "No synopsis available."


def _code_block(text: str, lang: str = "") -> str:
    fence = "````" if "```" in text else "```"
    return f"{fence}{lang}\n{text}\n{fence}"


def _morse_encode(text: str) -> str:
    words: list[str] = []
    for word in text.upper().split():
        encoded = [_MORSE_MAP[ch] for ch in word if ch in _MORSE_MAP]
        if encoded:
            words.append(" ".join(encoded))
    return " / ".join(words)


def _morse_decode(text: str) -> tuple[str, int]:
    cleaned = text.strip().replace("|", "/")
    if not cleaned:
        return "", 0
    unknown = 0
    decoded_words: list[str] = []
    for word in re.split(r"\s*/\s*|\s{3,}", cleaned):
        chars: list[str] = []
        for token in word.split():
            if token in _MORSE_REV:
                chars.append(_MORSE_REV[token])
            else:
                chars.append("?")
                unknown += 1
        if chars:
            decoded_words.append("".join(chars))
    return " ".join(decoded_words), unknown


def _binary_encode(text: str) -> str:
    return " ".join(f"{byte:08b}" for byte in text.encode("utf-8"))


def _binary_decode(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        raise ValueError("Input cannot be empty.")
    compact = re.sub(r"\s+", "", stripped)
    if not re.fullmatch(r"[01]+", compact):
        raise ValueError("Binary input may only contain `0`, `1`, and spaces.")
    if " " in stripped:
        tokens = stripped.split()
        if any(len(tok) > 8 or not re.fullmatch(r"[01]+", tok) for tok in tokens):
            raise ValueError("Each space-separated group must be 1–8 binary digits.")
        raw = bytes(int(tok, 2) for tok in tokens)
    else:
        if len(compact) % 8 != 0:
            raise ValueError("Contiguous binary input length must be a multiple of 8.")
        raw = bytes(int(compact[i : i + 8], 2) for i in range(0, len(compact), 8))
    return raw.decode("utf-8")


def _generate_password(length: int, selected: list[str]) -> tuple[str, float]:
    pools = [_CHARSETS[key][1] for key in selected if key in _CHARSETS]
    if not pools:
        raise ValueError("Select at least one character set.")
    alphabet = "".join(pools)
    chars = [secrets.choice(pool) for pool in pools]
    chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    entropy = length * math.log2(len(alphabet))
    return "".join(chars), entropy


def _strength_label(entropy: float) -> str:
    if entropy < 45:
        return "Weak"
    if entropy < 65:
        return "Moderate"
    if entropy < 90:
        return "Strong"
    return "Very Strong"


class _PassgenModal(discord.ui.Modal, title="Password Generator"):
    def __init__(self) -> None:
        super().__init__(timeout=180)
        self.length_in = discord.ui.TextInput(
            placeholder="8–64",
            default="20",
            min_length=1,
            max_length=2,
            required=True,
        )
        self.sets_in = discord.ui.CheckboxGroup(
            required=True,
            min_values=1,
            max_values=4,
            options=[
                discord.CheckboxGroupOption(
                    label="Uppercase (A-Z)", value="upper", default=True
                ),
                discord.CheckboxGroupOption(
                    label="Lowercase (a-z)", value="lower", default=True
                ),
                discord.CheckboxGroupOption(
                    label="Digits (0-9)", value="digits", default=True
                ),
                discord.CheckboxGroupOption(
                    label="Symbols (!@#...)", value="symbols", default=True
                ),
            ],
        )
        self.add_item(discord.ui.Label(text="Password length (8–64)", component=self.length_in))
        self.add_item(discord.ui.Label(text="Character sets", component=self.sets_in))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw_len = self.length_in.value.strip()
        if not raw_len.isdigit():
            await interaction.response.send_message(
                view=cv2_err("Password length must be a number between 8 and 64."),
                ephemeral=True,
            )
            return
        length = int(raw_len)
        if not 8 <= length <= 64:
            await interaction.response.send_message(
                view=cv2_err("Password length must be between **8** and **64**."),
                ephemeral=True,
            )
            return

        selected = [v for v in self.sets_in.values if v in _CHARSETS]
        if not selected:
            await interaction.response.send_message(
                view=cv2_err("Select at least one character set."),
                ephemeral=True,
            )
            return

        password, entropy = _generate_password(length, selected)
        labels = ", ".join(_CHARSETS[k][0] for k in selected)
        body = (
            f"{_code_block(password)}\n"
            f"-# **Length:** `{length}` · **Entropy:** `{entropy:.1f} bits` ({_strength_label(entropy)})\n"
            f"-# **Sets:** {labels}"
        )
        await interaction.response.send_message(
            view=cv2_card("Generated Password", body, color=COLOR_OK, footer="secrets · csprng"),
            ephemeral=True,
        )


class _AniListView(discord.ui.LayoutView):
    def __init__(self, author_id: int, media: dict[str, Any]) -> None:
        super().__init__(timeout=180)
        self.author_id = author_id
        self.media = media
        self.show_info = False
        self._build()

    def _build(self) -> None:
        self.clear_items()
        m = self.media
        title_obj = m.get("title") or {}
        title = title_obj.get("english") or title_obj.get("romaji") or "Unknown Title"
        alt = title_obj.get("romaji") if title_obj.get("english") else None
        score = m.get("averageScore")
        score_txt = f"{score}%" if score is not None else "N/A"
        episodes = m.get("episodes")
        ep_txt = str(episodes) if episodes is not None else "?"
        status = (m.get("status") or "UNKNOWN").replace("_", " ").title()
        genres = ", ".join(m.get("genres") or []) or "N/A"
        cover = (m.get("coverImage") or {}).get("large") or (m.get("coverImage") or {}).get("medium")
        site_url = m.get("siteUrl") or "https://anilist.co"

        header_lines = [f"### {trunc(title, 180)}"]
        if alt and alt != title:
            header_lines.append(f"-# {trunc(alt, 140)}")
        header_lines.append(
            f"**Score:** `{score_txt}` · **Episodes:** `{ep_txt}` · **Status:** `{status}`"
        )

        items: list[discord.ui.Item] = []
        if cover:
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay("\n".join(header_lines)),
                    accessory=discord.ui.Thumbnail(cover),
                )
            )
        else:
            items.append(discord.ui.TextDisplay("\n".join(header_lines)))

        items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

        if self.show_info:
            fmt = (m.get("format") or "N/A").replace("_", " ")
            if fmt.upper() in ("TV", "OVA", "ONA"):
                fmt = fmt.upper()
            else:
                fmt = fmt.title()
            duration = f"{m['duration']} min" if m.get("duration") else "N/A"
            season = " ".join(
                p for p in (
                    (m.get("season") or "").title(),
                    str(m.get("seasonYear") or ""),
                ) if p
            ) or "N/A"
            source = (m.get("source") or "N/A").replace("_", " ").title()
            popularity = f"{m['popularity']:,}" if m.get("popularity") is not None else "N/A"
            mean_score = f"{m['meanScore']}%" if m.get("meanScore") is not None else "N/A"
            studios = ", ".join(
                node["name"] for node in ((m.get("studios") or {}).get("nodes") or []) if node.get("name")
            ) or "N/A"
            info_text = (
                f"**Format:** `{fmt}` · **Duration:** `{duration}`\n"
                f"**Season:** `{season}` · **Source:** `{source}`\n"
                f"**Mean Score:** `{mean_score}` · **Popularity:** `{popularity}`\n"
                f"**Studios:** {trunc(studios, 200)}\n"
                f"**Genres:** {trunc(genres, 200)}"
            )
            items.append(discord.ui.TextDisplay(info_text))
        else:
            synopsis = _strip_html(m.get("description"))
            items.append(
                discord.ui.TextDisplay(
                    f"**Genres:** {trunc(genres, 200)}\n\n{trunc(synopsis, 1400)}"
                )
            )

        toggle_btn: discord.ui.Button[_AniListView] = discord.ui.Button(
            label="Synopsis" if self.show_info else "More Info",
            style=discord.ButtonStyle.secondary,
        )
        toggle_btn.callback = self._toggle
        items.append(
            discord.ui.ActionRow(
                toggle_btn,
                discord.ui.Button(label="AniList", url=site_url),
            )
        )
        items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        items.append(discord.ui.TextDisplay(watermark_line("anilist")))
        self.add_item(discord.ui.Container(*items, accent_color=COLOR_BASE))

    async def _toggle(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can toggle this card."),
                ephemeral=True,
            )
            return
        self.show_info = not self.show_info
        self._build()
        await interaction.response.edit_message(view=self)


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class ToolsCog(
    commands.GroupCog,
    group_name="tools",
    group_description="OCR, crypto/hash utils, passgen & lookups",
):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="hash", description="Hash text with a cryptographic digest algorithm")
    @app_commands.describe(
        algorithm="Hashing algorithm",
        text="Text to hash",
        ephemeral="Only show the result to you",
    )
    @app_commands.choices(
        algorithm=[
            app_commands.Choice(name="MD5", value="md5"),
            app_commands.Choice(name="SHA-1", value="sha1"),
            app_commands.Choice(name="SHA-256", value="sha256"),
            app_commands.Choice(name="SHA-512", value="sha512"),
            app_commands.Choice(name="BLAKE2b", value="blake2b"),
        ]
    )
    async def hash_cmd(
        self,
        interaction: discord.Interaction,
        algorithm: app_commands.Choice[str],
        text: str,
        ephemeral: bool = False,
    ) -> None:
        digest = hashlib.new(algorithm.value, text.encode("utf-8")).hexdigest()
        body = (
            f"**Algorithm:** `{algorithm.name}` · **Input:** `{len(text)} chars`\n"
            f"{_code_block(digest)}"
        )
        await interaction.response.send_message(
            view=cv2_card("Hash Result", body, color=COLOR_BASE),
            ephemeral=ephemeral,
        )

    @app_commands.command(name="uuid", description="Generate 1–10 random UUID4 values")
    @app_commands.describe(
        count="How many UUIDs to generate (1–10)",
        ephemeral="Only show the result to you",
    )
    async def uuid_cmd(
        self,
        interaction: discord.Interaction,
        count: app_commands.Range[int, 1, 10] = 1,
        ephemeral: bool = False,
    ) -> None:
        values = "\n".join(str(uuid.uuid4()) for _ in range(count))
        title = "Generated UUID" if count == 1 else f"Generated {count} UUIDs"
        await interaction.response.send_message(
            view=cv2_card(title, _code_block(values), color=COLOR_BASE, footer="uuid4"),
            ephemeral=ephemeral,
        )

    @app_commands.command(name="passgen", description="Open the interactive secure password generator")
    async def passgen_cmd(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_PassgenModal())

    @app_commands.command(name="morse", description="Encode or decode Morse code")
    @app_commands.describe(
        mode="Encode text to Morse or decode Morse to text",
        text="Input text or Morse code (use / between words)",
        ephemeral="Only show the result to you",
    )
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Encode", value="encode"),
            app_commands.Choice(name="Decode", value="decode"),
        ]
    )
    async def morse_cmd(
        self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
        text: str,
        ephemeral: bool = False,
    ) -> None:
        if mode.value == "encode":
            out = _morse_encode(text)
            if not out:
                await interaction.response.send_message(
                    view=cv2_err("No supported characters found to encode."),
                    ephemeral=True,
                )
                return
            footer = "morse · encode"
        else:
            out, unknown = _morse_decode(text)
            if not out:
                await interaction.response.send_message(
                    view=cv2_err("No Morse tokens found to decode."),
                    ephemeral=True,
                )
                return
            footer = f"morse · decode · {unknown} unknown" if unknown else "morse · decode"

        await interaction.response.send_message(
            view=cv2_card(f"Morse ({mode.name})", _code_block(trunc(out, 1900)), color=COLOR_BASE, footer=footer),
            ephemeral=ephemeral,
        )

    @app_commands.command(name="binary", description="Encode or decode UTF-8 binary")
    @app_commands.describe(
        mode="Encode text to binary or decode binary to text",
        text="Input text or binary string",
        ephemeral="Only show the result to you",
    )
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Encode", value="encode"),
            app_commands.Choice(name="Decode", value="decode"),
        ]
    )
    async def binary_cmd(
        self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
        text: str,
        ephemeral: bool = False,
    ) -> None:
        if mode.value == "encode":
            out = _binary_encode(text)
        else:
            try:
                out = _binary_decode(text)
            except (ValueError, UnicodeDecodeError) as exc:
                await interaction.response.send_message(
                    view=cv2_err(str(exc)),
                    ephemeral=True,
                )
                return

        await interaction.response.send_message(
            view=cv2_card(
                f"Binary ({mode.name})",
                _code_block(trunc(out, 1900)),
                color=COLOR_BASE,
                footer=f"utf-8 · {mode.value}",
            ),
            ephemeral=ephemeral,
        )

    @app_commands.command(name="ocr", description="Extract text from an attached image")
    @app_commands.describe(
        image="Image attachment to read text from",
        ephemeral="Only show the result to you",
    )
    async def ocr_cmd(
        self,
        interaction: discord.Interaction,
        image: discord.Attachment,
        ephemeral: bool = False,
    ) -> None:
        ctype = (image.content_type or "").lower()
        is_image = ctype.startswith("image/") or image.filename.lower().endswith(_IMAGE_EXTS)
        if not is_image:
            await interaction.response.send_message(
                view=cv2_err("Please attach a valid image file (PNG, JPG, WebP, GIF, BMP, TIFF)."),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=ephemeral)
        api_key = os.getenv("OCR_API_KEY", "helloworld")
        form = aiohttp.FormData()
        form.add_field("apikey", api_key)
        form.add_field("url", image.url)
        form.add_field("OCREngine", "2")
        form.add_field("language", "eng")

        try:
            async with self.bot.web.session.post("https://api.ocr.space/parse/image", data=form) as resp:
                status = resp.status
                data = await resp.json(content_type=None)
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"OCR request failed: {exc}"))
            return

        if status != 200 or not isinstance(data, dict):
            await interaction.followup.send(view=cv2_err(f"OCR service returned HTTP `{status}`."))
            return

        if data.get("IsErroredOnProcessing"):
            msg = data.get("ErrorMessage") or data.get("ErrorDetails") or "Processing failed."
            if isinstance(msg, list):
                msg = "; ".join(str(x) for x in msg)
            await interaction.followup.send(view=cv2_err(trunc(str(msg), 500)))
            return

        results = data.get("ParsedResults") or []
        extracted = "\n".join(
            (r.get("ParsedText") or "").strip() for r in results if isinstance(r, dict)
        ).strip()
        if not extracted:
            await interaction.followup.send(
                view=cv2_card("OCR Result", "No text was detected in the image.", color=COLOR_BASE, footer="ocr.space")
            )
            return

        await interaction.followup.send(
            view=cv2_card(
                "OCR Result",
                _code_block(trunc(extracted, 1850)),
                color=COLOR_BASE,
                thumbnail_url=image.url,
                footer="ocr.space",
            )
        )

    @app_commands.command(name="anilist", description="Look up an anime on AniList")
    @app_commands.describe(query="Anime title to search for")
    async def anilist_cmd(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        try:
            status, data = await self.bot.web.post_json(
                "https://graphql.anilist.co",
                {"query": _ANILIST_QUERY, "variables": {"search": query}},
            )
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"AniList request failed: {exc}"))
            return

        if status != 200 or not isinstance(data, dict):
            await interaction.followup.send(view=cv2_err(f"AniList returned HTTP `{status}`."))
            return

        media = (data.get("data") or {}).get("Media")
        if not media:
            await interaction.followup.send(view=cv2_err(f"No anime found for **{trunc(query, 80)}**."))
            return

        await interaction.followup.send(view=_AniListView(interaction.user.id, media))

    @app_commands.command(name="wiki", description="Search Wikipedia and show an article summary")
    @app_commands.describe(query="Wikipedia topic to look up")
    async def wiki_cmd(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        slug = quote(query.strip().replace(" ", "_"), safe="")
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"

        try:
            status, data = await self.bot.web.get_json(url)
            if status == 404:
                s_status, s_data = await self.bot.web.get_json(
                    "https://en.wikipedia.org/w/api.php",
                    params={"action": "opensearch", "search": query, "limit": 1, "format": "json"},
                )
                if s_status == 200 and isinstance(s_data, list) and len(s_data) >= 2 and s_data[1]:
                    slug = quote(str(s_data[1][0]).replace(" ", "_"), safe="")
                    status, data = await self.bot.web.get_json(
                        f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
                    )
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Wikipedia request failed: {exc}"))
            return

        if status != 200 or not isinstance(data, dict) or data.get("type") == "https://mediawiki.org/wiki/HyperSwitch/errors/not_found":
            await interaction.followup.send(view=cv2_err(f"No Wikipedia article found for **{trunc(query, 80)}**."))
            return

        title = data.get("title") or query
        description = data.get("description")
        extract = data.get("extract") or "No summary available."
        thumb = (data.get("thumbnail") or {}).get("source")
        page_url = (
            ((data.get("content_urls") or {}).get("desktop") or {}).get("page")
            or f"https://en.wikipedia.org/wiki/{slug}"
        )

        body = f"-# {trunc(description, 150)}\n\n{trunc(extract, 1500)}" if description else trunc(extract, 1500)
        row = discord.ui.ActionRow(discord.ui.Button(label="Wikipedia", url=page_url))
        await interaction.followup.send(
            view=cv2_card(
                title,
                body,
                color=COLOR_BASE,
                thumbnail_url=thumb,
                action_row=row,
                footer="wikipedia",
            )
        )

    @app_commands.command(name="steam", description="Look up a game on the Steam Store")
    @app_commands.describe(query="Game title to search for")
    async def steam_cmd(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        try:
            s_status, s_data = await self.bot.web.get_json(
                "https://store.steampowered.com/api/storesearch/",
                params={"term": query, "l": "english", "cc": "US"},
            )
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Steam search failed: {exc}"))
            return

        if s_status != 200 or not isinstance(s_data, dict):
            await interaction.followup.send(view=cv2_err(f"Steam search returned HTTP `{s_status}`."))
            return

        items = s_data.get("items") or []
        if not items:
            await interaction.followup.send(view=cv2_err(f"No Steam game found for **{trunc(query, 80)}**."))
            return

        top = items[0]
        app_id = top.get("id")
        if not app_id:
            await interaction.followup.send(view=cv2_err("Steam returned an invalid result."))
            return

        details: dict[str, Any] = {}
        try:
            d_status, d_data = await self.bot.web.get_json(
                "https://store.steampowered.com/api/appdetails",
                params={"appids": app_id, "l": "english", "cc": "US"},
            )
            if d_status == 200 and isinstance(d_data, dict):
                entry = d_data.get(str(app_id)) or {}
                if entry.get("success") and isinstance(entry.get("data"), dict):
                    details = entry["data"]
        except Exception:
            pass

        name = details.get("name") or top.get("name") or query
        store_url = f"https://store.steampowered.com/app/{app_id}/"
        header_img = details.get("header_image") or top.get("tiny_image")
        short_desc = _strip_html(details.get("short_description")) if details.get("short_description") else None

        price_ov = details.get("price_overview")
        if details.get("is_free"):
            price_txt = "Free to Play"
            discount_txt = None
        elif isinstance(price_ov, dict):
            price_txt = price_ov.get("final_formatted") or "Unknown"
            pct = price_ov.get("discount_percent") or 0
            if pct > 0 and price_ov.get("initial_formatted"):
                discount_txt = f"-{pct}% (was {price_ov['initial_formatted']})"
            elif pct > 0:
                discount_txt = f"-{pct}%"
            else:
                discount_txt = None
        elif isinstance(top.get("price"), dict):
            final = top["price"].get("final", 0)
            currency = top["price"].get("currency", "USD")
            price_txt = "Free" if final == 0 else f"{currency} {final / 100:.2f}"
            discount_txt = None
        else:
            price_txt = "N/A"
            discount_txt = None

        plat_map = details.get("platforms") or top.get("platforms") or {}
        platforms = [
            label for key, label in (("windows", "Windows"), ("mac", "macOS"), ("linux", "Linux"))
            if plat_map.get(key)
        ]
        plat_txt = ", ".join(platforms) or "N/A"

        meta_lines = [f"**Price:** `{price_txt}`" + (f" (`{discount_txt}`)" if discount_txt else "")]
        meta_lines.append(f"**Platforms:** {plat_txt}")
        release = (details.get("release_date") or {}).get("date")
        if release:
            meta_lines.append(f"**Released:** {release}")
        if short_desc:
            meta_lines.append(f"\n{trunc(short_desc, 500)}")

        row = discord.ui.ActionRow(discord.ui.Button(label="Store Page", url=store_url))
        await interaction.followup.send(
            view=cv2_card(
                name,
                "\n".join(meta_lines),
                color=COLOR_BASE,
                gallery_url=header_img,
                action_row=row,
                footer=f"steam · app {app_id}",
            )
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(ToolsCog(bot))
