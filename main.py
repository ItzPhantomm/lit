from __future__ import annotations

import asyncio
import logging
import sys

from config.settings import Config
from core.bot import LitBot


async def _run() -> None:
    config = Config.from_env()
    level = getattr(logging, config.log_level, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    if level > logging.DEBUG:
        logging.getLogger("discord").setLevel(logging.ERROR)
        logging.getLogger("discord.voice_client").setLevel(logging.WARNING)
        logging.getLogger("discord.voice_state").setLevel(logging.WARNING)
        logging.getLogger("discord.player").setLevel(logging.WARNING)

    bot = LitBot(config)
    async with bot:
        await bot.start(config.discord_token)


def main() -> None:
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
