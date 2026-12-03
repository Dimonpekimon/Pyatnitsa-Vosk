# -*- coding: utf-8 -*-
"""Точка входа тестовой версии Пятницы.

Версия называется так же — «Пятница» — но голосовой тракт собран заново по
пяти компонентам: Silero VAD, keyword spotting, streaming STT, RapidFuzz NLU
и банк предзаписанных фраз. Ядро 3.7 (команды, нейросеть, действия)
подключается как есть и не меняется.

Примеры запуска::

    python pyatnitsa_v2.py                # голос: оклик, команда, ответ
    python pyatnitsa_v2.py --ui           # окно интерфейса (мост + оверлей)
    python pyatnitsa_v2.py --text         # только текст (проверка NLU + ядра)
    python pyatnitsa_v2.py --check        # что установлено и чего не хватает
    python pyatnitsa_v2.py --fetch-models # скачать модели VAD и голоса
    python pyatnitsa_v2.py --bench файл.wav   # замер распознавания
    python pyatnitsa_v2.py --no-tts       # без озвучки (текстом в консоль)
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import _bootstrap  # noqa: F401  — sys.path до ядра Пятницы

import config
from utils import log
from voice.settings import VoiceSettings, load

BASE_DIR = Path(__file__).resolve().parent


# =====================================================================
#  АРГУМЕНТЫ
# =====================================================================
def build_parser() -> argparse.ArgumentParser:
    """Разбирает ключи командной строки."""
    parser = argparse.ArgumentParser(
        prog="pyatnitsa-v2",
        description=f"{config.ASSISTANT_NAME} — тестовая версия конвейера "
                    f"(VAD → KWS → STT → NLU → TTS)",
    )
    parser.add_argument("--text", action="store_true",
                        help="текстовый режим: без микрофона и озвучки")
    parser.add_argument("--ui", action="store_true",
                        help="открыть окно интерфейса (мост + окно поверх стола)")
    parser.add_argument("--check", action="store_true",
                        help="диагностика: модели, движки, устройства")
    parser.add_argument("--fetch-models", action="store_true",
                        help="скачать модели VAD и голоса и выйти")
    parser.add_argument("--bench", metavar="WAV",
                        help="распознать файл и показать замер")
    parser.add_argument("--no-tts", action="store_true", help="без озвучки")
    parser.add_argument("--no-wake", action="store_true",
                        help="не ждать обращения (команда сразу после паузы)")
    parser.add_argument("--config", metavar="JSON", help="свой файл настроек")
    parser.add_argument("--no-download", action="store_true",
                        help="не скачивать модели, только использовать готовые")
    return parser


# =====================================================================
#  ДИАГНОСТИКА
# =====================================================================
def _audio_devices() -> str:
    """Список устройств ввода, если sounddevice доступен."""
    try:
        import sounddevice as sd

        devices = sd.query_devices()
        inputs = [f"{index}: {item['name']}" for index, item in enumerate(devices)
                  if item.get("max_input_channels", 0) > 0]
    except Exception as exc:  # noqa: BLE001 - причина зависит от драйвера
        return f"недоступны ({exc})"
    return ", ".join(inputs) if inputs else "нет устройств ввода"


def run_check(settings) -> int:
    """Печатает состояние всех пяти этапов; 0 — всё готово к запуску."""
    from voice import describe_models
    from voice.kws import KeywordSpotter
    from voice.nlu import HAS_RAPIDFUZZ, CommandMatcher
    from voice.settings import KEYWORDS_FILE

    print(f"\n{config.ASSISTANT_NAME} — тестовая версия (ядро {config.APP_VERSION})")
    print(f"Ядро:  {_bootstrap.APP_PATH}")
    print(f"Тесты: {BASE_DIR}")

    models = describe_models(settings.vad.model_file, settings.tts.voice)
    vad = models["vad"]
    tts = models["tts"]
    print("\n[1] VAD (Silero)")
    print(f"    модель: {vad['path']} — "
          f"{'готова' if vad['ready'] else 'НЕТ'} ({vad['size_mb']} МБ)")

    print("\n[2] KWS (слово-активатор)")
    kws = KeywordSpotter(settings.kws, keywords_file=KEYWORDS_FILE)
    if kws.available:
        print(f"    слова: {', '.join(settings.kws.keywords)} — готов")
        print(f"    файл:  {KEYWORDS_FILE}")
    else:
        print(f"    НЕДОСТУПЕН: {kws.error} — оклик будет искаться в тексте")

    print("\n[3] STT (распознавание)")
    try:
        from voice.stt import StreamingRecognizer

        stt = StreamingRecognizer(settings.stt)
        print(f"    движок: {stt.label}")
        print(f"    модель: {'загружена' if stt.ready else 'загрузится при первом запуске'}")
    except Exception as exc:  # noqa: BLE001
        print(f"    НЕДОСТУПНО: {exc}")

    print("\n[4] NLU (команды без нейросети)")
    matcher = CommandMatcher(settings.nlu)
    engine = "rapidfuzz" if HAS_RAPIDFUZZ else "difflib (резерв)"
    print(f"    формулировок в индексе: {matcher.alias_count} ({engine})")
    print(f"    порог уверенности: {settings.nlu.threshold}")

    print("\n[5] TTS (голос)")
    if str(getattr(settings.tts, "engine", "piper")).lower() == "silero":
        try:
            import torch  # noqa: F401  — без него Silero не поднимется

            silero = "torch есть, модель загрузится при первом промахе"
        except ImportError:
            silero = "НЕТ torch — промахи уйдут на Piper"
        print(f"    движок: Silero v4_ru, голос «{settings.tts.speaker}» ({silero})")
        print(f"    резерв: Piper «{settings.tts.voice}» — "
              f"{'готов' if tts['ready'] else 'НЕТ'}")
    else:
        print(f"    голос: {tts['voice']} — {'готов' if tts['ready'] else 'НЕТ'}")
    print(f"    фраз в банке: {len(list((BASE_DIR / 'data' / 'phrases').glob('*.wav')))}")

    print("\nМикрофон")
    print(f"    {_audio_devices()}")
    print()
    ready = vad["ready"] and tts["ready"]
    print("Итог: " + ("готово к запуску." if ready else
                      "не хватает моделей — запустите --fetch-models."))
    return 0 if ready else 1


# =====================================================================
#  ЗАГРУЗКА МОДЕЛЕЙ
# =====================================================================
def run_fetch(settings) -> int:
    """Скачивает VAD и голос; печатает результат по каждому."""
    from voice.models import ensure_tts_model, ensure_vad_model

    print("Качаю модели (это один раз)…")
    try:
        path = ensure_vad_model(settings.vad.model_file)
        print(f"  VAD:   {path.name} — готово")
    except Exception as exc:  # noqa: BLE001
        print(f"  VAD:   ошибка — {exc}")
        return 1
    try:
        model = ensure_tts_model(settings.tts.voice)
        print(f"  Голос: {model.name} — готово")
    except Exception as exc:  # noqa: BLE001
        print(f"  Голос: ошибка — {exc}")
        return 1
    print("Готово.")
    return 0


# =====================================================================
#  ЗАМЕР РАСПОЗНАВАНИЯ
# =====================================================================
def run_bench(settings, wav_path: str) -> int:
    """Распознаёт WAV и печатает текст с временем — проверка на реальном файле."""
    from voice.audio import read_wav
    from voice.stt import StreamingRecognizer

    path = Path(wav_path)
    if not path.exists():
        print(f"Файл не найден: {path}")
        return 1
    samples, rate = read_wav(path)
    if rate != 16000:
        from voice.audio import Resampler

        samples = Resampler(rate, 16000).process(samples)
    recognizer = StreamingRecognizer(settings.stt)
    recognizer.warmup()
    started = time.perf_counter()
    transcript = recognizer.transcribe(samples)
    elapsed = (time.perf_counter() - started) * 1000
    duration = len(samples) / 16000
    print(f"Файл:    {path.name} ({duration:.2f} с)")
    print(f"Текст:   «{transcript.text}»")
    print(f"Время:   {elapsed:.0f} мс (RTF {elapsed / 1000 / duration:.3f})")
    return 0 if transcript.text else 1


# =====================================================================
#  РЕЖИМЫ
# =====================================================================
def _make_core(text_mode: bool, no_tts: bool):
    """Создаёт ядро Пятницы с выключенным собственным голосовым циклом.

    ``wake_required=False``: обращение ловит конвейер, ядру его ждать не нужно.
    """
    from pyatnitsa_core import Pyatnitsa

    return Pyatnitsa(mode="text" if text_mode else "voice",
                     enable_tts=not no_tts, wake_required=False,
                     background=False)


def run_text(settings, no_tts: bool) -> int:
    """Текстовый режим: фраза → NLU → ядро → ответ в консоль."""
    from voice import build

    core = _make_core(True, no_tts)
    # В текстовом режиме оклик не нужен вовсе — не тратим время на загрузку
    # декодера KWS.
    pipeline = build(_with_wake_disabled(settings), core=core, prerender=False)
    print("Текстовый режим. Пустая строка или Ctrl+C — выход.\n")
    try:
        while True:
            try:
                phrase = input("Вы: ").strip()
            except EOFError:
                break
            if not phrase:
                break
            turn = pipeline.process_text(phrase)
            intent = f"{turn.intent.name} ({turn.intent.score})" if turn.intent else "—"
            print(f"NLU: {intent}")
            print(f"{config.ASSISTANT_NAME}: {turn.answer or '(нет ответа)'}")
            print(f"     stt {turn.timings.stt_ms:.0f} мс · nlu {turn.timings.nlu_ms:.0f} мс "
                  f"· think {turn.timings.think_ms:.0f} мс\n")
    except KeyboardInterrupt:
        print("\nВыход.")
    finally:
        _shutdown(core)
    return 0


def run_voice(settings, no_tts: bool, no_wake: bool) -> int:
    """Голосовой режим: микрофон, оклик, команда, ответ."""
    from voice import build

    if no_tts:
        settings = _with_tts_disabled(settings)
    if no_wake:
        settings = _with_wake_disabled(settings)

    core = _make_core(False, no_tts)
    pipeline = build(settings, core=core)
    print(f"{config.ASSISTANT_NAME}: конвейер собран. Скажите "
          f"«{settings.kws.keywords[0].title()}». Ctrl+C — выход.\n")
    try:
        pipeline.run()
    except KeyboardInterrupt:
        print("\nОстановка по Ctrl+C.")
    finally:
        pipeline.stop()
        _shutdown(core)
    return 0


def _with_tts_disabled(settings: VoiceSettings) -> VoiceSettings:
    """Копия настроек с выключенной озвучкой."""
    from dataclasses import replace

    return replace(settings, tts=replace(settings.tts, enabled=False))


def _with_wake_disabled(settings: VoiceSettings) -> VoiceSettings:
    """Копия настроек без слова-активатора (команда сразу после паузы)."""
    from dataclasses import replace

    return replace(settings, kws=replace(settings.kws, enabled=False))


def _shutdown(core) -> None:
    """Гасит фоновые службы ядра, не мешая выходу при ошибке."""
    try:
        core.shutdown()
    except Exception as exc:  # noqa: BLE001
        log(f"Ядро завершилось с ошибкой: {exc}", "debug")


# =====================================================================
#  ГЛАВНОЕ
# =====================================================================
def main(argv: list[str] | None = None) -> int:
    """Точка входа: разбирает ключи и запускает нужный режим."""
    args = build_parser().parse_args(argv)

    try:
        settings = load(Path(args.config) if args.config else None)
    except ValueError as exc:
        print(f"Настройки не прочитаны: {exc}")
        return 2

    if args.check:
        return run_check(settings)
    if args.fetch_models:
        return run_fetch(settings)
    if args.bench:
        return run_bench(settings, args.bench)
    if args.ui:
        # Окно — отдельный режим: у него свой цикл (мост + оболочка), поэтому
        # передаём управление лаунчеру, а не пытаемся ужиться в одном процессе.
        from ui.launcher import main as launch_ui

        return launch_ui(["--no-tts"] if args.no_tts else [])
    if args.text:
        return run_text(settings, args.no_tts)
    return run_voice(settings, args.no_tts, args.no_wake)


if __name__ == "__main__":
    # Запуск двойным щелчком по ярлыку: консоль закрылась бы мгновенно вместе
    # с трейсбеком, и причину сбоя никто бы не увидел. Поэтому неожиданную
    # ошибку печатаем и ждём Enter — но только если окно действительно есть.
    try:
        exit_code = main()
    except KeyboardInterrupt:
        exit_code = 0
    except Exception:  # noqa: BLE001 - последний рубеж перед закрытием окна
        import traceback

        traceback.print_exc()
        if sys.stdin is not None and sys.stdin.isatty():
            input("\nНажмите Enter, чтобы закрыть окно…")
        exit_code = 1
    sys.exit(exit_code)
