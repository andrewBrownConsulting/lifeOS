# PhoneOS: undo, errors and Pad hints

## 1. Worst failures (ranked)

1. **Videos overwrite each other (certain data loss).** In Camera, two recordings started in the same second get the same file name, and ffmpeg's `-y` overwrites the first. **Fix:** use the burst naming scheme with its `-2` suffix and drop `-y`.
2. **A flick deletes or unpairs at once, with no undo.** The shared core swipe counts a quick flick past 120 units as Remove. Wi-Fi forgets the network and its saved password, Alfred deletes the chat, Music removes the song from the playlist on the server. The Headphones connected screen is worse: a slow drag anywhere on it unpairs, and that takes a re-pair to fix. **Fix:** a pending remove in core with a ↶ chip on the Pad (section 2). Count only a slow drag as Remove. Take Forget off the Headphones connected screen.
3. **A pocket press summons Alfred, and Alfred acts on what he heard.** A 0.5 s power press summons him even while asleep, with no proximity check. Letting go always sends. Alfred's yes check approves "okay never mind". A forget asks about the name you said but deletes the closest fuzzy match. **Fix:** no summon while proximity says near. A palm cover or Pad touch while listening cancels. Accept only an exact short yes. Decide the exact target when the request is held for a yes, and show it on the Pad.
4. **The screen stays on in a pocket with touch live.** There is no idle sleep. Proximity is only watched while asleep. A summon that woke the screen leaves it on. Pocket brushes then play music, skip songs, open apps and forget networks. **Fix:** idle sleep. Treat proximity "near" while the screen is on like a palm cover. A summon that woke the screen sends it back to sleep afterwards.
5. **Failures look like success.** Three cases:
   - **Camera:** a failed recording still shows a red Pad and a running timer. A failed save still shows the "8" thumbnail. Free space is never checked.
   - **Alfred:** a failed send drops the typed message. A model that is broken looks the same as one still loading.
   - **Uploads:** one stray 401 deletes the Immich token, and uploads stop for days with no sign.

   **Fix:** the error model in section 3, plus a status-bar mark for uploads and a free-space check before each burst or recording.
6. **Music skips through every song without sound when streaming fails.** When the session expires or the server returns 5xx, the player moves on every second, makes no sound and keeps the phone from suspending. Sign-in only appears when Playlists is opened. **Fix:** stop after one full pass of the queue, release the suspend hold, show an error mark on Now Playing, and ask for sign-in straight away.
7. **A thumb resting on Wi-Fi or Headphones disconnects.** A hold anywhere on the connected screen disconnects. For Wi-Fi, NetworkManager then stops reconnecting on its own. **Fix:** a hold counts only on the header card. The ↶ chip reconnects. Deactivate the connection instead of the whole device.
8. **Wrong deletes and dead ends.**
   - A saved network whose password changed fails on every tap, and "Try again" just resends the old password.
   - Deleting the Assistant chat quietly turns off Alfred's tools for every later summon until the shell restarts.
   - There is no emergency power-off.

   **Fix:** open the password sheet when a saved network fails with a wrong password. Clear or protect the Assistant chat. Make a 5 s power hold, with a filling ring, power the phone off.

Not ranked, but it blocks the undo model: the `home-swipe` branch deletes the only system undo there is (`LAST_TAP`, the first-tap undo of a Pad double-tap). Music queue undo and Camera burst undo depend on it. Don't merge it without the undo slot in section 2.

## 2. Undo model

**Rule:** a change applies immediately and stays undoable for a few seconds. Ask for confirmation only when an action can't be undone.

- **One undo slot, kept by the core.** It lives in `navigation`, and any app or Alfred tool can fill it: `undo::offer(label, inverse: Box<dyn FnOnce>, ttl)`. Only the newest action counts. When a new one arrives, the old one is committed.
- **What it looks like:** a faint `↶ <object>` chip at the top edge of the Pad, such as `↶ Home-5G` or `↶ Vol 100`. A thin line along it drains over the time left. When it runs out, it fades in 200 ms and the action is committed.
- **Gesture:** a quick swipe right that starts on the chip. Swipe right means "back", so it fits the grammar and doesn't clash with Pad tap, which is play/pause. You get a short buzz, and the object comes back in place. Voice works too: Alfred's `undo` tool calls the same slot.
- **Two kinds of action:**
  - **Held back until the timer ends:** removes and forgets (playlist song, Wi-Fi forget, chat delete, a burst not yet uploaded). The row slides out, but the real call only runs when the chip expires, the screen changes or the screen sleeps. Undo then only has to clear the pending action.
  - **Applied now, with an inverse:** toggles, volume, queue changes, skips, seeks, disconnects, network switches, and every Alfred tool, each of which returns the call that reverses it.
