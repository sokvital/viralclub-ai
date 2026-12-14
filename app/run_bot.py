"""Точка входа polling-бота для Docker и локального запуска."""
import asyncio

from app.bot import run_polling

asyncio.run(run_polling())
