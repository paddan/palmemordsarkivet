"""Ett AI-svar som skrivs i en egen tråd och överlever att sidan slutar köras.

Streamlit avbryter sidkörningen vid sidbyte och varje klick. Kördes anropet i
sidan försvann svaret. Här äger tråden anropet, och sidan läser bara av läget.
Arbetet får objektet som platshållare och statusruta (samma metoder som
Streamlits) och rör aldrig ``st.*`` eller ``session_state`` — sidan bokför
``usage`` och ritar resultatet när svaret är klart.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

_CURRENT: ContextVar[LiveAnswer | None] = ContextVar("live_answer", default=None)


def current() -> LiveAnswer | None:
    """Svaret som anroparen arbetar åt, eller ``None`` utanför ett bakgrundssvar."""
    return _CURRENT.get()


class LiveAnswer:
    """Läget för ett pågående eller färdigt svar."""

    def __init__(self) -> None:
        self.text = ""
        self.steps: list[str] = []
        self.label: str | None = None
        self.state = "running"
        # (cfg, usage, kostnad) per avslutat LLM-anrop, i ordning
        self.usage: list[tuple[dict, dict | None, float | None]] = []
        self.cancelled = False
        self._result: Any = None
        self._error: Exception | None = None
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[Any] | None = None

    @classmethod
    def start(cls, work: Callable[[LiveAnswer], Awaitable[Any]]) -> LiveAnswer:
        """Kör ``work(live)`` i en egen tråd och returnera direkt."""
        live = cls()
        threading.Thread(target=live._run, args=(work,), name="live-answer", daemon=True).start()
        return live

    def _run(self, work: Callable[[LiveAnswer], Awaitable[Any]]) -> None:
        async def main() -> Any:
            _CURRENT.set(self)
            with self._lock:
                self._loop = asyncio.get_running_loop()
                self._task = asyncio.current_task()
                if self.cancelled:
                    return None
            return await work(self)

        try:
            self._result = asyncio.run(main())
        except asyncio.CancelledError:
            self.cancelled = True
        except Exception as exc:  # noqa: BLE001 — lämnas till sidan via result()
            self._error = exc
        finally:
            with self._lock:
                self._loop = self._task = None
            self._done.set()

    # --- platshållare och statusruta -------------------------------------------
    def markdown(self, text: str, **_: Any) -> None:
        self.text = text

    def write(self, step: str) -> None:
        self.steps.append(step)

    def update(self, *, label: str | None = None, state: str | None = None, **_: Any) -> None:
        self.label = label or self.label
        self.state = state or self.state

    # --- sidans del -------------------------------------------------------------
    def wait(self, timeout: float | None = None) -> bool:
        """Sant när arbetet är slut; väntar högst ``timeout`` sekunder."""
        return self._done.wait(timeout)

    def result(self) -> Any:
        """Arbetets returvärde; kastar dess fel. Anropas när ``wait`` är sant."""
        if self._error is not None:
            raise self._error
        return self._result

    def cancel(self) -> None:
        """Avbryt anropet, även mitt i en väntan på modellen."""
        with self._lock:
            self.cancelled = True
            if self._loop is not None and self._task is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)
