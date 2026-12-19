from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from core.ui import COLOR_BASE, COLOR_ERR, COLOR_OK, cv2_err

if TYPE_CHECKING:
    from core.bot import LitBot

_GRID = 4
_TILES = _GRID * _GRID


def _mines_mult(safe_revealed: int, bombs: int) -> float:
    if safe_revealed <= 0:
        return 1.0
    fair = math.comb(_TILES, safe_revealed) / math.comb(_TILES - bombs, safe_revealed)
    return round(fair * 0.97, 2)


class _MinesView(discord.ui.LayoutView):
    def __init__(self, author: discord.User | discord.Member, bombs: int) -> None:
        super().__init__(timeout=180)
        self.author_id = author.id
        self.author_name = author.display_name
        self.bombs_count = bombs
        self.bombs = set(random.sample(range(_TILES), bombs))
        self.revealed: set[int] = set()
        self.state = "playing"  # playing | won | lost | cashed
        self.hit_idx: int | None = None
        self._build()

    def _build(self) -> None:
        self.clear_items()
        safe_total = _TILES - self.bombs_count
        mult = _mines_mult(len(self.revealed), self.bombs_count)
        next_mult = _mines_mult(len(self.revealed) + 1, self.bombs_count) if len(self.revealed) < safe_total else mult

        if self.state == "playing":
            color = COLOR_BASE
            status = f"**Bombs:** `{self.bombs_count}` · **Safe:** `{len(self.revealed)}/{safe_total}` · **Mult:** `{mult:.2f}x` *(next `{next_mult:.2f}x`)*"
        elif self.state == "won":
            color = COLOR_OK
            status = f"**Board cleared!** Final multiplier **`{mult:.2f}x`**"
        elif self.state == "cashed":
            color = COLOR_OK
            status = f"**Cashed out** at **`{mult:.2f}x`** (`{len(self.revealed)}/{safe_total}` safe)"
        else:
            color = COLOR_ERR
            status = f"**Hit a bomb!** Lost at `{len(self.revealed)}/{safe_total}` safe"

        rows: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"### Mines — {self.author_name}"),
            discord.ui.TextDisplay(status),
        ]

        done = self.state != "playing"
        for r in range(_GRID):
            row_btns: list[discord.ui.Button[_MinesView]] = []
            for c in range(_GRID):
                idx = r * _GRID + c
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
            label=f"Cash Out · {mult:.2f}x",
            style=discord.ButtonStyle.primary,
            disabled=done or len(self.revealed) == 0,
        )
        quit_btn = discord.ui.Button(label="Forfeit", style=discord.ButtonStyle.danger, disabled=done)
        cash_btn.callback = self._on_cashout  # type: ignore[method-assign]
        quit_btn.callback = self._on_forfeit  # type: ignore[method-assign]
        rows.append(discord.ui.ActionRow(cash_btn, quit_btn))
        rows.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        rows.append(discord.ui.TextDisplay("-# made by [ylemn](https://discord.com/users/1449235608022286347)"))

        self.add_item(discord.ui.Container(*rows, accent_color=color))

    def _make_tile_cb(self, idx: int):
        async def _cb(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.author_id:
                await interaction.response.send_message(view=cv2_err("Not your game."), ephemeral=True)
                return
            if self.state != "playing" or idx in self.revealed:
                return
            if idx in self.bombs:
                self.state = "lost"
                self.hit_idx = idx
            else:
                self.revealed.add(idx)
                if len(self.revealed) >= _TILES - self.bombs_count:
                    self.state = "won"
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb

    async def _on_cashout(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your game."), ephemeral=True)
            return
        self.state = "cashed"
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_forfeit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=cv2_err("Not your game."), ephemeral=True)
            return
        self.state = "lost"
        self._build()
        await interaction.response.edit_message(view=self)


_TTT_WINS = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)


