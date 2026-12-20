# lit

A small, cozy Discord user-install app that goes wherever you go — DMs, group chats, and servers the bot isn't even in.

Built with Python 3.12+, `discord.py` 2.7+, borderless **Components V2** (with the new `Label`, `RadioGroup`, and `CheckboxGroup` modals), SQLite (WAL), FFmpeg + `davey` voice, and a Cloudflare Worker update API.

Made by [ylemn](https://discord.com/users/1449235608022286347).

## Commands

| Group | What it does |
| --- | --- |
| **`/help`** | Interactive CV2 command guide with category dropdown, context menus view & keyword search modal |
| **`/aboutme`** | Overview, features & system tabs with live user installs, servers, total members & uptime |
| **`/util`** | `userinfo`, `inviteinfo`, `timestamp`, `translate`, `calc`, `remind`, `color`, `qr`, `weather` (tabbed), `define` (tabbed), `poll` (CV2 modal), `encode`, `json` |
| **`/fun`** | `quote`, `avatar`, `banner`, `caption`, `urban`, `8ball`, `ship`, `roast`, `iq`, `gayrate`, `pp`, `choose`, `coinflip`, `roll`, `mock`, `emojify`, `say`, `uwufy`, `how*` meters |
| **`/act`** | Anime hug, kiss, slap, cuddle, kill, pat, poke, bite, bonk, kick, tickle, highfive, handhold, yeet, baka, shoot, feed & moods (free keyless APIs) |
| **`/meme`** | Live interactive effect studio (`deepfry`, `pixelate`, `blur`, `invert`, `grayscale`, `mirror`, `wasted`, `wanted`, `demotivational`, `speechbubble`), `spin` & `triggered` GIFs, `caption`, `discordmsg` (CV2 modal) |
| **`/eco`** | Cross-server wallet: `balance`, `daily` (streaks), `work`, `gamble`, `mines` (real wagering), `pay`, `shop` (badges), `leaderboard` |
| **`/music`** | VC voice playback with queue, pause/skip/stop, **live synced English/Hinglish lyrics** in a separate CV2 menu, **Audio FX modal** (Bass, Nightcore, Slowed+Reverb, Vaporwave, 8D, Volume), `lyrics`, `now` |
| **`/media`** | `img` gallery search, `imglookup` (reverse search + Pillow metadata), `dl` (live CV2 progress `yt-dlp` downloader) |
| **`/repost`** | Quick social repost for TikTok, Instagram Reels, X/Twitter, Reddit & Shorts with stats |
| **`/fm`** | Last.fm `link`, `unlink`, `np` (keyless out of the box + lyrics), `top`, `chart` (3×3 album collage) |
| **`/tools`** | `hash`, `uuid`, `passgen` (CV2 modal + entropy), `morse`, `binary`, `ocr`, `anilist`, `wiki`, `steam` |
| **`/crypto`** | `price` (Refresh + More Stats), `convert`, `address` (BTC/LTC/ETH), `tx` (BTC/LTC), `fees`, `paylink` (QR code) |
| **`/game`** | Interactive 4×4 `mines` with live multipliers, PvP `tictactoe`, `rps` |
| **`/troll`** | 5× `spam` with repeat button, parody `nitro` gift card |
| **`/osint`** | `ip`, `dns`, `whois`, `github`, `npm`, `pypi`, `fx`, `unshorten`, `roblox`, advanced `minecraft`, live `crawl` (stack + security grade) |
| **`/vault`** | Personal `tag`, saved `emote`, private `note`, `afk`, `settings` |
| **`/ai`** | Optional OpenAI-compatible `chat`, `summarize`, `explain`, `imagine`, plus `/ai summary` (uses optional user token) |
| **`/account`** | Encrypted optional user-token manager (`token` modal panel & `stats`) |
| **`/suggest` · `/feedback`** | New CV2 modal submission with Accept / In Review / Decline review cards & submitter DM notifications |
| **`/credit` · `/invite` · `/changelog`** | Binary-verified developer credit, dynamic instance invite (User + Server), and interactive CV2 version browser |

### Right-Click Context Menus (`Apps`)
- **Message**: `Quote Message`, `Translate Message`, `Summarize Message`, `Save to Vault`, `Mock Text`
- **User**: `User Info`, `Avatar`, `Banner`, `Ship`, `Hug`

## Layout

```text
core/       bot, http pool, pillow images, cv2 ui, binary brand, updater, crypto store, welcome DMs
handlers/   all slash command groups, standalone commands & context menus
database/   async sqlite (wal) storage
config/     env settings
api/        local aiohttp update & discord-events api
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
# add your DISCORD_TOKEN in .env (other keys are optional)

python main.py
```

Make sure **User Install** and the `applications.commands` scope are enabled under **Installation** in the Discord Developer Portal.

## Tests

```bash
pytest -v
```

## Update API

Points to `https://lit-api.notforyo5.workers.dev` by default (`UPDATE_API_URL` in `.env`):

- `GET /api/health`
- `GET /api/version`
- `GET /api/changelog`
- `POST /api/releases` (Bearer `UPDATE_API_KEY`, auto-bumps semver, requires a changelog)

You can also run the bundled local API with `python -m api.server` or deploy your own from `worker/`.
