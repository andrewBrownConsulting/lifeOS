#!/bin/sh
SSH=${SSH:-$HOME/LocalStorage/PhoneOS/scripts/ssh.sh}
args=
for arg in "$@"; do
	args="$args '$(printf %s "$arg" | sed "s/'/'\\\\''/g")'"
done
"$SSH" "python3 - $args" <"$(dirname "$0")/testmode_phone.py"
status=$?
if [ $status -eq 2 ]; then
	echo "usage: testmode.sh test on|off|status | open APP | tool APP NAME [JSON] | mark | log [MARK] [PATTERN] | wait MARK PATTERN [SECONDS] | state" >&2
fi
exit $status
