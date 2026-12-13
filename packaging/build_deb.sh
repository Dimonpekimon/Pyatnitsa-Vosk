#!/bin/sh
# Сборка .deb из того же install.sh, что и обычная установка.
#
# Пакет намеренно не ставит зависимости Python: их ставит обёртка при первом
# запуске. Иначе postinst тянул бы сеть, а установка пакета без интернета
# падала бы на середине, оставляя систему в неопределённом состоянии.
#
#   ./packaging/build_deb.sh             # dist/pyatnitsa_<версия>_amd64.deb

set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

VERSION=$(sed -n 's/^APP_VERSION = "\([^"]*\)".*/\1/p' app/config.py | head -1)
if [ -z "$VERSION" ]; then
    echo "Не нашёл APP_VERSION в app/config.py" >&2
    exit 1
fi

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "Нужен dpkg-deb (пакет dpkg-dev)." >&2
    exit 1
fi

ARCH=$(dpkg --print-architecture 2>/dev/null || echo amd64)
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT INT TERM

sh packaging/install.sh --prefix /usr --destdir "$STAGE"

mkdir -p "$STAGE/DEBIAN"
SIZE=$(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)

cat > "$STAGE/DEBIAN/control" <<EOF
Package: pyatnitsa
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Installed-Size: $SIZE
Depends: python3 (>= 3.10), python3-venv, xdg-utils, libnotify-bin
Recommends: zenity, tesseract-ocr, tesseract-ocr-rus, wmctrl, xdotool,
 brightnessctl, playerctl, wl-clipboard, xclip, pulseaudio-utils, alsa-utils,
 libpulse0, glib2.0-bin, ffmpeg
Maintainer: Dimonpekimon <https://github.com/Dimonpekimon/Pyatnitsa-Vosk>
Homepage: https://github.com/Dimonpekimon/Pyatnitsa-Vosk
Description: Голосовой ассистент «Пятница»
 Голосовой ассистент с настольным окном: распознавание речи локально
 (sherpa-onnx), синтез речи (Piper), управление системой, OCR экрана.
 .
 Зависимости Python ставятся при первом запуске: установка пакета
 не требует сети.
EOF

mkdir -p dist
DEB="dist/pyatnitsa_${VERSION}_${ARCH}.deb"
# --root-owner-group: пакет собирается обычным пользователем, а в архиве
# владельцем должен быть root — иначе dpkg предупреждает при установке.
dpkg-deb --root-owner-group --build "$STAGE" "$DEB"

echo "Собрано: $DEB"
echo "Установка: sudo apt install ./$(basename "$DEB")"
