# lit

A small, cozy Discord user-install app that goes wherever you go — DMs, group chats, and servers the bot isn't even in.

Built with Python, `discord.py` 2.7+, Components V2, SQLite (WAL), and a Cloudflare Worker for updates & changelogs.

Made by [ylemn](https://discord.com/users/1449235608022286347).

## What's inside

- **`/util`** — userinfo (with accent colors & buttons), invite info, timestamps, translate, safe calc, DM reminders, hex color swatches, QR codes, weather, dictionary
- **`/fun`** — quote cards, avatar/banner, meme captions, urban dictionary, 8ball, ship, roast, uwufy, say, meters, coinflip, roll, mock, emojify
- **`/act`** — anime hug, kiss, slap, cuddle, kill, pat, poke, bite, bonk, and more (free APIs, no keys)
- **`/crypto`** — live prices, conversions, BTC/LTC/ETH balances & tx lookups, network fees, payment URIs + QR codes
- **`/media`** — image search gallery, reverse image lookup & metadata, `yt-dlp` video/audio downloader with live CV2 progress
- **`/troll`** — 5× spam with a repeat button, parody Nitro gift card
- **`/game`** — 4×4 Mines with live multipliers, PvP Tic-Tac-Toe, Rock · Paper · Scissors
- **`/osint`** — IP, DNS, WHOIS, GitHub, npm, PyPI, FX, URL unshortener, Roblox, advanced Minecraft profile lookup, site info crawler
- **`/vault`** — personal tags, saved emotes/stickers, private notes, AFK, settings
- **`/ai`** — optional OpenAI-compatible chat, summarize, explain, and image gen
- **`/credit` · `/invite` · `/changelog`** — developer credit & integrity check, dynamic invite for your running instance, interactive version browser
- **Context menus** — Quote, Translate, Summarize, Save to Vault, User Info

## Layout

```text
core/       bot, http pool, pillow images, cv2 ui, binary brand, updater
handlers/   all slash commands and context menus
database/   async sqlite storage
config/     env settings
api/        local aiohttp update api
worker/     cloudflare worker update api (kv-backed)
data/       releases.json changelog store
tests/      pytest suite
```

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# add your DISCORD_TOKEN in .env

python main.py
```

Make sure **User Install** and the `applications.commands` scope are turned on under **Installation** in the Discord Developer Portal.

## Tests

```bash
pytest -v
```

## Update API

The bot points to `https://lit-api.notforyo5.workers.dev` by default (`UPDATE_API_URL` in `.env`):

- `GET /api/health`
- `GET /api/version`
- `GET /api/changelog`
- `POST /api/releases` (Bearer `UPDATE_API_KEY`, auto-bumps semver, requires a changelog)

You can also run the bundled local API with `python -m api.server`, or deploy your own copy from `worker/`.
