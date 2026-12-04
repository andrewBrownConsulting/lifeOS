# lifeOS

PhoneOS (the phone) and HomeOS (the house and the servers it runs on) in one repo, organised by app. An app has a
phone half, a server half if it needs one, and the contract between them; [docs/ROADMAP.md](docs/ROADMAP.md) is the plan.

```
apps/<name>/phone/    the PhoneOS app: <name>.py, <name>.tools.json, its session files
apps/<name>/server/   the Docker service on ubuntu-server (andrew@192.168.1.158), if there is one
os/                   PhoneOS core: pad, statusbar, buttons, phoneos (App base), sound, glide, icons, session, scripts, tests
infra/                landing (HomeOS status page, :3500), storage (the 1 TB USB drive remount)
house/                home-assistant and tv-ready (submodules: Home Assistant installs add-ons from their own repos), blinds
docs/                 mission, wishlist, roadmap, testing, designs
```

Server halves today: alfred/server (brain: llama.cpp Qwen3-4B on :8092; voice-tune: the nightly voice training),
camera/server (photo-enhancer), music/server (home-music submodule, the explo, get_a_song and slskd add-ons),
videos/server (mediaOS, media.andrewb.site, :3400). Each deploys with its own deploy.sh or compose file. Home Assistant
runs on its own VM (192.168.1.216). Not in git: .env files and HomeOS backups (~/LocalStorage/HomeOS/backups).

## PhoneOS

Read [docs/MISSION.md](docs/MISSION.md) first; [docs/WISHLIST.md](docs/WISHLIST.md) holds what we want but have not built. Priority 1 is time to market, priority 2 is performance.
Use off-the-shelf software for everything that is not the Pad, the app screens or the AI tools, and write
the least code possible. No code comments.

