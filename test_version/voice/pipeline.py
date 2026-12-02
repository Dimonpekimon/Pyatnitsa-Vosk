# -*- coding: utf-8 -*-
"""Конвейер: один аудиопоток, пять этапов, явный конечный автомат.

Схема обработки:

    IDLE ──оклик(KWS)──▶ LISTENING ──конец фразы(VAD)──▶ THINKING
      ▲                                                     │
      └──────── окно продолжения / пауза ◀── SPEAKING ◀──────┘

Почему автомат, а не «цикл с флагами»: у голосового ассистента всего четыре
состояния, но переходы между ними асинхронны (микрофон, VAD, сеть, звук), и
именно на переходах рождаются гонки. Явная таблица состояний делает
невозможным «слушаю и говорю одновременно» и упрощает тесты: каждое
состояние — отдельный метод с предсказуемым входом и выходом.

Аудио читает отдельный поток (:class:`AudioPump`) с ограниченной очередью.
Пока ядро думает или говорит, очередь заполняется и старые кадры
выбрасываются: после ответа ассистент не должен «дослушивать» комнату,
которую записал, пока молчал.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Callable

import numpy as np

from _bootstrap import APP_DIR  # noqa: F401  — sys.path до utils
from utils import log
from voice.audio import AudioSource, RingBuffer
from voice.contracts import (
    AudioUnavailable,
    IntentMatch,
    SpeechSegment,
    StageTimings,
    Turn,
)
from voice.settings import VoiceSettings

#: Сколько ждём кадр из очереди, прежде чем проверить таймауты.
QUEUE_TIMEOUT = 0.2


class State(str, Enum):
    """Состояния конвейера."""

    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    STOPPED = "stopped"


@dataclass(slots=True)
class _Utterance:
    """Накопленная реплика: преролл, куски речи и моменты времени."""

    started: float
    parts: list[np.ndarray] = field(default_factory=list)
    last_voice: float = 0.0
    has_speech: bool = False
    acked: bool = False
    woke: bool = True
    #: Готовый текст, если он уже получен (резервный оклик через STT):
    #: повторно гонять распознавание по тому же звуку незачем.
    preset_text: str = ""

    def audio(self) -> np.ndarray:
        """Склеивает накопленные куски в один массив."""
        if not self.parts:
            return np.zeros(0, dtype=np.float32)
        if len(self.parts) == 1:
            return self.parts[0]
        return np.concatenate(self.parts)


class AudioPump(threading.Thread):
    """Читает микрофон в отдельном потоке и складывает кадры в очередь.

    Ограниченная очередь с выбросом самого старого кадра — единственный
    способ не съесть память, если обработка отстала: лучше потерять старый
    звук, чем накопить минуту и ответить на неё через минуту.
    """

    def __init__(self, source: AudioSource, max_frames: int):
        super().__init__(name="voice-audio", daemon=True)
        self._source = source
        self._queue: "queue.Queue[tuple[float, np.ndarray]]" = queue.Queue(maxsize=max_frames)
        self._stop = threading.Event()
        self._error: Exception | None = None

    def run(self) -> None:
        """Основной цикл потока: кадр из микрофона → очередь."""
        try:
            for frame in self._source.frames():
                if self._stop.is_set():
                    break
                self._put(frame)
        except AudioUnavailable as exc:
            self._error = exc
            log(f"Микрофон отвалился: {exc}", "error")
        except Exception as exc:  # noqa: BLE001 - поток не должен падать молча
            self._error = exc
            log(f"Поток микрофона остановлен: {exc}", "error")

    def _put(self, frame: np.ndarray) -> None:
        """Кладёт кадр, вытесняя самый старый при переполнении."""
        item = (time.monotonic(), frame)
        try:
            self._queue.put_nowait(item)
            return
        except queue.Full:
            pass
        try:
            self._queue.get_nowait()
        except queue.Empty:  # pragma: no cover - гонка «полный/пустой» редка
            pass
        try:
            self._queue.put_nowait(item)
        except queue.Full:  # pragma: no cover
            log("Очередь микрофона переполнена — кадр потерян.", "debug")

    def get(self, timeout: float = QUEUE_TIMEOUT) -> tuple[float, np.ndarray] | None:
        """Берёт кадр; ``None`` — за отведённое время ничего не пришло."""
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    @property
    def error(self) -> Exception | None:
        """Ошибка чтения микрофона, если поток уже умер."""
        return self._error

    def stop(self) -> None:
        """Просит поток завершиться и закрывает микрофон."""
        self._stop.set()
        self._source.close()


class VoicePipeline:
    """Связывает пять этапов с ядром Пятницы.

    Параметры этапов передаются снаружи (инъекция зависимостей): так тесты
    подставляют заглушки вместо микрофона и моделей, а конвейер не знает,
    откуда они взялись.
    """

    def __init__(self, settings: VoiceSettings, *,
                 vad, kws, stt, nlu, tts, core,
                 source: AudioSource | None = None,
                 on_event: Callable[[str, dict], None] | None = None):
        self._settings = settings
        self._vad = vad
        self._kws = kws
        self._stt = stt
        self._nlu = nlu
        self._tts = tts
        self._core = core
        self._source = source
        self._on_event = on_event
        self._ring = RingBuffer(settings.audio.preroll_sec, settings.audio.sample_rate)
        self._state = State.IDLE
        self._utterance: _Utterance | None = None
        self._stop = threading.Event()
        self._follow_up_until = 0.0
        self._follow_up_turns = 0
        #: До какого момента KWS включён (см. :meth:`_kws_should_listen`).
        self._kws_gate_until = 0.0
        #: До какого момента игнорируем микрофон: он слышит наш же голос.
        self._mic_guard_until = 0.0
        self._history: list[Turn] = []
        self._lock = threading.Lock()

    # ---------------- состояние ----------------
    @property
    def state(self) -> State:
        """Текущее состояние автомата."""
        return self._state

    def _set_state(self, state: State) -> None:
        """Меняет состояние и уведомляет наблюдателя (окно, лог, тесты)."""
        if state is self._state:
            return
        self._state = state
        self._emit("state", {"state": state.value})

    def _emit(self, kind: str, payload: dict) -> None:
        """Отправляет событие наружу; ошибка наблюдателя не ломает конвейер."""
        if self._on_event is None:
            return
        try:
            self._on_event(kind, payload)
        except Exception as exc:  # noqa: BLE001
            log(f"Обработчик события «{kind}» упал: {exc}", "debug")

    # ---------------- запуск ----------------
    def run(self) -> None:
        """Основной цикл: читает кадры и передаёт их текущему состоянию."""
        if self._source is None:
            self._source = AudioSource(
                sample_rate=self._settings.audio.sample_rate,
                frame_samples=self._settings.audio.frame_samples,
                preferred_rates=self._settings.audio.preferred_rates,
            )
        pump = AudioPump(self._source, self._settings.audio.max_queued_frames)
        pump.start()
        log("Конвейер запущен: слушаю обращение.", "info")
        try:
            while not self._stop.is_set():
                item = pump.get()
                if item is None:
                    self._check_timeout()
                    # Поток микрофона мог закончиться штатно (источник исчерпан
                    # в тестах) или умереть с ошибкой — в обоих случаях крутить
                    # пустой цикл бессмысленно.
                    if pump.error is not None or not pump.is_alive():
                        self._drain_before_stop()
                        break
                    continue
                timestamp, frame = item
                # Кадр из прошлого (пока думали или говорили) — не команда.
                if time.monotonic() - timestamp > self._settings.audio.max_frame_age_sec:
                    continue
                self._handle_frame(frame)
        finally:
            pump.stop()
            self._set_state(State.STOPPED)
            log("Конвейер остановлен.", "info")

    def stop(self) -> None:
        """Останавливает конвейер и глушит звук."""
        self._stop.set()
        try:
            self._tts.stop()
        except Exception as exc:  # noqa: BLE001
            log(f"Не удалось прервать озвучку: {exc}", "debug")

    # ---------------- маршрутизация по состояниям ----------------
    def _handle_frame(self, frame: np.ndarray) -> None:
        """Один кадр — один обработчик состояния."""
        if time.monotonic() < self._mic_guard_until:
            # Хвост собственной озвучки: не команда и не оклик.
            return
        if self._state is State.IDLE:
            self._frame_idle(frame)
        elif self._state is State.LISTENING:
            self._frame_listening(frame)
        # В THINKING и SPEAKING кадры не нужны: они уже устарели.

    def _frame_idle(self, frame: np.ndarray) -> None:
        """Ждём обращение (KWS) или продолжение разговора (VAD)."""
        self._ring.extend(frame)

        if getattr(self._kws, "available", False):
            self._idle_with_kws(frame)
        else:
            self._idle_without_kws(frame)

    def _idle_with_kws(self, frame: np.ndarray) -> None:
        """Основной путь: обращение ловит KWS, продолжение — VAD."""
        segments = self._vad.push(frame)

        if self._follow_up_open():
            for segment in segments:
                if segment.duration >= self._settings.vad.min_speech_sec:
                    self._start_utterance(woke=False, initial=segment.samples)
                    return

        if not self._kws_should_listen(frame):
            return

        event = self._kws.accept(frame)
        if event is None:
            return
        self._emit("wake", {"keyword": event.keyword})
        # Преролл — это звук ДО оклика; VAD начинаем с чистого листа, иначе
        # сегмент самого слова «пятница» закрылся бы первым и дал пустую команду.
        self._start_utterance(woke=True, preroll=self._ring.snapshot())
        self._ring.clear()
        self._vad.reset()
        self._kws.reset()

    def _kws_should_listen(self, frame: np.ndarray) -> bool:
        """Держит декодер выключенным в тишине (экономия CPU).

        KWS — самый дорогой этап в простое: 3,9 % ядра против 1,6 % у VAD.
        Поэтому декодер включается только на всплеск речи, а при включении
        получает последние ``replay_sec`` звука: VAD замечает речь не
        мгновенно, и без «догона» начало слова осталось бы позади.
        """
        if not self._settings.kws.gated:
            return True

        now = time.monotonic()
        if getattr(self._vad, "in_speech", False):
            if not self._kws_gate_open():
                rate = self._settings.audio.sample_rate
                tail = self._ring.snapshot()[-int(self._settings.kws.replay_sec * rate):]
                if tail.size:
                    self._kws.accept(tail)
            self._kws_gate_until = now + self._settings.kws.gate_sec
            return True

        if self._kws_gate_open():
            return True
        # Окно закрылось — сбрасываем декодер, чтобы следующая фраза не
        # склеивалась с хвостом прошлой.
        if self._kws_gate_until:
            self._kws_gate_until = 0.0
            self._kws.reset()
        return False

    def _kws_gate_open(self) -> bool:
        """Включён ли декодер прямо сейчас."""
        return time.monotonic() < self._kws_gate_until

    def _idle_without_kws(self, frame: np.ndarray) -> None:
        """Резерв: KWS недоступен, поэтому обращение ищем в тексте STT.

        Дороже (каждый сегмент распознаётся), но ассистент остаётся голосовым
        даже без модели keyword spotting — например, если модель не скачалась.
        """
        for segment in self._vad.push(frame):
            if segment.duration < self._settings.vad.min_speech_sec:
                continue
            try:
                text = self._stt.transcribe(segment.samples).text
            except Exception as exc:  # noqa: BLE001
                log(f"Резервный оклик: распознавание упало ({exc}).", "debug")
                continue
            if not text:
                continue
            if self._follow_up_open():
                self._start_utterance(woke=False, initial=segment.samples,
                                      preset_text=text)
                self._finish_utterance()
                return
            if self._nlu.is_wake_word(text):
                self._emit("wake", {"keyword": text})
                self._start_utterance(woke=True, initial=segment.samples,
                                      preset_text=text)
                self._finish_utterance()
                return

    def _start_utterance(self, *, woke: bool, preroll: np.ndarray | None = None,
                         initial: np.ndarray | None = None,
                         preset_text: str = "") -> None:
        """Открывает реплику и переходит в LISTENING."""
        now = time.monotonic()
        # Счётчик продолжений: без него окно «без оклика» продлевалось бы
        # бесконечно, и ассистент отвечал бы на любой разговор в комнате.
        if woke:
            self._follow_up_turns = 0
        else:
            self._follow_up_turns += 1
        parts: list[np.ndarray] = []
        if preroll is not None and preroll.size:
            parts.append(preroll)
        if initial is not None and initial.size:
            parts.append(initial)
        self._utterance = _Utterance(
            started=now,
            parts=parts,
            last_voice=now,
            has_speech=initial is not None,
            woke=woke,
            preset_text=preset_text,
        )
        self._set_state(State.LISTENING)
        self._emit("listening", {"woke": woke})

    def _frame_listening(self, frame: np.ndarray) -> None:
        """Копим речь и закрываем реплику, когда VAD услышал паузу."""
        utterance = self._utterance
        if utterance is None:
            self._set_state(State.IDLE)
            return

        segments = self._vad.push(frame)
        if getattr(self._vad, "in_speech", False):
            utterance.last_voice = time.monotonic()
        for segment in segments:
            self._append_segment(utterance, segment)

        if segments:
            self._finish_utterance()
            return

        # Обращение без продолжения: человек сказал только «Пятница».
        self._maybe_ack(utterance)

        if time.monotonic() - utterance.started > self._settings.stt.max_utterance_sec:
            log("Реплика слишком длинная — закрываю принудительно.", "warn")
            self._finish_utterance()

    def _append_segment(self, utterance: _Utterance, segment: SpeechSegment) -> None:
        """Добавляет участок речи к реплике."""
        if segment.duration < self._settings.vad.min_speech_sec:
            return
        utterance.parts.append(segment.samples)
        utterance.has_speech = True
        utterance.last_voice = time.monotonic()

    def _maybe_ack(self, utterance: _Utterance) -> None:
        """Отвечает «Слушаю» только если человек не начал говорить сразу."""
        ack = self._settings.tts.wake_ack.strip()
        if not ack or utterance.acked or utterance.has_speech:
            return
        if time.monotonic() - utterance.started < self._settings.pipeline.ack_delay_sec:
            return
        utterance.acked = True
        self._speak(ack)

    def _check_timeout(self) -> None:
        """Закрывает молчащую реплику, когда кадры не приходят вовсе."""
        if self._state is not State.LISTENING or self._utterance is None:
            return
        if self._utterance.has_speech:
            return
        if time.monotonic() - self._utterance.started > self._settings.vad.start_timeout_sec:
            log("После оклика речи не было — возвращаюсь к ожиданию.", "debug")
            self._reset_to_idle()

    def _drain_before_stop(self) -> None:
        """Закрывает реплику, если поток звука оборвался посреди фразы.

        Без этого последняя фраза терялась бы при закрытии микрофона или
        выходе из приложения: VAD не успевает увидеть паузу, участок не
        закрывается, и накопленный звук просто выбрасывается.
        """
        if self._state is not State.LISTENING or self._utterance is None:
            return
        if not self._utterance.has_speech:
            self._reset_to_idle()
            return
        for segment in self._vad.flush():
            self._append_segment(self._utterance, segment)
        log("Поток звука закончился — закрываю реплику принудительно.", "debug")
        self._finish_utterance()

    # ---------------- обработка реплики ----------------
    def _finish_utterance(self) -> None:
        """Распознаёт накопленное, спрашивает ядро и озвучивает ответ."""
        utterance = self._utterance
        self._utterance = None
        if utterance is None:
            self._reset_to_idle()
            return

        audio = utterance.audio()
        if audio.size == 0:
            self._reset_to_idle()
            return

        timings = StageTimings()
        text = utterance.preset_text.strip()
        if not text:
            started = time.perf_counter()
            try:
                transcript = self._stt.transcribe(audio)
            except Exception as exc:  # noqa: BLE001 - движок мог упасть на фразе
                log(f"Распознавание не удалось: {exc}", "error")
                self._speak("Не расслышала, сэр.")
                self._reset_to_idle()
                return
            timings.stt_ms = (time.perf_counter() - started) * 1000.0
            text = transcript.text.strip()

        if not text:
            log("Речь была, но текста нет — пропускаю.", "debug")
            self._reset_to_idle()
            return
        self._emit("heard", {"text": text})

        turn = self._answer(text, timings, woke=utterance.woke)
        with self._lock:
            self._history.append(turn)
            if len(self._history) > self._settings.pipeline.history_size:
                self._history.pop(0)

        if turn.answer:
            self._set_state(State.SPEAKING)
            started = time.perf_counter()
            self._speak(turn.answer)
            # StageTimings неизменяемый: замер озвучки добавляем заменой, а не
            # мутацией — так объект остаётся безопасным для чтения из другого
            # потока (окно интерфейса читает историю).
            turn.timings = replace(
                turn.timings,
                tts_ms=(time.perf_counter() - started) * 1000.0,
            )
        self._reset_to_idle()

    def _answer(self, text: str, timings: StageTimings, *, woke: bool) -> Turn:
        """NLU → ядро → текст ответа. ИИ не подменяется, только маршрутизируется."""
        started = time.perf_counter()
        intent = self._match(text)
        timings.nlu_ms = (time.perf_counter() - started) * 1000.0
        if intent is not None:
            self._emit("intent", {"name": intent.name, "score": intent.score,
                                  "confident": intent.confident})

        if not self._nlu.is_actionable(text):
            log(f"Фраза не похожа на команду: «{text}» — пропускаю.", "debug")
            return Turn(heard=text, intent=intent, woke=woke)

        started = time.perf_counter()
        try:
            answer = self._core.process(text)
        except Exception as exc:  # noqa: BLE001 - ядро не должно ронять конвейер
            log(f"Ядро не обработало фразу: {exc}", "error")
            answer = "Произошла ошибка, сэр."
        timings.think_ms = (time.perf_counter() - started) * 1000.0

        answer = (answer or "").strip()
        if answer:
            self._emit("answer", {"text": answer})
            log(f"Ответ ({timings.think_ms:.0f} мс): {answer}", "info")
        return Turn(heard=text, intent=intent, answer=answer, timings=timings, woke=woke)

    def _match(self, text: str) -> IntentMatch | None:
        """NLU без исключений: сбой сопоставления не должен мешать ответу."""
        try:
            return self._nlu.match(text)
        except Exception as exc:  # noqa: BLE001
            log(f"NLU не смог разобрать фразу: {exc}", "warn")
            return None

    def _speak(self, text: str) -> None:
        """Озвучка с защитой от ошибок движка."""
        try:
            self._tts.speak(text)
        except Exception as exc:  # noqa: BLE001
            log(f"Озвучка не удалась: {exc}", "error")
            return
        # Микрофон слышит колонки: без паузы ассистент принял бы собственный
        # ответ за команду. Пауза короткая — окно продолжения от этого не
        # страдает, а эхо не попадает в распознавание.
        guard = float(self._settings.pipeline.mic_guard_sec or 0.0)
        if guard > 0:
            self._mic_guard_until = time.monotonic() + guard

    # ---------------- завершение реплики ----------------
    def _reset_to_idle(self) -> None:
        """Возвращает конвейер в ожидание и открывает окно продолжения."""
        self._vad.reset()
        self._kws.reset()
        self._kws_gate_until = 0.0
        self._ring.clear()
        self._open_follow_up()
        self._set_state(State.IDLE)

    def _open_follow_up(self) -> None:
        """Разрешает продолжить разговор без повторного оклика."""
        window = self._settings.pipeline.follow_up_sec
        limit = self._settings.pipeline.follow_up_turns
        if window <= 0 or self._follow_up_turns >= limit:
            self._follow_up_until = 0.0
            return
        self._follow_up_until = time.monotonic() + window

    def _follow_up_open(self) -> bool:
        """Открыто ли окно продолжения."""
        return time.monotonic() < self._follow_up_until

    # ---------------- текстовый режим и диагностика ----------------
    def process_text(self, text: str) -> Turn:
        """Прогоняет фразу без микрофона: NLU + ядро (для ``--text`` и тестов)."""
        timings = StageTimings()
        turn = self._answer(text, timings, woke=False)
        with self._lock:
            self._history.append(turn)
            if len(self._history) > self._settings.pipeline.history_size:
                self._history.pop(0)
        return turn

    def history(self) -> list[Turn]:
        """Копия последних реплик (для отчёта и тестов)."""
        with self._lock:
            return list(self._history)

    def stats(self) -> dict:
        """Сводка замеров: средние по этапам и число реплик."""
        with self._lock:
            turns = [turn for turn in self._history if turn.answer]
        if not turns:
            return {"turns": 0}
        count = len(turns)
        totals = {key: 0.0 for key in ("vad_ms", "kws_ms", "stt_ms", "nlu_ms",
                                       "think_ms", "tts_ms")}
        for turn in turns:
            for key in totals:
                totals[key] += getattr(turn.timings, key)
        averages = {key: round(value / count, 1) for key, value in totals.items()}
        averages["turns"] = count
        averages["total_ms"] = round(sum(averages[key] for key in totals), 1)
        return averages
