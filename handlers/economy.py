from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import watermark_line
from core.ui import COLOR_BASE, COLOR_ERR, COLOR_OK, cv2_card, cv2_err, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

DAILY_COOLDOWN = 86400
WORK_COOLDOWN = 3600
_MINES_GRID = 4
_MINES_TILES = _MINES_GRID * _MINES_GRID

_JOBS: tuple[str, ...] = (
    "steamed oat lattes at a late-night café",
    "tuned synths for a lo-fi bedroom producer",
    "debugged a haunted regex for a freelancer",
    "restocked vinyl records at the corner shop",
    "organized cable clutter behind a gaming setup",
    "delivered warm ramen in the rain",
    "designed a minimal icon pack",
    "moderated a cozy study stream",
    "roasted a small batch of espresso beans",
    "archived old forum threads for a retro site",
)


@dataclass(frozen=True, slots=True)
class ShopItem:
    item_id: str
    name: str
    tag: str
    price: int
    description: str


SHOP_ITEMS: tuple[ShopItem, ...] = (
    ShopItem("minimalist", "Minimalist", "◌ Minimalist", 300, "Clean, zero-noise profile tag."),
    ShopItem("yapper", "Yapper", "◈ Yapper", 500, "For the ones keeping chat alive."),
    ShopItem("night_owl", "Night Owl", "☾ Night Owl", 750, "Earned after midnight hours."),
    ShopItem("pixel_vip", "Pixel VIP", "◆ Pixel VIP", 1200, "Crisp retro club badge."),
    ShopItem("verified_og", "Verified OG", "✓ Verified OG", 2500, "Early supporter status."),
    ShopItem("high_roller", "High Roller", "♛ High Roller", 5000, "Top-table wallet flex."),
)

_SHOP_BY_ID: dict[str, ShopItem] = {item.item_id: item for item in SHOP_ITEMS}


def _fmt_coins(amount: int) -> str:
    return f"{amount:,}"


def _badge_label(badge_id: str | None) -> str:
    if not badge_id:
        return "None"
    item = _SHOP_BY_ID.get(badge_id)
    return item.tag if item else badge_id


def _mines_mult(safe_revealed: int, bombs: int) -> float:
    if safe_revealed <= 0:
        return 1.0
    fair = math.comb(_MINES_TILES, safe_revealed) / math.comb(_MINES_TILES - bombs, safe_revealed)
    return round(fair * 0.97, 2)


async def _perform_daily(bot: LitBot, user: discord.User | discord.Member) -> tuple[bool, discord.ui.LayoutView]:
    now = int(time.time())
    wallet = await bot.db.ensure_wallet(user.id)
    last_daily = int(wallet["last_daily"])
    elapsed = now - last_daily
    if last_daily > 0 and elapsed < DAILY_COOLDOWN:
        ready_at = last_daily + DAILY_COOLDOWN
        return False, cv2_err(
            f"Your daily reward is on cooldown. Come back <t:{ready_at}:R>.",
            title="Daily Cooldown",
        )

    if last_daily > 0 and elapsed <= DAILY_COOLDOWN * 2:
        streak = int(wallet["streak"]) + 1
    else:
        streak = 1

    reward = 250 + min(streak, 10) * 25
    new_bal = await bot.db.set_wallet_claim(user.id, "last_daily", now, reward, streak=streak)
    bonus = min(streak, 10) * 25
    body = (
        f"**Claimed:** `+{_fmt_coins(reward)}` coins *(250 base + {bonus} streak)*\n"
        f"**Streak:** `{streak}` day{'s' if streak != 1 else ''}\n"
        f"**Balance:** `{_fmt_coins(new_bal)}` coins"
    )
    return True, cv2_card("Daily Reward", body, color=COLOR_OK, footer=f"next daily in 24h")