- **How long:**

  | Action | Window |
  |---|---|
  | Remove, forget, delete | 5 s |
  | Toggle, disconnect, volume, Alfred tool | 5 s |
  | Skip, seek | 5 s, plus a faint tick at the old position on the progress bar |
  | Queue replaced | 10 s |
  | Burst or video discard | 10 s, the uploader's settle time |

- **Can't be undone, so hold to confirm** (swipe past the threshold, then hold 400 ms, with a buzz and a filling ring): unpairing headphones, Wi-Fi forget until it is soft (until settings and secrets are snapshotted and can be re-added), and power-off. Sending a message is not undoable: hold to talk can be cancelled by sliding left before you let go.
- **Keyboard:** undo works there too. Keep an edit stack, and undo with a left flick on backspace.

## 3. Error model

**Rule:** an error shows on the thing that failed, the Pad gives a way to retry, and the status bar shows anything that lasts.

- **Where errors show:**
  - **On the item that failed:** danger outline or muted red, plus a mark: a red bubble with ↻, a broken-image mark, a song with a "!", or a toggle that snaps back.
  - **On the Pad:** a red `!` mark and a short reason for the current screen's action, such as a failed recording or an Alfred error. Never a Pad that silently disappears.
  - **In the status bar,** for lasting states: uploads waiting (a count), uploads stuck (outline with "!"), offline or server down, muted, storage low, suspend blocked, Wi-Fi hollow when disconnected. If the battery can't be read, show "?" instead of hiding the icon.
- **Retry:** a Pad tap on an item that failed retries it. Pull down retries a list. Never leave a failure that can't be retried.
- **Text allowed:** state and cause in at most three words, such as `No password`, `Server 502`, `Disk full`, `Mic missing`, `Offline` or `Signed out`. No advice like "Try again" or "Keep the case open". The full back-end error goes to the log only.
- **Rules for the code:**
  - No errors swallowed silently (`let _ =`, `eprintln` alone, `Err(_) => {}`). Each one sends an event that the UI shows.
  - Update the screen only once the action succeeds, or snap it back when it fails.
  - Ignore a single network blip: go offline after two failures, and clear a sign-in token only after a second 401.
  - Writes made while offline (playlist removes, scrobbles) go into a saved queue that replays later, and their rows show a faint "pending" mark.

## 4. Pad hints for power users

- **API:** `App::pad_hints() -> PadHints { tap, hold, up, down, left, right, centre_state }`. Each hint is a mark plus an optional label of one or two words. System draws them, and they are driven by state.
- **How visible:**
  - Marks are always there but faint. Raise their contrast from about 1.5:1 to about 3:1.
  - Labels show for 1.5 s on four occasions: the first five times a screen is opened after a gesture's meaning changes (as tenet 4.6 allows), after a touch that does nothing, while a finger rests on the Pad over 300 ms, and the first time a screen is seen.
  - A touch that does nothing makes the nearest mark pulse.
- **Per screen:**

  | Screen | Pad marks |
  |---|---|
  | Everywhere | ˄ = Home (labelled `Home` until the meaning settles). ‹‹ ›› only while music is playing. Centre mark follows playback (▶ when paused, ⏸ when playing). |
  | Home | Vertical tick pair (slide to pick an app), `2×` = last app |
  | Music menus | Vertical ticks (highlight), dot (tap = open). ˄ only below the top level. |
  | Music Now Playing | Horizontal scrub line with the target time while scrubbing. Shuffle or repeat-one mode mark. ‹‹ ›› |
  | Camera | Shutter ring (tap = burst), red dot (hold = video), ‹ › gain. No ˅, and no edge zones. |
  | Alfred chat | Mic at the centre (hold to talk), ˄ keyboard, ‹ back, ■ while he answers. While recording: ↑ puts the words in the box, ✕ on the left cancels. While listening after a summon: `cover ✕`. |
  | Wi-Fi / Headphones | Vertical ticks plus a dot, using a new Pad highlight. Hold on the header = disconnect. ‹ › on the connected screen to step networks or devices. |
  | Removable rows | A thin trash notch at the right edge. The reveal fills fully at 120 units to show it will commit. |

