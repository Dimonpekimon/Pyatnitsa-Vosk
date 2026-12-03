# -*- coding: utf-8 -*-
"""Сессия ассистента: единственный владелец ядра и голосового конвейера.

Окно не имеет права трогать конвейер напрямую — иначе два обработчика (HTTP и
микрофон) начнут менять состояние друг друга. Поэтому всё общение идёт через
этот класс, и у каждой операции ровно один владелец:

* микрофон и распознавание живут в потоке ``ui-audio`` (``pipeline.run``);
* текст из окна обрабатывает один рабочий поток с очередью на 4 реплики —
  быстрый ответ HTTP не должен ждать, пока ассистент проговорит фразу;
* «стоп», «сброс» и «без звука» — короткие команды, они не встают в очередь.

Очередь, а не «поток на запрос»: два одновременных ответа — это два голоса
из колонок и каша в истории. Переполнение очереди честно отдаётся окну как
«занята» (HTTP 429), а не копится в памяти.
"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable

from utils import log
from voice.settings import VoiceSettings

#: Сколько реплик из окна может ждать обработки; сверх — «занята».
QUEUE_MAX = 4
#: Сколько ждём рабочий поток при остановке.
STOP_TIMEOUT = 2.0
#: Канал ядра для фраз из окна: от него зависит форма ответа (текст, не картинка).
CHANNEL_API = "api"


class NullCore:
    """Ядро-заглушка (Null Object): окно работает, ответов нет.

    Нужна, когда ядро 3.7 не поднялось (нет зависимости, битые настройки).
    Без неё интерфейс падал бы на первом же вопросе, хотя виноват не он:
    человек видел бы пустое окно вместо «ядро не на связи».
    """

    def process(self, raw: str, channel: str = CHANNEL_API) -> str:
        """Отвечает честно: ядра нет."""
        return "Ядро не на связи, сэр."

    def reset_dialog(self) -> None:
        """Сбрасывать нечего."""

    def status(self) -> str:
        """Статус для окна."""
        return "Ядро не на связи"

    def shutdown(self) -> None:
        """Останавливать нечего."""


class AssistantSession:
    """Собирает ядро и конвейер, публикует их события и принимает команды окна."""

    def __init__(self, settings: VoiceSettings, bus, *,
                 build_pipeline: Callable[..., Any] | None = None,
                 core_factory: Callable[[], Any] | None = None,
                 voice: bool = True) -> None:
        self._settings = settings
        self._bus = bus
        self._voice = voice
        self._build_pipeline = build_pipeline
        self._core_factory = core_factory
        self._core: Any = None
        self._pipeline: Any = None
        self._audio: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._jobs: "queue.Queue[str | None]" = queue.Queue(maxsize=QUEUE_MAX)
        self._stopping = threading.Event()
        #: Остановка уже выполнена: повторный вызов не должен второй раз гасить
        #: конвейер (его ``stop`` глушит звук и пишет в лог).
        self._stopped = threading.Event()
        #: Ядро умеет выключиться насовсем — предупреждаем об этом один раз.
        self._core_stopped = False
        self._started = False

    # ---------------- жизненный цикл ----------------
    def start(self) -> None:
        """Поднимает ядро, конвейер, рабочий поток окна и поток микрофона."""
        if self._started:
            return
        self._stopped.clear()
        self._core = self._make_core()
        self._pipeline = self._make_pipeline()

        self._worker = threading.Thread(target=self._work, name="ui-turns", daemon=True)
        self._worker.start()

        if self._voice:
            self._audio = threading.Thread(target=self._listen, name="ui-audio",
                                           daemon=True)
            self._audio.start()
        else:
            log("Окно запущено без микрофона: только текст.", "warn")
            self._bus.publish("system", {"text": "Микрофон выключен: окно работает текстом."})

        self._started = True
        self._bus.publish("state", self._pipeline.snapshot())
        log("Сессия окна запущена.", "info")

    def stop(self) -> None:
        """Гасит микрофон, очередь и ядро. Повторный вызов безопасен."""
        if self._stopped.is_set():
            return
        self._stopped.set()
        self._stopping.set()
        try:
            self._jobs.put_nowait(None)
        except queue.Full:  # pragma: no cover - очередь полна только под нагрузкой
            pass
        if self._pipeline is not None:
            try:
                self._pipeline.stop()
            except Exception as exc:  # noqa: BLE001
                log(f"Конвейер остановился с ошибкой: {exc}", "warn")
        for thread in (self._audio, self._worker):
            if thread is not None and thread.is_alive():
                thread.join(STOP_TIMEOUT)
        if self._core is not None:
            try:
                self._core.shutdown()
            except Exception as exc:  # noqa: BLE001
                log(f"Ядро завершилось с ошибкой: {exc}", "debug")
        self._started = False
        log("Сессия окна остановлена.", "info")

    # ---------------- сборка ----------------
    def _make_core(self) -> Any:
        """Ядро 3.7; при отказе — заглушка и сообщение в окно."""
        try:
            if self._core_factory is not None:
                return self._core_factory()
            from pyatnitsa_core import Pyatnitsa

            return Pyatnitsa(
                mode="voice" if self._voice else "text",
                enable_tts=True,
                # Оклик ловит конвейер: ядру ждать обращение не нужно.
                wake_required=False,
                background=False,
            )
        except Exception as exc:  # noqa: BLE001 - причин много: зависимости, конфиг
            log(f"Ядро Пятницы не поднялось: {exc}", "error")
            self._bus.publish("system", {"text": f"Ядро не на связи: {exc}"})
            return NullCore()

    def _make_pipeline(self) -> Any:
        """Конвейер: боевой или подставленный тестом."""
        if self._build_pipeline is not None:
            return self._build_pipeline(self._settings, core=self._core,
                                        on_event=self._on_event)
        from voice import build

        return build(self._settings, core=self._core, on_event=self._on_event)

    def _on_event(self, kind: str, payload: dict[str, Any]) -> None:
        """Пробрасывает событие конвейера в шину окна."""
        self._bus.publish(kind, payload)
        if kind == "answer":
            self._check_core_alive()

    def _check_core_alive(self) -> None:
        """Замечает «выключенное» ядро: иначе оно остаётся зомби.

        Команда выключения ставит ядру ``_running = False``, и на каждую
        следующую фразу оно честно отвечает «уже выключается». Снаружи это
        выглядит как поломка: фразы принимаются, ответы приходят, ничего не
        работает. Пишем это один раз и явно.

        Обращение к ``_running`` — единственная точка, где мы заглядываем
        внутрь ядра: публичного «я жив?» у него нет, а менять ядро нельзя.
        """
        if self._core_stopped or getattr(self._core, "_running", True):
            return
        self._core_stopped = True
        log("Ядро Пятницы выключено командой — дальнейшие ответы будут «уже выключается».", "warn")
        self.notify("Ядро Пятницы остановлено командой выключения — перезапустите её.")

    # ---------------- потоки ----------------
    def _listen(self) -> None:
        """Поток микрофона: пока конвейер жив, окно получает состояния и уровни."""
        try:
            self._pipeline.run()
        except Exception as exc:  # noqa: BLE001 - поток не должен падать молча
            log(f"Голосовой поток упал: {exc}", "error")
            self._bus.publish("system", {"text": f"Голос остановлен: {exc}"})
            return
        if not self._stopping.is_set():
            # Конвейер закончился сам: микрофон отвалился или источник исчерпан.
            self._bus.publish("system", {
                "text": "Микрофон недоступен — окно работает текстом.",
            })

    def _work(self) -> None:
        """Рабочий поток окна: по одной реплике из очереди."""
        while not self._stopping.is_set():
            try:
                phrase = self._jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            if phrase is None:
                break
            try:
                self._pipeline.say(phrase)
            except Exception as exc:  # noqa: BLE001
                log(f"Фраза из окна не обработана: {exc}", "error")
                self._bus.publish("system", {"text": f"Не удалось обработать: {exc}"})

    # ---------------- команды окна ----------------
    def submit_text(self, text: str) -> bool:
        """Ставит фразу из окна в очередь. ``False`` — занята или пустая."""
        phrase = (text or "").strip()
        if not phrase or self._pipeline is None:
            return False
        try:
            self._jobs.put_nowait(phrase)
        except queue.Full:
            log("Очередь окна переполнена — реплика отклонена.", "warn")
            return False
        return True

    def interrupt(self) -> None:
        """Прерывает текущий ответ (кнопка «стоп»)."""
        if self._pipeline is None:
            return
        self._pipeline.interrupt()

    def reset(self) -> None:
        """Сбрасывает контекст диалога (кнопка «↺»)."""
        if self._core is not None:
            try:
                self._core.reset_dialog()
            except Exception as exc:  # noqa: BLE001
                log(f"Сброс контекста не удался: {exc}", "warn")
        self._bus.publish("system", {"text": "Контекст диалога сброшен."})

    def set_muted(self, muted: bool) -> bool:
        """Включает или выключает озвучку; возвращает фактическое состояние."""
        if self._pipeline is None:
            return bool(muted)
        return bool(self._pipeline.set_muted(muted))

    def notify(self, text: str) -> None:
        """Системное сообщение в окно (ошибки запуска, подсказки)."""
        self._bus.publish("system", {"text": text})

    # ---------------- состояние ----------------
    def status(self) -> dict[str, Any]:
        """Всё, что окно показывает про ассистента, одним словарём."""
        snapshot = (self._pipeline.snapshot() if self._pipeline is not None
                    else {"state": "starting", "wake_required": True,
                          "follow_up_left": 0.0, "muted": False})
        return {
            **snapshot,
            "voice": self._voice,
            "core": not isinstance(self._core, NullCore),
            "queued": self._jobs.qsize(),
            "windows": self._bus.subscribers,
            "follow_up_sec": self._settings.pipeline.follow_up_sec,
            "keywords": list(self._settings.kws.keywords),
        }
