#!/bin/sh
# Build every downloadable artifact for a VIBE release.
#
#   packaging/release.sh
#
# Produces, in packaging/out/:
#   vibe-<version>.tar.gz        source tarball (contains install.sh)
#   vibe_<version>_amd64.deb     Debian/Ubuntu package (x86-64)
#   SHA256SUMS                   checksums for all of the above

set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
VERSION="$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$ROOT/vibelang/cli.py")"
OUT="$HERE/out"
mkdir -p "$OUT"

echo "VIBE $VERSION"

# --- source tarball ---------------------------------------------------------
STAGE="$(mktemp -d)"
DIR="$STAGE/vibe-$VERSION"
mkdir -p "$DIR"
for item in vibelang vibec bootstrap examples tests bench tools packaging \
            README.md SPEC.md LICENSE install.sh install.ps1; do
    [ -e "$ROOT/$item" ] && cp -R "$ROOT/$item" "$DIR/"
done
rm -rf "$DIR/packaging/out" "$DIR/packaging/apt"
find "$DIR" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
find "$DIR" -name '*.pyc' -delete 2>/dev/null || true
find "$DIR" -name '*.bin' -delete 2>/dev/null || true
rm -f "$OUT/vibe-$VERSION.tar.gz"
tar -C "$STAGE" -czf "$OUT/vibe-$VERSION.tar.gz" "vibe-$VERSION"
rm -rf "$STAGE"
echo "  source tarball"

# --- debian package ---------------------------------------------------------
sh "$HERE/mkdeb.sh" >/dev/null
echo "  debian package"

# --- checksums --------------------------------------------------------------
cd "$OUT"
rm -f SHA256SUMS
# shellcheck disable=SC2035
sha256sum *.tar.gz *.deb > SHA256SUMS
echo
echo "artifacts in $OUT:"
ls -1sh *.tar.gz *.deb 2>/dev/null | sed 's/^/  /'
echo
cat SHA256SUMS
