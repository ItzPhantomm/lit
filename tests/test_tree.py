from pathlib import Path

from config.settings import Config
from core.bot import HANDLERS, LitBot


async def test_command_tree_user_install_compliance():
    cfg = Config(
        discord_token="dummy",
        ai_base_url="https://api.openai.com/v1",
        ai_api_key="",
        ai_chat_model="gpt-4o-mini",
        ai_image_model="dall-e-3",
        db_path=Path(":memory:"),
        log_level="INFO",
    )
    bot = LitBot(cfg)
    await bot.db.connect()
    await bot.web.start()
    try:
        for ext in HANDLERS:
            await bot.load_extension(ext)

        cmds = bot.tree.get_commands()
        # Discord global limit: <= 100 slash commands, <= 5 user, <= 5 message context menus
        assert len(cmds) <= 100
        assert len(cmds) >= 34  # 16 groups + 8 standalone + 10 context menus = 34

        for cmd in cmds:
            payload = cmd.to_dict(bot.tree)
            # 0 = GUILD_INSTALL, 1 = USER_INSTALL
            assert set(payload.get("integration_types", [])) == {0, 1}
            # 0 = GUILD, 1 = BOT_DM, 2 = PRIVATE_CHANNEL
            assert set(payload.get("contexts", [])) == {0, 1, 2}
    finally:
        await bot.close()
