#!/bin/sh
# Установка Пятницы на Linux: файлы, ярлык и иконка.
#
# Один скрипт на все дистрибутивы: он не знает про apt/pacman/dnf, а просто
# раскладывает файлы по префиксу. Пакетные менеджеры вызывают его же с
# --destdir (см. build_deb.sh и PKGBUILD), поэтому раскладка в системе и
# «вручную» не может разойтись.
#
# Зависимости Python не ставятся: окружение создаётся при первом запуске
# (bin/pyatnitsa), когда видно, что пользователь действительно запускает
# ассистента. Так установка не требует интернета, а пакет остаётся маленьким.
#
#   ./install.sh                      # в ~/.local
#   ./install.sh --prefix /usr        # системно (нужен root)
#   ./install.sh --prefix /usr --destdir /tmp/pkg   # для сборки пакета
#
# Запуск: pyatnitsa

set -eu

PREFIX="${HOME}/.local"
DESTDIR=""
WITH_DESKTOP=1
SRC=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

usage() {
    cat <<'EOF'
Установка Пятницы на Linux.

  --prefix DIR    куда ставить (по умолчанию ~/.local)
  --destdir DIR   корень для сборки пакета: файлы кладутся в DIR/PREFIX
  --no-desktop    не создавать ярлык в меню приложений
  -h, --help      эта справка

Файлы: PREFIX/lib/pyatnitsa, запуск: PREFIX/bin/pyatnitsa.
Зависимости Python создаются при первом запуске.
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix)    PREFIX=${2:?--prefix требует путь}; shift 2 ;;
        --destdir)   DESTDIR=${2:?--destdir требует путь}; shift 2 ;;
        --no-desktop) WITH_DESKTOP=0; shift ;;
        -h|--help)   usage; exit 0 ;;
        *) echo "Неизвестный аргумент: $1" >&2; usage >&2; exit 2 ;;
    esac
done

APP_SRC="$SRC/app"
if [ ! -f "$APP_SRC/main.py" ]; then
    echo "Не нашёл app/main.py рядом со скриптом ($SRC)." >&2
    echo "Запускайте install.sh из распакованного архива Пятницы." >&2
    exit 1
fi

APP_DIR="$DESTDIR$PREFIX/lib/pyatnitsa"
BIN_DIR="$DESTDIR$PREFIX/bin"

echo "Куда ставлю: $PREFIX/lib/pyatnitsa"

mkdir -p "$APP_DIR" "$BIN_DIR"

# Копируем через tar: он есть везде и умеет исключения без дополнительных
# утилит. venv, data и кэши — машинные, их переносить нельзя.
( cd "$APP_SRC" && tar -cf - \
    --exclude=./venv \
    --exclude=./data \
    --exclude=__pycache__ \
    --exclude='*.pyc' \
    --exclude=.ruff_cache \
    --exclude=.pytest_cache \
    --exclude=.mypy_cache \
    . ) | ( cd "$APP_DIR" && tar -xf - )

# --- запуск ---
# Скрипт-обёртка, а не симлинк на main.py: при первом запуске он создаёт
# окружение. Плейсхолдер @PREFIX@ подставляется здесь, а не в рантайме —
# иначе путь пришлось бы вычислять из расположения скрипта, а он может быть
# симлинком из /usr/local/bin.
cat > "$BIN_DIR/pyatnitsa" <<EOF
#!/bin/sh
# Пятница — запуск. Создан install.sh, править не нужно.
set -eu
APP_DIR="$PREFIX/lib/pyatnitsa"
VENV="\$APP_DIR/venv"

if [ ! -x "\$VENV/bin/python" ]; then
    echo "Первый запуск: создаю окружение и ставлю зависимости."
    echo "Это займёт несколько минут и потребует интернет."
    if ! command -v python3 >/dev/null 2>&1; then
        echo "Нужен python3. Установите его пакетным менеджером." >&2
        exit 1
    fi
    if ! python3 -m venv "\$VENV"; then
        echo "Не удалось создать окружение. Проверьте, установлен ли пакет python3-venv." >&2
        exit 1
    fi
    "\$VENV/bin/python" -m pip install --upgrade pip
    "\$VENV/bin/python" -m pip install -r "\$APP_DIR/requirements.txt"
fi

exec "\$VENV/bin/python" "\$APP_DIR/main.py" "\$@"
EOF
chmod 0755 "$BIN_DIR/pyatnitsa"

# --- ярлык и иконка ---
if [ "$WITH_DESKTOP" = "1" ]; then
    DATA_DIR="$DESTDIR$PREFIX/share"
    mkdir -p "$DATA_DIR/applications" "$DATA_DIR/icons/hicolor/256x256/apps"
    ICON="$APP_SRC/assets/icon.png"
    if [ -f "$ICON" ]; then
        cp "$ICON" "$DATA_DIR/icons/hicolor/256x256/apps/pyatnitsa.png"
    else
        echo "Иконка не найдена ($ICON) — ярлык будет без неё." >&2
    fi

    cat > "$DATA_DIR/applications/pyatnitsa.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Пятница
GenericName=Голосовой ассистент
Comment=Голосовой ассистент с настольным окном
Exec=$PREFIX/bin/pyatnitsa
Icon=pyatnitsa
Terminal=false
Categories=Utility;AudioVideo;
Keywords=assistant;voice;пятница;
StartupWMClass=pyatnitsa
EOF
    chmod 0644 "$DATA_DIR/applications/pyatnitsa.desktop"
fi

# --- что ещё нужно системе ---
# Не ошибка: без этого ассистент работает, просто часть команд скажет
# «не реализовано». Список — из PORTING.md, раздел «Зависимости».
missing=""
for tool in xdg-open notify-send tesseract wmctrl brightnessctl playerctl; do
    command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done

echo
echo "Готово. Запуск: $PREFIX/bin/pyatnitsa"
if [ -n "$missing" ]; then
    echo "Для части команд не хватает:$missing"
    echo "Поставьте их пакетным менеджером — без них ассистент тоже запустится."
fi
if [ "$WITH_DESKTOP" = "1" ]; then
    echo "Ярлык в меню приложений: $PREFIX/share/applications/pyatnitsa.desktop"
fi
