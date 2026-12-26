"""Запуск бота (polling): python bot.py

Основной бот + (если задан токен) админ-бот владельца в одном процессе.
"""

import asyncio
import logging

import analytics
import claims
import config
from core import dp, make_bot

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")


def _log_background_exit(task: asyncio.Task) -> None:
    """Фоновые задачи не роняют основной бот, но их ошибки видны сразу."""
    if task.cancelled():
        return
    try:
        task.result()
    except Exception:
        log.exception("Фоновая задача %s завершилась с ошибкой", task.get_name())
    else:
        log.warning("Фоновая задача %s завершилась досрочно", task.get_name())


async def main() -> None:
    bot = make_bot()
    claims.main_bot = bot  # админ-бот шлёт через него отбивки менеджерам по рекламациям
    await bot.delete_webhook(drop_pending_updates=False)
    tasks = [asyncio.create_task(dp.start_polling(bot), name="main-bot")]
    from utils import pricelist

    tasks.append(asyncio.create_task(pricelist.warm_loop(), name="price-warm"))  # прайс заранее в памяти

    admin_bot = None
    admin_poll_task = None
    admin_start_failed = False
    if config.ADMIN_BOT_TOKEN:
        from admin_bot import admin_dp, digest_loop, make_admin_bot, sync_loop

        try:
            admin_bot = make_admin_bot()
            analytics.configure(admin_bot)
            await admin_bot.delete_webhook(drop_pending_updates=False)
            loaded = await analytics.load()
            log.info("Админ-бот включён, событий в журнале: %s", loaded)
            admin_poll_task = asyncio.create_task(admin_dp.start_polling(admin_bot, handle_signals=False), name="admin-bot")
            tasks.append(admin_poll_task)
            tasks.append(asyncio.create_task(digest_loop(admin_bot), name="digest-loop"))
            tasks.append(asyncio.create_task(sync_loop(), name="web-sync"))  # сайту — список рекламационистов
        except Exception:  # noqa: BLE001 — сбой админ-бота не должен ронять основной
            admin_start_failed = True
            log.exception("Админ-бот не запустился, продолжаю без него")
            analytics.configure(None)

    for task in tasks[1:]:
        task.add_done_callback(_log_background_exit)

    try:
        # основной бот сам обрабатывает SIGINT/SIGTERM. await пробрасывает аварийное
        # завершение polling, в отличие от asyncio.wait, который только ждёт задачу.
        await tasks[0]
        # Админ-бот опционален: основной продолжает работу, но при плановом
        # завершении отмечаем такой неполный запуск как ошибку.
        if admin_start_failed or (admin_poll_task is not None and admin_poll_task.done()):
            raise RuntimeError("Админ-бот не работал до конца запуска")
    finally:
        try:
            if analytics.enabled():
                await analytics.persist()  # успеть сохранить журнал перед остановкой
        finally:
            for task in tasks[1:]:
                task.cancel()
            await asyncio.gather(*tasks[1:], return_exceptions=True)
            if admin_bot is not None:
                await admin_bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
