"""Единый production-entrypoint API и Telegram-бота для Railway."""
import asyncio
import os

import uvicorn

from app.bot import run_polling
from app.config import settings
from app.main import app


async def serve() -> None:
    """Запускает два асинхронных сервиса в одном контейнере и завершает их согласованно."""
    try:
        port = int(os.environ.get("PORT", "8080"))
    except ValueError as error:
        raise RuntimeError("PORT должен быть целым числом") from error

    server = uvicorn.Server(uvicorn.Config(
        app, host="0.0.0.0", port=port, log_level=settings.log_level.lower(), workers=1,
    ))
    api_task = asyncio.create_task(server.serve(), name="api")
    bot_task = asyncio.create_task(run_polling(), name="telegram-bot")
    done, pending = await asyncio.wait({api_task, bot_task}, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    for task in done:
        task.result()


if __name__ == "__main__":
    asyncio.run(serve())
