"""One row per active user/day, one first attributed join per user/channel."""
import logging
from datetime import datetime, timedelta, timezone

from bot.database.bonus import _query

MSK = timezone(timedelta(hours=3))
log = logging.getLogger(__name__)


def today(at=None):
    return int((at or datetime.now(MSK)).astimezone(MSK).strftime("%Y%m%d"))


async def init_stats():
    for sql in (
        """CREATE TABLE IF NOT EXISTS pick_activity (
            bot_id BIGINT, day INTEGER, uid BIGINT,
            visited INTEGER DEFAULT 0, delivered INTEGER DEFAULT 0,
            PRIMARY KEY(bot_id, day, uid))""",
        """CREATE TABLE IF NOT EXISTS pick_joins (
            bot_id BIGINT, channel BIGINT, uid BIGINT, day INTEGER,
            PRIMARY KEY(bot_id, channel, uid))""",
        """CREATE INDEX IF NOT EXISTS pick_join_dates ON pick_joins(bot_id, day)""",
        """CREATE TABLE IF NOT EXISTS pick_links (
            bot_id BIGINT, channel BIGINT, url TEXT NOT NULL,
            PRIMARY KEY(bot_id, channel))""",
    ):
        await _query(sql)


async def activity(bot_id, uid, *, delivered=False, at=None):
    field = "delivered" if delivered else "visited"
    try:
        await _query(f"""INSERT INTO pick_activity(bot_id,day,uid,{field})
            VALUES(?,?,?,1) ON CONFLICT(bot_id,day,uid)
            DO UPDATE SET {field}=1 WHERE pick_activity.{field}=0""",
            bot_id, today(at), uid)
    except Exception:
        log.exception("Could not save %s", field)


async def membership(bot_id, channel, uid, tracked, at=None):
    # A leave proves prior membership. Reserve the key to exclude later re-joins.
    try:
        await _query("""INSERT INTO pick_joins(bot_id,channel,uid,day)
            VALUES(?,?,?,?) ON CONFLICT(bot_id,channel,uid) DO NOTHING""",
            bot_id, channel, uid, today(at) if tracked else 0)
    except Exception:
        log.exception("Could not save membership")


async def link(bot_id, channel):
    row = await _query("SELECT url FROM pick_links WHERE bot_id=? AND channel=?",
                       bot_id, channel, fetch=True)
    return row["url"] if row else None


async def save_link(bot_id, channel, url):
    await _query("""INSERT INTO pick_links VALUES(?,?,?)
        ON CONFLICT(bot_id,channel) DO UPDATE SET url=excluded.url""",
        bot_id, channel, url)


async def report(bot_id, period, channels, at=None):
    end = today(at)
    start = {"day": end, "month": end // 100 * 100 + 1,
             "year": end // 10000 * 10000 + 101}[period]
    counts = await _query("""SELECT
        COUNT(CASE WHEN v=1 THEN 1 END) AS visitors,
        COUNT(CASE WHEN d=1 THEN 1 END) AS recipients,
        COUNT(CASE WHEN v=1 AND d=1 THEN 1 END) AS both
        FROM (SELECT uid, MAX(visited) AS v, MAX(delivered) AS d
              FROM pick_activity WHERE bot_id=? AND day BETWEEN ? AND ?
              GROUP BY uid) AS people""", bot_id, start, end, fetch=True)
    columns = ["COUNT(DISTINCT uid) AS total"]
    columns.extend(f"COUNT(CASE WHEN channel=? THEN 1 END) AS c{i}"
                   for i in range(len(channels)))
    joins = await _query(f"""SELECT {', '.join(columns)} FROM pick_joins
        WHERE bot_id=? AND day BETWEEN ? AND ?""",
        *channels, bot_id, start, end, fetch=True)
    return dict(counts), dict(joins)
