from __future__ import annotations

import io
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

import discord
from discord import app_commands
from discord.ext import commands

from core.brand import watermark_line
from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err

if TYPE_CHECKING:
    from core.bot import LitBot

_COIN_ALIASES = {
    "btc": "bitcoin",
    "eth": "ethereum",
    "ltc": "litecoin",
    "sol": "solana",
    "usdt": "tether",
    "usdc": "usd-coin",
    "bnb": "binancecoin",
    "doge": "dogecoin",
    "xrp": "ripple",
    "ton": "the-open-network",
    "trx": "tron",
    "xmr": "monero",
    "matic": "matic-network",
    "pol": "polygon-ecosystem-token",
    "ada": "cardano",
}


def _resolve_coin(raw: str) -> str:
    key = raw.strip().lower()
    return _COIN_ALIASES.get(key, key)


class _CryptoPriceView(discord.ui.LayoutView):
    def __init__(self, bot: LitBot, cid: str, cur: str, row: dict) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.cid = cid
        self.cur = cur
        self.row = row
        self.details = None
        self.expanded = False
        self._build()

    def _build(self) -> None:
        self.clear_items()
        price = self.row[self.cur]
        chg = self.row.get(f"{self.cur}_24h_change")
        mcap = self.row.get(f"{self.cur}_market_cap")
        vol = self.row.get(f"{self.cur}_24h_vol")
        color = COLOR_OK if isinstance(chg, (int, float)) and chg >= 0 else 0xE5484D
        chg_str = f"`{chg:+.2f}%`" if isinstance(chg, (int, float)) else "`—`"
        mcap_str = f"`{mcap:,.0f} {self.cur.upper()}`" if isinstance(mcap, (int, float)) else "`—`"
        vol_str = f"`{vol:,.0f} {self.cur.upper()}`" if isinstance(vol, (int, float)) else "`—`"

        items: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"### {self.cid.replace('-', ' ').title()}  ·  {self.cur.upper()}"),
            discord.ui.TextDisplay(f"**Price:** `{price:,.6g} {self.cur.upper()}`\n**24h Change:** {chg_str}"),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(f"**Market Cap:** {mcap_str}\n**24h Volume:** {vol_str}"),
        ]
        if self.expanded and isinstance(self.details, dict):
            md = self.details.get("market_data") or {}
            hi = (md.get("high_24h") or {}).get(self.cur)
            lo = (md.get("low_24h") or {}).get(self.cur)
            ath = (md.get("ath") or {}).get(self.cur)
            chg7 = md.get("price_change_percentage_7d")
            rank = self.details.get("market_cap_rank") or "—"
            supply = md.get("circulating_supply")
            items.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            items.append(
                discord.ui.TextDisplay(
                    f"**Rank:** `#{rank}`  ·  **7d:** `{chg7:+.2f}%`" if isinstance(chg7, (int, float)) else f"**Rank:** `#{rank}`"
                )
            )
            if hi is not None and lo is not None:
                items.append(
                    discord.ui.TextDisplay(
                        f"**24h Range:** `{lo:,.6g}` → `{hi:,.6g}`\n"
                        f"**ATH:** `{ath:,.6g}`" + (f"  ·  **Supply:** `{supply:,.0f}`" if isinstance(supply, (int, float)) else "")
                    )
                )

        b_ref = discord.ui.Button(label="Refresh", style=discord.ButtonStyle.secondary)
        b_det = discord.ui.Button(
            label="Less Stats" if self.expanded else "More Stats",
            style=discord.ButtonStyle.primary if self.expanded else discord.ButtonStyle.secondary,
        )
        b_ref.callback = self._on_refresh  # type: ignore[method-assign]
        b_det.callback = self._on_details  # type: ignore[method-assign]

        row = discord.ui.ActionRow(
            b_ref,
            b_det,
            discord.ui.Button(label="CoinGecko", url=f"https://www.coingecko.com/en/coins/{self.cid}"),
        )
        items.extend(
            [
                row,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(watermark_line("coingecko")),
            ]
        )
        self.add_item(discord.ui.Container(*items, accent_color=color))

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        status, data = await self.bot.web.get_json(
            "https://api.coingecko.com/api/v3/simple/price",
            params={
                "ids": self.cid,
                "vs_currencies": self.cur,
                "include_24hr_change": "true",
                "include_market_cap": "true",
                "include_24hr_vol": "true",
            },
        )
        if status == 200 and isinstance(data, dict) and self.cid in data and self.cur in data[self.cid]:
            self.row = data[self.cid]
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_details(self, interaction: discord.Interaction) -> None:
        self.expanded = not self.expanded
        if self.expanded and self.details is None:
            await interaction.response.defer()
            st, d = await self.bot.web.get_json(
                f"https://api.coingecko.com/api/v3/coins/{quote(self.cid)}",
                params={"localization": "false", "tickers": "false", "community_data": "false", "developer_data": "false"},
            )
            if st == 200 and isinstance(d, dict):
                self.details = d
            self._build()
            if interaction.message:
                await interaction.followup.edit_message(message_id=interaction.message.id, view=self)
            return
        self._build()
        await interaction.response.edit_message(view=self)


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class CryptoCog(commands.GroupCog, group_name="crypto", group_description="Crypto & payment utilities"):
    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="price", description="Live price, 24h change, market cap & volume")
    async def price(
        self, interaction: discord.Interaction, coin: str, currency: str = "usd"
    ) -> None:
        await interaction.response.defer()
        cid = _resolve_coin(coin)
        cur = currency.strip().lower()
        status, data = await self.bot.web.get_json(
            "https://api.coingecko.com/api/v3/simple/price",
            params={
                "ids": cid,
                "vs_currencies": cur,
                "include_24hr_change": "true",
                "include_market_cap": "true",
                "include_24hr_vol": "true",
            },
        )
        if status != 200 or not isinstance(data, dict) or cid not in data or cur not in data[cid]:
            await interaction.followup.send(
                view=cv2_err(f"Coin `{coin}` not found. Try a ticker like `btc`, `eth`, `sol`, or CoinGecko ID."),
                ephemeral=True,
            )
            return

        await interaction.followup.send(view=_CryptoPriceView(self.bot, cid, cur, data[cid]))

    @app_commands.command(name="convert", description="Convert crypto amount to fiat currency")
    async def convert(
        self, interaction: discord.Interaction, amount: float, coin: str, to_currency: str = "usd"
    ) -> None:
        await interaction.response.defer()
        cid = _resolve_coin(coin)
        cur = to_currency.strip().lower()
        status, data = await self.bot.web.get_json(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": cid, "vs_currencies": cur},
        )
        if status != 200 or not isinstance(data, dict) or cid not in data or cur not in data[cid]:
            await interaction.followup.send(view=cv2_err(f"Could not convert `{coin}` → `{to_currency}`."), ephemeral=True)
            return
        rate = data[cid][cur]
        total = amount * rate
        view = cv2_card(
            "Conversion",
            f"`{amount:g} {cid}` = **`{total:,.4f} {cur.upper()}`**\n-# rate: `1 {cid} = {rate:,.6g} {cur.upper()}`",
            color=COLOR_BASE,
            footer="coingecko",
        )
        await interaction.followup.send(view=view)

    @app_commands.command(name="address", description="Check on-chain balance for BTC, LTC, or ETH")
    async def address(
        self,
        interaction: discord.Interaction,
        chain: Literal["btc", "ltc", "eth"],
        addr: str,
        public: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        addr = addr.strip()

        if chain == "btc":
            status, data = await self.bot.web.get_json(f"https://mempool.space/api/address/{quote(addr)}")
            if status != 200 or not isinstance(data, dict) or "chain_stats" not in data:
                await interaction.followup.send(view=cv2_err("Invalid BTC address or lookup failed."), ephemeral=True)
                return
            cs = data["chain_stats"]
            ms = data.get("mempool_stats", {})
            conf_sats = cs["funded_txo_sum"] - cs["spent_txo_sum"]
            unconf_sats = ms.get("funded_txo_sum", 0) - ms.get("spent_txo_sum", 0)
            body = (
                f"**Address:** `{addr}`\n"
                f"**Confirmed:** `{conf_sats / 1e8:.8f} BTC` (`{conf_sats:,} sats`)\n"
                f"**Mempool:** `{unconf_sats / 1e8:+.8f} BTC`\n"
                f"**Tx Count:** `{cs['tx_count']:,}`"
            )
            url = f"https://mempool.space/address/{addr}"
        elif chain == "ltc":
            status, data = await self.bot.web.get_json(f"https://api.blockcypher.com/v1/ltc/main/addrs/{quote(addr)}/balance")
            if status != 200 or not isinstance(data, dict) or "balance" not in data:
                await interaction.followup.send(view=cv2_err("Invalid LTC address or lookup failed."), ephemeral=True)
                return
            body = (
                f"**Address:** `{addr}`\n"
                f"**Confirmed:** `{data['balance'] / 1e8:.8f} LTC`\n"
                f"**Unconfirmed:** `{data.get('unconfirmed_balance', 0) / 1e8:+.8f} LTC`\n"
                f"**Tx Count:** `{data.get('n_tx', 0):,}`"
            )
            url = f"https://live.blockcypher.com/ltc/address/{addr}/"
        else:
            status, data = await self.bot.web.post_json(
                "https://ethereum-rpc.publicnode.com",
                {"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance", "params": [addr, "latest"]},
            )
            if status != 200 or not isinstance(data, dict) or "result" not in data:
                await interaction.followup.send(view=cv2_err("Invalid ETH address or RPC failed."), ephemeral=True)
                return
            wei = int(data["result"], 16)
            body = f"**Address:** `{addr}`\n**Balance:** `{wei / 1e18:.6f} ETH`"
            url = f"https://etherscan.io/address/{addr}"

        row = discord.ui.ActionRow(discord.ui.Button(label="Explorer", url=url))
        await interaction.followup.send(
            view=cv2_card(f"{chain.upper()} Address", body, action_row=row),
            ephemeral=not public,
        )

    @app_commands.command(name="tx", description="Inspect a BTC or LTC transaction by hash")
    async def tx(
        self,
        interaction: discord.Interaction,
        chain: Literal["btc", "ltc"],
        txid: str,
        public: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        txid = txid.strip()
        if chain == "btc":
            status, data = await self.bot.web.get_json(f"https://mempool.space/api/tx/{quote(txid)}")
            if status != 200 or not isinstance(data, dict) or "txid" not in data:
                await interaction.followup.send(view=cv2_err("BTC transaction not found."), ephemeral=True)
                return
            st = data.get("status", {})
            confirmed = st.get("confirmed", False)
            out_sats = sum(v.get("value", 0) for v in data.get("vout", []))
            body = (
                f"**Hash:** `{txid[:20]}…{txid[-8:]}`\n"
                f"**Status:** `{'Confirmed' if confirmed else 'Pending'}`"
                + (f" (block `{st['block_height']:,}`)" if confirmed and "block_height" in st else "")
                + f"\n**Total Out:** `{out_sats / 1e8:.8f} BTC`\n"
                f"**Fee:** `{data.get('fee', 0):,} sats` · **Size:** `{data.get('size', 0):,} B`"
            )
            url = f"https://mempool.space/tx/{txid}"
        else:
            status, data = await self.bot.web.get_json(f"https://api.blockcypher.com/v1/ltc/main/txs/{quote(txid)}")
            if status != 200 or not isinstance(data, dict) or "hash" not in data:
                await interaction.followup.send(view=cv2_err("LTC transaction not found."), ephemeral=True)
                return
            body = (
                f"**Hash:** `{txid[:20]}…{txid[-8:]}`\n"
                f"**Confirmations:** `{data.get('confirmations', 0):,}`\n"
                f"**Total Out:** `{data.get('total', 0) / 1e8:.8f} LTC`\n"
                f"**Fees:** `{data.get('fees', 0):,} litoshis`"
            )
            url = f"https://live.blockcypher.com/ltc/tx/{txid}/"

        row = discord.ui.ActionRow(discord.ui.Button(label="Explorer", url=url))
        await interaction.followup.send(
            view=cv2_card(f"{chain.upper()} Transaction", body, action_row=row),
            ephemeral=not public,
        )

    @app_commands.command(name="fees", description="Live BTC network fees & ETH gas price")
    async def fees(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        sections: list[str] = []
        s1, btc = await self.bot.web.get_json("https://mempool.space/api/v1/fees/recommended")
        if s1 == 200 and isinstance(btc, dict):
            sections.append(
                f"**Bitcoin (sat/vB)**\n"
                f"Fast `{btc.get('fastestFee')}` · 30m `{btc.get('halfHourFee')}` · 1h `{btc.get('hourFee')}` · Econ `{btc.get('economyFee')}`"
            )
        s2, eth = await self.bot.web.post_json(
            "https://ethereum-rpc.publicnode.com",
            {"jsonrpc": "2.0", "id": 1, "method": "eth_gasPrice", "params": []},
        )
        if s2 == 200 and isinstance(eth, dict) and "result" in eth:
            gwei = int(eth["result"], 16) / 1e9
            sections.append(f"**Ethereum Gas**\nBase `{gwei:.2f} gwei`")

        if not sections:
            await interaction.followup.send(view=cv2_err("Could not fetch network fees."), ephemeral=True)
            return
        await interaction.followup.send(view=cv2_card("Network Fees", *sections))

    @app_commands.command(name="paylink", description="Generate a payment URI/link and QR code")
    async def paylink(
        self,
        interaction: discord.Interaction,
        method: Literal["btc", "ltc", "eth", "sol", "upi", "paypal"],
        recipient: str,
        amount: str | None = None,
        note: str | None = None,
    ) -> None:
        await interaction.response.defer()
        rec = recipient.strip()
        params: list[str] = []
        if method == "btc":
            if amount:
                params.append(f"amount={quote(amount)}")
            if note:
                params.append(f"label={quote(note)}")
            uri = f"bitcoin:{rec}" + (f"?{'&'.join(params)}" if params else "")
        elif method == "ltc":
            if amount:
                params.append(f"amount={quote(amount)}")
            uri = f"litecoin:{rec}" + (f"?{'&'.join(params)}" if params else "")
        elif method == "eth":
            uri = f"ethereum:{rec}"
        elif method == "sol":
            if amount:
                params.append(f"amount={quote(amount)}")
            if note:
                params.append(f"label={quote(note)}")
            uri = f"solana:{rec}" + (f"?{'&'.join(params)}" if params else "")
        elif method == "upi":
            params.append(f"pa={quote(rec)}")
            if amount:
                params.append(f"am={quote(amount)}")
            params.append("cu=INR")
            if note:
                params.append(f"tn={quote(note)}")
            uri = f"upi://pay?{'&'.join(params)}"
        else:
            handle = rec.lstrip("@")
            uri = f"https://paypal.me/{quote(handle)}" + (f"/{quote(amount)}" if amount else "")

        qr_bytes = await self.bot.web.get_bytes(
            f"https://api.qrserver.com/v1/create-qr-code/?size=320x320&data={quote(uri)}"
        )
        file = discord.File(io.BytesIO(qr_bytes), filename="pay-qr.png")
        meta = f"**Method:** `{method.upper()}`\n**Recipient:** `{rec}`"
        if amount:
            meta += f"\n**Amount:** `{amount}`"
        if note:
            meta += f"\n**Note:** {note}"
        meta += f"\n**URI:**\n```text\n{uri}\n```"

        row = (
            discord.ui.ActionRow(discord.ui.Button(label="Open Payment Link", url=uri))
            if uri.startswith("https://")
            else None
        )
        view = cv2_card(
            f"Payment — {method.upper()}",
            meta,
            gallery_url="attachment://pay-qr.png",
            action_row=row,
            color=COLOR_OK,
        )
        await interaction.followup.send(view=view, file=file)


async def setup(bot: LitBot) -> None:
    await bot.add_cog(CryptoCog(bot))