async def _perform_work(bot: LitBot, user: discord.User | discord.Member) -> tuple[bool, discord.ui.LayoutView]:
    now = int(time.time())
    wallet = await bot.db.ensure_wallet(user.id)
    last_work = int(wallet["last_work"])
    elapsed = now - last_work
    if last_work > 0 and elapsed < WORK_COOLDOWN:
        ready_at = last_work + WORK_COOLDOWN
        return False, cv2_err(
            f"You need a short break. You can work again <t:{ready_at}:R>.",
            title="Work Cooldown",
        )

    reward = random.randint(80, 220)
    job = random.choice(_JOBS)
    new_bal = await bot.db.set_wallet_claim(user.id, "last_work", now, reward)
    body = (
        f"You {job} and earned **`+{_fmt_coins(reward)}`** coins.\n"
        f"**Balance:** `{_fmt_coins(new_bal)}` coins"
    )
    return True, cv2_card("Work Complete", body, color=COLOR_OK, footer="next shift in 1h")


class _BalanceView(discord.ui.LayoutView):
    def __init__(
        self,
        bot: LitBot,
        author_id: int,
        target: discord.User | discord.Member,
        balance: int,
        bank: int,
        streak: int,
        badge: str | None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.author_id = author_id
        self.target = target
        self.balance = balance
        self.bank = bank
        self.streak = streak
        self.badge = badge
        self._build()

    def _build(self) -> None:
        self.clear_items()
        total = self.balance + self.bank
        details = (
            f"**Wallet:** `{_fmt_coins(self.balance)}` coins\n"
            f"**Bank:** `{_fmt_coins(self.bank)}` coins\n"
            f"**Net Worth:** `{_fmt_coins(total)}` coins\n"
            f"**Streak:** `{self.streak}` day{'s' if self.streak != 1 else ''}\n"
            f"**Badge:** `{_badge_label(self.badge)}`"
        )
        header = discord.ui.Section(
            discord.ui.TextDisplay(f"### {trunc(self.target.display_name, 100)}'s Wallet"),
            discord.ui.TextDisplay(details),
            accessory=discord.ui.Thumbnail(self.target.display_avatar.url),
        )

        daily_btn = discord.ui.Button(label="Daily", style=discord.ButtonStyle.secondary)
        work_btn = discord.ui.Button(label="Work", style=discord.ButtonStyle.secondary)
        shop_btn = discord.ui.Button(label="Shop", style=discord.ButtonStyle.primary)
        daily_btn.callback = self._on_daily  # type: ignore[method-assign]
        work_btn.callback = self._on_work  # type: ignore[method-assign]
        shop_btn.callback = self._on_shop  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                header,
                discord.ui.ActionRow(daily_btn, work_btn, shop_btn),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("cross-server wallet")),
                accent_color=COLOR_BASE,
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can use these buttons."),
                ephemeral=True,
            )
            return False
        return True

    async def _on_daily(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        ok, view = await _perform_daily(self.bot, interaction.user)
        await interaction.response.send_message(view=view, ephemeral=not ok)

    async def _on_work(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        ok, view = await _perform_work(self.bot, interaction.user)
        await interaction.response.send_message(view=view, ephemeral=not ok)

    async def _on_shop(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        wallet = await self.bot.db.ensure_wallet(interaction.user.id)
        inventory = set(await self.bot.db.list_inventory(interaction.user.id))
        view = _ShopView(
            self.bot,
            interaction.user.id,
            int(wallet["balance"]),
            inventory,
            wallet["badge"],
        )
        await interaction.response.send_message(view=view)


class _GambleHubView(discord.ui.LayoutView):
    def __init__(self, bot: LitBot, author: discord.User | discord.Member, amount: int, balance: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.author_id = author.id
        self.author_name = author.display_name
        self.amount = amount
        self.balance = balance
        self.double_stake = amount
        self.last_result = f"Pick a game to wager **`{_fmt_coins(amount)}`** coins."
        self.color: int | None = COLOR_BASE
        self._build()

    def _build(self) -> None:
        self.clear_items()
        info = (
            f"{self.last_result}\n\n"
            f"**Bet:** `{_fmt_coins(self.amount)}` · "
            f"**Double Stake:** `{_fmt_coins(self.double_stake)}` · "
            f"**Balance:** `{_fmt_coins(self.balance)}`"
        )
        coin_btn = discord.ui.Button(label="Coinflip", style=discord.ButtonStyle.secondary)
        dice_btn = discord.ui.Button(label="Dice", style=discord.ButtonStyle.secondary)
        double_btn = discord.ui.Button(label="Double or Nothing", style=discord.ButtonStyle.primary)
        coin_btn.callback = self._on_coinflip  # type: ignore[method-assign]
        dice_btn.callback = self._on_dice  # type: ignore[method-assign]
        double_btn.callback = self._on_double  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### Gamble Hub — {trunc(self.author_name, 80)}"),
                discord.ui.TextDisplay(info),
                discord.ui.ActionRow(coin_btn, dice_btn, double_btn),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("instant settlement")),
                accent_color=self.color,
            )
        )

    async def _check_and_guard(self, interaction: discord.Interaction, stake: int) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Not your betting session."),
                ephemeral=True,
            )
            return False
        wallet = await self.bot.db.ensure_wallet(self.author_id)
        self.balance = int(wallet["balance"])
        if self.balance < stake:
            await interaction.response.send_message(
                view=cv2_err(
                    f"Insufficient funds. Need `{_fmt_coins(stake)}` coins, you have `{_fmt_coins(self.balance)}`."
                ),
                ephemeral=True,
            )
            return False
        return True

    async def _on_coinflip(self, interaction: discord.Interaction) -> None:
        if not await self._check_and_guard(interaction, self.amount):
            return
        won = random.random() < 0.5
        delta = self.amount if won else -self.amount
        self.balance = await self.bot.db.add_balance(self.author_id, delta)
        side = "Heads" if won else "Tails"
        if won:
            self.last_result = f"**Coinflip:** `{side}` — You won **`+{_fmt_coins(self.amount)}`** coins!"
            self.color = COLOR_OK
        else:
            self.last_result = f"**Coinflip:** `{side}` — You lost **`-{_fmt_coins(self.amount)}`** coins."
            self.color = COLOR_ERR
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_dice(self, interaction: discord.Interaction) -> None:
        if not await self._check_and_guard(interaction, self.amount):
            return
        user_roll = random.randint(1, 6)
        bot_roll = random.randint(1, 6)
        if user_roll > bot_roll:
            self.balance = await self.bot.db.add_balance(self.author_id, self.amount)
            self.last_result = (
                f"**Dice:** You rolled `{user_roll}` vs lit's `{bot_roll}` — "
                f"You won **`+{_fmt_coins(self.amount)}`** coins!"
            )
            self.color = COLOR_OK
        elif user_roll < bot_roll:
            self.balance = await self.bot.db.add_balance(self.author_id, -self.amount)
            self.last_result = (
                f"**Dice:** You rolled `{user_roll}` vs lit's `{bot_roll}` — "
                f"You lost **`-{_fmt_coins(self.amount)}`** coins."
            )
            self.color = COLOR_ERR
        else:
            self.last_result = (
                f"**Dice:** You rolled `{user_roll}` vs lit's `{bot_roll}` — **Push!** Bet refunded."
            )
            self.color = COLOR_BASE
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_double(self, interaction: discord.Interaction) -> None:
        stake = self.double_stake
        if not await self._check_and_guard(interaction, stake):
            return
        won = random.random() < 0.5
        if won:
            self.balance = await self.bot.db.add_balance(self.author_id, stake)
            next_stake = stake * 2
            self.double_stake = next_stake
            self.last_result = (
                f"**Double or Nothing:** **HIT!** Won **`+{_fmt_coins(stake)}`** coins. "
                f"Next flip risks `{_fmt_coins(next_stake)}`."
            )
            self.color = COLOR_OK
        else:
            self.balance = await self.bot.db.add_balance(self.author_id, -stake)
            self.double_stake = self.amount
            self.last_result = (
                f"**Double or Nothing:** **BUST!** Lost **`-{_fmt_coins(stake)}`** coins. "
                f"Stake reset to `{_fmt_coins(self.amount)}`."
            )
            self.color = COLOR_ERR
        self._build()
        await interaction.response.edit_message(view=self)


