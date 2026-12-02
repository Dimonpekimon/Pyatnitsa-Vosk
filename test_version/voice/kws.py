# -*- coding: utf-8 -*-
"""KWS — слово-активатор по звуку (sherpa-onnx KeywordSpotter).

Почему отдельный этап, а не «распознать всё и поискать слово»: пока ассистент
ждёт обращения, он не должен ничего расшифровывать. Keyword spotting — это
constrained decoding: декодер идёт по графу из одного-двух ключевых слов и
срабатывает, как только они прозвучали. Отсюда ~20 мс и 1-2 % CPU вместо
десятков процентов у непрерывного STT.

Русской KWS-модели в открытом доступе нет, зато русский streaming-трансдьюсер
ядра 3.7 содержит кириллические BPE-токены. KWS в sherpa-onnx — это тот же
трансдьюсер плюс файл ключевых слов, поэтому обращение кодируется токенами
модели (:class:`TokenEncoder`) и подхватывается без обучения новой сети.
Работоспособность проверена на живом звуке: «Пятница» находится по одному
слову, без полного распознавания фразы.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from _bootstrap import APP_DIR  # noqa: F401  — sys.path до utils
from utils import log
from voice.contracts import EngineUnavailable, ModelMissing, WakeEvent
from voice.settings import KwsSettings

#: Символ начала слова в BPE-словаре zipformer.
WORD_BOUNDARY = "▁"


class TokenEncoder:
    """Кодирует русский текст в BPE-токены модели жадным совпадением.

    Отдельный sentencepiece-токенизатор тащить не нужно: словарь модели —
    обычный ``tokens.txt``, а ключевых слов у нас два. Жадный разбор по
    самым длинным кускам даёт ровно ту последовательность, которую ждёт
    constrained decoding.
    """

    def __init__(self, tokens_file: Path):
        if not tokens_file.exists():
            raise ModelMissing(f"нет словаря токенов: {tokens_file}")
        self._tokens: set[str] = set()
        for line in tokens_file.read_text(encoding="utf-8").splitlines():
            piece = line.split(" ", 1)[0]
            if piece:
                self._tokens.add(piece)
        if not self._tokens:
            raise ModelMissing(f"пустой словарь токенов: {tokens_file}")
        # Длина самого длинного токена: по ней ограничиваем окно поиска.
        self._max_len = max(len(token) for token in self._tokens)

    def encode(self, text: str, *, word_start: bool = True) -> list[str] | None:
        """Возвращает токены или ``None``, если слово не кодируется.

        ``word_start`` добавляет границу слова: «пятница» в начале фразы
        звучит иначе, чем в середине, и модель это различает.
        """
        source = (WORD_BOUNDARY if word_start else "") + text.lower().strip()
        result: list[str] = []
        index = 0
        while index < len(source):
            for size in range(min(self._max_len, len(source) - index), 0, -1):
                piece = source[index:index + size]
                if piece in self._tokens:
                    result.append(piece)
                    index += size
                    break
            else:
                return None
        return result

    def can_encode(self, text: str) -> bool:
        """Проверка без исключений — для диагностики и отбора ключевых слов."""
        return self.encode(text) is not None


def write_keywords_file(path: Path, keywords: list[tuple[str, list[str]]],
                        score: float, threshold: float) -> Path:
    """Пишет файл ключевых слов в формате sherpa-onnx.

    Формат строки: ``токен токен … :boost #threshold @ПОДПИСЬ``. Подпись
    возвращается в результате — по ней конвейер понимает, какое из слов
    сработало.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for label, tokens in keywords:
        lines.append(f"{' '.join(tokens)} :{score:.2f} #{threshold:.2f} @{label.upper()}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class KeywordSpotter:
    """Слушает поток и сообщает, когда прозвучало обращение."""

    def __init__(self, settings: KwsSettings, *, keywords_file: Path,
                 model_dir: Path | None = None):
        self._settings = settings
        self._model_dir = Path(model_dir or settings.model_dir)
        self._keywords_file = Path(keywords_file)
        self._last_hit = 0.0
        self._spotter = None
        self._stream = None
        self._labels: list[str] = []
        self._init_error: str | None = None
        self._build()

    # ---------------- инициализация ----------------
    def _build(self) -> None:
        """Готовит словарь, файл ключевых слов и сам декодер."""
        try:
            encoder = TokenEncoder(self._model_dir / self._settings.tokens)
        except ModelMissing as exc:
            self._init_error = str(exc)
            log(f"KWS: {exc}", "warn")
            return

        prepared: list[tuple[str, list[str]]] = []
        for word in self._settings.keywords:
            tokens = encoder.encode(word)
            if tokens is None:
                log(f"KWS: слово «{word}» не кодируется словарём модели — пропущено.", "warn")
                continue
            prepared.append((word, tokens))
        if not prepared:
            self._init_error = "ни одно ключевое слово не кодируется"
            log("KWS: нет пригодных ключевых слов — оклик по звуку отключён.", "warn")
            return

        write_keywords_file(self._keywords_file, prepared,
                            self._settings.score, self._settings.threshold)
        self._labels = [word.upper() for word, _ in prepared]

        import sherpa_onnx

        try:
            self._spotter = sherpa_onnx.KeywordSpotter(
                tokens=str(self._model_dir / self._settings.tokens),
                encoder=str(self._model_dir / self._settings.encoder),
                decoder=str(self._model_dir / self._settings.decoder),
                joiner=str(self._model_dir / self._settings.joiner),
                keywords_file=str(self._keywords_file),
                num_threads=int(self._settings.num_threads),
                sample_rate=16000,
                keywords_score=float(self._settings.score),
                keywords_threshold=float(self._settings.threshold),
            )
            self._stream = self._spotter.create_stream()
        except Exception as exc:  # noqa: BLE001 - onnxruntime отдаёт разные типы
            self._init_error = f"KeywordSpotter не создан: {exc}"
            log(f"KWS: {self._init_error}", "warn")
            return
        log(f"KWS готов: слова {', '.join(self._labels)}.", "info")

    @property
    def available(self) -> bool:
        """Загружен ли декодер (иначе конвейер идёт по резервному пути)."""
        return self._spotter is not None and self._stream is not None

    @property
    def error(self) -> str | None:
        """Причина, по которой KWS недоступен (для ``--check``)."""
        return self._init_error

    # ---------------- работа ----------------
    def accept(self, frame: np.ndarray) -> WakeEvent | None:
        """Подаёт кадр и возвращает событие, если обращение прозвучало."""
        if not self.available:
            return None
        samples = np.asarray(frame, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return None
        assert self._stream is not None and self._spotter is not None
        try:
            self._stream.accept_waveform(16000, samples)
            while self._spotter.is_ready(self._stream):
                self._spotter.decode_stream(self._stream)
                result = self._spotter.get_result(self._stream)
                if not result:
                    continue
                event = self._event(str(result))
                if event is not None:
                    return event
        except Exception as exc:  # noqa: BLE001
            # Сбой декодера не должен убивать ассистента: сообщаем и живём
            # дальше, следующий кадр может пройти нормально.
            log(f"KWS: сбой декодирования ({exc}) — пропускаю кадр.", "warn")
        return None

    def _event(self, result: str) -> WakeEvent | None:
        """Отсекает дребезг: одно «пятница» не должно давать два оклика."""
        now = time.monotonic()
        if now - self._last_hit < self._settings.debounce_sec:
            return None
        self._last_hit = now
        label = result.strip() or (self._labels[0] if self._labels else "WAKE")
        log(f"KWS: услышала обращение «{label}».", "info")
        return WakeEvent(keyword=label, score=1.0, at=now)

    def reset(self) -> None:
        """Сбрасывает декодер после срабатывания или смены фразы."""
        if not self.available:
            return
        assert self._spotter is not None and self._stream is not None
        try:
            self._spotter.reset_stream(self._stream)
        except Exception as exc:  # noqa: BLE001
            log(f"KWS: reset не удался ({exc}) — пересоздаю поток.", "debug")
            try:
                self._stream = self._spotter.create_stream()
            except Exception as inner:  # noqa: BLE001
                raise EngineUnavailable(f"KWS не пересоздал поток: {inner}") from inner


class NullWakeSpotter:
    """Заглушка на случай, когда KWS недоступен.

    Конвейер проверяет ``available`` и уходит на резервный оклик через STT,
    поэтому объект должен существовать и молча ничего не делать — иначе
    пришлось бы городить проверки на ``None`` в каждом переходе.
    """

    available = False

    def __init__(self, reason: str = "KWS отключён"):
        self._reason = reason
        log(f"KWS не используется: {reason}", "warn")

    @property
    def error(self) -> str:
        """Причина, по которой оклик по звуку недоступен."""
        return self._reason

    def accept(self, frame: np.ndarray) -> WakeEvent | None:
        """Ничего не делает: оклик ищется в тексте распознавания."""
        return None

    def reset(self) -> None:
        """Сбрасывать нечего."""
