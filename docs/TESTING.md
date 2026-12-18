# Testing

The commands below run from `os/` (the scripts cd there themselves).

Everything goes through `scripts/phone.sh` (run `scripts/phone.sh` alone for the usage). A typical run:

    scripts/phone.sh test on                 # snapshot Wi-Fi, Bluetooth, volumes, sink, focus, screen, music, EQ
    M=$(scripts/phone.sh mark)
    scripts/phone.sh open gallery            # prints how long until the app painted
    scripts/phone.sh pad wheel 2 wait 0.5 tap
    scripts/phone.sh wait-log $M "send wheel" 10
    scripts/phone.sh screenshot out/gallery.png
    scripts/phone.sh tool Music now_playing
    scripts/phone.sh alfred-eval --only dylan
    scripts/phone.sh perf --seconds 10
    scripts/phone.sh test off                # puts all of it back; says what it couldn't

Test mode restores play/pause but not which songs are queued, and an open Settings keeps its EQ in memory.

scripts/phone.sh is the single entry point for driving and checking the phone from the Mac.

## Input and screenshots

- `scripts/phone.sh screenshot [file]` runs grim on the phone and saves the PNG on the Mac (default out/screen.png), printing the path.
- Everything else is one input sequence: phone.sh copies scripts/phone_input.py to /tmp on the phone and runs it as root.
  It makes a real-looking touchscreen (`phoneos-test-input`) and keyboard (`phoneos-test-keys`) with py3-evdev UInput,
  each once per run (about 1.2 s while Sway picks it up), so put several gestures in one call:
  `scripts/phone.sh pad tap wait 0.5 wheel 2 key power double`.
  The words `touch`, `pad` and `key` switch what the following commands mean; a sequence starts in `touch`.
  Commands are 0.3 s apart (longer than the Pad's 250 ms double-tap wait); add `wait SECONDS` for more.
- touch, in screen pixels (1080x2280): `tap X Y`, `doubletap X Y`, `swipe X1 Y1 X2 Y2 [MS]` (300 ms),
  `drag X1 Y1 X2 Y2 MS` (stays still 150 ms before lifting, so no fling), `hold X Y MS`,
  `holdslide X Y HOLDMS X2 Y2 MOVEMS`, `trace MS X1 Y1 X2 Y2 ...`, `circle CX CY R TURNS MS [ccw]`.
- pad: real touches on the Pad (y 1520..2280) timed against os/pad.py's constants:
  `tap`, `hold [MS]` (700), `confirm [MS]` (1600, past the 1 s ring), `back` / `down` / `left` / `right` (300 px in 100 ms),
  `home` (from the bottom edge), `tap-left` / `tap-right` / `tap-up` / `tap-down` (edge taps; the Pad names them),
  `navigate down,down,right` (hold, then one NOTCH per step, with a sharp hook at each corner so turns never start the wheel;
  at most 4 net steps up or down and 7 left or right stay on the Pad), `slide FRACTION [slow]` (of the Pad's width, negative is left;
  slow stays under FAST), `wheel TURNS [ccw] [SECONDS]` (radius 200 px, 1 s a turn; the first 150° only starts the wheel),
  `tapslide FRACTION` (zoom: a tap, then a slide of FRACTION of the Pad's height, up is positive; needs the app's `zoom` state),
  `pan DX DY [SECONDS]` (slow drag in screen pixels; the app gets half that in pan:dx:dy, which is in GTK pixels).
- key: `power|volup|voldown [MS]` (80 ms; `key power 1500` summons Alfred) and `power double`.
- Each command prints `<monotonic> phone_input.py <mode> <command> <args>`, the same clock and shape as
  ~/.local/state/phoneos-v2.log, so the two sort together.

## Test mode and log helpers (scripts/testmode.sh)

Runs from the Mac over scripts/ssh.sh; the phone side is scripts/testmode_phone.py, piped to `python3 -` each time.

- `test on` snapshots what a test may change into /tmp/phoneos-test.state: Wi-Fi radio and connection, Bluetooth power and
  connected devices, every sink's volume and mute, the default sink, the focused workspace and app, screen power and touch,
  Music's play state (through its now_playing tool) and ~/.config/phoneos/eq.json, then logs "test on". An existing
  snapshot is never overwritten, so a crashed run can still be put back.
- `test off` restores all of it (eq.json is applied live through sound.py), logs "test off" and lists anything it could not restore.
  `test status` shows the snapshot.
- `open APP` focuses or launches an app and prints how long until it logged "shown".
- `tool APP NAME [JSON]` calls an app's Alfred tool and prints the answer (launches the app if it is not running).
- `mark` prints the log's line count; `log [MARK] [PATTERN]` prints lines after it (default: the last 40), `wait MARK PATTERN [SECONDS]`
  blocks until a matching line appears (exit 1 after SECONDS, default 10).
- `state` prints Wi-Fi, Bluetooth, volume, default sink, focused app, screen and battery.

Lines written to the log go through `swaymsg exec echo`, because sway holds the log open without O_APPEND and a direct
append would be overwritten by the next app line.

## Alfred evaluation

`scripts/alfred_eval.py` (on the Mac) sends each request in `tests/alfred_cases.json` to Alfred's `ask` action
over D-Bus, the same path a summon takes after transcription, so no speech is needed. It reads Alfred's lines in
~/.local/state/phoneos-v2.log until `summon reply` (60 s at most) and scores the first `tool <name> <args> on <App>`
against the case: the tool name (null: no tool may be called) and each expected argument as a case-insensitive
substring. It prints a table (ok, BAD: right tool wrong args, FAIL), the pass rate and latency (ask to reply), notes
which brain answered (phone or home), and writes out/alfred-eval-<timestamp>.json.

    scripts/alfred_eval.py                  # every case except the dry ones
    scripts/alfred_eval.py --only music     # cases whose text contains "music"
    scripts/alfred_eval.py --all --min 0.9  # dry cases too; exit 1 below 90 %

Alfred must be running with the `ask` action deployed. The tools really run (music plays, volume changes, apps
open) and Alfred speaks each reply. Cases marked `"dry": true` (take_photo, new_note, wifi_off, join_wifi,
disconnect_wifi, disconnect_headphones, set_volume 0 or 100) are only sent with --all.

## Performance report (scripts/perf.sh)

`scripts/perf.sh [--seconds N] [--launch] [--battery MINUTES]` copies scripts/perf_phone.py to
/tmp/phoneos-v2-perf on the phone, runs it there as root in the background (so the USB cable can be pulled
during a drain run) and polls until it finishes. It prints a one-line summary and saves the full report to
out/perf-<timestamp>.json.

- Memory: RSS, PSS and swap per process (our apps by script name, llama-server and whisper-server by port,
  sway, wvkbd-phoneos, pipewire, pipewire-pulse, wireplumber) and total/available memory and swap.
- CPU: per-process CPU % of one core over `--seconds` (default 10, leave the phone alone), busy % of all
  cores, load average, and mean/max frequency per cluster.
- Battery: capacity, status, plugged, current, voltage and draw in W (positive = taken from the battery).
  `--battery MINUTES` samples every 10 s and reports mean draw, %/h, mAh used and hours to empty; unplug
  the phone first (the report counts plugged samples). Reach it over Wi-Fi with
  `PHONEOS_HOST=192.168.1.112 scripts/perf.sh --battery 30`, or pull the cable after it starts and plug it
  back in to collect the result.
- `--launch`: for Camera, Gallery, Notes, Wifi, Headphones, Music, Alfred and Settings, focuses Home, then
  times a cold start (`swaymsg "workspace <app>; exec ..."`, only if the app is not running) and a warm
  focus (`swaymsg [app_id=...] focus`) to the app's next `shown` log line. It opens apps and leaves them
  running; it never kills anything.

## Virtual machine

`scripts/vm.sh` runs postmarketOS aarch64 in QEMU on the Mac (V1's virtual phone base image, `~/LocalStorage/PhoneOS/out/vphone/base`), with V2 deployed into it by the normal deploy. Use it for app, gesture and Alfred-tool work; performance is measured on the phone only (perf refuses a vm), and it has no modem, camera, Bluetooth, real audio or sensors.

    scripts/vm.sh create dev && scripts/vm.sh start dev
    scripts/vm.sh run dev scripts/deploy.sh full     # once per new vm (installs the packages), then plain deploy
    scripts/vm.sh view                               # use every running vm live at http://127.0.0.1:8799/
    scripts/vm.sh run dev scripts/phone.sh pad tap   # any phone script, pointed at the vm
    scripts/vm.sh stop dev | destroy dev | list

Texts runs against the vm's own conduit: `scripts/vm.sh run dev scripts/phone.sh texts-fixture` makes a DM from Sam and a
Family group (with Mum, back-dated messages and a photo; a second run does nothing), and
`... texts-fixture say sam|mum TEXT [family]` posts a message as them (Sam to the DM, or to Family with `family`; Mum to Family).

Mail runs against the vm's own dovecot and an SMTP sink: `scripts/vm.sh run dev scripts/phone.sh mail-fixture` seeds a
mailbox and signs Mail in as andy@phone.test; `... mail-fixture say sam TEXT` delivers a message, `break` / `fix` changes the
password, `smtp off|on` stops or starts the sink and `ls INBOX|Sent` lists a folder. Contacts and Calendar test against a
Radicale server installed in the vm only (not on the apk line).

The view is live: a click or drag on the screen is a finger (os/scripts/vm_live.py runs a uinput touchscreen and the power and
volume keys in the vm, fed over one SSH stream), the stroke is drawn over the screen with its gesture and speed, and the
Power, Vol - and Vol + buttons are held as long as you hold them.

Alfred works as on the phone: the base has the models, and `start` copies Alfred's voices from the phone once (cached in out/vm/alfred). Instances live in out/vm/<name> (a copy-on-write overlay; SSH from port 2301 up). The display is software rendered.
