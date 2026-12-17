"""Persistent bonus settings and delivery history, separate from shop orders."""
import re
import sqlite3
from pathlib import Path

from config import DB_ENABLED
from bot.database import db

LOCAL_DB = Path("data/shop_bonus.sqlite3")

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS pick_shop_bonus (
        bot_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        file_id TEXT NOT NULL,
        file_name TEXT NOT NULL,
        invite_link TEXT NOT NULL,
        version BIGINT NOT NULL,
        PRIMARY KEY (bot_id, chat_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pick_shop_bonus_recipients (
        bot_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        user_id BIGINT NOT NULL,
        requested INTEGER NOT NULL DEFAULT 0,
        last_version BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (bot_id, chat_id, user_id)
    )
    """,
)


async def _query(sql, *args, fetch=False):
    if DB_ENABLED:
        # Use the shop's existing connection pool and PostgreSQL database.
        counter = iter(range(1, len(args) + 1))
        pg_sql = re.sub(r"\?", lambda _: f"${next(counter)}", sql)
        async with db._pool.acquire() as conn:
            if fetch:
                return await conn.fetchrow(pg_sql, *args)
            await conn.execute(pg_sql, *args)
        return None

    LOCAL_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(LOCAL_DB)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            cursor = conn.execute(sql, args)
            return cursor.fetchone() if fetch else None
    finally:
        conn.close()


async def init_bonus():
    for sql in SCHEMA:
        await _query(sql)


async def get_bonus(bot_id, chat_id):
    return await _query(
        "SELECT * FROM pick_shop_bonus WHERE bot_id=? AND chat_id=?",
        bot_id, chat_id, fetch=True,
    )


async def save_bonus(bot_id, chat_id, file_id, file_name, invite_link):
    await _query(
        """
        INSERT INTO pick_shop_bonus
            (bot_id, chat_id, file_id, file_name, invite_link, version)
        VALUES (?, ?, ?, ?, ?, 1)
        ON CONFLICT (bot_id, chat_id) DO UPDATE SET
            file_id=excluded.file_id,
            file_name=excluded.file_name,
            invite_link=excluded.invite_link,
            version=pick_shop_bonus.version + 1
        """,
        bot_id, chat_id, file_id, file_name, invite_link,
    )


async def replace_invite_link(bot_id, chat_id, invite_link):
    await _query(
        "UPDATE pick_shop_bonus SET invite_link=? WHERE bot_id=? AND chat_id=?",
        invite_link, bot_id, chat_id,
    )


async def get_recipient(bot_id, chat_id, user_id):
    return await _query(
        """SELECT * FROM pick_shop_bonus_recipients
           WHERE bot_id=? AND chat_id=? AND user_id=?""",
        bot_id, chat_id, user_id, fetch=True,
    )


async def request_bonus(bot_id, chat_id, user_id):
    await _query(
        """
        INSERT INTO pick_shop_bonus_recipients
            (bot_id, chat_id, user_id, requested)
        VALUES (?, ?, ?, 1)
        ON CONFLICT (bot_id, chat_id, user_id) DO UPDATE
            SET requested=1
        """,
        bot_id, chat_id, user_id,
    )


async def mark_delivered(bot_id, chat_id, user_id, version):
    await _query(
        """
        INSERT INTO pick_shop_bonus_recipients
            (bot_id, chat_id, user_id, last_version)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (bot_id, chat_id, user_id) DO UPDATE SET
            last_version=CASE
                WHEN excluded.last_version > pick_shop_bonus_recipients.last_version
                THEN excluded.last_version
                ELSE pick_shop_bonus_recipients.last_version
            END
        """,
        bot_id, chat_id, user_id, version,
    )
