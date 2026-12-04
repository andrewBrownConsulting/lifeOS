# Gesture grammar

Each gesture means one thing, and it means the same thing in every app. Apps use gestures instead of
buttons for their actions. Agreed with Andy on 29 Nov 2026.

## The screen has two zones

- **The pad** is the bottom third of the screen. It belongs to the system and works the same in
  every app: the system recognises every Pad gesture and owns up (Back) and down (Home); apps only fill
  in their left and right, their action and long action, and what a slow drag moves, through the core.
- **The content area** is the top two thirds. It belongs to the app, which uses the content verbs
  below.

## Status bar

A thin bar at the top of every screen (y 12, 24 high, small muted type) shows the time on the left and Wi-Fi, connected headphones with their battery, and the phone's battery on the right. On Home the large clock already shows the time, so the bar there shows only the icons. There's no status sheet.

## Keyboard

One universal keyboard: swipe typing, with taps still working. Password fields use plain tapping with no suggestions. The keyboard and the pad share the bottom third. A fast straight flick down that starts on the keyboard's top bar returns to the pad, and on a screen with a text box the box is the Pad's action: a middle tap brings the keyboard back (the Pad hint reads "Type"); quick swipes up and down stay Back and Home (Andy, 1 Dec 2026). There's no mic button: dictation is hold-to-talk on the pad. Speech-to-text runs on the phone (whisper.cpp).

Built 30 Nov 2026 (`phoneos-core` keyboard, shared by Alfred, the Wi-Fi password sheet and the Home Music sign-in):

- **Layout:** 400 x 280: a top bar with three suggestions (the best in bold, in the middle) and a hide ⌄ on the right (only the ⌄ in password fields), three QWERTY rows of 32 x 48 keys with 8 gaps, shift and backspace in the spare ends of the third row, then 123 / space / the field's action (send, join, next, sign in).
- **Swipe:** a trace that starts on a letter and leaves its key by 24 units draws the trail and, on lift, is matched against an English word list built into the shell (about 20,000 words, by frequency). The best word goes in, with a space before it when needed; the strip offers the next two. Tapping a letter straight after a swiped word starts a new word. Backspace right after a swiped word removes the whole word.
- **Taps:** a letter goes in on lift; the strip completes the word being typed, and tapping a suggestion replaces it and adds a space. In message fields the first letter of a sentence is capitalised and a lone "i" becomes "I".
- **Space slide:** sliding along the space bar moves the cursor one character per 10 units; it inserts nothing.
- **Hide:** the ⌄ or a fast straight flick down from the top bar (40 units, at least 0.6 units/ms) hides it; a middle tap on the Pad brings it back. Sending a message hides it too. While it is shown the keyboard is the Pad, so there are no edge taps.

## Content verbs

| Gesture | Meaning |
|---|---|
| **Flick** left or right (fast, decided by speed at lift) | Previous or next *item* |
| **Drag** left or right (slow, finger followed) | Scrub *within* the item |
| **Drag** up or down | Scroll a list directly, with inertia: a fling keeps gliding and slows to a stop. That's pure physics following the finger, with no bounce or overshoot, and state shown through motion. The highlight stays on its item. |
| **Hold** (about 400 ms, highlight shown at once) | Pause or toggle the thing under the finger |
| **Tap** | Open or select, on list items only |
| **Swipe an item left** past a threshold | Remove it |
| **Pull down** at the top of a list | Refresh or rescan |
| **Palm cover** | Momentary pause: music pauses while the screen is covered and resumes when every finger lifts |

## Pad (system)

