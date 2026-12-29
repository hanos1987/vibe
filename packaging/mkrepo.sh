#!/bin/sh
# Build an APT repository so users can run `sudo apt install vibe`.
#
#   packaging/mkrepo.sh                       unsigned (needs [trusted=yes])
#   packaging/mkrepo.sh --sign <gpg-key-id>   signed, the normal case
#
# The repo is for amd64, the architecture of the vibe package (see mkdeb.sh). For a scratch test:
#   VIBE_DEB_OUT=/some/folder VIBE_REPO_OUT=/some/folder packaging/mkrepo.sh
# reads the .deb from the first folder and writes the repo into the second, not packaging/.
#
# Upload packaging/apt/ to a static host, e.g. https://example.org/vibe/apt
# Then, on a user's machine:
#
#   curl -fsSL https://example.org/vibe/apt/vibe.gpg \
#     | sudo tee /usr/share/keyrings/vibe.gpg >/dev/null
#   echo "deb [signed-by=/usr/share/keyrings/vibe.gpg] \
#     https://example.org/vibe/apt stable main" \
#     | sudo tee /etc/apt/sources.list.d/vibe.list
#   sudo apt update && sudo apt install vibe

set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
REPO="${VIBE_REPO_OUT:-$HERE/apt}"
DEBS="${VIBE_DEB_OUT:-$HERE/out}"
SIGNKEY=""
ORIGIN="${VIBE_ORIGIN:-vibe}"
SUITE="${VIBE_SUITE:-stable}"

while [ $# -gt 0 ]; do
    case "$1" in
        --sign) SIGNKEY="$2"; shift 2 ;;
        -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "mkrepo.sh: unknown option $1" >&2; exit 2 ;;
    esac
done

command -v apt-ftparchive >/dev/null 2>&1 || {
    echo "mkrepo.sh: apt-ftparchive is required (apt install apt-utils)" >&2
    exit 1
}

VIBE_DEB_OUT="$DEBS" sh "$HERE/mkdeb.sh" >/dev/null
DEB="$(ls -1 "$DEBS"/vibe_*_amd64.deb | tail -1)"

rm -rf "$REPO"
mkdir -p "$REPO/pool/main/v/vibe" "$REPO/dists/$SUITE/main/binary-amd64"
cp "$DEB" "$REPO/pool/main/v/vibe/"

cd "$REPO"
apt-ftparchive packages pool > "dists/$SUITE/main/binary-amd64/Packages"
gzip -9kfn "dists/$SUITE/main/binary-amd64/Packages"

RELCONF="$(mktemp)"
trap 'rm -f "$RELCONF"' EXIT
cat > "$RELCONF" <<CONF
APT::FTPArchive::Release::Origin "$ORIGIN";
APT::FTPArchive::Release::Label "VIBE";
APT::FTPArchive::Release::Suite "$SUITE";
APT::FTPArchive::Release::Codename "$SUITE";
APT::FTPArchive::Release::Architectures "amd64";
APT::FTPArchive::Release::Components "main";
APT::FTPArchive::Release::Description "The VIBE programming language";
CONF
apt-ftparchive -c "$RELCONF" release "dists/$SUITE" \
    > "dists/$SUITE/Release"
rm -f "$RELCONF"

if [ -n "$SIGNKEY" ]; then
    rm -f "dists/$SUITE/Release.gpg" "dists/$SUITE/InRelease"
    gpg --default-key "$SIGNKEY" -abs -o "dists/$SUITE/Release.gpg" \
        "dists/$SUITE/Release"
    gpg --default-key "$SIGNKEY" --clearsign -o "dists/$SUITE/InRelease" \
        "dists/$SUITE/Release"
    gpg --export "$SIGNKEY" > "$REPO/vibe.gpg"
    echo "signed with $SIGNKEY; public key written to apt/vibe.gpg"
else
    echo "NOT signed. Users must add [trusted=yes] to their sources line,"
    echo "which apt warns about. Re-run with --sign <key-id> for a real repo."
fi

echo "repository built at $REPO"
find "$REPO" -type f | sed "s|^$REPO|  apt|" | sort