class _TicTacToeView(discord.ui.LayoutView):
    def __init__(self, p1: discord.User | discord.Member, p2: discord.User | discord.Member) -> None:
        super().__init__(timeout=180)
        self.players = {"X": p1, "O": p2}
        self.turn = "X"
        self.board = [""] * 9
        self.winner: str | None = None
        self.win_line: set[int] = set()
        self._build()

    def _build(self) -> None:
        self.clear_items()
        if self.winner == "draw":
            status = "**Draw!** Neither player won."
            color = COLOR_BASE
        elif self.winner:
            status = f"**{self.players[self.winner].display_name}** (`{self.winner}`) wins!"
            color = COLOR_OK
        else:
            status = f"Turn: **{self.players[self.turn].display_name}** (`{self.turn}`)"
            color = COLOR_BASE

        items: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"### Tic-Tac-Toe · {self.players['X'].display_name} vs {self.players['O'].display_name}"),
            discord.ui.TextDisplay(status),
        ]
        done = self.winner is not None
        for r in range(3):
            btns: list[discord.ui.Button[_TicTacToeView]] = []
            for c in range(3):
                idx = r * 3 + c
                val = self.board[idx]
                if val == "X":
                    style = discord.ButtonStyle.success if idx in self.win_line else discord.ButtonStyle.primary
                    btn = discord.ui.Button(label="X", style=style, disabled=True)
                elif val == "O":
                    style = discord.ButtonStyle.success if idx in self.win_line else discord.ButtonStyle.danger
                    btn = discord.ui.Button(label="O", style=style, disabled=True)
                else:
                    btn = discord.ui.Button(label="·", style=discord.ButtonStyle.secondary, disabled=done)
                    btn.callback = self._make_cb(idx)  # type: ignore[method-assign]
                btns.append(btn)
            items.append(discord.ui.ActionRow(*btns))

        items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        items.append(discord.ui.TextDisplay("-# made by [ylemn](https://discord.com/users/1449235608022286347)"))
        self.add_item(discord.ui.Container(*items, accent_color=color))

    def _make_cb(self, idx: int):
        async def _cb(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.players[self.turn].id:
                await interaction.response.send_message(view=cv2_err("It is not your turn."), ephemeral=True)
                return
            if self.winner or self.board[idx]:
                return
            self.board[idx] = self.turn
            for line in _TTT_WINS:
                if self.board[line[0]] == self.board[line[1]] == self.board[line[2]] != "":
                    self.winner = self.turn
                    self.win_line = set(line)
                    break
            if not self.winner and all(self.board):
                self.winner = "draw"
            elif not self.winner:
                self.turn = "O" if self.turn == "X" else "X"
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb


class _RPSView(discord.ui.LayoutView):
    def __init__(self, author_id: int) -> None:
        super().__init__(timeout=60)
        self.author_id = author_id
        self._build("Pick your move.")

    def _build(self, result: str, *, done: bool = False, color: int = COLOR_BASE) -> None:
        self.clear_items()
        row = discord.ui.ActionRow()
        for label in ("Rock", "Paper", "Scissors"):
            btn = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary, disabled=done)
            btn.callback = self._make_cb(label)  # type: ignore[method-assign]
            row.add_item(btn)
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("### Rock · Paper · Scissors"),
                discord.ui.TextDisplay(result),
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay("-# made by [ylemn](https://discord.com/users/1449235608022286347)"),
                accent_color=color,
            )
        )

    def _make_cb(self, pick: str):
        async def _cb(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.author_id:
                await interaction.response.send_message(view=cv2_err("Not your game."), ephemeral=True)
                return
            bot_pick = random.choice(("Rock", "Paper", "Scissors"))
            wins = {("Rock", "Scissors"), ("Paper", "Rock"), ("Scissors", "Paper")}
            if pick == bot_pick:
                txt, col = f"You: **{pick}** · lit: **{bot_pick}** → **Draw**", COLOR_BASE
            elif (pick, bot_pick) in wins:
                txt, col = f"You: **{pick}** · lit: **{bot_pick}** → **You win**", COLOR_OK
            else:
                txt, col = f"You: **{pick}** · lit: **{bot_pick}** → **lit wins**", COLOR_ERR
            self._build(txt, done=True, color=col)
            await interaction.response.edit_message(view=self)

        return _cb


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class GamesCog(commands.GroupCog, group_name="game", group_description="Interactive mini-games"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="mines", description="Play interactive 4×4 Mines with live multipliers")
    async def mines(
        self,
        interaction: discord.Interaction,
        bombs: app_commands.Range[int, 1, 15] = 3,
    ) -> None:
        await interaction.response.send_message(view=_MinesView(interaction.user, bombs))

    @app_commands.command(name="tictactoe", description="Play PvP Tic-Tac-Toe")
    async def tictactoe(self, interaction: discord.Interaction, opponent: discord.User) -> None:
        if opponent.bot or opponent.id == interaction.user.id:
            await interaction.response.send_message(
                view=cv2_err("Pick another human player as your opponent."), ephemeral=True
            )
            return
        await interaction.response.send_message(view=_TicTacToeView(interaction.user, opponent))

    @app_commands.command(name="rps", description="Play Rock · Paper · Scissors against lit")
    async def rps(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(view=_RPSView(interaction.user.id))


async def setup(bot: LitBot) -> None:
    await bot.add_cog(GamesCog(bot))
