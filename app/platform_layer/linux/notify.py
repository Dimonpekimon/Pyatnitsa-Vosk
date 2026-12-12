# -*- coding: utf-8 -*-
"""Notify для Linux: notify-send для уведомлений, zenity для окна с ошибкой."""

from __future__ import annotations

from ._run import first_available, run

#: Окна с сообщением: GNOME/KDE/прочее.
DIALOGS = ("zenity", "kdialog", "yad")


class LinuxNotify:
    """Контракт ``Notify``: D-Bus через notify-send."""

    def notify(self, title: str, message: str) -> bool:
        """Всплывающее уведомление рабочего стола."""
        if first_available(("notify-send",)) is None:
            return False
        return run(["notify-send", "--app-name=Пятница", title, message])[0]

    def show_message(self, title: str, message: str, error: bool = False) -> None:
        """Модальное окно — лаунчеру нужно показать, почему не запустилось."""
        dialog = first_available(DIALOGS)
        flag = "--error" if error else "--info"
        if dialog in ("zenity", "yad"):
            # zenity и yad принимают текст и заголовок только ключами.
            run([dialog, flag, f"--title={title}", f"--text={message}"], timeout=60.0)
            return
        if dialog == "kdialog":
            # kdialog — наоборот: текст позицией, заголовок ключом.
            run([dialog, flag, message, "--title", title], timeout=60.0)
            return
        # Окна нет — пусть хотя бы уведомление останется, иначе ошибка
        # запуска из меню исчезнет бесследно (консоли там нет).
        if first_available(("notify-send",)) is not None:
            run(["notify-send", "--app-name=Пятница", title, message])
            return
        print(f"{title}: {message}")