- **Edge zones** (planned, not built): only if they are drawn as faint ticks and switched off on Camera, the keyboard bar and sheets. Every edge action also goes through the undo chip.

## 5. Roadmap (priority order)

| # | Item | What | Size |
|---|---|---|---|
| 1 | Video name fix | Burst naming scheme, drop `-y` | S |
| 2 | Quick safety fixes | Dismissing touch does nothing else; palm-sized contact isn't a tap; hold only on the header card; Music highlight moves on Tap, not Press; strict yes check; clear the Assistant chat when deleted | S |
| 3 | Pocket guard | Proximity while the screen is on; no summon when near; cancel while listening; summon goes back to sleep; idle sleep | M |
| 4 | Core undo slot and chip | `undo::offer`, ↶ chip, swipe right on it; a slow drag means remove, a flick doesn't. Must land before or with `home-swipe` | M |
| 5 | Held-back removes | Playlist song, chat soft delete, Wi-Fi forget with a settings and secrets snapshot; Headphones forget behind hold to confirm | M |
| 6 | Errors in core | Status-bar marks (uploads, offline, muted, storage, suspend); error events in place of silent `eprintln` | M |
| 7 | Camera save and record errors | Recorder and save failures shown in the UI; free-space check; thumbnail shows the real frame count; burst queue limited to 2 | M |
| 8 | `PadHints` API and hints on every screen | Including fixes for wrong marks: Music ˄, centre mark, Pad contrast | M |
| 9 | Music recovery | Stop the endless skip loop; sign-in on SignIn; saved queue for removes and scrobbles; offline mark; queue undo | M |
| 10 | Alfred tool chips and inverses | Each tool returns its inverse; listen to the `Tool` signal; ramp big volume rises; `undo` tool | M |
| 11 | Alfred send and state | Keep the draft until sent; red bubble with retry; show the `State` event (loading, error); `Heard` always reports a reason | S |
| 12 | Wi-Fi and Headphones recovery | Password sheet for a saved network; cancel a join; connect the new headphones before dropping the old; respawn NetworkManager worker; snap back toggles | M |
| 13 | Keyboard edit stack | Undo with a left flick on backspace; recover a message just sent | S |
| 14 | Emergency power-off | 5 s power hold with a filling ring | S |
| 15 | Volume | Read the real level at start; show mute; cap blind rises with the screen off; flash red on a failed write | S |
| 16 | Gallery cache | No eviction on an empty or much shorter list; broken-image mark with retry | S |
| 17 | Testing mode | Banner fills while held; mute only after the snapshot is saved | S |

Some review claims are only partly checked:
- **Unconfirmed:** the summon-during-answer race in Alfred, the Music burst-save RAM growth, and whether a tap select in Music replaces the queue on `home-swipe`.
- **Planned, not on main:** the edge-zone findings describe work that isn't built yet.

Main code paths: `/Users/andrewbrown/LocalStorage/PhoneOS/shell-rs/crates/phoneos-core/src/gesture.rs`, `/Users/andrewbrown/LocalStorage/PhoneOS/shell-rs/crates/phoneos-core/src/navigation.rs`, `/Users/andrewbrown/LocalStorage/PhoneOS/shell-rs/crates/alfred/src/prompt.rs`, `/Users/andrewbrown/LocalStorage/PhoneOS/shell-rs/crates/app-camera/src/lib.rs`, `/Users/andrewbrown/LocalStorage/PhoneOS/shell-rs/crates/app-alfred/src/alfred.rs`

_Read-only review of main on 1 Dec 2026 (five area reviewers and a synthesis). The home-swipe change removes the double-tap's first-tap undo on purpose, because the double-tap no longer goes Home; the core undo slot (item 4) is still needed for real undo._
