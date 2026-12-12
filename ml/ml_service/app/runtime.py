"""Постоянный event loop для синхронных обработчиков FastAPI.

AsyncOpenAI привязывает HTTP-клиент к циклу, поэтому нельзя вызывать asyncio.run()
на каждый запрос — второй вызов упадёт с «Event loop is closed». Здесь один цикл
крутится в фоновом потоке, а запросы ждут результат через run_coroutine_threadsafe.
"""
from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future
from typing import Any, Coroutine


class _LoopThread:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._started = threading.Event()

    def _run(self) -> None:
        assert self._loop is not None
        asyncio.set_event_loop(self._loop)
        self._started.set()
        self._loop.run_forever()

    def start(self) -> None:
        # Поток запускается ровно один раз; если он умер — пересоздаём цикл и поток.
        # Без лока здесь гонка: несколько потоков-обработчиков одновременно видят
        # is_alive() == False и зовут .start() на одном и том же Thread. Первый стартует,
        # остальные получают «threads can only be started once», а двойной старт рвёт
        # threading._limbo (KeyError) и роняет фоновый цикл насовсем.
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._loop = asyncio.new_event_loop()
            self._started = threading.Event()
            self._thread = threading.Thread(target=self._run, name="ml-async-loop", daemon=True)
            self._thread.start()
            self._started.wait(timeout=5)

    def submit(self, coro: Coroutine[Any, Any, Any], timeout: float = 180.0) -> Any:
        self.start()
        assert self._loop is not None
        fut: Future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)


_loop = _LoopThread()


def run_async(coro: Coroutine[Any, Any, Any], timeout: float = 180.0) -> Any:
    return _loop.submit(coro, timeout=timeout)
