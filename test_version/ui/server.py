# -*- coding: utf-8 -*-
"""HTTP/SSE-мост между окном и конвейером (только стандартная библиотека).

Почему свой сервер, а не FastAPI: окну нужны два действия — «дай поток событий»
и «прими команду». Всё это умеет ``ThreadingHTTPServer``, а лишняя зависимость
в тестовой версии — лишний повод не запуститься.

Устройство повторяет проверенный мост рабочей Пятницы (``app/api.py``):

* HTTP/1.0 и явный ``Content-Length``: SSE-поток живёт до конца соединения,
  без возни с chunked-кодированием;
* проверка ``Host``/``Origin``/``Sec-Fetch-Site``: порт локальный, но браузер
  с открытой чужой страницей иначе мог бы отправить сюда POST;
* ``port=0`` — эфемерный порт (тесты), иначе перебор десяти соседних портов.

Маршруты: ``/api/health``, ``/api/state``, ``/api/config``, ``/api/stream``
(SSE), ``POST /api/message``, ``POST /api/interrupt``, ``POST /api/reset``,
``POST /api/mute``; всё остальное — статика из ``ui/web``.
"""

from __future__ import annotations

import json
import queue
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from utils import log

#: Папка со статикой окна: index.html, app.css, app.js.
WEB_DIR = Path(__file__).resolve().parent / "web"
#: Пустой комментарий в SSE, чтобы прокси и браузер не закрыли поток.
SSE_PING_SEC = 15.0
#: Сколько портов перебрать, если основной занят.
PORT_ATTEMPTS = 10
#: Предел ожидания запроса и тела.
READ_TIMEOUT = 10.0
#: Предел тела запроса: команда из окна — это строка, а не файл.
MAX_BODY = 64 * 1024
#: Предел длины команды.
MAX_TEXT = 4000
#: Единственные имена, которые сервер считает «своими».
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
#: Расширения статики → Content-Type.
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


class _Server(ThreadingHTTPServer):
    """Потоковый сервер: SSE-соединение не должно блокировать остальные."""

    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        """Обрыв соединения клиентом — норма, а не авария."""
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionResetError, ConnectionAbortedError,
                              BrokenPipeError)):
            log(f"Клиент отключился: {client_address[0]}", "debug")
            return
        super().handle_error(request, client_address)


