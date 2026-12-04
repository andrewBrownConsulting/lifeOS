#!/bin/sh
set -e
cd "$(dirname "$0")/.."
HOME_DIR=$PWD/out/vm
BASE=${VM_BASE:-$HOME/LocalStorage/PhoneOS/out/vphone/base}
SSH=$HOME/LocalStorage/PhoneOS/scripts/ssh.sh

die() { echo "vm: $*" >&2; exit 1; }
need() { [ -n "$1" ] || die "name missing"; case "$1" in *[!A-Za-z0-9_-]*) die "bad name: $1" ;; esac; D=$HOME_DIR/$1; }
running() { p=$(cat "$HOME_DIR/$1/pid" 2>/dev/null) && ps -p "$p" -o command= 2>/dev/null | grep -q "^qemu-system-aarch64 -name vm-$1 "; }
on() { n=$1; shift; PHONEOS_HOST=127.0.0.1 PHONEOS_PORT=$(cat "$HOME_DIR/$n/port") "$@"; }

case "$1" in
create)
	need "$2"
	[ ! -e "$D" ] || die "$2 exists"
	[ -e "$BASE/rootfs.img" ] || die "no base image at $BASE"
	base=$(cd "$BASE" && pwd -P)
	port=2301
	while cat "$HOME_DIR"/*/port 2>/dev/null | grep -qx $port || nc -z 127.0.0.1 $port 2>/dev/null; do port=$((port + 1)); done
	mkdir -p "$D"
	echo $port >"$D/port"
	echo "$base" >"$D/base"
	qemu-img create -q -f qcow2 -b "$base/rootfs.img" -F raw "$D/disk.qcow2"
	echo "created $2; next: scripts/vm.sh start $2 && scripts/vm.sh run $2 scripts/deploy.sh full"
	;;
start)
	need "$2"
	[ -f "$D/disk.qcow2" ] || die "no vm $2 (scripts/vm.sh create $2)"
	running "$2" && { echo "$2 is running"; exit 0; }
	base=$(cat "$D/base")
	rm -f "$D/qmp.sock"
	qemu-system-aarch64 -name "vm-$2" -M virt -accel hvf -cpu host -smp "${VM_CPUS:-4}" -m "${VM_MEMORY:-6144}" \
		-kernel "$base/vmlinuz" -initrd "$base/initramfs" \
		-append "root=/dev/vda rw console=ttyAMA0 quiet loglevel=3 vphone.name=$2" \
		-drive "if=none,id=disk,file=$D/disk.qcow2,format=qcow2,discard=unmap,cache=writeback" \
		-device virtio-blk-pci,drive=disk \
		-netdev "user,id=net,hostfwd=tcp:127.0.0.1:$(cat "$D/port")-:22" -device virtio-net-pci,netdev=net \
		-device virtio-gpu-pci,xres=1080,yres=2280 -device virtio-rng-pci \
		-display none -monitor none -serial "file:$D/serial.log" \
		-qmp "unix:$D/qmp.sock,server,nowait" -pidfile "$D/pid" -daemonize
	i=0
	until on "$2" "$SSH" -o ConnectTimeout=1 true 2>/dev/null; do
		running "$2" || die "qemu exited; see $D/serial.log"
		i=$((i + 1)); [ $i -lt 90 ] || die "no ssh after 90 s; see $D/serial.log"
		sleep 1
	done
	if ! on "$2" "$SSH" 'test -s ~/.local/share/alfred/voices/en_GB-alan-medium.onnx'; then
		if [ ! -d "$HOME_DIR/alfred/voices" ]; then
			echo "fetching Alfred's voices from the phone (once)"
			mkdir -p "$HOME_DIR/alfred.part"
			"$SSH" 'tar -c -C ~/.local/share/alfred voices' | tar -x -C "$HOME_DIR/alfred.part"
			mv "$HOME_DIR/alfred.part" "$HOME_DIR/alfred"
		fi
		tar -c -C "$HOME_DIR/alfred" voices | on "$2" "$SSH" 'mkdir -p ~/.local/share/alfred && tar -x -C ~/.local/share/alfred'
	fi
	echo "$2 is up (ssh port $(cat "$D/port"))"
	;;
stop)
	need "$2"
	running "$2" || { echo "$2 is not running"; exit 0; }
	on "$2" "$SSH" -o ConnectTimeout=2 "echo 147147 | sudo -S -p '' sh -c 'fstrim /; poweroff'" >/dev/null 2>&1 || true
	i=0; while running "$2" && [ $i -lt 30 ]; do sleep 0.5; i=$((i + 1)); done
	running "$2" && kill "$(cat "$D/pid")"
	rm -f "$D/pid" "$D/qmp.sock"
	echo "$2 stopped"
	;;
destroy)
	need "$2"
	[ -d "$D" ] || die "no vm $2"
	"$0" stop "$2"
	rm -rf "$D"
	echo "$2 destroyed"
	;;
list)
	for d in "$HOME_DIR"/*/; do
		[ -f "$d/disk.qcow2" ] || continue
		n=$(basename "$d")
		printf '%-12s %-8s port %s\n' "$n" "$(running "$n" && echo running || echo stopped)" "$(cat "$d/port")"
	done
	;;
run)
	need "$2"
	running "$2" || die "$2 is not running"
	n=$2; shift 2
	on "$n" "$@"
	;;
ssh)
	need "$2"
	n=$2; shift 2
	on "$n" "$SSH" "$@"
	;;
log) need "$2"; cat "$D/serial.log" ;;
view) VM_HOME=$HOME_DIR exec python3 scripts/vm_view.py ;;
*)
	cat >&2 <<'EOF'
usage: scripts/vm.sh create|start|stop|destroy|log NAME
       scripts/vm.sh list | view                        view: watch every running vm at http://127.0.0.1:8799/
       scripts/vm.sh run NAME COMMAND ...               run a phone script against the vm, e.g.
                                                        scripts/vm.sh run dev scripts/deploy.sh full
                                                        scripts/vm.sh run dev scripts/phone.sh pad tap
       scripts/vm.sh ssh NAME [COMMAND]
Performance is measured on the phone only; perf refuses a vm.
EOF
	exit 2
	;;
esac