class _EcoMinesView(discord.ui.LayoutView):
    def __init__(
        self,
        bot: LitBot,
        author: discord.User | discord.Member,
        wager: int,
        bombs: int,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.author_id = author.id
        self.author_name = author.display_name
        self.wager = wager
        self.bombs_count = bombs
        self.bombs = set(random.sample(range(_MINES_TILES), bombs))
        self.revealed: set[int] = set()
        self.state = "playing"  # playing | won | lost | cashed
        self.hit_idx: int | None = None
        self.settled = False
        self.final_balance: int | None = None
        self._build()

    def _build(self) -> None:
        self.clear_items()
        safe_total = _MINES_TILES - self.bombs_count
        mult = _mines_mult(len(self.revealed), self.bombs_count)
        next_mult = (
            _mines_mult(len(self.revealed) + 1, self.bombs_count)
            if len(self.revealed) < safe_total
            else mult
        )
        payout = int(self.wager * mult)

        if self.state == "playing":
            color: int | None = COLOR_BASE
            status = (
                f"**Wager:** `{_fmt_coins(self.wager)}` · **Bombs:** `{self.bombs_count}` · "
                f"**Safe:** `{len(self.revealed)}/{safe_total}`\n"
                f"**Mult:** `{mult:.2f}x` *(next `{next_mult:.2f}x`)* · "
                f"**Cash Out:** `{_fmt_coins(payout)}`"
            )
        elif self.state == "won":
            color = COLOR_OK
            bal_txt = f" · **Balance:** `{_fmt_coins(self.final_balance)}`" if self.final_balance is not None else ""
            status = (
                f"**Board cleared!** Won **`{_fmt_coins(payout)}`** coins "
                f"(`{mult:.2f}x`, `+{_fmt_coins(payout - self.wager)}`){bal_txt}"
            )
        elif self.state == "cashed":
            color = COLOR_OK
            bal_txt = f" · **Balance:** `{_fmt_coins(self.final_balance)}`" if self.final_balance is not None else ""
            status = (
                f"**Cashed out** for **`{_fmt_coins(payout)}`** coins "
                f"(`{mult:.2f}x`, `+{_fmt_coins(payout - self.wager)}`){bal_txt}"
            )
        else:
            color = COLOR_ERR
            bal_txt = f" · **Balance:** `{_fmt_coins(self.final_balance)}`" if self.final_balance is not None else ""
            status = (
                f"**Boom!** Lost **`{_fmt_coins(self.wager)}`** coins "
                f"at `{len(self.revealed)}/{safe_total}` safe{bal_txt}"
            )

        rows: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"### Mines — {trunc(self.author_name, 80)}"),
            discord.ui.TextDisplay(status),
        ]

        done = self.state != "playing"
        for r in range(_MINES_GRID):
            row_btns: list[discord.ui.Button[_EcoMinesView]] = []
            for c in range(_MINES_GRID):
                idx = r * _MINES_GRID + c
                if idx in self.revealed:
                    btn = discord.ui.Button(label="◆", style=discord.ButtonStyle.success, disabled=True)
                elif done and idx in self.bombs:
                    btn = discord.ui.Button(
                        label="✹",
                        style=discord.ButtonStyle.danger if idx == self.hit_idx else discord.ButtonStyle.secondary,
                        disabled=True,
                    )
                else:
                    btn = discord.ui.Button(label="·", style=discord.ButtonStyle.secondary, disabled=done)
                    btn.callback = self._make_tile_cb(idx)  # type: ignore[method-assign]
                row_btns.append(btn)
            rows.append(discord.ui.ActionRow(*row_btns))

        cash_btn = discord.ui.Button(
            label=f"Cash Out · {_fmt_coins(payout)}",
            style=discord.ButtonStyle.primary,
            disabled=done or len(self.revealed) == 0,
        )
        quit_btn = discord.ui.Button(label="Forfeit", style=discord.ButtonStyle.danger, disabled=done)
        cash_btn.callback = self._on_cashout  # type: ignore[method-assign]
        quit_btn.callback = self._on_forfeit  # type: ignore[method-assign]
        rows.append(discord.ui.ActionRow(cash_btn, quit_btn))
        rows.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        rows.append(discord.ui.TextDisplay(watermark_line(f"wager {_fmt_coins(self.wager)}")))

        self.add_item(discord.ui.Container(*rows, accent_color=color))

    async def _settle(self, state: str, hit_idx: int | None = None) -> None:
        if self.settled:
            return
        self.settled = True
        self.state = state
        self.hit_idx = hit_idx
        if state in ("won", "cashed"):
            mult = _mines_mult(len(self.revealed), self.bombs_count)
            payout = int(self.wager * mult)
            self.final_balance = await self.bot.db.add_balance(self.author_id, payout)
        else:
            wallet = await self.bot.db.ensure_wallet(self.author_id)
            self.final_balance = int(wallet["balance"])

    def _make_tile_cb(self, idx: int):
        async def _cb(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.author_id:
                await interaction.response.send_message(view=cv2_err("Not your game."), ephemeral=True)
                return
            if self.state != "playing" or self.settled or idx in self.revealed:
                return
            if idx in self.bombs:
                await self._settle("lost", hit_idx=idx)
            else:
                self.revealed.add(idx)
                if len(self.revealed) >= _MINES_TILES - self.bombs_count:
                    await self._settle("won")
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb

    async def _on_cashout(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your game."), ephemeral=True)
            return
        if self.state != "playing" or self.settled or not self.revealed:
            return
        await self._settle("cashed")
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_forfeit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your game."), ephemeral=True)
            return
        if self.state != "playing" or self.settled:
            return
        await self._settle("lost")
        self._build()
        await interaction.response.edit_message(view=self)


class _ShopView(discord.ui.LayoutView):
    def __init__(
        self,
        bot: LitBot,
        author_id: int,
        balance: int,
        inventory: set[str],
        equipped: str | None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.author_id = author_id
        self.balance = balance
        self.inventory = inventory
        self.equipped = equipped
        self.selected_id = SHOP_ITEMS[0].item_id
        self.notice = ""
        self.color: int | None = COLOR_BASE
        self._build()

    def _build(self) -> None:
        self.clear_items()
        selected = _SHOP_BY_ID[self.selected_id]
        owned = selected.item_id in self.inventory
        is_equipped = self.equipped == selected.item_id

        lines: list[str] = [f"**Balance:** `{_fmt_coins(self.balance)}` · **Equipped:** `{_badge_label(self.equipped)}`"]
        if self.notice:
            lines.append(self.notice)

        catalog_lines: list[str] = []
        options: list[discord.SelectOption] = []
        for item in SHOP_ITEMS:
            item_owned = item.item_id in self.inventory
            item_eq = self.equipped == item.item_id
            if item_eq:
                status = "Equipped"
            elif item_owned:
                status = "Owned"
            else:
                status = f"{_fmt_coins(item.price)} coins"
            marker = "▸ " if item.item_id == self.selected_id else ""
            catalog_lines.append(f"{marker}**{item.tag}** — `{status}`\n-# {item.description}")
            options.append(
                discord.SelectOption(
                    label=item.name,
                    value=item.item_id,
                    description=f"{status} · {item.description}"[:100],
                    default=item.item_id == self.selected_id,
                )
            )

        select = discord.ui.Select(placeholder="Choose a badge…", options=options)
        select.callback = self._on_select  # type: ignore[method-assign]

        buy_btn = discord.ui.Button(
            label="Owned" if owned else f"Buy · {_fmt_coins(selected.price)}",
            style=discord.ButtonStyle.success if not owned else discord.ButtonStyle.secondary,
            disabled=owned,
        )
        equip_btn = discord.ui.Button(
            label="Equipped" if is_equipped else "Equip",
            style=discord.ButtonStyle.primary,
            disabled=not owned or is_equipped,
        )
        buy_btn.callback = self._on_buy  # type: ignore[method-assign]
        equip_btn.callback = self._on_equip  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("### Economy Shop"),
                discord.ui.TextDisplay("\n".join(lines)),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay("\n".join(catalog_lines)),
                discord.ui.ActionRow(select),
                discord.ui.ActionRow(buy_btn, equip_btn),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("badges & titles")),
                accent_color=self.color,
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=cv2_err("Only the command author can use this shop."),
                ephemeral=True,
            )
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        values = interaction.data.get("values") if interaction.data else None
        if values and values[0] in _SHOP_BY_ID:
            self.selected_id = str(values[0])
        self.notice = ""
        self.color = COLOR_BASE
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_buy(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        item = _SHOP_BY_ID[self.selected_id]
        bought = await self.bot.db.buy_item(
            self.author_id,
            item.item_id,
            item.price,
            equip_badge=item.item_id,
        )
        wallet = await self.bot.db.ensure_wallet(self.author_id)
        self.balance = int(wallet["balance"])
        self.equipped = wallet["badge"]
        self.inventory = set(await self.bot.db.list_inventory(self.author_id))
        if bought:
            self.notice = f"Purchased and equipped **{item.tag}**."
            self.color = COLOR_OK
        else:
            if item.item_id in self.inventory:
                self.notice = f"You already own **{item.tag}**."
            else:
                self.notice = f"Need `{_fmt_coins(item.price)}` coins to buy **{item.tag}**."
            self.color = COLOR_ERR
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_equip(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        item = _SHOP_BY_ID[self.selected_id]
        self.inventory = set(await self.bot.db.list_inventory(self.author_id))
        if item.item_id not in self.inventory:
            self.notice = f"You don't own **{item.tag}** yet."
            self.color = COLOR_ERR
        else:
            await self.bot.db.set_badge(self.author_id, item.item_id)
            self.equipped = item.item_id
            self.notice = f"Equipped **{item.tag}**."
            self.color = COLOR_OK
        self._build()
        await interaction.response.edit_message(view=self)


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class EconomyCog(commands.GroupCog, group_name="eco", group_description="Cross-server wallet, games, shop & leaderboard"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="balance", description="View wallet balance, bank, streak, and badge")
    async def balance(
        self,
        interaction: discord.Interaction,
        user: discord.User | None = None,
    ) -> None:
        target = user or interaction.user
        wallet = await self.bot.db.ensure_wallet(target.id)
        view = _BalanceView(
            self.bot,
            interaction.user.id,
            target,
            int(wallet["balance"]),
            int(wallet["bank"]),
            int(wallet["streak"]),
            wallet["badge"],
        )
        await interaction.response.send_message(view=view)

    @app_commands.command(name="daily", description="Claim your daily coin reward with streak bonus")
    async def daily(self, interaction: discord.Interaction) -> None:
        ok, view = await _perform_daily(self.bot, interaction.user)
        await interaction.response.send_message(view=view, ephemeral=not ok)

    @app_commands.command(name="work", description="Work a random shift for coins (1h cooldown)")
    async def work(self, interaction: discord.Interaction) -> None:
        ok, view = await _perform_work(self.bot, interaction.user)
        await interaction.response.send_message(view=view, ephemeral=not ok)

    @app_commands.command(name="gamble", description="Open the interactive Coinflip, Dice & Double or Nothing hub")
    async def gamble(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 1_000_000],
    ) -> None:
        wallet = await self.bot.db.ensure_wallet(interaction.user.id)
        balance = int(wallet["balance"])
        if balance < amount:
            await interaction.response.send_message(
                view=cv2_err(
                    f"Insufficient funds. You have `{_fmt_coins(balance)}` coins, tried to wager `{_fmt_coins(amount)}`."
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(view=_GambleHubView(self.bot, interaction.user, amount, balance))

    @app_commands.command(name="mines", description="Wager coins in interactive 4×4 Mines with live multipliers")
    async def mines(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 1_000_000],
        bombs: app_commands.Range[int, 1, 15] = 3,
    ) -> None:
        wallet = await self.bot.db.ensure_wallet(interaction.user.id)
        balance = int(wallet["balance"])
        if balance < amount:
            await interaction.response.send_message(
                view=cv2_err(
                    f"Insufficient funds. You have `{_fmt_coins(balance)}` coins, tried to wager `{_fmt_coins(amount)}`."
                ),
                ephemeral=True,
            )
            return
        await self.bot.db.add_balance(interaction.user.id, -amount)
        await interaction.response.send_message(view=_EcoMinesView(self.bot, interaction.user, amount, bombs))

    @app_commands.command(name="pay", description="Safely send coins to another user")
    async def pay(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        amount: app_commands.Range[int, 1, 1_000_000_000],
    ) -> None:
        if user.id == interaction.user.id:
            await interaction.response.send_message(view=cv2_err("You cannot pay yourself."), ephemeral=True)
            return
        if user.bot:
            await interaction.response.send_message(view=cv2_err("You cannot pay a bot."), ephemeral=True)
            return
        if amount <= 0:
            await interaction.response.send_message(view=cv2_err("Amount must be greater than zero."), ephemeral=True)
            return

        ok = await self.bot.db.transfer_balance(interaction.user.id, user.id, amount)
        if not ok:
            wallet = await self.bot.db.ensure_wallet(interaction.user.id)
            await interaction.response.send_message(
                view=cv2_err(
                    f"Insufficient funds. You have `{_fmt_coins(int(wallet['balance']))}` coins."
                ),
                ephemeral=True,
            )
            return

        sender_wallet = await self.bot.db.ensure_wallet(interaction.user.id)
        body = (
            f"Sent **`{_fmt_coins(amount)}`** coins to **{trunc(user.display_name, 80)}**.\n"
            f"**Your Balance:** `{_fmt_coins(int(sender_wallet['balance']))}` coins"
        )
        await interaction.response.send_message(view=cv2_card("Transfer Sent", body, color=COLOR_OK))

    @app_commands.command(name="shop", description="Browse, buy, and equip cross-server badges")
    async def shop(self, interaction: discord.Interaction) -> None:
        wallet = await self.bot.db.ensure_wallet(interaction.user.id)
        inventory = set(await self.bot.db.list_inventory(interaction.user.id))
        view = _ShopView(
            self.bot,
            interaction.user.id,
            int(wallet["balance"]),
            inventory,
            wallet["badge"],
        )
        await interaction.response.send_message(view=view)

    @app_commands.command(name="leaderboard", description="Top 10 richest users across all servers and DMs")
    async def leaderboard(self, interaction: discord.Interaction) -> None:
        rows = await self.bot.db.top_wallets(limit=10)
        if not rows:
            await interaction.response.send_message(
                view=cv2_card("Leaderboard", "No wallets yet. Use `/eco daily` to get started.", color=COLOR_BASE)
            )
            return

        lines: list[str] = []
        for rank, row in enumerate(rows, start=1):
            uid = int(row["user_id"])
            bal = int(row["balance"])
            bank = int(row["bank"])
            total = bal + bank
            badge = row["badge"]
            badge_str = f" · `{_badge_label(badge)}`" if badge else ""
            lines.append(
                f"`{rank:>2}.` <@{uid}>{badge_str} — **`{_fmt_coins(total)}`** "
                f"*(wallet `{_fmt_coins(bal)}` · bank `{_fmt_coins(bank)}`)*"
            )

        await interaction.response.send_message(
            view=cv2_card(
                "Global Leaderboard",
                "\n".join(lines),
                color=COLOR_BASE,
                footer="top 10 across all servers & DMs",
            )
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(EconomyCog(bot))
