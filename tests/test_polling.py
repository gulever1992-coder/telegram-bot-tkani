"""Проверка жизненного цикла polling без подключения к Telegram."""
import asyncio
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


BOT_SOURCE = (Path(__file__).resolve().parents[1] / "bot.py").read_text(encoding="utf-8")


class PollingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.admin_started = asyncio.Event()
        self.main_finished = False
        self.main_bot = types.SimpleNamespace(delete_webhook=AsyncMock())
        self.admin_bot = types.SimpleNamespace(
            delete_webhook=AsyncMock(), session=types.SimpleNamespace(close=AsyncMock())
        )
        self.analytics = types.SimpleNamespace(
            configure=MagicMock(), enabled=MagicMock(return_value=True),
            load=AsyncMock(return_value=0), persist=AsyncMock(),
        )
        self.analytics.configure.side_effect = lambda bot: setattr(
            self.analytics.enabled, "return_value", bot is not None
        )
        self.config = types.SimpleNamespace(ADMIN_BOT_TOKEN="fake-token")
        self.claims = types.SimpleNamespace()
        self.main_poll = AsyncMock(side_effect=self._main_poll)
        self.admin_poll = AsyncMock(side_effect=self._admin_poll)
        self.background_cancelled = []

        async def background(*args):
            try:
                await asyncio.Future()
            finally:
                self.background_cancelled.append(True)

        self.modules = {
            "analytics": self.analytics,
            "claims": self.claims,
            "config": self.config,
            "core": types.SimpleNamespace(dp=types.SimpleNamespace(start_polling=self.main_poll),
                                          make_bot=lambda: self.main_bot),
            "utils": types.SimpleNamespace(pricelist=types.SimpleNamespace(warm_loop=background)),
            "admin_bot": types.SimpleNamespace(admin_dp=types.SimpleNamespace(start_polling=self.admin_poll),
                                               make_admin_bot=lambda: self.admin_bot,
                                               digest_loop=background, sync_loop=background),
        }

    async def _main_poll(self, *args, **kwargs):
        await self.admin_started.wait()
        await asyncio.sleep(0)
        self.main_finished = True

    async def _admin_poll(self, *args, **kwargs):
        self.admin_started.set()
        await asyncio.Future()

    async def run_bot(self):
        # Исполняем именно production-функцию main, подменяя только внешние зависимости.
        with patch.dict(sys.modules, self.modules):
            namespace = {"__name__": "test_bot"}
            exec(compile(BOT_SOURCE, "bot.py", "exec"), namespace)
            await asyncio.wait_for(namespace["main"](), timeout=2)

    async def test_clean_shutdown_keeps_both_telegram_queues(self):
        await self.run_bot()
        self.main_bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False)
        self.admin_bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False)
        self.admin_poll.assert_awaited_once_with(self.admin_bot, handle_signals=False)
        self.analytics.persist.assert_awaited_once()
        self.admin_bot.session.close.assert_awaited_once()
        self.assertTrue(self.main_finished)
        self.assertEqual(len(self.background_cancelled), 3)

    async def test_main_polling_error_propagates_after_cleanup(self):
        self.main_poll.side_effect = RuntimeError("synthetic polling failure")
        with self.assertRaisesRegex(RuntimeError, "synthetic polling failure"):
            await self.run_bot()
        self.analytics.persist.assert_awaited_once()
        self.admin_bot.session.close.assert_awaited_once()

    async def test_admin_polling_failure_is_visible_but_main_finishes(self):
        async def fail_admin(*args, **kwargs):
            self.admin_started.set()
            raise ValueError("synthetic admin failure")

        self.admin_poll.side_effect = fail_admin
        with self.assertLogs("bot", level="ERROR") as captured:
            with self.assertRaisesRegex(RuntimeError, "Админ-бот"):
                await self.run_bot()
        self.assertTrue(self.main_finished)
        self.assertIn("synthetic admin failure", "\n".join(captured.output))
        self.admin_bot.session.close.assert_awaited_once()

    async def test_admin_startup_failure_does_not_interrupt_main(self):
        self.admin_bot.delete_webhook.side_effect = RuntimeError("synthetic startup failure")
        self.admin_started.set()
        with self.assertLogs("bot", level="ERROR") as captured:
            with self.assertRaisesRegex(RuntimeError, "Админ-бот"):
                await self.run_bot()
        self.assertTrue(self.main_finished)
        self.assertIn("synthetic startup failure", "\n".join(captured.output))
        self.analytics.persist.assert_not_awaited()
        self.admin_bot.session.close.assert_awaited_once()

    async def test_main_without_optional_admin_finishes_normally(self):
        self.config.ADMIN_BOT_TOKEN = ""
        self.analytics.enabled.return_value = False
        self.admin_started.set()
        await self.run_bot()
        self.admin_poll.assert_not_awaited()
        self.admin_bot.delete_webhook.assert_not_awaited()
        self.assertTrue(self.main_finished)


if __name__ == "__main__":
    unittest.main()
