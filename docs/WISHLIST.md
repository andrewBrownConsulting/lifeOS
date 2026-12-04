# Wishlist

Things we want but have not built, newest first. Each says why it waits.

- **Swipes on navigate screens** (4 Dec 2026): on this branch's Pad experiment (2076de5, Andy) a swipe on a list or grid
  is one step that way, sent as drag-<way> then drag-end, so list screens have no left/right/down actions: Mail, Calendar
  and Contacts tell a swipe from a slow drag by that pair (self.moves), Clock moved its list actions into the detail
  screens. If the experiment is dropped, delete the self.moves guards.
- **Clock** (4 Dec 2026, left out of v1 to ship sooner): vibration with the ring (feedbackd); the power key snoozes a
  ring; an RTC wake once the phone suspends (rtcwake from ~/.cache/phoneos/clock-next); a supervisor that restarts Clock;
  stopwatch and world clocks; choosing the sound or a song and the snooze length; bedtime; skipping one occurrence and
  holidays; Calendar reminders through Clock; a second-by-second countdown in the bar (statusbar.py polls every 2 s).
- **Calendar** (4 Dec 2026, left out of v1 to ship sooner): moving or retiming repeating events and making new ones;
  reminders while the phone sleeps (RTC wake, with Clock) and notification banners (mako, with Texts); invitations (iTIP);
  subscribed webcal calendars (vdirsyncer http storage); Google Calendar (OAuth client); a month and week view;
  restoring a calendar removed on the server from ~/Calendar/.trash; tasks (VTODO).
- **Contacts** (4 Dec 2026, left out of v1 to ship sooner): calling and SMS from a contact (waits for the SIM); photos;
  Google contacts (OAuth client); sync with the app closed (a timer shared with Calendar); groups, merging duplicates,
  sorting by surname; .vcf import and sharing a vCard in Texts; names in Texts and Mail; address rows that open Maps and
  email rows that open Mail; an Alfred undo longer than the 6 s banner.
- **Mail** (4 Dec 2026, left out of v1 to ship sooner): OAuth sign-in (Outlook, Microsoft 365, Google Workspace);
  push (IMAP IDLE) and banners; attachments (save, open in Files, attach from Gallery); links (needs a browser) and
  one-tap unsubscribe; several accounts, offering ~/Mail-<email> back on signing in again; other folders and server search;
  an outbox that sends when the network returns (msmtpq); drafts on the server; HTML with images per sender; PGP.
- **Authenticator** (4 Dec 2026, left out of v1 to ship sooner): importing Google Authenticator exports
  (otpauth-migration); export as QR codes and an encrypted backup; an app lock or a passphrase on otp.json; renaming
  and reordering; Steam Guard; typing a code into the focused field; codes from SMS (needs the SIM); choosing which
  older deleted account to restore from the Pad. The front-camera scan is untested until it runs on the phone.
- **Maps** (4 Dec 2026, left out of v1 to ship sooner): spoken turn-by-turn, re-routing and arrival; offline vector
  maps (PMTiles on the home server); self-hosted Nominatim and Valhalla; beaconDB Wi-Fi positioning (opt-in); accuracy
  circle and heading; renaming places; "Here" with a street address; public transport (Transitous); routes to contacts and
  the next event's place; stopping tile fetches once offline; a Pad route with no fix starting from the last known fix.
- **Files** (4 Dec 2026, left out of v1 to ship sooner): tool_open_file in Gallery, Music and Notes (Files hands over
  as soon as one exists); a PDF view (poppler-glib); thumbnails; move, copy and multi-select; sort; search from the Pad;
  sharing into Texts; a low-storage bar mark with Files closed; network shares (SFTP/SMB) and USB-C storage.
- **USB Stick** (4 Dec 2026, left out of v1 to ship sooner): a CD-ROM mode (lun.0/cdrom with an ISO, to boot a PC
  from the phone); a read-only mode; MTP through umtp-responder for live sharing with Linux and Windows (macOS has no
  built-in MTP). The real gadget is only tested on the phone: the VM kernel has no dummy_hcd or configfs mass storage.
