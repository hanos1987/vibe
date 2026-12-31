#!/bin/sh
# VIBE installer for Linux x86-64.
#
#   ./install.sh                      install from a checkout
#   ./install.sh --prefix ~/.local    choose where it goes
#   curl -fsSL <url>/install.sh | sh  fetch and install
#
# Needs git only when fetching. The native compiler and the Linux x86-64
# programs it produces are static executables.

set -eu

REPO="${VIBE_REPO:-https://github.com/hanos1987/vibe.git}"
PREFIX="${VIBE_PREFIX:-$HOME/.local}"

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix) PREFIX="$2"; shift 2 ;;
        --prefix=*) PREFIX="${1#--prefix=}"; shift ;;
        -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "install.sh: unknown option $1" >&2; exit 2 ;;
    esac
done

case "$(uname -s):$(uname -m)" in
    Linux:x86_64) ;;
    *) echo "vibe: the native installer requires Linux x86-64" >&2; exit 1 ;;
esac

SRC=""
CLEAN=""
if [ -f "$(dirname "$0")/vibec" ] && [ -d "$(dirname "$0")/vibelang" ]; then
    SRC="$(cd "$(dirname "$0")" && pwd)"
else
    command -v git >/dev/null 2>&1 || {
        echo "vibe: git is required to fetch the source" >&2; exit 1; }
    SRC="$(mktemp -d)"
    CLEAN="$SRC"
    echo "fetching $REPO"
    git clone --depth 1 --quiet "$REPO" "$SRC"
fi

SHARE="$PREFIX/share/vibe"
BIN="$PREFIX/bin"
[ -x "$SRC/bin/vibec" ] || "$SRC/vibec" --version >/dev/null
mkdir -p "$SHARE" "$BIN"
# A link there is replaced, and what it points to stays as it is. What is neither a file nor a link stays, too.
for f in "$SHARE/vibec" "$SHARE/bin/vibec" "$BIN/vibec"; do
    if [ -L "$f" ]; then
        rm "$f"
    elif [ -e "$f" ] && [ ! -f "$f" ]; then
        echo "install.sh: $f is not a file; nothing installed there" >&2; exit 1
    fi
done

rm -rf "$SHARE/vibelang"
cp -R "$SRC/vibelang" "$SHARE/vibelang"
# Install the native compiler next to its launcher and standard library.
cp "$SRC/vibec" "$SHARE/vibec"
mkdir -p "$SHARE/bin"
cp "$SRC/bin/vibec" "$SHARE/bin/.vibec.new"
chmod +x "$SHARE/bin/.vibec.new"
mv -f "$SHARE/bin/.vibec.new" "$SHARE/bin/vibec"
for f in SPEC.md README.md LICENSE; do
    [ -f "$SRC/$f" ] && cp "$SRC/$f" "$SHARE/$f"
done
[ -d "$SRC/examples" ] && { rm -rf "$SHARE/examples"; cp -R "$SRC/examples" "$SHARE/examples"; }
chmod +x "$SHARE/vibec"
find "$SHARE" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

cat > "$BIN/vibec" <<EOF
#!/bin/sh
exec "$SHARE/vibec" "\$@"
EOF
chmod +x "$BIN/vibec"

[ -n "$CLEAN" ] && rm -rf "$CLEAN"

echo "installed vibec to $BIN/vibec"
echo "language reference: $SHARE/SPEC.md"
echo "examples:           $SHARE/examples"

case ":$PATH:" in
    *":$BIN:"*) ;;
    *) printf '\nadd it to your PATH:\n    export PATH="%s:$PATH"\n' "$BIN" ;;
esac

printf '\ntry it:\n'
printf '    cat > hello.vibe <<%s\n' "'EOF'"
printf '@! () s64 {\n'
printf '  $ s %%Str = "hello from VIBE\\n"\n'
printf '  \\1(1, s.p, s.n)\n'
printf '  ^ 0\n'
printf '}\n'
printf 'EOF\n'
printf '    vibec hello.vibe -o hello && ./hello\n'
