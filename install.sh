#!/bin/bash
# installer: salin hestia-proxy ke /usr/local/bin
# jalankan dari folder repo:  sudo ./install.sh
set -euo pipefail

INSTALL_PATH="${INSTALL_PATH:-/usr/local/bin/hestia-proxy}"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SRC_DIR/hestia-proxy.py"

[ "$(id -u)" -eq 0 ] || { echo "jalankan dengan sudo/root" >&2; exit 1; }
[ -f "$SRC" ] || { echo "file tidak ditemukan: $SRC" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 belum terpasang" >&2; exit 1; }

mkdir -p /root/hestia-proxy-backup
touch /var/log/hestia-proxy.log
chmod 640 /var/log/hestia-proxy.log

if [ -f "$INSTALL_PATH" ]; then
    cp -p "$INSTALL_PATH" "$INSTALL_PATH.bak.$(date +%Y%m%d-%H%M%S)"
    echo "salinan lama disimpan: ${INSTALL_PATH}.bak.*"
fi

install -m 755 "$SRC" "$INSTALL_PATH"
python3 -m py_compile "$INSTALL_PATH"

echo "OK: terpasang di $INSTALL_PATH"
"$INSTALL_PATH" --help | head -3
