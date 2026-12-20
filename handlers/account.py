from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import watermark_line
from core.crypto_store import decrypt_secret, encrypt_secret, mask_token
from core.ui import COLOR_BASE, COLOR_ERR, COLOR_OK, cv2_card, cv2_err

if TYPE_CHECKING:
    from core.bot import LitBot


async def fetch_discord_me(bot: LitBot, token: str) -> tuple[int, dict[str, Any]]:
    status, data = await bot.web.get_json(
        "https://discord.com/api/v10/users/@me",
        headers={"Authorization": token},
    )
    return status, data if isinstance(data, dict) else {}


async def fetch_channel_messages(
    bot: LitBot, token: str, channel_id: int, limit: int = 30
) -> tuple[int, list[dict[str, Any]]]:
    capped = max(5, min(limit, 100))
    status, data = await bot.web.get_json(
        f"https://discord.com/api/v10/channels/{channel_id}/messages",
        headers={"Authorization": token},
        params={"limit": capped},
    )
    if status == 200 and isinstance(data, list):
        return status, data
    return status, []


class _TokenModal(discord.ui.Modal, title="Manage User Token"):
    def __init__(self, bot: LitBot, parent_view: _AccountManagerView) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.parent_view = parent_view

        self.token_input = discord.ui.TextInput(
            placeholder="Paste your optional Discord user token",
            style=discord.TextStyle.short,
            required=True,
            min_length=20,
            max_length=200,
        )
        self.verify_check = discord.ui.Checkbox(default=True)

        self.add_item(
            discord.ui.Label(
                text="User Token",
                description="Encrypted at rest in SQLite. Never echoed back.",
                component=self.token_input,
            )
        )
        self.add_item(
            discord.ui.Label(
                text="Verify immediately",
                description="Checks the token against Discord /users/@me on save.",
                component=self.verify_check,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.token_input.value.strip().strip('"').strip("'")
        account_tag: str | None = None
        account_id: str | None = None
        last_verified: int | None = None

        await interaction.response.defer(ephemeral=True)
        if self.verify_check.value:
            status, data = await fetch_discord_me(self.bot, raw)
            if status != 200 or not data.get("id"):
                await interaction.followup.send(
                    view=cv2_err(f"Token verification failed (`HTTP {status}`). Nothing was saved."),
                    ephemeral=True,
                )
                return
            account_tag = data.get("username")
            account_id = str(data["id"])
            last_verified = int(time.time())

        await self.bot.db.save_user_token(
            interaction.user.id,
            encrypt_secret(raw),
            mask_token(raw),
            account_tag=account_tag,
            account_id=account_id,
            last_verified=last_verified,
        )
        await self.parent_view.refresh(interaction.user.id)
        if interaction.message:
            await interaction.followup.edit_message(
                message_id=interaction.message.id,
                view=self.parent_view,
            )
        else:
            await interaction.followup.send(view=self.parent_view, ephemeral=True)


class _AccountManagerView(discord.ui.LayoutView):
    def __init__(self, bot: LitBot, author_id: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.author_id = author_id
        self.row_data: Any = None

    async def refresh(self, user_id: int) -> None:
        self.row_data = await self.bot.db.get_user_token(user_id)
        self._build()

    def _build(self) -> None:
        self.clear_items()
        connected = self.row_data is not None

        if connected:
            tag = self.row_data["account_tag"] or "unverified"
            aid = self.row_data["account_id"] or "—"
            masked = self.row_data["masked"]
            added = f"<t:{self.row_data['added_at']}:R>"
            ver_txt = f"<t:{self.row_data['last_verified']}:R>" if self.row_data["last_verified"] else "never"
            status_block = (
                f"**Status:** `● Connected`\n"
                f"**Account:** `{tag}` (`{aid}`)\n"
                f"**Token:** `{masked}`\n"
                f"**Added:** {added} · **Verified:** {ver_txt}"
            )
            accent = COLOR_OK
        else:
            status_block = (
                "**Status:** `○ Not connected`\n"
                "Connect an optional user token to unlock `/ai summary` (read recent channel/DM history) "
                "and personal account stats."
            )
            accent = COLOR_BASE

        features_block = (
            "**Optional Token Features**\n"
            "• `/ai summary [count]` — summarize recent messages in any DM or server\n"
            "• `/account stats` — view account overview (Nitro, guilds, verification)\n"
            "-# Encrypted at rest (HMAC stream cipher). Use at your own discretion — user tokens are optional."
        )

        add_btn = discord.ui.Button(
            label="Update Token" if connected else "Add Token",
            style=discord.ButtonStyle.primary,
        )
        verify_btn = discord.ui.Button(
            label="Verify",
            style=discord.ButtonStyle.secondary,
            disabled=not connected,
        )
        stats_btn = discord.ui.Button(
            label="Stats",
            style=discord.ButtonStyle.secondary,
            disabled=not connected,
        )
        remove_btn = discord.ui.Button(
            label="Remove",
            style=discord.ButtonStyle.danger,
            disabled=not connected,
        )
        add_btn.callback = self._on_add  # type: ignore[method-assign]
        verify_btn.callback = self._on_verify  # type: ignore[method-assign]
        stats_btn.callback = self._on_stats  # type: ignore[method-assign]
        remove_btn.callback = self._on_remove  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("### Account & Token Manager"),
                discord.ui.TextDisplay(status_block),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(features_block),
                discord.ui.ActionRow(add_btn, verify_btn, stats_btn, remove_btn),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("ephemeral · encrypted")),
                accent_color=accent,
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your panel."), ephemeral=True)
            return False
        return True

    async def _on_add(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.send_modal(_TokenModal(self.bot, self))

    async def _on_verify(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction) or not self.row_data:
            return
        await interaction.response.defer(ephemeral=True)
        try:
            tok = decrypt_secret(self.row_data["token_enc"])
        except Exception as exc:
            await interaction.followup.send(view=cv2_err(f"Decrypt error: `{exc}`"), ephemeral=True)
            return
        status, data = await fetch_discord_me(self.bot, tok)
        if status != 200 or not data.get("id"):
            await interaction.followup.send(
                view=cv2_err(f"Token invalid or expired (`HTTP {status}`)."), ephemeral=True
            )
            return
        await self.bot.db.save_user_token(
            interaction.user.id,
            self.row_data["token_enc"],
            self.row_data["masked"],
            account_tag=data.get("username"),
            account_id=str(data["id"]),
            last_verified=int(time.time()),
        )
        await self.refresh(interaction.user.id)
        if interaction.message:
            await interaction.followup.edit_message(message_id=interaction.message.id, view=self)
        await interaction.followup.send(
            view=cv2_card("Verified", f"Token is valid for **`{data.get('username')}`**.", color=COLOR_OK),
            ephemeral=True,
        )

    async def _on_stats(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction) or not self.row_data:
            return
        await interaction.response.defer(ephemeral=True)
        tok = decrypt_secret(self.row_data["token_enc"])
        st, me = await fetch_discord_me(self.bot, tok)
        if st != 200 or not me.get("id"):
            await interaction.followup.send(view=cv2_err(f"Token invalid (`HTTP {st}`)."), ephemeral=True)
            return
        _, guilds = await self.bot.web.get_json(
            "https://discord.com/api/v10/users/@me/guilds", headers={"Authorization": tok}
        )
        guild_count = len(guilds) if isinstance(guilds, list) else 0
        nitro_map = {0: "None", 1: "Classic", 2: "Nitro", 3: "Basic"}
        body = (
            f"**User:** `{me.get('username')}` (`{me.get('id')}`)\n"
            f"**Nitro:** `{nitro_map.get(me.get('premium_type', 0), 'None')}` · "
            f"**MFA:** `{'On' if me.get('mfa_enabled') else 'Off'}` · "
            f"**Verified:** `{'Yes' if me.get('verified') else 'No'}`\n"
            f"**Servers:** `{guild_count}`"
        )
        await interaction.followup.send(
            view=cv2_card("Connected Account Stats", body, color=COLOR_BASE),
            ephemeral=True,
        )

    async def _on_remove(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        await self.bot.db.delete_user_token(interaction.user.id)
        await self.refresh(interaction.user.id)
        await interaction.response.edit_message(view=self)


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class AccountCog(commands.GroupCog, group_name="account", group_description="Optional user-token manager"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="token", description="Add, verify, inspect, or remove your optional user token")
    async def token(self, interaction: discord.Interaction) -> None:
        view = _AccountManagerView(self.bot, interaction.user.id)
        await view.refresh(interaction.user.id)
        await interaction.response.send_message(view=view, ephemeral=True)

    @app_commands.command(name="stats", description="View stats for your connected optional user token")
    async def stats(self, interaction: discord.Interaction) -> None:
        row = await self.bot.db.get_user_token(interaction.user.id)
        if not row:
            await interaction.response.send_message(
                view=cv2_err("No token connected. Run `/account token` first."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        tok = decrypt_secret(row["token_enc"])
        st, me = await fetch_discord_me(self.bot, tok)
        if st != 200 or not me.get("id"):
            await interaction.followup.send(view=cv2_err(f"Token invalid (`HTTP {st}`)."), ephemeral=True)
            return
        _, guilds = await self.bot.web.get_json(
            "https://discord.com/api/v10/users/@me/guilds", headers={"Authorization": tok}
        )
        guild_count = len(guilds) if isinstance(guilds, list) else 0
        nitro_map = {0: "None", 1: "Classic", 2: "Nitro", 3: "Basic"}
        body = (
            f"**User:** `{me.get('username')}` (`{me.get('id')}`)\n"
            f"**Nitro:** `{nitro_map.get(me.get('premium_type', 0), 'None')}` · "
            f"**MFA:** `{'On' if me.get('mfa_enabled') else 'Off'}` · "
            f"**Verified:** `{'Yes' if me.get('verified') else 'No'}`\n"
            f"**Servers:** `{guild_count}`"
        )
        await interaction.followup.send(
            view=cv2_card("Connected Account Stats", body, color=COLOR_BASE),
            ephemeral=True,
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(AccountCog(bot))
