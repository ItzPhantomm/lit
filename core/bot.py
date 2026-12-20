from __future__ import annotations

import datetime as dt
import logging
import platform
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks
import discord.gateway

from api.server import start_api_server
from config.settings import Config
from core.brand import BOT_NAME, OWNER_ID, OWNER_NAME, verify_brand_integrity
from core.http import HttpClient
from core.ui import err_embed
from core.updater import current_version
from core.welcome import build_goodbye_view, build_welcome_view
from database.db import Database

log = logging.getLogger("lit.bot")

HANDLERS = (
    "handlers.utility",
    "handlers.fun",
    "handlers.actions",
    "handlers.memelab",
    "handlers.economy",
    "handlers.social",
    "handlers.tools",
    "handlers.crypto",
    "handlers.media",
    "handlers.music",
    "handlers.troll",
    "handlers.games",
    "handlers.ai",
    "handlers.osint",
    "handlers.vault",
    "handlers.account",
    "handlers.feedback",
    "handlers.help",
    "handlers.meta",
    "handlers.context",
)

# 24-bit ANSI TrueColor palette
_RST = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[38;2;113;113;122m"
_MUTED = "\033[38;2;161;161;170m"
_BORDER = "\033[38;2;63;63;70m"
_WHITE = "\033[38;2;244;244;245m"
_EMERALD = "\033[38;2;52;211;153m"
_CYAN = "\033[38;2;56;189;248m"
_VIOLET = "\033[38;2;167;139;250m"
_AMBER = "\033[38;2;251;191;36m"
_RED = "\033[38;2;248;113;113m"
_PILL_OK = "\033[48;2;6;78;59m\033[38;2;110;231;183m\033[1m"

_GRADIENT = (
    "\033[38;2;168;85;247m",   # #A855F7
    "\033[38;2;139;92;246m",   # #8B5CF6
    "\033[38;2;99;102;241m",   # #6366F1
    "\033[38;2;59;130;246m",   # #3B82F6
    "\033[38;2;56;189;248m",   # #38BDF8
    "\033[38;2;34;211;238m",   # #22D3EE
)

_LOGO_LINES = (
    "  ██╗   ██╗██╗     ███████╗███╗   ███╗███╗   ██╗",
    "  ╚██╗ ██╔╝██║     ██╔════╝████╗ ████║████╗  ██║",
    "   ╚████╔╝ ██║     █████╗  ██╔████╔██║██╔██╗ ██║",
    "    ╚██╔╝  ██║     ██╔══╝  ██║╚██╔╝██║██║╚██╗██║",
    "     ██║   ███████╗███████╗██║ ╚═╝ ██║██║ ╚████║",
    "     ╚═╝   ╚══════╝╚══════╝╚═╝     ╚═╝╚═╝  ╚═══╝",
)


def _render_banner() -> str:
    art = "\n".join(f"{_BOLD}{c}{line}{_RST}" for c, line in zip(_GRADIENT, _LOGO_LINES))
    ver = current_version()
    return (
        f"\n{art}\n"
        f"  {_WHITE}{_BOLD}{BOT_NAME}{_RST} {_DIM}v{ver}{_RST}  {_BORDER}│{_RST}  "
        f"{_MUTED}made by {_VIOLET}{_BOLD}{OWNER_NAME}{_RST}  {_BORDER}│{_RST}  "
        f"{_DIM}discord.com/users/{OWNER_ID}{_RST}\n"
    )


def _step(label: str, detail: str, ok: bool = True) -> None:
    icon = f"{_EMERALD}✓{_RST}" if ok else f"{_AMBER}◌{_RST}"
    print(f"  {icon}  {_DIM}{label:<11}{_RST} {_MUTED}{detail}{_RST}", flush=True)


# Show Discord mobile/phone indicator on bot presence
_ORIG_IDENTIFY = discord.gateway.DiscordWebSocket.identify


async def _mobile_identify(self: discord.gateway.DiscordWebSocket) -> None:
    payload = {
        "op": self.IDENTIFY,
        "d": {
            "token": self.token,
            "properties": {
                "os": "linux",
                "browser": "Discord Android",
                "device": "Discord Android",
            },
            "compress": True,
            "large_threshold": 250,
        },
    }
    if self.shard_id is not None and self.shard_count is not None:
        payload["d"]["shard"] = [self.shard_id, self.shard_count]
    state = self._connection
    if state._activity is not None or state._status is not None:
        payload["d"]["presence"] = {
            "status": state._status,
            "game": state._activity,
            "since": 0,
            "afk": False,
        }
    if state._intents is not None:
        payload["d"]["intents"] = state._intents.value
    await self.call_hooks("before_identify", self.shard_id, initial=self._initial_identify)
    await self.send_as_json(payload)
    self._initial_identify = False


discord.gateway.DiscordWebSocket.identify = _mobile_identify  # type: ignore[method-assign]

_STATUS_ROTATION = (
    discord.CustomActivity(name="best user-install bot out there!"),
    discord.Activity(type=discord.ActivityType.watching, name="made by ylemn"),
    discord.Game(name="Add Me"),
    discord.Activity(type=discord.ActivityType.listening, name="always here for yappers"),
)


class LitBot(commands.Bot):
    def __init__(self, config: Config, db: Database | None = None, web: HttpClient | None = None) -> None:
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default(), help_command=None)
        self.config = config
        self.db = db or Database(config.db_path)
        self.web = web or HttpClient()
        self.synced_count = 0
        self.command_ids: dict[str, int] = {}
        self.started_at = time.time()
        self._status_idx = 0
        self._banner_printed = False
        self._boot_t0 = time.perf_counter()
        self._api_runner = None

        self.tree.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.tree.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.tree.on_error = self._on_tree_error

    async def setup_hook(self) -> None:
        self._boot_t0 = time.perf_counter()
        print(_render_banner(), flush=True)

        await self.db.connect()
        _step("database", f"sqlite WAL · {self.config.db_path}")

        await self.web.start()
        _step("http pool", "aiohttp · 100 max conns · dns cache 300s")

        ok_brand = verify_brand_integrity()
        _step("integrity", "binary brand verified" if ok_brand else "brand mismatch!", ok=ok_brand)

        async def _handle_discord_event(ev_type: str, user_id: int) -> None:
            try:
                user = self.get_user(user_id) or await self.fetch_user(user_id)
            except discord.HTTPException:
                return
            if ev_type == "APPLICATION_AUTHORIZED":
                await self._send_welcome_dm(user)
            elif ev_type == "APPLICATION_DEAUTHORIZED":
                await self._send_goodbye_dm(user)

        try:
            self._api_runner = await start_api_server(
                self.config.update_api_host,
                self.config.update_api_port,
                api_key=self.config.update_api_key,
                on_discord_event=_handle_discord_event,
            )
            _step("update api", f"http://{self.config.update_api_host}:{self.config.update_api_port}")
        except OSError as exc:
            _step("update api", f"skipped ({exc.strerror})", ok=False)

        for ext in HANDLERS:
            await self.load_extension(ext)
        _step("handlers", f"{len(HANDLERS)}/{len(HANDLERS)} modules loaded")

        synced = await self.tree.sync()
        self.synced_count = len(synced)
        self.command_ids = {c.name: c.id for c in synced}
        _step("commands", f"{self.synced_count} global synced · user + guild install")
        _step("gateway", "connecting to discord...", ok=False)

    async def on_ready(self) -> None:
        if self._banner_printed or self.user is None:
            return
        self._banner_printed = True
        if not self._presence_loop.is_running():
            self._presence_loop.start()

        boot_s = time.perf_counter() - self._boot_t0
        latency_ms = round(self.latency * 1000)
        lat_col = _EMERALD if latency_ms < 150 else (_AMBER if latency_ms < 300 else _RED)
        ai_txt = (
            f"{_EMERALD}{self.config.ai_chat_model}{_RST}"
            if self.config.ai_api_key
            else f"{_AMBER}unconfigured{_RST}"
        )

        w = 58
        top = f"  {_BORDER}╭─ {_PILL_OK} ● ONLINE {_RST} {_BORDER}{'─' * (w - 13)}╮{_RST}"
        bot = f"  {_BORDER}╰{'─' * w}╯{_RST}"
        mods = " · ".join(h.split(".")[-1] for h in HANDLERS)

        def row(k: str, v: str) -> str:
            return f"  {_BORDER}│{_RST}  {_DIM}{k:<9}{_RST} {v}"

        print(
            f"\n{top}\n"
            f"{row('account', f'{_WHITE}{_BOLD}{self.user}{_RST} {_DIM}({self.user.id}){_RST}')}\n"
            f"{row('install', f'{_CYAN}User + Guild{_RST} {_DIM}· DMs, Group DMs, All Servers{_RST}')}\n"
            f"{row('commands', f'{_CYAN}{self.synced_count} global{_RST} {_DIM}· {mods}{_RST}')}\n"
            f"{row('ai', ai_txt)}\n"
            f"{row('runtime', f'{_MUTED}py {platform.python_version()} · d.py {discord.__version__} · {lat_col}{latency_ms}ms{_RST} {_DIM}(boot {boot_s:.1f}s){_RST}')}\n"
            f"{bot}\n",
            flush=True,
        )

    async def _send_welcome_dm(self, user: discord.User | discord.Member) -> None:
        if user.bot or await self.db.has_welcomed(user.id):
            return
        await self.db.mark_welcomed(user.id)
        try:
            await user.send(view=build_welcome_view(self))
        except discord.HTTPException:
            pass

    async def _send_goodbye_dm(self, user: discord.User | discord.Member) -> None:
        if user.bot:
            return
        await self.db.unmark_welcomed(user.id)
        try:
            await user.send(view=build_goodbye_view(self))
        except discord.HTTPException:
            pass

    async def on_guild_join(self, guild: discord.Guild) -> None:
        target: discord.User | discord.Member | None = guild.owner
        if guild.me and guild.me.guild_permissions.view_audit_log:
            try:
                async for entry in guild.audit_log(limit=1, action=discord.AuditLogAction.bot_add):
                    if entry.target and entry.target.id == guild.me.id and entry.user:
                        target = entry.user
                        break
            except discord.HTTPException:
                pass
        if target:
            await self._send_welcome_dm(target)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        if guild.owner:
            await self._send_goodbye_dm(guild.owner)

    async def on_app_command_completion(
        self, interaction: discord.Interaction, command: app_commands.Command | app_commands.ContextMenu
    ) -> None:
        now = dt.datetime.now().strftime("%H:%M:%S")
        name = command.qualified_name if isinstance(command, app_commands.Command) else command.name
        prefix = "/" if isinstance(command, app_commands.Command) else "ctx:"
        print(
            f"  {_DIM}{now}{_RST}  {_EMERALD}●{_RST}  {_CYAN}{prefix}{name:<18}{_RST} {_DIM}{interaction.user}{_RST}",
            flush=True,
        )
        # First-time welcome DM for user-installed users (without webhook requirement)
        self.loop.create_task(self._send_welcome_dm(interaction.user))

    @tasks.loop(seconds=15)
    async def _presence_loop(self) -> None:
        activity = _STATUS_ROTATION[self._status_idx % len(_STATUS_ROTATION)]
        self._status_idx += 1
        try:
            await self.change_presence(status=discord.Status.online, activity=activity)
        except discord.HTTPException:
            pass

    @_presence_loop.before_loop
    async def _before_presence_loop(self) -> None:
        await self.wait_until_ready()

    async def close(self) -> None:
        if self._presence_loop.is_running():
            self._presence_loop.cancel()
        if self._api_runner is not None:
            await self._api_runner.cleanup()
            self._api_runner = None
        await self.web.close()
        await self.db.close()
        await super().close()

    async def _on_tree_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        original = getattr(error, "original", error)
        if isinstance(error, app_commands.CommandOnCooldown):
            msg = f"Cooldown active. Retry in `{error.retry_after:.1f}s`."
        elif isinstance(error, app_commands.CheckFailure):
            msg = str(error) or "You cannot use this command here."
        else:
            log.exception("Unhandled app command error", exc_info=original)
            msg = str(original) if str(original) else "An unexpected error occurred."

        emb = err_embed(msg)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=emb, ephemeral=True)
            else:
                await interaction.response.send_message(embed=emb, ephemeral=True)
        except discord.HTTPException:
            pass
