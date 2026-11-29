#!/usr/bin/env bash
# Build a Debian package around the PyInstaller binary.
#
# Usage (from anywhere in the repo):
#
#   packaging/build-deb.sh VERSION [BINARY] [OUTPUT_DIR]
#
# VERSION defaults to config.APP_VERSION when omitted.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

version="${1:-$(.venv/bin/python -c 'import config; print(config.APP_VERSION)' 2>/dev/null || python -c 'import config; print(config.APP_VERSION)')}"
binary="${2:-dist/important-task-manager}"
output="${3:-dist}"

if [ ! -f "$binary" ]; then
    echo "error: $binary not found; run PyInstaller first" >&2
    exit 1
fi

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "error: dpkg-deb is required to build the package" >&2
    exit 1
fi

arch="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
pkg="important-task-manager"
root="build/deb"

rm -rf "$root"
mkdir -p "$root/DEBIAN" \
    "$root/usr/lib/$pkg" \
    "$root/usr/bin" \
    "$root/usr/share/applications" \
    "$root/usr/share/icons/hicolor/scalable/apps" \
    "$root/usr/share/doc/$pkg"

install -m 0755 "$binary" "$root/usr/lib/$pkg/$pkg"
ln -sf "/usr/lib/$pkg/$pkg" "$root/usr/bin/$pkg"

install -m 0644 packaging/important-task-manager.desktop \
    "$root/usr/share/applications/$pkg.desktop"
install -m 0644 packaging/important-task-manager.svg \
    "$root/usr/share/icons/hicolor/scalable/apps/$pkg.svg"
install -m 0644 README.md LICENSE "$root/usr/share/doc/$pkg/"

sed -e "s/@VERSION@/$version/" -e "s/@ARCH@/$arch/" \
    packaging/linux-deb-control > "$root/DEBIAN/control"

mkdir -p "$output"
# xz keeps the archive readable by any tar, unlike zstd on older hosts.
dpkg-deb -Zxz --build --root-owner-group "$root" \
    "$output/${pkg}_${version}_${arch}.deb"
