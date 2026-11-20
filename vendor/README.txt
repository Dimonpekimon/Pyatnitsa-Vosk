# ============================================================================
#  vendor\ — всё, что должно лежать ВНУТРИ установщика
# ============================================================================
#
#  Здесь намеренно нет файлов: 300 МБ бинарников незачем хранить в git.
#  Папку наполняет prepare_vendor.py (см. BUILD.md). Пока она пуста,
#  компиляция .iss падает с понятным сообщением, а не собирает пустышку.
#
#  Что должно оказаться на своих местах перед компиляцией:
#
#  vendor\python-embed.zip
#      python-3.14.x-embed-amd64.zip с python.org (~11 МБ).
#      https://www.python.org/ftp/python/3.14.0/python-3.14.0-embed-amd64.zip
#      ВАЖНО: именно embed-amd64, а не «Windows installer».
#
#  vendor\get-pip.py
#      https://bootstrap.pypa.io/get-pip.py (~2,4 МБ)
#
#  vendor\wheels\*.whl
#      ВСЕ колёса зависимостей из requirements.txt плюс pip/setuptools/wheel.
#      Скачиваются под cp314/win_amd64 — см. prepare_vendor.py.
#      Без pip-*.whl не заработает установка pip (интернета-то нет).
#
#  vendor\models\vosk-model-small-ru-0.22.zip
#      https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip (~45 МБ)
#
#  vendor\voices\ru_RU-sova200-medium.onnx
#  vendor\voices\ru_RU-sova200-medium.onnx.json
#      Голос Piper (~63 МБ). Имена строго такие: voices.py выводит имя файла
#      из ключа каталога (ru_RU-<ключ>-medium.onnx).
#
#  vendor\electron\package.json
#  vendor\electron\dist\electron.exe (+ locales\, *.dll, resources\)
#      Готовый рантайм Electron (~250 МБ) из desktop\node_modules\electron.
#      Без него окно не запустится: desktop\dist — это только JS-код,
#      ему нужен electron.exe. Node.js при этом НЕ нужен ни там, ни там.
#
# ============================================================================
