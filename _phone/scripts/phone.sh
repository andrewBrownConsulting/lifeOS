#!/bin/sh
set -e
HERE=$(dirname "$0")
SSH=${SSH:-$HOME/LocalStorage/PhoneOS/scripts/ssh.sh}
PASSWORD=${PHONEOS_PASSWORD:-147147}

case "$1" in
screenshot)
	out=${2:-$HERE/../out/screen.png}
	mkdir -p "$(dirname "$out")"
	"$SSH" 'export XDG_RUNTIME_DIR=/run/user/$(id -u); WAYLAND_DISPLAY=$(cd $XDG_RUNTIME_DIR && ls -t wayland-[0-9] | head -1) grim -' >"$out.part"
	mv "$out.part" "$out"
	echo "$out"
	;;
pad | key | touch | wait | tap | doubletap | swipe | drag | hold | holdslide | trace | circle)
	"$SSH" "cat >/tmp/phone_input.py && echo $PASSWORD | sudo -S -p '' python3 -I /tmp/phone_input.py $*" <"$HERE/phone_input.py"
	;;
test | open | tool | mark | log | wait-log | state)
	[ "$1" = wait-log ] && shift && set -- wait "$@"
	exec "$HERE/testmode.sh" "$@"
	;;
swipes)
	"$SSH" "cat >/tmp/swipes_phone.py && echo $PASSWORD | sudo -S -p '' python3 -I -u /tmp/swipes_phone.py ${2:-60}" <"$HERE/swipes_phone.py"
	;;
texts-fixture)
	shift
	args=$(for a; do printf "'%s' " "$(printf %s "$a" | sed "s/'/'\\\\''/g")"; done)
	"$SSH" "cat >/tmp/texts_fixture.py && echo $PASSWORD | sudo -S -p '' python3 -I /tmp/texts_fixture.py $args" <"$HERE/texts_fixture.py"
	;;
mail-fixture)
	shift
	args=$(for a; do printf "'%s' " "$(printf %s "$a" | sed "s/'/'\\\\''/g")"; done)
	"$SSH" "cat >/tmp/mail_fixture.py && echo $PASSWORD | sudo -S -p '' python3 -I /tmp/mail_fixture.py $args" <"$HERE/mail_fixture.py"
	;;
alfred-eval)
	shift
	exec python3 "$HERE/alfred_eval.py" "$@"
	;;
perf)
	shift
	exec "$HERE/perf.sh" "$@"
	;;
*)
	cat >&2 <<'EOF'
usage: phone.sh screenshot [file]                  grim on the phone, saved on the Mac (default out/screen.png)
       phone.sh [touch|pad|key] COMMAND ... [pad|touch|key COMMAND ...]   one sequence, one device each
touch (screen pixels, 1080x2280): tap X Y | doubletap X Y | swipe X1 Y1 X2 Y2 [MS] | drag X1 Y1 X2 Y2 MS
       | hold X Y MS | holdslide X Y HOLDMS X2 Y2 MOVEMS | trace MS X1 Y1 X2 Y2 ... | circle CX CY R TURNS MS [ccw]
pad:   tap | hold [MS] | confirm [MS] | back | home | down | left | right | tap-left | tap-right | tap-up | tap-down
       | navigate [STEP,STEP,...] (up/down/left/right) | slide FRACTION [slow] | wheel TURNS [ccw] [SECONDS]
       | tapslide FRACTION | pan DX DY [SECONDS]
key:   power|volup|voldown [MS] | power double
any:   wait SECONDS
test:  test on|off|status  (snapshot the phone's state, restore it afterwards)
apps:  open APP | tool APP NAME [JSON] | state | mark | log [MARK] [PATTERN] | wait-log MARK PATTERN [SECONDS]
swipes [SECONDS]: measure real swipes on the touchscreen (distance, time, speed at the Pad's decision point)
eval:  alfred-eval [--only TEXT] [--all] [--min 0.8]      perf: perf [--seconds N] [--launch] [--battery MINUTES]
e.g.   phone.sh pad tap wait 0.5 wheel 2 key power double
EOF
	exit 1
	;;
esac
