from __future__ import annotations

import discord

from core.brand import WATERMARK, watermark_line

# Transparent dark-mode accent for legacy embeds & borderless None accent for CV2
COLOR_BASE: int | None = None
EMBED_TRANSPARENT = 0x2B2D31
COLOR_OK = 0x43B581
COLOR_ERR = 0xE5484D
COLOR_WARN = 0xF5A623


def trunc(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def embed(
    title: str | None = None,
    description: str | None = None,
    *,
    color: int | None = None,
    footer: str | None = None,
) -> discord.Embed:
    max_body = 4096 - len(WATERMARK) - 2
    body = trunc(description, max_body) if description else ""
    full_desc = f"{body}\n\n{WATERMARK}" if body else WATERMARK
    e = discord.Embed(
        title=trunc(title, 256) if title else None,
        description=full_desc,
        color=EMBED_TRANSPARENT if color is None else color,
    )
    if footer:
        e.set_footer(text=trunc(footer, 2048))
    return e


def ok_embed(title: str, description: str | None = None) -> discord.Embed:
    return embed(title, description, color=COLOR_OK)


def err_embed(description: str, title: str = "Error") -> discord.Embed:
    return embed(title, description, color=COLOR_ERR)


def warn_embed(title: str, description: str | None = None) -> discord.Embed:
    return embed(title, description, color=COLOR_WARN)


class PaginatorView(discord.ui.View):
    def __init__(self, pages: list[discord.Embed], author_id: int, timeout: float = 120) -> None:
        super().__init__(timeout=timeout)
        self.pages = pages
        self.author_id = author_id
        self.index = 0
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        total = len(self.pages)
        self.prev_btn.disabled = self.index <= 0
        self.next_btn.disabled = self.index >= total - 1
        self.page_btn.label = f"{self.index + 1} / {total}"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can control this view."),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="‹", style=discord.ButtonStyle.secondary)
    async def prev_btn(
        self, interaction: discord.Interaction, _button: discord.ui.Button[PaginatorView]
    ) -> None:
        self.index = max(0, self.index - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)

    @discord.ui.button(label="1 / 1", style=discord.ButtonStyle.secondary, disabled=True)
    async def page_btn(
        self, _interaction: discord.Interaction, _button: discord.ui.Button[PaginatorView]
    ) -> None:
        pass

    @discord.ui.button(label="›", style=discord.ButtonStyle.secondary)
    async def next_btn(
        self, interaction: discord.Interaction, _button: discord.ui.Button[PaginatorView]
    ) -> None:
        self.index = min(len(self.pages) - 1, self.index + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)


def cv2_card(
    title: str | None = None,
    *sections: str,
    color: int | None = None,
    thumbnail_url: str | None = None,
    gallery_url: str | None = None,
    action_row: discord.ui.ActionRow | None = None,
    extra_items: list[discord.ui.Item] | None = None,
    footer: str | None = None,
    timeout: float | None = 180,
) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=timeout)
    items: list[discord.ui.Item] = []

    if title and thumbnail_url:
        header = discord.ui.Section(
            discord.ui.TextDisplay(f"### {trunc(title, 200)}"),
            *(discord.ui.TextDisplay(trunc(sections[0], 1800)) for _ in (0,) if sections),
            accessory=discord.ui.Thumbnail(thumbnail_url),
        )
        items.append(header)
        remaining = sections[1:]
    elif title:
        items.append(discord.ui.TextDisplay(f"### {trunc(title, 200)}"))
        remaining = sections
    elif thumbnail_url and sections:
        items.append(
            discord.ui.Section(
                discord.ui.TextDisplay(trunc(sections[0], 1800)),
                accessory=discord.ui.Thumbnail(thumbnail_url),
            )
        )
        remaining = sections[1:]
    else:
        remaining = sections

    for idx, block in enumerate(remaining):
        if idx > 0 or (title and remaining is sections):
            items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        items.append(discord.ui.TextDisplay(trunc(block, 3500)))

    if gallery_url:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(gallery_url)))

    if extra_items:
        items.extend(extra_items)

    if action_row is not None:
        items.append(action_row)

    items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    items.append(discord.ui.TextDisplay(watermark_line(footer)))

    view.add_item(discord.ui.Container(*items, accent_color=color))
    return view


def cv2_err(description: str, title: str = "Error") -> discord.ui.LayoutView:
    return cv2_card(title, description, color=COLOR_ERR, timeout=None)


def cv2_ok(title: str, description: str | None = None, *, footer: str | None = None) -> discord.ui.LayoutView:
    if description:
        return cv2_card(title, description, color=COLOR_OK, footer=footer)
    return cv2_card(title, color=COLOR_OK, footer=footer)