- **The everyday apps** (Andy, 4 Dec 2026): PhoneOS needs users, and users need a phone with no missing basics.
  In order: calls and SMS (ModemManager or oFono); messaging (Matrix, bridged to WhatsApp, Signal and Telegram;
  the EU's Digital Markets Act opens WhatsApp to other clients); a browser (an off-the-shelf engine with a Pad
  shell, which also covers banks, ride-hailing and shops on the web); wallet passes. Each waits only for building. No Waydroid and no Android compatibility layer, ever: apps
  that require Google Play Integrity (banking, payments, government) come to open phones through years of
  pressure on the companies and regulators, never by giving in to Android. Keep a record of which apps lock
  open phones out, so that pressure is concrete.
- **Locked out: WhatsApp** (Andy, 4 Dec 2026): Meta licenses no third-party client for personal accounts.
  Texts uses mautrix-whatsapp, which links as a companion device (against WhatsApp's terms), so a primary phone
  running WhatsApp must come online about every 14 days. The EU's Digital Markets Act forces interoperability
  for messaging services only, and not in the UK. We push for UK interoperability by making noise.
- **Texts** (4 Dec 2026, left out of v1 to ship sooner): linking by QR code (pairing code only today; needs qrencode);
  dictation into the composer on a Pad hold (Alfred's whisper path); marking a conversation unread; notification
  banners (mako with Gio.Notification); playing voice notes and videos (shown as chips today); older history when
  scrolling to the top of a thread (the newest 50 load); SMS through ModemManager as a second source in the same list.

- **Stereo speakers** (Andy, 2 Dec 2026; given up for now): the earpiece (WCD934x RX0, PCM 0, MultiMedia1)
  plays music fine from aplay, but PipeWire prepares the PCM twice and this kernel's q6asm-dai fails the second
  prepare ("Buffer already allocated", DSP error 9), leaving the DSP stream stuck until a reboot. Routing the
  speaker's MultiMedia3 to SLIMBUS_0_RX as well silenced the speaker. Needs a q6asm-dai fix (close before a second
  prepare) or a kernel with it.
- **Voice self-training:** a GPU on the home server to make the nightly training and the 4B model fast.
- **Alfred:** duck the music while Alfred speaks; deleting a photo from Gallery (it has no delete-with-undo yet).
- **Keyboard** (iOS look and behaviour, glide, autocorrect, completion and password fields are done): still missing a blue
  return key that names the action, accent long-press, next-word prediction and the previous word as context for glides (to/too,
  of/off), showing the keyboard when a field that already has focus is tapped (--auto only fires on text-input-v3 enable), the
  input method staying inactive after wvkbd restarts until the field is refocused (wtype fills in), and sending os/session/wvkbd.patch upstream.
- **Microphone after a bad boot:** on boots where SLIMbus logs "QMI wait timeout" every microphone records
  silence until a reboot (not every time: the 2 Dec 02:37 boot logged it and the mics worked). Alfred and Train my voice
  now notice all-zero recordings and say a restart fixes it; recovering without a reboot needs the kernel fix.
- **Rear camera** (disabled, REAR = False in camera.py): the imx519 sometimes times out on its I2C bus when it
  starts streaming and stays broken until a reboot. Needs a kernel or driver fix.
- **Podcasts:** removing ads and sponsor reads that are spliced into the audio: MinusPod or Podly on the home
  server (Whisper transcript + the home llama-server marks the ads), the phone subscribes to its cleaned feed URL;
  downloading episodes for offline listening; a grid of show artwork as in the mockup.
- **Videos** (4 Dec 2026, left out of v1 to ship sooner; design in docs/VIDEOS.md): offline copies (Keep offline /
  Delete download, keep_video_offline) and summarise_video (captions summarised by the home brain into ~/Notes/Videos);
  a live frame that follows the scrub; captions overlay; jumping to a topic and asking about a video from captions;
  PeerTube channels; NewPipe / OPML import; channel groups; auto-download Up next on Wi-Fi while charging;
  "Share to Up next" from Texts and Notes; media keys; live streams.
- **Hardware video decode** (4 Dec 2026): Venus is unusable on this kernel (v4l2vp9dec hangs, v4l2h264dec fails with a
  poll error), so Videos decodes VP9 in software (avdec_vp9, about 4x faster than real time at 720p30). Needs a
  kernel or driver fix; then drop the NONE ranks in videos.py.
- **Notes:** making, renaming and moving folders on the phone (today they come from Alfred or the file system).
