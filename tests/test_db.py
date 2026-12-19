import time
import pytest

from database.db import Database


@pytest.fixture
async def db():
    database = Database(":memory:")
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


async def test_settings_and_afk(db: Database):
    s = await db.get_settings(123)
    assert s["ephemeral_default"] is False
    assert s["afk_message"] is None

    updated = await db.upsert_settings(123, ephemeral_default=True, ai_system_prompt="Be brief.")
    assert updated["ephemeral_default"] is True
    assert updated["ai_system_prompt"] == "Be brief."

    ts = await db.set_afk(123, "Sleeping")
    assert ts is not None
    assert (await db.get_settings(123))["afk_message"] == "Sleeping"

    await db.set_afk(123, None)
    assert (await db.get_settings(123))["afk_message"] is None


async def test_tags_notes_emotes_reminders(db: Database):
    await db.save_tag(1, "Docs", "https://example.com")
    assert await db.get_tag(1, "docs") == "https://example.com"
    assert await db.list_tags(1) == ["docs"]
    assert await db.delete_tag(1, "docs") is True
    assert await db.get_tag(1, "docs") is None

    nid = await db.add_note(1, "Todo", "Ship bot")
    assert (await db.get_note(1, nid))["content"] == "Ship bot"
    assert len(await db.list_notes(1)) == 1
    assert await db.delete_note(1, nid) is True

    await db.save_emote(1, "wave", "https://example.com/wave.gif", "emoji")
    assert (await db.get_emote(1, "wave"))["url"] == "https://example.com/wave.gif"
    assert len(await db.list_emotes(1)) == 1
    assert await db.delete_emote(1, "wave") is True

    now = int(time.time())
    rid = await db.add_reminder(1, "Check deploy", now - 5)
    due = await db.get_due_reminders(now)
    assert len(due) == 1 and due[0]["id"] == rid
    await db.mark_reminder_delivered(rid)
    assert await db.get_due_reminders(now) == []


async def test_ai_history_trimming(db: Database):
    msgs = [{"role": "user", "content": f"m{i}"} for i in range(20)]
    await db.save_ai_history(42, msgs, max_turns=6)
    loaded = await db.get_ai_history(42)
    assert len(loaded) == 6
    assert loaded[0]["content"] == "m14"
    await db.clear_ai_history(42)
    assert await db.get_ai_history(42) == []
