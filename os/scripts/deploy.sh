#!/bin/sh
set -e
cd "$(dirname "$0")/../.."
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/apps/icons" "$STAGE/session"
cp os/*.py os/*.txt apps/*/phone/*.py apps/*/phone/*.tools.json apps/*/phone/*.txt "$STAGE/apps/"
cp os/icons/*.svg "$STAGE/apps/icons/"
cp os/session/* "$STAGE/session/"
find apps/*/phone -maxdepth 1 -type f ! -name '*.py' ! -name '*.json' ! -name '*.txt' -exec cp {} "$STAGE/session/" \;
SSH=${SSH:-$HOME/LocalStorage/PhoneOS/scripts/ssh.sh}
FULL=$(test "$1" = full && echo 1 || true)
SUDO='echo 147147 | sudo -S -p ""'
tar -c -C "$STAGE" apps session | "$SSH" "rm -rf /tmp/v2 && mkdir /tmp/v2 && tar -x -C /tmp/v2 && $SUDO sh -c '
apk add -q sway grim adwaita-icon-theme gtk4-layer-shell networkmanager libcamera-ipa py3-libcamera py3-numpy py3-gobject3 gtk4.0 gst-plugins-base gst-plugins-good gst-plugins-bad gst-plugins-ugly gst-plugins-rs-gtk4 gst-libav libglycin wtype font-dejavu build-base wayland-dev libxkbcommon-dev pango-dev py3-cairo pipewire-filter-graph pipewire-filter-graph-builtin py3-rapidfuzz py3-evdev llama.cpp llama-server whisper.cpp whisper-server py3-onnxruntime espeak-ng conduit mautrix-whatsapp yt-dlp yt-dlp-ejs yt-dlp-ejs-rt-quickjs nodejs sound-theme-freedesktop vdirsyncer py3-vobject py3-icalendar libshumate geoclue modemmanager exfatprogs util-linux-misc losetup psmisc zbar imagemagick imagemagick-jpeg wl-clipboard libcamera-gstreamer shared-mime-info isync msmtp notmuch w3m && apk upgrade -q yt-dlp yt-dlp-ejs &&
{ cmp -s /tmp/v2/session/wvkbd.patch /usr/local/lib/phoneos/wvkbd.patch || ( rm -rf /tmp/wvkbd && mkdir /tmp/wvkbd && cd /tmp/wvkbd && wget -qO w.tgz https://git.sr.ht/~proycon/wvkbd/archive/v0.21.tar.gz && echo \"891eeb14ba7c93a08e6dac8d534656d0ca67f150b3d9bd51da51186f8a4637c68d412a1091aba0449bac7da43afabcef00355dba0d6ddaaacc241b604be14bb1  w.tgz\" | sha512sum -c -s && tar -xzf w.tgz && cd wvkbd-v0.21 && patch -sp1 </tmp/v2/session/wvkbd.patch && cp keymap.mobintl.h keymap.phoneos.h && make -s LAYOUT=phoneos wvkbd-phoneos && install -Dm755 wvkbd-phoneos /usr/local/bin/wvkbd-phoneos && install -Dm644 /tmp/v2/session/wvkbd.patch /usr/local/lib/phoneos/wvkbd.patch ); } &&
mkdir -p /home/user/.cache/phoneos/gallery && chown -R user /home/user/.cache/phoneos &&
rm -rf /usr/local/share/phoneos-v2 && install -Dm644 -t /usr/local/share/phoneos-v2 /tmp/v2/apps/*.py /tmp/v2/apps/*.tools.json /tmp/v2/apps/*.txt /tmp/v2/session/sway.config && install -Dm644 -t /usr/local/share/phoneos-v2/icons /tmp/v2/apps/icons/*.svg &&
rm -f /etc/pipewire/pipewire.conf.d/speaker-eq.conf && install -Dm755 /tmp/v2/session/phoneos-v2-session /tmp/v2/session/phoneos-v2-reload -t /usr/local/bin &&
install -Dm755 /tmp/v2/session/phoneos-v2.initd /etc/init.d/phoneos-v2 &&
install -Dm644 /tmp/v2/session/geoclue-maps.conf /etc/geoclue/conf.d/90-phoneos-maps.conf &&
install -Dm755 /tmp/v2/session/mail-sync -t /usr/local/bin &&
install -Dm755 /tmp/v2/session/texts-setup -t /usr/local/sbin && { /usr/local/sbin/texts-setup || echo texts-setup failed >&2; } &&
install -Dm755 /tmp/v2/session/usb-stick -t /usr/local/sbin && install -Dm440 /tmp/v2/session/usb-stick.sudoers /etc/sudoers.d/zz-phoneos-usb-stick && install -Dm755 /tmp/v2/session/usb-stick.initd /etc/init.d/usb-stick && { rc-update -q add usb-stick default || true; } && rc-service usb-stick restart &&
rm -f /etc/sudoers.d/phoneos-reboot && install -Dm644 /tmp/v2/session/90-phoneos-flash.rules /etc/udev/rules.d/90-phoneos-flash.rules && { chmod 666 /sys/class/leds/*:flash/brightness /sys/class/backlight/*/brightness 2>/dev/null || true; } &&
if rc-service phoneos status >/dev/null 2>&1; then rc-service phoneos stop; fi; rc-update del phoneos default 2>/dev/null; rc-update add phoneos-v2 default &&
if [ \"$FULL\" ] || ! rc-service phoneos-v2 status >/dev/null 2>&1; then rc-service phoneos-v2 restart; fi' && [ -z \"$FULL\" ] && phoneos-v2-reload; XDG_RUNTIME_DIR=/run/user/10000 python3 /usr/local/share/phoneos-v2/sound.py --restart || true"
