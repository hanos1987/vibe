#!/bin/sh
# What -o makes on a Mac: a new program can be run by whom the umask allows, and a pipe keeps its mode.
#   sh tests/macos_output_mode.sh VIBEC [RUNNER]      RUNNER starts a Mac program elsewhere than on a Mac
# On a Mac the program that was there is removed first (macOS remembers its signature), so its mode is not kept.
# Every file is in a folder of the test's own; nothing here names a file in /dev as the output.
V=$1; R=$2
D=$(mktemp -d "${TMPDIR:-/tmp}/out-mode.XXXXXX") || exit 1
trap 'rm -r "$D"' EXIT
printf '<<"std.vibe"\n@! () s64 {\n  ps("hello\\n")\n  ^ 0\n}\n' > "$D/hello.vibe"
bad=0
mode () { stat -f %Lp "$1" 2>/dev/null || stat -c %a "$1"; }
case $(uname) in Linux) mode () { stat -c %a "$1"; };; esac
same () { if [ "$2" = "$3" ]; then echo "ok   $1: $2"; else echo "FAIL $1: $2, not $3"; bad=1; fi; }

# umask, the mode of a file that was there (-: none), the mode after
while read -r mask before after; do
  p=$D/p.$mask.$before
  [ "$before" = - ] || { echo old > "$p"; chmod "$before" "$p"; }
  (umask "$mask"; $R "$V" "$D/hello.vibe" -o "$p" < /dev/null) || bad=1
  same "umask $mask, before $before" "$(mode "$p")" "$after"
  same "  it runs" "$($R "$p" < /dev/null)" hello
done <<T
022 - 755
077 - 700
027 - 750
022 644 755
077 644 700
022 755 755
T

mkfifo "$D/pipe" && chmod 600 "$D/pipe"
cat "$D/pipe" > "$D/got" &
$R "$V" "$D/hello.vibe" -o "$D/pipe" < /dev/null || bad=1
wait
same "a pipe keeps its mode" "$(mode "$D/pipe")" 600
same "  the program came through" "$(wc -c < "$D/got" | tr -d ' ')" "$(wc -c < "$D/p.022.-" | tr -d ' ')"
# a link to a program, by a relative and an absolute way: the link stays, the program behind it is the new one
mkdir "$D/sub"; ln -s sub/two "$D/one"; ln -s "$D/real" "$D/sub/two"; echo old > "$D/real"
$R "$V" "$D/hello.vibe" -o "$D/one" < /dev/null || bad=1
same "a link stays a link" "$(readlink "$D/one") $(readlink "$D/sub/two")" "sub/two $D/real"
same "  the program behind it is new" "$($R "$D/real" < /dev/null)" hello

same "--run" "$(umask 077; $R "$V" "$D/hello.vibe" --run < /dev/null)" hello
exit $bad