One mapping for every app and screen (Andy, 1 Dec 2026: "up is back, down is home and left and right
are left to the app. Menus are all the same, with down and up. Middle tap is action and middle hold is
long action"). Each app fills it in through the same `App` methods in `phoneos-core`
(`phoneos_core::app::App`: `back`, `pad_action`, `pad_long_action`, `pad_side`, `pad_hold*`, `pad_drag*`); up and
down are the system's, so they mean the same everywhere.

| Gesture | Meaning |
|---|---|
| **Swipe up**, quickly | **Back**: up one level (what the ‹ Back rows do: Now Playing to the playlist, a photo to its grid, a chat to the chats, a sheet closes). At an app's top level, Back goes Home. On Home it returns to the previous app (nothing if there is none). |
| **Pull up from the bottom edge** | **Home**, from everywhere, at any speed: a touch that starts in the bottom edge zone and moves up; sliding back down before lifting cancels (Andy, 1 Dec 2026). On Home it does nothing. |
| **Swipe down**, quickly | The app's own (`down`); in a note it brings the keyboard back. |
| **Swipe left / right**, quickly | The app's own left and right, only where the app has them (below); otherwise nothing. There is no system-wide left/right any more: no song skip from other apps. |
| **Drag up or down**, slowly | Menus are all the same: it moves the highlight, one row per notch (a row's pitch over the pad gain of 3.5, like turning the iPod wheel). That is the only use of vertical drags in menus. In grids (Home's icons, the Gallery grid) the highlight moves in two dimensions: horizontal travel moves it by column and vertical travel by row, each with its own notch (the cell's pitch over the pad gain), a diagonal drag moves diagonally, and it stops at the grid's edges. Lists stay one-dimensional. Letting go keeps the highlight where it is; it never opens anything. |
| **Drag left or right**, slowly | The app's own scan, where it has one: Music scrubs the song (the pad's width covers the whole song, it seeks when you lift), an open Gallery photo scans the photos, Camera sets the preview gain. |
| **Tap** in the middle | The screen's **action**, at once and never undone: in a menu, open the highlighted item (iPod centre button); on Now Playing, play or pause; Camera, a burst; a screen with a text box, the keyboard; elsewhere the screen's primary action (below). There is no system-wide tap any more (no play or pause from other apps). |
| **Hold** in the middle (400 ms) | The screen's **long action**. Fired on lift when the finger did not move (a long press then a slide is a slow drag, so it still scrubs or moves the highlight): Now Playing toggles the lyrics, and Wi-Fi and Headphones disconnect. Where the hold itself is the action it starts at 400 ms with a buzz: Home selects an app (it moves in two dimensions from the highlight, lift opens it, a palm or second finger cancels), Alfred's conversation is push to talk (red pad with a level meter, music paused, release sends), Camera records video. Menus have no long action yet (Music's remove from a playlist needs an undo first). |
| **Tap on an edge** | A still tap (lifted within 350 ms, moving no more than 12 units: the same thresholds as a Pad tap) in one of four invisible edge zones equals that edge's quick swipe: top = up = Back, bottom = down (the app's), left and right = the app's left and right. The zones are 52 units deep from the drawn Pad's sides and meet along 45-degree diagonals from its corners (picture-frame trapezoids; "Pad zones" version B on the design canvas). The tapped edge glows in its trapezoid for 200 ms, from the input frame. A tap in the middle area is the action. Swipes, drags and holds that start on an edge behave as normal. Camera opts out (the whole Pad is the shutter), as do the keyboard and the sign-in and Wi-Fi password sheets while they are up. |
| **Double-tap** | Nothing while the screen is on (every tap acts at once, so there is no tap undo). With the screen off a pad double-tap still wakes it. |

**Swipe off the Pad cancels actions, not navigation** (Andy, 1 Dec 2026). When the finger leaves the Pad
(above the bottom third) during an action, nothing commits on lift, the Pad turns red with "Cancelled" at
once, and sliding back onto the Pad resumes the action. Actions: scrubbing (the song goes back to where
it was), Camera's gain scan (the old gain comes back), push to talk (nothing is sent), video recording
(the file is discarded: it records to `.mkv.part` and is only renamed to `.mkv` when kept). Content
actions too: a row swipe-to-remove, a seek drag or a flick on the content that slides down into the Pad
lets go of its item until it comes back. Navigation keeps going: highlight drags, Home's hold-select,
quick swipes and taps behave as before when the finger leaves the Pad.

**Keep going at the edge** (Andy, 1 Dec 2026). During a slow navigation drag (a list or grid highlight,
Home's hold-select, the scan in an open Gallery photo), when the finger reaches the Pad's edge in the
direction of travel (within 16 units of it, or past it) the highlight keeps stepping by itself: 6 steps
a second at first, speeding up to 30 over 1.5 s and the further past the edge the finger is (48 units
past is full speed). It stops when the finger moves back inward, lifts, or the end of the list or grid
is reached. The edge in use glows faintly (its trapezoid) while it steps, and the list scrolls to keep
the highlight in view. Never for actions or in Camera.

**Hints** (tenet 4). The Pad always shows faint markers of what each gesture does on the screen: ˄
"Back" at the top (on Home only when there is an app to go back to), ˅ "Home" at the bottom (not on
Home), ‹ › with the app's labels at the sides only where the app uses left and right ("Next" on the
left, "Prev" on the right: an edge's label says what tapping or swiping towards it does), the centre
dot (the pause mark on Now Playing) with the action's label under it ("Open", "Play", "Pause", "Photo",
"Type", "Join", "Connect", "Test") and "Hold: …" for the long action ("Lyrics", "Talk", "Video",
"Select", "Disconnect").

A pad tap never waits to see whether a second tap follows, and nothing undoes it.

## Hardware

| Control | Meaning |
|---|---|
| **Volume keys** | Volume. A press moves one step; holding slides it continuously, speeding up from 30% to 75% a second after 0.25 s. A thin bar flush to the left edge (12 px, white level on black) appears instantly and disappears 1.5 s after the last press, with no fade for now. With the screen off, presses and holds change the volume silently, with no bar and no wake. |
| **Power** press / hold 5 s | Sleep or wake / power off |
| **Power** hold (about 0.5 s) | Summon Alfred, from any screen, screen on or off (it wakes): only the Pad changes (dark amber, amber outline, Listening, the words as you speak, a level meter). Keep holding to talk, release to send. Then the Pad shows your request small in grey and Alfred's reply large; it returns to normal 4 s after the reply or at once on any touch. Music pauses while the mic listens. The exchange is saved in the Assistant chat. A quick press still sleeps or wakes and a 5 s hold still powers off (Andy, 30 Nov 2026). The Pad changes on the frame the hold is recognised and the mic opens about 140 ms later (summon_to_listening_ms, budget 300); the summon also loads Alfred's model and prefills the Assistant chat while you speak |
| **Power** double-press | Play or pause from anywhere, even with the screen asleep |
| **Alert slider** | Playback mode: normal, shuffle, repeat one |

## Rules

1. **Live feedback.** While the finger is down, the screen shows what will happen. Lifting commits
   it, and reversing the motion cancels it. There's no hint text.
2. **No added latency.** A gesture is decided at lift-off from speed and distance, or at the hold
   threshold. Recognition never delays a frame. Palm pause takes effect on the frame it's detected.
3. **Palm detection** uses the touchscreen's contact size (ABS_MT_TOUCH_MAJOR) and contact count,
   read from evdev: one very large contact, or three or more contacts at once. It never triggers on
   a normal fingertip.
4. **Controls stay only for settings**, such as the Wi-Fi on/off switch. Actions are gestures.

## Per app

Home is an app like the others. Its items are the app icons. The Pad rows follow the mapping above;
"—" means the gesture does nothing there.

| | Home | Music | Wi-Fi | Headphones | Alfred | Camera | Gallery |
|---|---|---|---|---|---|---|---|
| Pad up (Back) | Previous app | Up a level (lyrics close first); Home from the top menu or a sign-in sheet's close | Closes the password sheet; else Home | Closes the AirPods card; else Home | Conversation to chats; chats to Home | Home | Photo to grid, grid to its menu, Albums to the top; Home from the top |
| Pad down | — | Home | Home | Home | Home | Home | Home |
| Pad left / right | — | Next / previous song (every Music screen) | Next / previous saved network (connected view) | Next / previous paired device (connected view) | — | — | Next (older) / previous photo (open photo) |
| Pad slow drag | 2D highlight over the icons | Menus: highlight; any screen: horizontal scrubs | Highlight a network | Highlight a device | Chats: highlight | Horizontal: preview gain | Menus: highlight; grid: 2D highlight; photo: horizontal scan |
| Pad tap (action) | Open the highlighted app | Menus: open the highlighted row; Now Playing: play or pause; sign-in: keyboard | Join the highlighted network; connected: speed test; sheet: keyboard | Connect the highlighted device; card: its button | Chats: open the highlighted one; conversation: keyboard | Burst | Menus: open the row; grid: open the highlighted photo; sign-in: keyboard |
| Pad hold (long action) | Select an app (2D, lift opens) | Now Playing: lyrics on or off | Connected: disconnect | Connected: disconnect | Conversation: push to talk | Record video | — |
| Flick | Previous or next app, in the order Home, Music, Headphones, Wi-Fi, Alfred, Camera, Gallery (opens it) | Next or previous song | Next or previous network (connected view) | Next or previous paired device | Flick right in a conversation: back to the chats | | On a photo: next (left) or previous (right) photo; in the menus: left opens the highlighted row, right goes up |
| Drag left/right | | Seek | | | | | |
| Drag up/down | Scroll the icons (when there are more) | Scroll the menus; on Now Playing, scroll the lyrics when they're shown (they follow the song again 3 s after lifting) | Scroll the list | Scroll the list | Scroll the chats or the conversation, with inertia | | Scroll the menus and the grid, with inertia |
| Hold | Toggle the app's main thing: hold Music to play or pause, hold Wi-Fi to turn it on or off, hold Headphones to connect or disconnect | Play or pause | Connect or disconnect the network | Connect or disconnect | Stop the answer while it's being written | | |
| Tap | Open the app | Open or play the item; on Now Playing, tap the art to show the lyrics; tap a synced lyric line to jump to it, tap anywhere else in the lyrics to hide them | Join a network | Pair from the AirPods card | Open a chat (New chat first), the current-chat tile, or the message box | | Open a row, the last-viewed tile, a photo, or ‹ Back |
| Swipe item left | | Remove from a playlist | Forget the network | Forget the headphones | Delete the chat | | |
| Pull down | | Rescan the library | Rescan networks | Search again | | | Refresh from Immich |
| Palm | Pauses music | Pause while covered | Pauses music | Pauses music | Pauses music | Pauses music | Pauses music |

## Alfred

- **Tools:** each app gives Alfred its own tools (Music: play a playlist or an artist, shuffle, pause, resume, next, previous, seek, now playing; Headphones: connect, disconnect, status; Wi-Fi: on/off, status, join a saved network) and the core adds apps.open, volume, screen sleep and battery. Tools and the phone state (playlists, paired headphones, Wi-Fi, the song, volume, battery) go to the Assistant chat, where summons land; other chats stay plain and fast. Irreversible ones (remove a song from a playlist, forget a network or headphones) wait for a spoken or typed yes. No internet tools yet.
- **Voice:** when the volume is on (sink not muted, above 0) Alfred speaks his replies in a British voice (Piper, en_GB-alan-medium, on the phone), sentence by sentence, with the music ducked to 20%; a Pad hold, a power-key summon or a new question stops him. Muted, he only writes.

- **Chats:** the top level, titled Alfred: New chat first, then saved chats, newest first, with their times. A slow pad drag moves the highlight, a pad tap opens it, a pad swipe up (Back) goes Home. The chat you were last in shows as a tile under the list; tapping it opens it.
- **Conversation:** the chat title and the model on top, your bubbles on the right, Alfred's on the left, the answer streaming in with a caret, the message box above the pad. Tap the box, or tap the middle of the pad, for the keyboard. Hold the pad to dictate (it sends on release; sliding off the pad while holding cancels, and nothing is sent). Hold the conversation to stop an answer. Flick right, or a pad swipe up, to go back to the chats.

## Camera

The front (selfie) camera only, as raw as the sensor gives it. The live viewfinder sits above the pad at the sensor's full 4656x3496 array (3:4 upright, never cropped or stretched) and is mirrored like a mirror; saved photos and videos are not mirrored.

- **Pad tap (anywhere: Camera has no edge zones, the whole Pad is the shutter):** a burst of 8 full-resolution frames at the sensor's 30 fps (about 0.27 s), exposure locked, saved as raw DNGs in `~/Pictures/PhoneOS-YYYYMMDD-HHMMSS/frame-01.dng` to `frame-08.dng`. No sound and no flash: a small thumbnail of the first frame with an 8 sits top right for 2 s. The burst is never undone.
- **Pad hold:** records video for as long as the finger stays down (the long-hold buzz is the start cue; the pad turns red with the elapsed time) and saves `~/Videos/PhoneOS-YYYYMMDD-HHMMSS.mkv` (H.264, Opus from the mic) on release; it is written as `.mkv.part` and renamed when kept. Sliding off the pad shows Cancelled, and lifting there discards the video; sliding back on keeps it. Music pauses while recording and resumes after.
- **Pad scan left/right (slow drag):** preview gain, 1x to 32x in stops (80 points per stop), default 4x. A readout at the top left of the viewfinder always shows it and turns solid while you scan, with a bar along the bottom of the viewfinder. Sliding off the pad puts the old gain back. It brightens the preview only; photos and videos stay as the sensor gives them.
- **Pad swipe up (Back) or down:** Home. The camera is powered off whenever the app is closed or the screen is off.

## Gallery

Built 30 Nov 2026 (`app-gallery`), for Andy's Immich server (LAN first, the public address when the LAN doesn't answer; testing mode pins the LAN). Its menus use the core's menu kit (`phoneos-core` `menu.rs` and `ui/menu.slint`), shared with Music.