- Stack: postmarketOS on the OnePlus 6 (V1's phone and scripts live in ~/LocalStorage/PhoneOS, which is the
  reference for phone access: SSH over USB at 172.16.42.1 or Wi-Fi 192.168.1.112, user `user`, see its
  scripts/ssh.sh and scripts/phone-lock.sh). Session: Sway (off-the-shelf wlroots compositor, configured by text, IPC via swaymsg); the status bar and the Pad are their own programs on the layer-shell (gtk4-layer-shell) with exclusive zones, and apps are separate programs shown full size in the middle (Andy, 1 Dec: start as we mean to continue, use a compositor, don't worry about the cost). Camera: libcamera through
  GStreamer `libcamerasrc`. Apps: Python + GTK4 (PyGObject).
- Programs (os/ for the core, apps/<name>/phone/ for each app): statusbar.py and pad.py (layer-shell bands), buttons.py (power and volume keys from Sway
  nop bindings, screen on or off read from Sway's outputs, the volume bar, volume up + power within 0.6 s = screenshot to ~/Pictures; Sway drops one release
  in a key combo, so combos go by press times), home.py, camera.py, gallery.py, notes.py and podcasts.py
  (apps; podcasts fetches RSS feeds directly, finds shows through the iTunes search API, streams with playbin + scaletempo; sections come from podcast:chapters or the timestamps in the episode notes, swipes left/right skip between them (else back 15 s / forward 30 s), a swipe down lists them with speed and sleep, chapters titled as ads are skipped), settings.py (Train my voice; Sound: a 5-band EQ per output), sound.py (the EQ: PipeWire filter-chain
  smart filters in front of the speaker, wired and Bluetooth sinks, written to ~/.config/pipewire from
  ~/.config/phoneos/eq.json, changed live with pw-cli; the speaker also has a fixed measured correction),
  texts.py (messages: a urllib Matrix client of the local conduit, with mautrix-whatsapp linked by pairing code; set up
  by apps/texts/phone/texts-setup; starts with the session, unread count or "!" in the status bar through ~/.cache/phoneos/bar/Texts),
  videos.py (YouTube channels through yt-dlp and their UULF Atom feeds, no Shorts; uridecodebin3 into gtk4paintablesink,
  SponsorBlock skips with undo, chapters left/right; audio-only in the background, shown through ~/.cache/phoneos/bar/Videos;
  plays through a local chunk proxy that keeps up to 60 min ahead on disk in ~/.cache/phoneos/videos/ahead, deletes what is
  behind, and downloads ahead only on unmetered networks; a swipe down is full screen, hold is the sheet. (Andy, 4 Dec 2026):
  Videos full screen hides the bar and the Pad; a touch shows the time, a swipe on the video or the power key leaves it),
  usbstick.py (USB Stick, Andy 4 Dec 2026: the phone is a USB drive until stopped; a preallocated exFAT image
  /var/lib/usb-stick/stick.img given to the computer as configfs mass storage next to pmOS's NCM in gadget g1, or
  loop-mounted at /media/usb-stick (~/USB Stick links to it) when off, never both; the root helper apps/usbstick/phone/usb-stick
  through sudo (/etc/sudoers.d/zz-phoneos-usb-stick) does every change and writes only root-owned paths (the bar mark
  ~/.cache/phoneos/bar/USB as user); the openrc service usb-stick keeps the state across boots and re-inserts it for the
  next computer; the first start after a boot rebinds the port, so USB networking drops for a second or two, and a
  failed bind takes the stick back out and rebinds),
  clock.py (alarms and timers in ~/.local/share/phoneos/clock.json; starts with the session; a ring wakes the screen, pauses
  the players and plays sound-theme-freedesktop at 70%, restoring the volume after; tap snoozes, a confirm hold stops; each
  alarm remembers the due moment it last handled, so a reload rings again and never twice; next alarm in ~/.cache/phoneos/clock-next),
  agenda.py (Calendar: .ics files in ~/Calendar, CalDAV through vdirsyncer with the account Contacts sets up in
  ~/.config/phoneos/dav.json; starts with the session for reminders (chime + bar mark ~/.cache/phoneos/bar/Calendar);
  Agenda, Day and Event pages, rows changed by turning; repeats shown, only title, place and reminder of a repeat change;
  birthdays from Contacts), contacts.py (vCards in ~/Contacts, CardDAV through vdirsyncer, set up here for Calendar too;
  undo on a swipe right; Import from WhatsApp copies the names and numbers saved in WhatsApp from the bridge's provisioning
  /v3/contacts, skipping numbers already saved), mail.py (one IMAP account: mbsync into the Maildir ~/Mail, notmuch to search, msmtp to send,
  w3m for HTML; apps/mail/phone/mail-sync runs every 5 min under a flock and writes the bar mark; sends wait 6 s for undo; failed
  sends stay as "Not sent" rows and retry after each sync; another address moves the old mail to ~/Mail-<email>),
  authenticator.py (TOTP/HOTP from otpauth URIs in ~/.config/phoneos/otp.json, mode 600; add by front-camera QR scan
  (zbar), the latest picture (zbarimg) or typing; tap copies a paste-once code with wl-copy that clears when it expires;
  codes are never logged), maps.py (libshumate over OSM tiles cached in ~/.cache/phoneos/maps, Nominatim search,
  Valhalla walk/cycle/drive routes, GeoClue position (apps/maps/phone/geoclue-maps.conf); endpoints in ~/.config/phoneos/maps.json,
  places in ~/.local/share/phoneos/places.json; pan mode with tap-slide zoom), files.py (browses home with Gio, delete is
  the freedesktop trash with undo and a Trash screen, emptied after 30 days or by a confirm hold; hands a file to an app
  that has tool_open_file (Notes writes it back only when edited), else the Gio default app),
  phoneos.py (shared: units, style, Sway helpers, the App base). Keyboard: wvkbd 0.21 (off the shelf, virtual-keyboard-v1 + input-method-v2)
  with os/session/wvkbd.patch, built from source by deploy.sh into /usr/local/bin/wvkbd-phoneos only when the patch changes. The patch
  adds layout.phoneos.h / config.phoneos.h (the dark iOS keyboard: rounded light letter keys with a shadow, darker function keys,
  lowercase caps, iOS rows, 123 and #+= layouts that return to letters after space, six emoji pages as a plain grid with a category
  row, the iOS preview balloon on press (none in password fields), a fading blue glide trail instead of tinted keys,
  keys type on release; shift taps once, a double tap within 350 ms locks caps from any state), delete that repeats after 450 ms
  (every 90 ms, words after 20), a space-bar trackpad (hold 350 ms: the keys go blank and the cursor follows), --flick-hide and
  --print-visibility (to upstream). pad.py starts it sized to the Pad's third minus the keyboard bar and reads its -O output:
  \x0e / \x0f shown / hidden, \x11 the text before the cursor (input-method surrounding text), \x12 hint and purpose, \x13 trackpad,
  \x17 a word deleted, a key line with \x10 W H and the touch points. It writes commands to wvkbd's stdin: s1 / s0 set or clear the
  shift latch (auto-capitals), r<n>\t<text> deletes n bytes before the cursor and commits text, f<px> <px/ms> retunes the flick.
  A quick mostly-downward flick (40 units at flick_speed, 1 unit/ms, in Settings > Gestures; or over 13 units at half that speed if
  lifted sooner) starting on any key hides it and types nothing. The App base creates GTK's Wayland input-method context before
  its window shows, because sway never sends enter to a text-input created later on an already focused window. Sway sets repeat_rate 0, so held letters never repeat.
  os/glide.py: FlorisBoard's statistical glide classifier ported to numpy (NOTICE) over os/words-en-gb.txt (os/scripts/words.py:
  wordfreq's top 60k English words in words-gb, CC-BY-SA 4.0), plus Words: noisy-channel autocorrect (rapidfuzz OSA candidates,
  a key-distance cost from the real touch points, frequency rank), contractions (dont, im, i, thats, whos) and completions, conservative on words of five letters or fewer; words learned
  by reverting a correction go to ~/.local/share/phoneos/words.txt. In text fields (not passwords, numbers or no-spellcheck hints)
  pad.py autocorrects on space or punctuation, capitalises sentences, turns a double space into ". ", curls quotes and apostrophes,
  spaces glides automatically (not after an opening bracket or quote); all of this only while the input method is active;
  backspace right after a correction offers the original; the keyboard bar is the iOS predictive bar: three slots with dividers,
  "typed" in quotes, the correction as a pill in the middle, completions or glide alternatives (a tap swaps the word in), the
  handle when empty; swipe down on it hides the keyboard, a short swipe up hides it and sends back, a long pull up past a third
  of the screen goes home; a sideways drag on it moves the text cursor a character per 8 units (cursor:<n>, handled by the App base).
  Apps show and hide it with App.keyboard (SIGUSR2 / SIGUSR1); --auto is on and shows it when a GTK text field
  gains focus (text-input-v3 enable), even without App.keyboard, but a tap in a field that already has focus does not. While it is visible the Pad is hidden, so apps never resize. Notes are Markdown files in ~/Notes. Each app is a Gtk.Application `org.phoneos.<Name>`; the
  Pad talks to the focused app (Sway focus events) over GApplication's standard org.gtk.Actions: it activates
  the `pad` action with the gesture name (back, down, left, right, tap, hold, hold-in, hold-out, hold-end,
  hold-cancel, drag-up/down/left/right, drag-end; home and back are also buttons inside the Pad's left edge, so the Pad is one shell: buttons, then the gesture zones) and shows the app's stateful
  `pad-state` action (a{ss}: up, down, left, right, tap, hold, label, class, edges, confirm, navigate, slide, wheel, zoom, pan, edgetaps: edge taps on the left/right arrive as tap-left / tap-right instead of left / right). class: rec (red,
  Camera), listen (amber, Alfred hearing you), loading (green, a fading line spins round the border). navigate (lists and grids):
  a screen has navigation or hold, never both; with navigate there is no hold and no edge taps, slow drags move the
  highlight at once (drag steps, no glide after lifting), a tap anywhere opens it. Swipe or drag is decided from the speed
  over the first 30 units of movement (swipes above 0.35 units/ms; measured on Andy's thumb: swipes 1.5-2.5,
  scrolls 0.02-0.09), and a swipe stays a swipe. slide: horizontal
  drags stream slide:<fraction> and slide-end:<fraction>:<speed> ("slow": only slow drags, quick swipes stay swipes). Wheel: on screens with navigate or
  wheel, a touch that stays inside a deadzone round where it landed (20 units) becomes the wheel, after resting 250 ms
  or as soon as it circles inside the zone (path over 1.5x the zone); leaving the zone first makes it a scroll or
  swipe, never a wheel; lifting without circling is a tap; tunable in Settings > Gestures (~/.config/phoneos/gestures.json); every 30° is a step, more when spinning fast; clockwise
  sends drag-down, anticlockwise drag-up (a few per notch at most), or wheel-next:<count> / wheel-prev:<count> if
  the app sets wheel; the count grows with spin speed squared and doubles each second of spinning one way (up to
  250 a notch; a pause or reversal resets it); lifting sends drag-end.
  zoom: a centre tap waits 250 ms; a second touch that slides streams zoom:<up fraction> and zoom-end. pan (pan mode,
  e.g. a zoomed photo): every drag, slow or quick, streams pan:<dx px>:<dy px> (moved since the touch began, 1:1) and
  pan-end; only the home pull from the bottom edge and taps stay gestures. With confirm set, a hold must
  be kept until the Pad's border fills (1 s after the hold starts) before the app gets hold; lifting or sliding
  off cancels. Hints are symbolic icon names
  (Adwaita, or os/icons), never words; label is status text. Apps release hardware
  when their window loses focus. Switching is a Sway focus change; each app opens on its own workspace.
- Every app must be entirely usable from Pad gestures and entirely usable through Alfred (Andy, 2 Dec 2026): each feature
  has a gesture path (touch is only a shortcut) and a tool in apps/<app>/phone/<app>.tools.json.
- Universal Alfred: an app declares tools in apps/<app>/phone/<app>.tools.json (name, description, JSON-schema parameters,
  "open" to bring the app forward) and implements tool_<name>(call_id, **args) returning the reply text (or calling
  self.answer(call_id, text) later). Alfred reads every *.tools.json, lets the model pick one, makes sure the app is
  running, activates its `tool` action and waits for `tool-result`. A power-button hold summons Alfred from anywhere;
  its `summon-state` (label, text, class) shows on the Pad over the focused app; a reply (sheet, asked, close) rises as a sheet out of the top of the Pad (a second layer surface, no exclusive zone, up to the status bar): Pad drags scroll it and keep it open, a Pad tap or a tap or swipe down on the sheet's top strip closes it, a blue line round the whole outline of sheet and Pad (each surface draws the shared outline, so it reads as one shape) drains until it closes (the border is where the Pad shows time: confirm fill, loading spin, this countdown); summon states carry no status words, the Pad colour says listening (amber) or thinking (green). Each summon sends only a shortlist
  (the 16 tools whose words best match the request by rapidfuzz token_set_ratio, the focused app's tools and open_app) as
  one-line signatures, and forces the reply through a JSON schema (one listed tool with its own arguments, or {"answer"}) at
  temperature 0, so the prompt stays ~550 tokens however many tools exist; slot 1 (id_slot 1, -np 2) keeps the summon prefix.
  Accuracy comes from tools.json wording: a request must share words with its tool's name or description.
- V1 (~/LocalStorage/PhoneOS) is read-only reference: reuse ideas and, only where off-the-shelf fails,
  small proven pieces of code.

### Designs (kept from V1; the code was scrapped)

- Design system: https://claude.ai/artifact/MiApQFNW9njWLDNgmBHv6Y (tokens: colours, Droid Sans type scale,
  4-unit grid, radii; the three screen bands; Pad, rows, buttons, status bar). Token values are also in
  docs/theme-tokens-V1.slint (design units: 400 wide; the OnePlus 6 is 2.7 px per unit).
- Mockup canvas: https://claude.ai/artifact/EK3vRGxEvByeD3KESXCjRv (Camera, Pad zones B, Headphones v2,
  Keyboard v2 iOS-style row, Notes, Music, Gallery, Alfred summon, Volume, Lyrics).
- Gesture grammar: docs/GESTURES-V1.md (the universal Pad mapping section is current; app details are V1).
- Usability review and the undo / error / Pad-hint models: docs/USABILITY-REVIEW-V1.md.
- VM: os/scripts/vm.sh runs the OS in QEMU on the Mac, watched live in the browser (docs/TESTING.md); performance
  is only measured on the phone.
- Deploy: os/scripts/deploy.sh copies and restarts our programs in place (phoneos-v2-reload: Sway keeps running,
  open apps come back on their workspaces); os/scripts/deploy.sh full restarts the whole session.
