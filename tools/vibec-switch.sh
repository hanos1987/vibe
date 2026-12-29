#!/bin/sh
# The root launcher always selects native. This tool also offers an explicit Python fallback.
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
case "${1:-}" in
    native)
        exec systemd-run --scope -q -p MemoryMax=6G -p CPUQuota=400% -- "$root/vibec" --version
        ;;
    python)
        shift
        exec python3 "$root/bootstrap/stage0/vibec0" "$@"
        ;;
    status)
        if [ -x "$root/bin/vibec" ]; then
            printf '%s\n' 'vibec runs bin/vibec'
            sha256sum "$root/bin/vibec"
        else
            printf '%s\n' 'vibec will build the compiler from the seed on first use'
        fi
        ;;
    *)
        printf '%s\n' 'usage: tools/vibec-switch.sh native|status|python [COMPILER_ARGUMENTS...]' >&2
        exit 2
        ;;
esac