def _make_handler(session, bus, on_quit=None):
    """Собирает обработчик, замкнутый на сессию и шину."""

    class UiHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "PyatnitsaUI/2.0"
        timeout = READ_TIMEOUT

        def log_message(self, fmt, *args):  # noqa: A003 - имя задано базой
            log(f"[ui] {fmt % args}", "debug")

        # ---------------- ответы ----------------
        def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, payload, status: int = 200) -> None:
            self._send(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", status)

        # ---------------- защита от чужих страниц ----------------
        def _local_request_reason(self) -> str | None:
            """Причина отказа или ``None``, если запрос свой."""
            actual_port = int(self.server.server_address[1])
            host, port = self.headers.get("Host", ""), None
            if host.startswith("["):  # IPv6 в квадратных скобках
                host, _, rest = host.partition("]")
                host = host[1:]
                port = rest[1:] if rest.startswith(":") else None
            elif ":" in host:
                host, _, port = host.partition(":")
            if not host:
                return "нет заголовка Host"
            if host not in LOOPBACK_HOSTS:
                return f"чужой Host: {host!r}"
            if port is None or not port.isdigit() or int(port) != actual_port:
                return f"порт в Host не совпадает: {port!r} != {actual_port}"

            site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if site == "cross-site":
                return "Sec-Fetch-Site: cross-site"

            origin = (self.headers.get("Origin") or "").strip()
            if origin and origin not in {
                f"http://127.0.0.1:{actual_port}", f"http://localhost:{actual_port}",
            }:
                return f"чужой Origin: {origin!r}"
            return None

        def _guard(self) -> bool:
            reason = self._local_request_reason()
            if reason is None:
                return True
            log(f"[ui] запрос отклонён: {reason}", "warn")
            self._json({"ok": False, "error": "forbidden"}, 403)
            return False

        # ---------------- разбор тела ----------------
        def _read_json_body(self):
            """Читает тело как JSON-объект. Возвращает ``(payload, error, status)``.

            Пустое тело — это ``{}``: кнопки «стоп» и «сброс» не обязаны
            присылать содержимое.
            """
            encoding = (self.headers.get("Transfer-Encoding") or "").strip().lower()
            if encoding and encoding != "identity":
                return None, "unsupported transfer-encoding", 400
            media = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if media != "application/json":
                return None, "content-type must be application/json", 415
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                return None, "content-length required", 411
            try:
                length = int(str(raw_length).strip())
            except (TypeError, ValueError):
                return None, "invalid content-length", 400
            if length < 0:
                return None, "invalid content-length", 400
            if length == 0:
                return {}, None, 0
            if length > MAX_BODY:
                return None, "body too large", 413
            try:
                body = self.rfile.read(length)
            except (OSError, socket.timeout):
                return None, "body read failed", 400
            if len(body) != length:
                return None, "incomplete body", 400
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None, "invalid json", 400
            if not isinstance(payload, dict):
                return None, "json must be an object", 400
            return payload, None, 0

        # ---------------- статика ----------------
        def _static(self, path: str) -> bool:
            """Отдаёт файл из ``ui/web``. ``False`` — файла нет или путь чужой."""
            relative = path.lstrip("/") or "index.html"
            target = (WEB_DIR / relative).resolve()
            if not target.is_relative_to(WEB_DIR) or not target.is_file():
                return False
            self._send(target.read_bytes(), MIME.get(target.suffix, "application/octet-stream"))
            return True

        # ---------------- GET ----------------
        def do_GET(self):  # noqa: N802 - имя задано базой
            if not self._guard():
                return
            path = self.path.split("?", 1)[0]
            if path == "/api/health":
                self._json({"ok": True, "app": "pyatnitsa-v2", "ui": "desktop"})
                return
            if path == "/api/state":
                self._json({"ok": True, **session.status()})
                return
            if path == "/api/config":
                self._json({"ok": True, **session.status()})
                return
            if path == "/api/stream":
                self._stream()
                return
            if path == "/favicon.ico":
                self._send(b"", "image/x-icon", 204)
                return
            if self._static(path):
                return
            self._json({"ok": False, "error": "not found"}, 404)

        # ---------------- SSE ----------------
        def _stream(self) -> None:
            """Поток событий: приветствие, история реплик, затем живые события."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            channel = bus.subscribe()
            try:
                self._event({"type": "hello", **session.status()})
                # История реплик: окно, открытое посреди разговора, не должно
                # выглядеть пустым.
                self._event({"type": "replay", "items": bus.history()})
                while True:
                    try:
                        event = channel.get(timeout=SSE_PING_SEC)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        continue
                    self._event(event)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass  # окно закрыло поток — это норма
            finally:
                bus.unsubscribe(channel)

        def _event(self, payload: dict) -> None:
            """Одно SSE-сообщение: json.dumps экранирует переводы строк."""
            data = json.dumps(payload, ensure_ascii=False)
            self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
            self.wfile.flush()

        # ---------------- POST ----------------
        def do_POST(self):  # noqa: N802 - имя задано базой
            if not self._guard():
                return
            path = self.path.split("?", 1)[0]
            payload, error, status = self._read_json_body()
            if error is not None:
                self._json({"ok": False, "error": error}, status)
                return

            if path == "/api/message":
                text = payload.get("text", "")
                if not isinstance(text, str):
                    self._json({"ok": False, "error": "text must be a string"}, 400)
                    return
                text = text.strip()
                if not text:
                    self._json({"ok": False, "error": "empty text"}, 400)
                    return
                if len(text) > MAX_TEXT:
                    self._json({"ok": False, "error": "text too long"}, 413)
                    return
                # Новая команда всегда перебивает текущий ответ — как в рабочей
                # версии: человек не должен ждать, пока договорит ассистент.
                session.interrupt()
                if not session.submit_text(text):
                    self._json({"ok": False, "error": "busy"}, 429)
                    return
                self._json({"ok": True})
                return
            if path == "/api/interrupt":
                session.interrupt()
                self._json({"ok": True})
                return
            if path == "/api/reset":
                session.reset()
                self._json({"ok": True})
                return
            if path == "/api/mute":
                muted = payload.get("muted")
                if muted is None:
                    muted = not session.status()["muted"]
                if not isinstance(muted, bool):
                    self._json({"ok": False, "error": "muted must be a boolean"}, 400)
                    return
                self._json({"ok": True, "muted": session.set_muted(muted)})
                return
            if path == "/api/quit":
                # Окно — единственный орган управления, когда ярлык запускает
                # pythonw без консоли: без этого пункта ассистента можно было
                # остановить только диспетчером задач.
                self._json({"ok": True})
                if on_quit is not None:
                    on_quit()
                return
            self._json({"ok": False, "error": "not found"}, 404)

    return UiHandler


class UiServer:
    """HTTP/SSE-мост в отдельном потоке."""

    def __init__(self, session, bus, host: str = "127.0.0.1", port: int = 0,
                 on_quit=None) -> None:
        self.session = session
        self.bus = bus
        self.host = host
        self.port = int(port)
        #: Что сделать по ``POST /api/quit``. Окно без консоли не может
        #: «закрыться в Ctrl+C», поэтому остановку просит именно оно.
        self.on_quit = on_quit
        self.url = ""
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        """Поднят ли сервер."""
        return self._server is not None

    def _bind(self) -> bool:
        """Занимает порт: ``0`` — эфемерный, иначе десять попыток подряд."""
        handler = _make_handler(self.session, self.bus, self.on_quit)
        attempts = 1 if self.port == 0 else PORT_ATTEMPTS
        last_error: OSError | None = None
        for offset in range(attempts):
            candidate = 0 if self.port == 0 else self.port + offset
            try:
                server = _Server((self.host, candidate), handler)
            except OSError as exc:
                last_error = exc
                continue
            self._server = server
            self.port = int(server.server_address[1])
            return True
        log(f"Не удалось занять порт моста: {last_error}", "error")
        return False

    def start(self) -> bool:
        """Поднимает сервер. ``False`` — порт занят, окну некуда подключаться."""
        if self._server is not None:
            return True
        if not self._bind():
            return False
        self.url = f"http://{self.host}:{self.port}/"
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name="ui-server", daemon=True)
        self._thread.start()
        log(f"Мост окна: {self.url}", "info")
        return True

    def stop(self) -> None:
        """Гасит сервер. Безопасно при повторном вызове."""
        server, self._server = self._server, None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception as exc:  # noqa: BLE001
                log(f"Остановка моста: {exc}", "debug")