- **Menu:** the top level, titled Gallery: All photos, Albums, Favourites and Recent, each with its count, and no Back row (a pad swipe up here goes Home). Albums lists Immich's albums (cover, name, count) under a ‹ Back row. Favourites are the photos starred in Immich; Recent is the newest 30 days. Every list below the top starts with ‹ Back and opens with the highlight on its first real row. The last photo you looked at shows as a tile under the menus; tapping it opens it again. A slow pad drag up or down moves the highlight one row per notch, a pad tap opens the highlighted row, tap a row to open it, drag to scroll with inertia, pull down to refresh.
- **Grid:** the photos of what you opened (all, an album, favourites or recent), newest first, as square thumbnails in three columns under a ‹ Back row showing its name. Videos carry a small play mark. Drag to scroll with inertia, pull down to refresh, tap a thumbnail to open it, tap ‹ Back or swipe up on the pad to go back to the menu. A slow pad drag moves a highlight over the thumbnails in two dimensions (a column per notch of horizontal travel, a row per notch of vertical travel, diagonally for a diagonal drag, stopping at the grid's edges; it starts from the last highlight or the first visible thumbnail). Letting go keeps the highlight (Andy: "when we let go we shouldn't open the picture"); a pad tap opens it. Coming back from a photo highlights that photo.
- **Photo:** the photo fitted above the pad (the thumbnail at once, the preview as soon as it's decoded); videos show their poster frame. Flick left for the next (older) photo, right for the previous one. A slow pad drag left or right scans through the photos live, one per notch (Home's icon pitch over the pad gain, about 26 units; right is older), showing the cached preview or the thumbnail until the preview is decoded; lifting keeps the photo you stopped on, and at the pad's edge the scan keeps going by itself. A quick pad swipe left or right, or a tap on the left or right edge, is the next or previous photo. A pad swipe up goes back to the grid. A pad tap does nothing here.
- **Pad:** Gallery's left and right are the photos' (on an open photo). Markers: Back and Home everywhere, the centre dot with "Open" on the menus and on the grid once something is highlighted, Next and Prev at the sides on a photo.
- **Sign in:** with no token the sheet opens with the keyboard (email, then password); a wrong password shows the server's message. Only the access token is kept (`~/.config/PhoneOS/immich`, mode 600), and a 401 opens the sheet again.
- **Offline:** the newest photos' previews and thumbnails stay on the phone (`~/.local/share/PhoneOS/gallery/`), up to 10 GiB, oldest evicted first, so they open without a network; older photos stream when opened. The albums list and every opened album's contents are cached there too. When Immich can't be reached, photos without a copy on the phone and albums never opened are greyed and ignore taps (like offline playlists). Background downloads run one at a time and pause in testing mode.

## Music lists

- **Back row:** every Music list below the top menu starts with a "‹ Back" row in the normal row
  style. Tapping it goes up one level, like a quick pad swipe up. The top menu has no Back row; a pad
  swipe up there goes Home. A list opens with the
  highlight on its first real item; a slow pad drag can move it up onto Back, and a pad tap there goes
  back. Back can't be swiped away and isn't counted (Andy, 30 Nov 2026).
- **Now Playing:** pad tap plays or pauses, a pad hold (lifted without moving) shows or hides the karaoke lyrics when the song has them (a long press then a slide still scrubs), pad left and right skip, a pad swipe up goes back to the playlist (closing the lyrics first). While the lyrics are open, scrubbing moves them to the line at the scrub point.
- **Lyrics stay up:** once the lyrics are open they stay open from song to song. A song without lyrics shows its art, and the next song with lyrics shows them again. The next song's lyrics are fetched ahead (Andy, 30 Nov 2026).
- **Offline:** when Home Music can't be reached, playlists and their songs come from the on-disk
  cache. A playlist shows its songs with a copy on the phone first, in playlist order and playable,
  then the rest greyed out at the bottom. Greyed songs ignore taps and next/previous skips them. The
  next request that reaches the server puts lists back in normal order; nothing polls.

## Screen off

Gestures keep working with the screen off, so music can be controlled without looking at the phone.
Built 30 Nov 2026 in the Rust shell: the touch thread reads the touchscreen straight from evdev while
the screen is off, so nothing depends on the compositor delivering touches to a dark output.

| Gesture (screen off, content area) | Action | Haptic |
|---|---|---|
| Drag up or down | Volume | One tick per step, a rising buzz at the limit |
| Flick left or right | Next or previous song | Double tick |
| Hold | Play or pause | Long buzz |
| Palm cover | Pause while covered | Long buzz |
| Pad double-tap | Wake the screen (the only double-tap left: with the screen on there is none) | Tick |

- **Haptics:** only long holds vibrate, screen on or off, as one buzz at 80% strength (100% makes a harsh sound). Everything else is silent: taps, swipes, flicks, volume, palm (Andy, 30 Nov 2026).
- **Testing mode:** while `/tmp/phoneos-testing` exists (`scripts/testing.sh on`) nothing vibrates, the clock reads "Testing" with the test step and last frame time, a "Testing" banner sits under the status bar and the physical touchscreen is ignored: only injected test touches count, each drawn as a dot while down. Holding a finger on the banner for 2 s ends testing mode, as does 30 minutes without test activity; ending restores the volume, Wi-Fi, Bluetooth, page and song saved on entry. `scripts/perf.sh` sets it for its scenarios (Andy, 30 Nov 2026).
- **Pocket guard:** touches are ignored while the proximity sensor is covered. The sensor is reached
  through the Sensor Core (libssc's `ssccli`), and it only runs while the screen is off. Screen-off
  gestures also need a clean, deliberate motion: a flick needs at least 64 units at 1 unit/ms, a
  volume drag only starts after 24 units, a second finger or a palm cancels the gesture, and a finger
  that was already down when the screen went off is ignored until it lifts.
- **Power:** the backlight goes off at once and the shell draws nothing while the screen is off; the
  touchscreen keeps reading. 5 s later the panel itself powers down (KMS DPMS), which saves about 46 mA
  of USB input. A touch on the pad while it is off powers the panel back up behind the black backlight
  (5 s later it goes off again), so a pad double-tap wake shows the screen in about 28 ms; a power-key
  wake waits for the panel and shows it in about 85 ms, inside the 100 ms budget. A power-key wake in
  the 0.23 s while the panel is powering down waits for that to finish (140 to 190 ms measured). 10 s
  after the screen goes off, if nothing is playing, downloading or uploading and no computer is attached
  over USB, the phone suspends fully (s2idle). The power key, the RTC, the charger, the hall sensor and (until item 18) the modem and DSPs can wake it:
  a power press resumes and lights the screen in about 0.7 s (the kernel resume takes 0.6 s of that);
  any other wake goes back to sleep 3 s later. While suspended, touches, the pad double-tap, screen-off
  holds and the volume keys do nothing (the volume keys are not wake sources in the device tree).
- **Tests** run the gestures with the screen off and check the haptic and music results
  (`scripts/perf.sh`, scenario "screen-off"). KPIs: screen-off gesture to action, screen-off gesture
  to haptic, frames drawn while the screen is off, and pad double-tap to screen lit.
