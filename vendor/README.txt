# ============================================================================
#  vendor\ — всё, что должно лежать ВНУТРИ установщика
# ============================================================================
#
#  Здесь намеренно нет файлов: ~700 МБ бинарников незачем хранить в git.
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
#  vendor\voices\ru_RU-mari-medium.onnx
#  vendor\voices\ru_RU-mari-medium.onnx.json
#  vendor\voices\ru_RU-sova200-medium.onnx
#  vendor\voices\ru_RU-sova200-medium.onnx.json
#      Голоса Piper (~61 МБ каждый). Каждый голос — отдельная галочка
#      установщика (компоненты voices\mari и voices\sova200), поэтому
#      файлы лежат попарно: .onnx и .onnx.json. Имена строго такие:
#      voices.py выводит имя файла из ключа каталога
#      (ru_RU-<ключ>-medium.onnx). Остальные голоса каталога
#      (irina, kat580, dmitri, denis, ruslan) в установщик не кладём —
#      приложение скачивает их само по команде «смени голос».
#
#  vendor\electron\package.json
#  vendor\electron\dist\electron.exe (+ locales\, *.dll, resources\)
#      Готовый рантайм Electron (~250 МБ) из desktop\node_modules\electron.
#      Без него окно не запустится: desktop\dist — это только JS-код,
#      ему нужен electron.exe. Для ЗАПУСКА окна Node.js не нужен.
#
#  vendor\node\node-win-x64.zip
#      Портативный Node.js 22 (~36 МБ), плоский архив: node.exe, npm.cmd
#      и node_modules\ в корне. Скачивается с nodejs.org и перепаковывается
#      prepare_vendor.py (верхняя папка с версией убирается). Нужен только
#      для ПЕРЕСБОРКИ окна (npm install / npm run build), поэтому в
#      установщике это отдельная галочка.
#
# ============================================================================
