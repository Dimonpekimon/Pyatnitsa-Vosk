# -*- coding: utf-8 -*-
"""Звук, яркость, питание, окна и сведения о компьютере.

Часть класса ``Pyatnitsa``: методы-обработчики живут здесь, а сам класс
в ``pyatnitsa_core`` остаётся их наследником. Имена и сигнатуры не менялись.
"""

from __future__ import annotations

import re

import config
import power
from utils import in_quiet_hours, normalize_text

#: Фразы, которыми тихий режим снимают. Всё остальное, что попало в этот
#: интент, режим включает: «тихий режим» вслух — это просьба замолчать, а не
#: вопрос «включён ли он».
_QUIET_OFF = ("верни голос", "включи озвучку", "выключи тихий режим",
              "отключи тихий режим", "верни звук")


class SystemHandlers:
    # ==================================================================
    #  ОБРАБОТЧИКИ: ЗВУК И ЯРКОСТЬ
    # ==================================================================
    def _h_volume_up(self, _raw, _alias) -> str:
        return self.actions.volume("up")

    def _h_volume_down(self, _raw, _alias) -> str:
        return self.actions.volume("down")

    def _h_volume_set(self, raw, _alias) -> str:
        level = self._extract_percent(raw)
        if level is None:
            return "На сколько процентов поставить громкость, сэр?"
        return self.actions.volume("set", level=level)

    def _h_volume_mute(self, _raw, _alias) -> str:
        return self.actions.volume("mute")

    def _h_volume_unmute(self, _raw, _alias) -> str:
        return self.actions.volume("unmute")

    def _h_brightness_up(self, _raw, _alias) -> str:
        return self.actions.brightness("up")

    def _h_brightness_down(self, _raw, _alias) -> str:
        return self.actions.brightness("down")

    def _h_brightness_set(self, raw, _alias) -> str:
        level = self._extract_percent(raw)
        if level is None:
            return "Какая яркость нужна, сэр? Скажите, например, «яркость на 70»."
        return self.actions.brightness("set", level=level)

    # ==================================================================
    #  ОБРАБОТЧИКИ: ПИТАНИЕ
    # ==================================================================
    def _h_lock(self, _raw, _alias) -> str:
        return self.actions.lock_screen()

    def _h_shutdown(self, _raw, _alias) -> str:
        return self.actions.shutdown()

    def _h_reboot(self, raw, _alias) -> str:
        """Перезагрузка с объяснением: «перезагрузись, я поправил настройки».

        Повод берётся из той же фразы, по которой выбрана команда: если в ней
        названы настройки, обновление или установка, Пятница говорит, зачем
        перезагружает компьютер.
        """
        decision = power.decide(raw)
        reason = ""
        if decision is not None and decision.action is power.PowerAction.REBOOT:
            reason = decision.reason
        return self.actions.reboot(reason=reason)

    def _h_cancel_shutdown(self, _raw, _alias) -> str:
        return self.actions.cancel_shutdown()

    # ==================================================================
    #  ОБРАБОТЧИКИ: ОКНА
    # ==================================================================
    def _h_switch_app(self, _raw, _alias) -> str:
        return self.actions.switch_window()

    #: Служебные части фразы «переключись на …». Длинные варианты идут первыми:
    #: иначе «переключись на» съест «переключись на окно».
    _FOCUS_ALIASES = ("переключись на окно", "переключись на",
                      "переключи на окно", "переключи на",
                      "перейди в окно", "перейди в",
                      "активируй окно", "активируй",
                      "открой окно", "сделай активным окно", "сделай активным",
                      "выведи вперёд окно", "выведи вперёд", "выведи окно",
                      "выведи", "покажи окно", "разверни окно", "подними окно",
                      "фокус на", "фокус")

    def _h_focus_window(self, raw, _alias) -> str:
        """«Переключись на хром» — активирует окно по названию программы."""
        name = self._strip_aliases(raw, self._FOCUS_ALIASES)
        # Предлог остаётся, когда он был отдельным словом: «фокус на код» ->
        # «на код» после снятия «фокус».
        name = re.sub(r"^(?:на|в|во|с|к|ко)\s+", "", name).strip(" ,.-")
        if not name:
            return "Какое окно вывести вперёд, сэр?"
        return self.actions.focus_window(name)

    def _h_list_windows(self, _raw, _alias) -> str:
        return self.actions.list_windows()

    def _h_close_window(self, _raw, _alias) -> str:
        return self.actions.close_window()

    def _h_minimize(self, _raw, _alias) -> str:
        return self.actions.minimize_window()

    def _h_maximize(self, _raw, _alias) -> str:
        return self.actions.maximize_window()

    # ==================================================================
    #  ОБРАБОТЧИКИ: СВЕДЕНИЯ О КОМПЬЮТЕРЕ И УТИЛИТЫ
    # ==================================================================
    def _h_system_info(self, _raw, _alias) -> str:
        return self.actions.system_info()

    def _h_disk_space(self, _raw, _alias) -> str:
        return self.actions.disk_space()

    def _h_memory(self, _raw, _alias) -> str:
        return self.actions.memory()

    def _h_battery(self, _raw, _alias) -> str:
        return self.actions.battery()

    def _h_uptime(self, _raw, _alias) -> str:
        return self.actions.uptime()

    def _h_ip_address(self, _raw, _alias) -> str:
        return self.actions.ip_address()

    def _h_monitor_off(self, _raw, _alias) -> str:
        return self.actions.monitor_off()

    def _h_quiet_hours(self, raw, _alias) -> str:
        """Тихий режим: включить, снять или рассказать о текущем состоянии.

        Режим живёт в памяти до перезапуска: он про «сейчас ночь», а не про
        постоянную настройку. Постоянный интервал задаётся в
        ``pyatnitsa_settings.json`` (QUIET_HOURS_ENABLED / QUIET_HOURS).
        """
        text = normalize_text(raw)
        if any(marker in text for marker in _QUIET_OFF):
            config.QUIET_HOURS_ENABLED = False
            return "Тихий режим выключен, сэр. Говорю вслух."
        config.QUIET_HOURS_ENABLED = True
        span = config.QUIET_HOURS
        if in_quiet_hours():
            return (f"Тихий режим включён, сэр: {span}. Сейчас как раз тихо — "
                    "ответы идут в окно и в Telegram.")
        return (f"Тихий режим включён, сэр: {span}. Сейчас время не попадает "
                "в интервал, так что голос ещё звучит.")

    def _h_sleep_mode(self, _raw, _alias) -> str:
        return self.actions.sleep_mode()

    def _h_random(self, raw, _alias) -> str:
        return self.actions.random_choice(raw)

    def _h_password(self, _raw, _alias) -> str:
        return f"Ваш новый пароль: {self.actions.generate_password()}"

    def _h_open_folder(self, raw, _alias) -> str:
        return self.actions.open_common_folder(raw)
