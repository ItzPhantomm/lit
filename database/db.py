from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER PRIMARY KEY,
    ephemeral_default INTEGER NOT NULL DEFAULT 0,
    ai_system_prompt TEXT,
    afk_message TEXT,
    afk_since INTEGER
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    remind_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders (delivered, remind_at);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE (user_id, name)
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_user ON notes (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS saved_emotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'emoji',
    UNIQUE (user_id, name)
);

CREATE TABLE IF NOT EXISTS ai_conversations (
    user_id INTEGER PRIMARY KEY,
    messages_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS user_tokens (
    user_id INTEGER PRIMARY KEY,
    token_enc TEXT NOT NULL,
    masked TEXT NOT NULL,
    account_tag TEXT,
    account_id TEXT,
    added_at INTEGER NOT NULL,
    last_verified INTEGER
);

CREATE TABLE IF NOT EXISTS welcomed_users (
    user_id INTEGER PRIMARY KEY,
    welcomed_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    details TEXT NOT NULL,
    allow_dm INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewer_note TEXT,
    message_id INTEGER,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS eco_wallets (
    user_id INTEGER PRIMARY KEY,
    balance INTEGER NOT NULL DEFAULT 250,
    bank INTEGER NOT NULL DEFAULT 0,
    last_daily INTEGER NOT NULL DEFAULT 0,
    last_work INTEGER NOT NULL DEFAULT 0,
    streak INTEGER NOT NULL DEFAULT 0,
    badge TEXT
);

CREATE TABLE IF NOT EXISTS eco_inventory (
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    bought_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, item_id)
);

CREATE TABLE IF NOT EXISTS lastfm_links (
    user_id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    linked_at INTEGER NOT NULL
);
"""


class Database:
    """Async SQLite repository for per-user state."""

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    # --- Settings & AFK ---

    async def get_settings(self, user_id: int) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT * FROM user_settings WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return {
                "user_id": user_id,
                "ephemeral_default": False,
                "ai_system_prompt": None,
                "afk_message": None,
                "afk_since": None,
            }
        return {
            "user_id": row["user_id"],
            "ephemeral_default": bool(row["ephemeral_default"]),
            "ai_system_prompt": row["ai_system_prompt"],
            "afk_message": row["afk_message"],
            "afk_since": row["afk_since"],
        }

    async def upsert_settings(
        self,
        user_id: int,
        *,
        ephemeral_default: bool | None = None,
        ai_system_prompt: str | None = ...,  # type: ignore[assignment]
    ) -> dict[str, Any]:
        current = await self.get_settings(user_id)
        eph = current["ephemeral_default"] if ephemeral_default is None else ephemeral_default
        prompt = current["ai_system_prompt"] if ai_system_prompt is ... else ai_system_prompt
        await self.conn.execute(
            """
            INSERT INTO user_settings (user_id, ephemeral_default, ai_system_prompt)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                ephemeral_default = excluded.ephemeral_default,
                ai_system_prompt = excluded.ai_system_prompt
            """,
            (user_id, int(eph), prompt),
        )
        await self.conn.commit()
        return await self.get_settings(user_id)

    async def set_afk(self, user_id: int, message: str | None) -> int | None:
        now = int(time.time()) if message is not None else None
        await self.conn.execute(
            """
            INSERT INTO user_settings (user_id, afk_message, afk_since)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                afk_message = excluded.afk_message,
                afk_since = excluded.afk_since
            """,
            (user_id, message, now),
        )
        await self.conn.commit()
        return now

    # --- Reminders ---

    async def add_reminder(self, user_id: int, message: str, remind_at: int) -> int:
        now = int(time.time())
        cur = await self.conn.execute(
            "INSERT INTO reminders (user_id, message, remind_at, created_at) VALUES (?, ?, ?, ?)",
            (user_id, message, remind_at, now),
        )
        await self.conn.commit()
        return int(cur.lastrowid or 0)

    async def get_due_reminders(self, now: int | None = None) -> list[aiosqlite.Row]:
        ts = now if now is not None else int(time.time())
        async with self.conn.execute(
            "SELECT * FROM reminders WHERE delivered = 0 AND remind_at <= ? ORDER BY remind_at ASC",
            (ts,),
        ) as cur:
            return list(await cur.fetchall())

    async def mark_reminder_delivered(self, reminder_id: int) -> None:
        await self.conn.execute("UPDATE reminders SET delivered = 1 WHERE id = ?", (reminder_id,))
        await self.conn.commit()

    # --- Tags ---

    async def save_tag(self, user_id: int, name: str, content: str) -> None:
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO tags (user_id, name, content, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, name) DO UPDATE SET
                content = excluded.content,
                created_at = excluded.created_at
            """,
            (user_id, name.lower(), content, now),
        )
        await self.conn.commit()

    async def get_tag(self, user_id: int, name: str) -> str | None:
        async with self.conn.execute(
            "SELECT content FROM tags WHERE user_id = ? AND name = ?",
            (user_id, name.lower()),
        ) as cur:
            row = await cur.fetchone()
        return row["content"] if row else None

    async def list_tags(self, user_id: int) -> list[str]:
        async with self.conn.execute(
            "SELECT name FROM tags WHERE user_id = ? ORDER BY name ASC", (user_id,)
        ) as cur:
            return [r["name"] for r in await cur.fetchall()]

    async def delete_tag(self, user_id: int, name: str) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM tags WHERE user_id = ? AND name = ?", (user_id, name.lower())
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # --- Notes ---

    async def add_note(self, user_id: int, title: str, content: str) -> int:
        now = int(time.time())
        cur = await self.conn.execute(
            "INSERT INTO notes (user_id, title, content, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, title, content, now, now),
        )
        await self.conn.commit()
        return int(cur.lastrowid or 0)

    async def list_notes(self, user_id: int) -> list[aiosqlite.Row]:
        async with self.conn.execute(
            "SELECT id, title, updated_at FROM notes WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ) as cur:
            return list(await cur.fetchall())

    async def get_note(self, user_id: int, note_id: int) -> aiosqlite.Row | None:
        async with self.conn.execute(
            "SELECT * FROM notes WHERE user_id = ? AND id = ?", (user_id, note_id)
        ) as cur:
            return await cur.fetchone()

    async def delete_note(self, user_id: int, note_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM notes WHERE user_id = ? AND id = ?", (user_id, note_id)
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # --- Emotes ---

    async def save_emote(self, user_id: int, name: str, url: str, kind: str = "emoji") -> None:
        await self.conn.execute(
            """
            INSERT INTO saved_emotes (user_id, name, url, kind)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, name) DO UPDATE SET
                url = excluded.url,
                kind = excluded.kind
            """,
            (user_id, name.lower(), url, kind),
        )
        await self.conn.commit()

    async def get_emote(self, user_id: int, name: str) -> aiosqlite.Row | None:
        async with self.conn.execute(
            "SELECT * FROM saved_emotes WHERE user_id = ? AND name = ?",
            (user_id, name.lower()),
        ) as cur:
            return await cur.fetchone()

    async def list_emotes(self, user_id: int) -> list[aiosqlite.Row]:
        async with self.conn.execute(
            "SELECT name, url, kind FROM saved_emotes WHERE user_id = ? ORDER BY name ASC",
            (user_id,),
        ) as cur:
            return list(await cur.fetchall())

    async def delete_emote(self, user_id: int, name: str) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM saved_emotes WHERE user_id = ? AND name = ?",
            (user_id, name.lower()),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # --- AI Conversation History ---

    async def get_ai_history(self, user_id: int) -> list[dict[str, str]]:
        async with self.conn.execute(
            "SELECT messages_json FROM ai_conversations WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return []
        return list(json.loads(row["messages_json"]))

    async def save_ai_history(
        self, user_id: int, messages: list[dict[str, str]], max_turns: int = 12
    ) -> None:
        trimmed = messages[-max_turns:]
        await self.conn.execute(
            """
            INSERT INTO ai_conversations (user_id, messages_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                messages_json = excluded.messages_json,
                updated_at = excluded.updated_at
            """,
            (user_id, json.dumps(trimmed), int(time.time())),
        )
        await self.conn.commit()

    async def clear_ai_history(self, user_id: int) -> None:
        await self.conn.execute("DELETE FROM ai_conversations WHERE user_id = ?", (user_id,))
        await self.conn.commit()

    # --- Optional User Tokens (encrypted at rest) ---

    async def save_user_token(
        self,
        user_id: int,
        token_enc: str,
        masked: str,
        account_tag: str | None = None,
        account_id: str | None = None,
        last_verified: int | None = None,
    ) -> None:
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO user_tokens (user_id, token_enc, masked, account_tag, account_id, added_at, last_verified)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                token_enc = excluded.token_enc,
                masked = excluded.masked,
                account_tag = excluded.account_tag,
                account_id = excluded.account_id,
                added_at = excluded.added_at,
                last_verified = excluded.last_verified
            """,
            (user_id, token_enc, masked, account_tag, account_id, now, last_verified),
        )
        await self.conn.commit()

    async def get_user_token(self, user_id: int) -> aiosqlite.Row | None:
        async with self.conn.execute(
            "SELECT * FROM user_tokens WHERE user_id = ?", (user_id,)
        ) as cur:
            return await cur.fetchone()

    async def delete_user_token(self, user_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM user_tokens WHERE user_id = ?", (user_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    # --- Welcome DM Tracking ---

    async def has_welcomed(self, user_id: int) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM welcomed_users WHERE user_id = ?", (user_id,)
        ) as cur:
            return (await cur.fetchone()) is not None

    async def mark_welcomed(self, user_id: int) -> None:
        await self.conn.execute(
            "INSERT OR IGNORE INTO welcomed_users (user_id, welcomed_at) VALUES (?, ?)",
            (user_id, int(time.time())),
        )
        await self.conn.commit()

    async def unmark_welcomed(self, user_id: int) -> None:
        await self.conn.execute("DELETE FROM welcomed_users WHERE user_id = ?", (user_id,))
        await self.conn.commit()

    # --- Feedback & Suggestions ---

    async def add_feedback(
        self, user_id: int, kind: str, title: str, details: str, allow_dm: bool = True
    ) -> int:
        cur = await self.conn.execute(
            """
            INSERT INTO feedback_items (user_id, kind, title, details, allow_dm, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
            """,
            (user_id, kind, title, details, int(allow_dm), int(time.time())),
        )
        await self.conn.commit()
        return int(cur.lastrowid or 0)

    async def set_feedback_status(
        self, item_id: int, status: str, note: str | None = None
    ) -> None:
        await self.conn.execute(
            "UPDATE feedback_items SET status = ?, reviewer_note = ? WHERE id = ?",
            (status, note, item_id),
        )
        await self.conn.commit()

    # --- Economy ---

    async def ensure_wallet(self, user_id: int) -> aiosqlite.Row:
        await self.conn.execute(
            "INSERT OR IGNORE INTO eco_wallets (user_id, balance) VALUES (?, 250)",
            (user_id,),
        )
        await self.conn.commit()
        async with self.conn.execute(
            "SELECT * FROM eco_wallets WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        assert row is not None
        return row

    async def add_balance(self, user_id: int, delta: int) -> int:
        await self.ensure_wallet(user_id)
        await self.conn.execute(
            "UPDATE eco_wallets SET balance = MAX(0, balance + ?) WHERE user_id = ?",
            (delta, user_id),
        )
        await self.conn.commit()
        row = await self.ensure_wallet(user_id)
        return int(row["balance"])

    async def transfer_balance(self, sender_id: int, target_id: int, amount: int) -> bool:
        if amount <= 0:
            return False
        s_row = await self.ensure_wallet(sender_id)
        if int(s_row["balance"]) < amount:
            return False
        await self.ensure_wallet(target_id)
        await self.conn.execute(
            "UPDATE eco_wallets SET balance = balance - ? WHERE user_id = ?",
            (amount, sender_id),
        )
        await self.conn.execute(
            "UPDATE eco_wallets SET balance = balance + ? WHERE user_id = ?",
            (amount, target_id),
        )
        await self.conn.commit()
        return True

    async def set_wallet_claim(
        self, user_id: int, field: str, timestamp: int, delta: int, streak: int | None = None
    ) -> int:
        if field not in ("last_daily", "last_work"):
            raise ValueError("Invalid claim field")
        await self.ensure_wallet(user_id)
        if streak is not None:
            await self.conn.execute(
                f"UPDATE eco_wallets SET balance = balance + ?, {field} = ?, streak = ? WHERE user_id = ?",
                (delta, timestamp, streak, user_id),
            )
        else:
            await self.conn.execute(
                f"UPDATE eco_wallets SET balance = balance + ?, {field} = ? WHERE user_id = ?",
                (delta, timestamp, user_id),
            )
        await self.conn.commit()
        row = await self.ensure_wallet(user_id)
        return int(row["balance"])

    async def top_wallets(self, limit: int = 10) -> list[aiosqlite.Row]:
        async with self.conn.execute(
            "SELECT user_id, balance, bank, badge FROM eco_wallets ORDER BY (balance + bank) DESC LIMIT ?",
            (limit,),
        ) as cur:
            return list(await cur.fetchall())

    async def buy_item(self, user_id: int, item_id: str, price: int, equip_badge: str | None = None) -> bool:
        row = await self.ensure_wallet(user_id)
        if int(row["balance"]) < price:
            return False
        async with self.conn.execute(
            "SELECT 1 FROM eco_inventory WHERE user_id = ? AND item_id = ?",
            (user_id, item_id),
        ) as cur:
            if await cur.fetchone():
                return False
        await self.conn.execute(
            "INSERT INTO eco_inventory (user_id, item_id, bought_at) VALUES (?, ?, ?)",
            (user_id, item_id, int(time.time())),
        )
        if equip_badge:
            await self.conn.execute(
                "UPDATE eco_wallets SET balance = balance - ?, badge = ? WHERE user_id = ?",
                (price, equip_badge, user_id),
            )
        else:
            await self.conn.execute(
                "UPDATE eco_wallets SET balance = balance - ? WHERE user_id = ?",
                (price, user_id),
            )
        await self.conn.commit()
        return True

    async def list_inventory(self, user_id: int) -> list[str]:
        async with self.conn.execute(
            "SELECT item_id FROM eco_inventory WHERE user_id = ? ORDER BY bought_at ASC",
            (user_id,),
        ) as cur:
            return [str(r["item_id"]) for r in await cur.fetchall()]

    async def set_badge(self, user_id: int, badge: str | None) -> None:
        await self.ensure_wallet(user_id)
        await self.conn.execute(
            "UPDATE eco_wallets SET badge = ? WHERE user_id = ?",
            (badge, user_id),
        )
        await self.conn.commit()

    # --- Last.fm ---

    async def set_lastfm(self, user_id: int, username: str) -> None:
        await self.conn.execute(
            """
            INSERT INTO lastfm_links (user_id, username, linked_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                linked_at = excluded.linked_at
            """,
            (user_id, username.strip(), int(time.time())),
        )
        await self.conn.commit()

    async def get_lastfm(self, user_id: int) -> str | None:
        async with self.conn.execute(
            "SELECT username FROM lastfm_links WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        return str(row["username"]) if row else None

    async def delete_lastfm(self, user_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM lastfm_links WHERE user_id = ?", (user_id,))
        await self.conn.commit()
        return cur.rowcount > 0
