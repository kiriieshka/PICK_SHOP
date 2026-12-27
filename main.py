import asyncio
import logging
from aiogram import Bot, Dispatcher
from fastapi import FastAPI
import uvicorn

from config import BOT_TOKEN, BONUS_CHAT_ID
from bot.database.db import init_db, close_db
from bot.handlers import start, shop, order, admin, bonus, stats
from bot.database.bonus import init_bonus
from bot.database.stats import init_stats
from aiogram.fsm.storage.memory import SimpleEventIsolation
from bot.services.yookassa_service import validate_config

app = FastAPI(title="Basketball Shop Bot")

@app.get("/")
async def root():
    return {"ok": True}

@app.post("/yookassa/webhook")
async def yookassa_webhook(payload: dict):
    from bot.services.payment_service import process_yookassa_event
    await process_yookassa_event(payload)
    return {"ok": True}

async def run_http():
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=8000))
    await server.serve()

async def run_bot():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is not set")
    validate_config()
    await init_db()
    if BONUS_CHAT_ID:
        try:
            await init_bonus()
        except Exception:
            # Keep the existing shop available if bonus table creation fails.
            logging.getLogger(__name__).exception("Bonus storage initialization failed")
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher(events_isolation=SimpleEventIsolation())
    try:
        await init_stats()
    except Exception:
        logging.exception("Statistics initialization failed")
    else:
        dp.message.outer_middleware(stats.track)
        dp.callback_query.outer_middleware(stats.track)
    dp.include_routers(stats.router, bonus.router, start.router, shop.router, admin.router, order.router)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        await close_db()

async def main():
    await asyncio.gather(run_bot(), run_http())

if __name__ == "__main__":
    asyncio.run(main())
