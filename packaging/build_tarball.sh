#!/bin/sh
# Сборка архива для любой Linux-системы: распаковал — запустил install.sh.
#
# Архив универсален намеренно. AppImage и .deb удобнее, но первый требует
# appimagetool и FUSE, второй — dpkg; а «скачал tar.gz и поставил» работает
# всюду, включая системы без пакетных менеджеров.
#
#   ./packaging/build_tarball.sh          # dist/pyatnitsa-<версия>-linux.tar.gz

set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

# Версию берём из config.py — она же попадает в заголовок окна и API.
VERSION=$(sed -n 's/^APP_VERSION = "\([^"]*\)".*/\1/p' app/config.py | head -1)
if [ -z "$VERSION" ]; then
    echo "Не нашёл APP_VERSION в app/config.py" >&2
    exit 1
fi

NAME="pyatnitsa-${VERSION}-linux"
ARCHIVE="dist/${NAME}.tar.gz"

mkdir -p dist

# app/desktop/dist — собранное окно, оно должно ехать в архиве: иначе
# пользователю понадобится Node.js только ради сборки интерфейса.
tar -czf "$ARCHIVE" \
    --exclude='app/venv' \
    --exclude='app/data' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='.ruff_cache' \
    --exclude='.pytest_cache' \
    --exclude='.mypy_cache' \
    --exclude='.git' \
    --transform "s,^,${NAME}/," \
    app packaging/install.sh packaging/README.md PORTING.md

echo "Собрано: $ARCHIVE"
echo "Установка:"
echo "  tar -xzf $(basename "$ARCHIVE")"
echo "  cd ${NAME} && ./packaging/install.sh"
