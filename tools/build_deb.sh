#!/bin/bash
# Bangun paket .deb Murup tanpa perlu root.
#   ./tools/build_deb.sh [versi]
# Hasil: dist/murup_<versi>_all.deb
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

VERSION=${1:-$(sed -n "s/^  version: '\([^']*\)',/\1/p" meson.build | head -1)}
if [ -z "${VERSION:-}" ]; then
    echo "Tidak bisa membaca versi dari meson.build" >&2
    exit 1
fi

command -v meson >/dev/null || { echo "meson tidak ditemukan" >&2; exit 1; }
command -v dpkg-deb >/dev/null || { echo "dpkg-deb tidak ditemukan" >&2; exit 1; }

BUILD="$ROOT/build-deb"
PKGROOT="$ROOT/build-deb-root"
rm -rf "$BUILD" "$PKGROOT"
mkdir -p "$PKGROOT/DEBIAN" "$ROOT/dist"

if [ ! -f "$BUILD/build.ninja" ]; then
    meson setup "$BUILD" --prefix=/usr --buildtype=release >/dev/null
fi
DESTDIR="$PKGROOT" meson install -C "$BUILD" >/dev/null

# Jangan ikutkan bytecode / cache Python ke dalam paket
find "$PKGROOT" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$PKGROOT" -name '*.pyc' -delete 2>/dev/null || true

INSTALLED_SIZE=$(du -sk "$PKGROOT/usr" | cut -f1)
sed -e "s/@VERSION@/$VERSION/" -e "s/@INSTALLED_SIZE@/$INSTALLED_SIZE/" \
    debian/control.in > "$PKGROOT/DEBIAN/control"

cp debian/postinst debian/postrm "$PKGROOT/DEBIAN/"
chmod 0755 "$PKGROOT/DEBIAN/postinst" "$PKGROOT/DEBIAN/postrm"

mkdir -p "$PKGROOT/usr/share/doc/murup"
cp README.md "$PKGROOT/usr/share/doc/murup/"
gzip -9 -c debian/changelog > "$PKGROOT/usr/share/doc/murup/changelog.gz" 2>/dev/null || true
cp debian/copyright "$PKGROOT/usr/share/doc/murup/copyright" 2>/dev/null || true

OUT="$ROOT/dist/murup_${VERSION}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$PKGROOT" "$OUT" >/dev/null
echo "Paket dibuat: $OUT"
dpkg-deb -I "$OUT" | sed -n '1,20p'
