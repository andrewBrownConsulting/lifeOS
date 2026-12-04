# Videos for PhoneOS V2: final design

Mockups: https://claude.ai/artifact/EK3vRGxEvByeD3KESXCjRv#page-2ba6d2a15d12 (Videos page). Status: built (4 Dec 2026), v1; v1.1 and later items are in docs/WISHLIST.md.

## Summary (10 lines)
1. `apps/videos/phone/videos.py` (`org.phoneos.Videos`) is a separate app next to Podcasts, built from the podcast-sibling design (judge totals 91, against 90 for pad-native and 88 for intent-first). It shares its helpers with Podcasts through `phoneos.py`.
2. You follow YouTube channels the way Podcasts follows shows. Home is one finite list: Continue, then Up next, then New (last 7 days). It ends with "That's everything new". Nothing plays by itself and nothing is recommended.
3. Engine: yt-dlp runs as a subprocess, one call at a time. One `-j --sponsorblock-mark` call returns both stream URLs, the chapters and the sponsor segments. Subscriptions are polled from the long-form-only `UULF` Atom feeds, so Shorts never arrive.
4. Player: two `uridecodebin3` branches (VP9 video, Opus audio through scaletempo) feed `gtk4paintablesink`. When the app loses focus it rebuilds with audio only, so playback carries on in the background and the video decoder is still freed.
5. Grafted in from the other designs: a left swipe within 5 s undoes a sponsor skip; theatre view rotated inside the band, which keeps the status bar and the Pad; a scrub overlay; on lists, only the first sideways step of a touch counts; the Shorts cross-check; a Continue section; a rate-limited state.
6. A swipe down on the player toggles full screen, the one screen that hides the bar and the Pad (Andy, 4 Dec 2026); hold opens the sheet, where sleep and theatre live. Theatre is the top row of the sheet and stays on until you turn it off.
7. Alfred gets 8 tools, merged on purpose. Today's 44 tools already take 10.7 KB of JSON in a slot of roughly 4k tokens.
8. v1 is about 690 lines in videos.py, plus a net-zero move of helpers into `phoneos.py`. Offline copies and caption summaries (written to `~/Notes/Videos`) come in v1.1, about 160 lines.
9. The first job on the phone, before any UI: check that Venus decodes VP9 and that gtk4paintablesink renders. A failure there changes the format choice.
10. A fallback that ships in a day: YouTube channels as audio-only shows inside Podcasts (about 120 lines).

---

## 1. Product rules
**What it is.** A player for videos you chose, from channels you follow, used with one thumb or by asking Alfred.

**What it isn't.** No recommendations, related videos, end screens, trending, comments or Shorts player. No view, like or subscriber counts. No Google account and no cookies. No autoplay. No "watched today" readout either: the judges flagged it as self-tracking, so it is dropped.

How it stays out of the attention economy:
- **R1. Home is finite and you build it.**
  - CONTINUE: part-watched videos, newest first, at most 3.
  - UP NEXT: your queue, oldest first. The header shows the count and total time ("· 3 · 41 MIN") so you can plan a session.
  - NEW: unwatched, not dismissed, published in the last 7 days, newest first.
  - End line: "That's everything new". When there is nothing: "Nothing new. Search or ask Alfred."
  - Older videos are only on a channel's page.
- **R2. Discovery only when asked.** Search shows 10 results, with no "load more". You can also open a channel or ask Alfred. Search order is still YouTube's ranking: it is bounded, and accepted for v1.
- **R3. No autoplay.** A video ends on a calm end card: "Finished. Up next: <title> · 12 min, 2 more after it". There is no countdown, and a tap starts the next one. With an empty queue it says "That's your queue done."
- **R4. No Shorts.** Three filters:
  - Subscriptions are polled through `UULF` feeds.
  - Search drops `/shorts/` links and live or upcoming items.
  - An ID that is in RSS but missing from the channel's flat `/videos` list is dropped.
  - A Short opened from a link plays as a normal video.
- **R5. Sponsors are skipped by default.** Skipped: sponsor, selfpromo, interaction, intro, outro, preview. Filler is kept. Each skip is announced on the Pad and can be undone with a left swipe for 5 s.
- **R6. Watched videos leave the lists.** A video counts as watched within 30 s of the end (`DONE_S`), or once it reaches its outro segment. It stays visible as "watched" on its channel page, and tapping it there replays it. Dismissing has an undo row.
- **R7. Your data is yours.** Everything is in plain files: `~/.config/phoneos/videos.json`, `~/Videos/<channel>/` (v1.1) and `~/Notes/Videos/*.md` (v1.1).

## 2. Sources and engine
**Packages** (added to the session's apk list): `yt-dlp yt-dlp-ejs yt-dlp-ejs-rt-quickjs gst-plugins-good-gtk gst-plugins-bad gst-libav`.

**How yt-dlp runs.** Always as a subprocess through `background()`, never more than one at a time. A subprocess keeps crashes and GIL stalls out of the GTK app, avoids bursts that trigger 429s, and lets yt-dlp update on its own. The cost is about 1 s of start-up per call.

| Need | Exact call | Measured in the vm |
|---|---|---|
| Poll a channel | urllib `GET https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{cid[2:]}`. Parse the Atom with ElementTree (~15 lines): `yt:videoId`, `title`, `published`, `media:group/media:description`. If it returns 404, fall back to `?channel_id=` and drop `/shorts/` links. | 0.04–0.36 s, 15 entries, 0 Shorts |
| Durations, and the Shorts cross-check (only for channels with new IDs) | `yt-dlp --flat-playlist -I 1:15 -J --no-warnings https://www.youtube.com/channel/{cid}/videos` | 0.56 s |
| Search | `yt-dlp --flat-playlist -J --no-warnings "ytsearch12:{q}"`. Drop Shorts and items with no duration, keep 10. Entries whose `id` starts with `UC` become channel rows. | 1.1–2 s |
| @handle or URL to channel | `yt-dlp --flat-playlist -I 1:1 -J https://www.youtube.com/@h/videos`, then read `.channel_id` and `.channel` | 0.56 s |
| Resolve | `yt-dlp -j --no-warnings --js-runtimes quickjs --sponsorblock-mark all -f "bv*[height<=720][vcodec^=vp9]+ba[acodec=opus]/18" -- {id}` | ~2–2.6 s |
| Thumbnail | `https://i.ytimg.com/vi/{id}/mqdefault.jpg` (320x180), through Podcasts' `thumb()` sha1 cache | 14 KB |

The resolve call returns `requested_formats[0/1].url` (or `url` for format 18), `chapters`, `sponsorblock_chapters`, `duration`, `channel`, `channel_id`, `description`, `live_status`, `width` and `height`.
- If there are no chapters, Podcasts' `sections()` reads the timestamps in the description.
- yt-dlp's SponsorBlock lookup uses the privacy hash-prefix endpoint (UNVERIFIED that yt-dlp uses it; if not, call `sponsor.ajay.app/api/skipSegments/<sha256[:4]>` directly, measured at 0.13 s, +8 lines).
- The original-language audio filter `ba[acodec=opus][format_note*=original]` is UNVERIFIED. It goes in only after a vm test.

**Caching** (plain files):
- `~/.cache/phoneos/videos/info/<id>.json`: the resolve, trimmed. Metadata is kept for good. Stream URLs are reused until their `expire=` value minus 10 min; they are tied to the IP address.
- `feeds/<key>.xml`: refreshed on focus when older than 30 min, one channel after another.
- `thumbs/`.

**Prefetch.** Resolve in the background, one call at a time, at least 2 s apart:
- the head of Up next and the first Continue item, when the app opens;
- any video row that stays highlighted for 800 ms.

Prefetch hides both the 2.5 s resolve and the 403 that GStreamer gets on fresh URLs for about 3 s (cause unknown).

**Offline (no network, from `Gio.NetworkMonitor`).**
- Lists come from the cache, with the note row "Offline. Lists from 14:02."
- Rows that are not resolved or not downloaded are dimmed. Tapping one gives the Pad label "Needs network".

**Live streams.** Not in v1. If `live_status` is set, the Pad label says "Live videos come later".

**Data file** (saved atomically through `.part`, as Podcasts does):
```json
{"channels":[{"id":"UC…","title":"…"}],"queue":["id"],"dismissed":["id"],
 "progress":{"id":{"at":412.0,"length":1141,"played":false,"when":1764855000}},
 "videos":{"id":{"title":"…","channel":"…","channel_id":"UC…","published":1764800000,"length":1141}},
 "skipkeep":{"id":[88.0]},"theatre":false,"speed":1.0,"now":"id"}
```
`skipkeep` holds the segments you chose to keep with an undo or a Sections tap.

**Errors and what you can do about them:**
- **403 on play:** retry after 1 s, up to 3 times, then re-resolve once.
- **Extraction failed:** in the video area, "YouTube changed and this video won't load. yt-dlp needs updating." Tap retries. The bar mark reads "update needed". The fix is `apk upgrade yt-dlp`, which deploy runs. There is no pip button, because the judges called it a fragile system change made from the UI.
- **429 or "confirm you're not a bot":** "YouTube is limiting this phone. Try again in a few minutes." Cached and resolved videos still play.

## 3. Screens
**Band and grid.** The band is 400 x 526.7 units, starting below the 36-unit status bar (1 unit = 2.7 px). One `Gtk.Stack` holds the pages `home`, `channel`, `search`, `now` and `sheet`. 4-unit grid, margin 24, row radius 12.

**Colours:** bg #0f0f14, surface #1c1c26, track #2a2a38, highlight #1c1c28, text #fff, secondary #b4b4c4, muted #9a9aa8, header #7a7a8c, faint #66667a, accent #3b82f6, danger #f87171.

**Type:** Droid Sans.

**Video row (72 tall):**
- Thumbnail 96x54, radius 8, at x24, centred vertically. A 3-unit accent progress bar sits on its bottom edge when the video is started.
- Text column at x132, 244 wide. Title 16 bold, 2 lines, ellipsized.
- Meta 12 muted, tabular: "Channel · 23 min · 2 d", plus "· watched" where it applies.

**Section headers:** 12 caps, letter-spacing .06em, #7a7a8c, 32 tall.

**Undo row:** 56 tall, accent text "Undo: removed <title>", shown in place of the row for 6 s (`UNDO_S`).

**A. home**
- "Videos" 32/40 bold at x24 y16.
- CONTINUE, then UP NEXT · n · total, then NEW.
- End line "That's everything new", 12 faint, centred, 48 tall, not selectable.
- CHANNELS: rows 56 tall, name 16 plus meta 12 muted ("2 new · 3 d").
- Last row "Find videos" with `system-search-symbolic`.

**B. channel**
- Name 28 bold at x24 y16.
- Its 15 latest long-form videos as video rows.
- Last row "Unsubscribe" in danger colour, followed by an undo row when used.

**C. search**
- Entry 352x48, radius 12, surface colour, at x24 y16. 400 ms debounce (`search_later`).
- Up to 10 rows. Channel rows have the meta "Subscribe" or "Subscribed".
- Note under the results: "10 results. Refine the search for others."

**D. now, portrait**

| y | Element |
|---|---|
| 0 | `Gtk.Picture` 400x225, `content_fit=CONTAIN`, on #000. Shows the thumbnail until the first frame. Scrub overlay (only while sliding): centred, time 28 bold tabular plus chapter title 16 secondary, on rgba(0,0,0,.5), radius 16. |
| 241 | Title 20/26 bold, 2 lines, x24, 352 wide |
| 297 | Channel 16 secondary |
| 325 | `draw_bar`: 352x4 track, white progress, current chapter 6 tall. Skipped segments are 2-unit gaps; a kept segment is drawn #66667a. |
| 337 | Time row 12 tabular: "12:41 · Chapter 3 of 9 · −8:10" (time left at the current speed) |
| 357 | "Now: <chapter> → <next>", 13 muted |
| 385 | Chips 28 tall (pill, #1c1c28 fill, 1-unit #2a2a38 border, 13 bold), shown only when not default: "1.5×", "Sleep 30 min", "Audio only", "Up next 3 · 41 min" |

**D2. now, theatre** (sticky setting `theatre`)
- A small `Gtk.Widget` subclass whose `do_snapshot` translates, rotates by 90° and snapshots the paintable at 526.7 x 296.3. It sits at x51.9 y0, filling the band at 16:9: 1.73x the area of portrait.
- About 25 lines. UNVERIFIED in GTK4. Fallback: `videoflip method=clockwise`, which costs CPU.
- The 52-unit side strips hold the title (13 secondary, rotated) and a 2-unit bar with the time (12 muted, rotated).
- The status bar and the Pad do not change. Turn the phone anticlockwise to watch.
- Pad gestures and hints stay in screen coordinates, so the arrows point the true physical way. pad.py does not change.

**D2b. full screen** (Andy, 4 Dec 2026: Videos full screen hides the bar and the Pad)
- A Pad swipe down (or Alfred's `fullscreen_on`) makes the window Sway fullscreen, which covers the status bar and the Pad; the theatre widget fills the display, rotated to landscape.
- With the Pad hidden, the video takes touches: any touch shows the title, time, clock and progress line for 3 s (always while paused), a tap plays or pauses, and a swipe in any direction leaves full screen. Any power-key press also leaves it (buttons.py sends the `pad` action `windowed`), so Alfred's summon is visible.
- It also leaves on focus loss, the end of the video, an error, audio only or any page change.

**D3. end card**
- The last frame, dimmed to 40%.
- "Finished" 20 bold.
- "Up next: <title> · 12 min" 16 secondary, and "2 more after it" 13 muted. Or "That's your queue done."

**D4. audio only**
- The thumbnail, dimmed to 40%, with `audio-x-generic-symbolic` at 48 units.

**E. sheet** (a list page, like Podcasts `open_sections`), rows 56 tall:
- Theatre: on / off.
- Chapters: time 12 tabular plus title 16. The current one is bold. Sponsor segments are muted, as "Sponsor · skipped · 1:28".
- Speed: cycles 1.0 / 1.2 / 1.5 / 1.8 / 2.0.
- Sleep: cycles off / 15 / 30 / 60 / end of chapter / end of video.
- Audio only: on / off.
- Replay from start.
- Save to Up next, or Remove from Up next.
- Open <channel>, or Subscribe to <channel>.
- v1.1: Keep offline / Delete download, and Summarise to Notes.

## 4. Pad state and gestures
`back` (the Pad's back button or a quick swipe up) and home are universal.

**Lists: home, channel, search, sheet.** `navigate="1"`, so there is no hold, no edge taps, and the wheel moves the highlight.
- **Hint `tap`, by row kind:**
  - video `media-playback-start-symbolic`
  - channel, Find `go-next-symbolic` / `system-search-symbolic`
  - search channel result `list-add-symbolic`
  - search entry `input-keyboard-symbolic`
  - undo `edit-undo-symbolic`
  - unsubscribe, remove `user-trash-symbolic`
  - sheet rows: `view-fullscreen-symbolic` (theatre), `media-playback-start-symbolic` (chapter), `power-profile-performance-symbolic`, `night-light-symbolic`, `audio-x-generic-symbolic`, `media-playlist-repeat-symbolic`, `bookmark-new-symbolic`, `system-users-symbolic`
- **Hint `right`:** `bookmark-new-symbolic`, only on video rows that are not queued. No dead hints.
- **Hint `left`:** `window-close-symbolic` on New and channel rows, `list-remove-symbolic` on Up next and Continue rows.
- **`label`:** "Offline", "Updating channels", or "Needs network".
- **`class`:** `loading` while a feed or search runs.

| Gesture | Effect |
|---|---|
| drag-up / drag-down, wheel | Move the highlight. Resting 800 ms on a video row prefetches it. |
| tap | Video: play (opens `now`). Channel: open it. Find: open search with the keyboard. Channel result: subscribe. Undo: restore. Unsubscribe: do it, with an undo row. Sheet rows act in place; a chapter row seeks there and returns to `now`. |
| drag-right | Add to Up next. Label "Saved to Up next". |
| drag-left | New or channel row: dismiss, with an undo row. Up next or Continue row: remove, with an undo row. |
| back | home → `org.phoneos.Home`; channel and search → home; sheet → now. |

**Once-per-touch rule.** pad.py `travel()` (line 624) emits repeated drag-left/right on slow sideways drift. So only the first sideways step per touch counts, and the rest are ignored until `drag-end`. This takes about 4 lines.

**now (portrait or theatre).** `slide="slow"`, hold enabled. No `zoom` (it would add 250 ms to every tap) and no `edgetaps` (edge taps act as swipes, as in Podcasts).

pad-state:
```
{"tap":"media-playback-pause-symbolic","left":"media-skip-backward-symbolic","right":"media-skip-forward-symbolic",
 "down":"view-fullscreen-symbolic","hold":"view-list-symbolic","slide":"slow","label":"","class":""}
```
- With no chapters, the arrows are `media-seek-backward/forward-symbolic`.
- When paused, tap is `media-playback-start-symbolic`.
- During the 5 s undo window, left is `edit-undo-symbolic` and the label is "Skipped sponsor 0:42".

| Gesture | Effect |
|---|---|
| tap | Play / pause. On an error state: retry. |
| left / right | Previous or next chapter. Previous restarts the current chapter if more than 3 s in. With no chapters, −15 / +30 s. Within 5 s of an auto-skip, left undoes it: seek to the segment start and add the segment to `skipkeep`. |
| slide / slide-end | Scrub, with Podcasts' scale: the Pad's width covers min(duration, 600 s) from the scrub start. The overlay and the label "12:03 / 31:00" show the target. It seeks once on release, and a flick on release is ignored. A live frame that follows the thumb comes later (perf risk on Venus). |
| down | Full screen (D2b). |
| hold | Opens the sheet (sleep, speed, theatre, chapters…). |
| back | To the page it came from. Playback carries on as audio (§7). |

**now, end card:** pad-state `{"tap":"media-skip-forward-symbolic","left":"media-skip-backward-symbolic","down":"view-list-symbolic","label":"Finished"}`.
- Tap plays the next queued video. With an empty queue the tap hint is blank and back goes home.
- Left replays the last chapter, which keeps left's meaning of "previous chapter".
- Down opens the sheet (Replay, Save, Channel).

**Every feature has a Pad path:**

| Feature | Pad path |
|---|---|
| Play | tap a row |
| Queue / unqueue | drag-right / drag-left, or the sheet |
| Dismiss | drag-left |
| Subscribe | search → channel row → tap, or the sheet |
| Unsubscribe | channel → last row |
| Chapters | left / right, or the sheet |
| Scrub | slide |
| Speed, audio only, theatre, sleep | hold opens the sheet |
| Full screen | down; leave with a touch swipe or the power key |
| Sponsor undo | left within 5 s, or tap the segment in the sheet |
| Replay | sheet, or left on the end card |
| Next video | tap on the end card |
| Search | home → Find videos |

## 5. apps/videos/phone/videos.tools.json
I checked the 44 existing tool names (camera, gallery, headphones, home, music, notes, podcasts, texts, wifi). None clash. Eight merged tools add about 1.9 KB.
```json
{
  "app": "Videos",
  "tools": [
    {"name": "find_videos", "open": true, "description": "Search YouTube for videos and show ten on screen; nothing plays. Shorts are left out.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "What to search for"}, "max_minutes": {"type": "integer", "description": "Longest length wanted, in minutes"}}, "required": ["query"]}},
    {"name": "play_video", "open": true, "description": "Play a video: a YouTube link, words from its title, or a followed channel's newest. Leave it out to resume, else start Up next.",
     "parameters": {"type": "object", "properties": {"video": {"type": "string", "description": "A link, title words, or a channel name"}}, "required": []}},
    {"name": "control_video", "description": "Control the playing video: pause, resume, skip seconds, speed, sleep timer, theatre view, full screen or audio only.",
     "parameters": {"type": "object", "properties": {
       "action": {"type": "string", "enum": ["pause", "resume", "skip", "speed", "sleep", "theatre_on", "theatre_off", "fullscreen_on", "fullscreen_off", "audio_only", "picture"]},
       "amount": {"type": "number", "description": "Seconds for skip (negative goes back), speed such as 1.5, minutes for sleep (0 at the end of the video, -1 cancels)"}}, "required": ["action"]}},
    {"name": "video_chapter", "description": "Jump to a chapter of the playing video by title words or number, or next, previous, start; or list to read them out.",
     "parameters": {"type": "object", "properties": {"chapter": {"type": "string", "description": "Chapter words, a number, next, previous, start, or list"}}, "required": ["chapter"]}},
    {"name": "save_video", "description": "Add a video to Up next, take it out, or dismiss a new one. Leave out video for the one playing.",
     "parameters": {"type": "object", "properties": {
       "video": {"type": "string", "description": "A link or words from the title"},
       "action": {"type": "string", "enum": ["add", "remove", "dismiss"]}}, "required": ["action"]}},
    {"name": "up_next", "description": "Say what is in Up next and how long it takes to watch.", "parameters": {"type": "object", "properties": {}}},
    {"name": "new_videos", "description": "Say which videos are new this week from followed YouTube channels, or from one channel.",
     "parameters": {"type": "object", "properties": {"channel": {"type": "string", "description": "A followed channel's name"}}, "required": []}},
    {"name": "follow_channel", "open": true, "description": "Follow or stop following a YouTube channel by name, @handle or link.",
     "parameters": {"type": "object", "properties": {"channel": {"type": "string", "description": "The channel's name, @handle or link"}, "follow": {"type": "boolean", "description": "false to stop following"}}, "required": ["channel", "follow"]}}
  ]
}
```
**How the tools answer.** Replies are one sentence, because Alfred shows and speaks them as they are.
- Anything that searches or resolves answers through `background()` + `self.answer`, well inside `TOOL_S = 20`.
- `find_videos` reply: `Top: "X" by Y, 6 min. 9 more on screen.`
- `play_video` looks in this order: Up next, Continue, New, cache, then a `ytsearch1:` hit. Only an explicit "play" plays a search hit.
- `follow_channel` with a name runs `ytsearch10:` and takes the most common `channel_id` whose uploader matches the name.
- `state_text` and `context`: `Videos: playing "T" by C, 12:41 of 21:40, chapter "Angles", 1.5×, audio only; Up next 3 (41 min)`. This is how Alfred knows what "this video" means.

**v1.1 adds two tools:**
- **`keep_video_offline`** (`video`, `remove`).
- **`summarise_video`.**
  - It replies at once: "Summarising, it'll be in Notes in about a minute."
  - It fetches captions with `--skip-download --write-subs --write-auto-subs --sub-langs en --sub-format vtt`. Only `en`, because `en.*` hit 429.
  - It removes duplicate lines and chunks the text by chapter.
  - It sends the chunks to the home brain (`HOME_BRAIN`, Qwen 3 4B).
  - It writes `~/Notes/Videos/<title>.md` with the link, the chapters and the summary.
  - It does not run on the phone, because a 19-minute transcript is about 4.8k tokens and does not fit the roughly 4k-token slot.

**Later:** jumping to a topic and asking about a video from captions (chapter titles, then keyword overlap, then the model only if both miss).

## 6. Always show state

| State | Pad | Status bar mark `~/.cache/phoneos/bar/Videos` | On screen |
|---|---|---|---|
| Resolving or prerolling | class `loading` | — | thumbnail |
| Buffering more than 300 ms (no `async-done` after load or seek, or a BUFFERING message: UNVERIFIED that uridecodebin3 posts it) | `loading`, label "Buffering" | — | — |
| Playing, app not focused | — | "▶ 8 min left", written every 5 s by `store`, deleted on pause or stop | — |
| Paused while away | label "Paused 12:03" on return | none | — |
| Sponsor skipped | label "Skipped sponsor 0:42" and left = undo, for 5 s | — | gap in the bar |
| Sleep set | label "Sleep 4 min" in the last 5 min | — | chip |
| Audio only | — | — | dimmed thumbnail and chip |
| Offline | label "Offline" on lists | the existing "No Wi-Fi" | note row, dimmed rows |
| Retrying a 403 | label "Retrying" | — | — |
| Extraction failed | label "YouTube changed", tap `view-refresh-symbolic` | "update needed" | message in the video area |
| Rate-limited | label "YouTube limiting" | — | message |
| Downloading (v1.1) | — | "↓ 42%" | chip |

`confirm` is never used: every removal has an undo row.

Podcasts should write the same kind of bar mark (+6 lines).

## 7. Playback architecture
**Pipeline**, built with `Gst.parse_launch`:
```
uridecodebin3 uri={V} ! queue max-size-time=4000000000 ! gtk4paintablesink name=vs
uridecodebin3 uri={A} ! queue ! audioconvert ! scaletempo ! audioconvert ! audioresample ! autoaudiosink
```
- Put `vs.props.paintable` into the `Gtk.Picture` (or the theatre widget) on the main thread.
- There is no `videoconvert`, because it would force a CPU copy of every frame. Add it, or `glsinkbin sink=gtk4paintablesink`, only if caps fail to negotiate (UNVERIFIED).
- In the vm, VP9+Opus prerolled in 0.35–0.51 s and seeked at 1.5x in 0.06–0.8 s.
- Fragmented MP4/H.264 DASH does not seek ("ignoring seek in push mode"), so the format string demands VP9.
- Format 18, and offline files in v1.1, play through `playbin uri=… audio-filter=scaletempo video-sink=gtk4paintablesink`, which is Podcasts' player plus one property.

**Code carried over from Podcasts:** `load(at, video)` (PAUSED, then a cued seek on `async-done`), `position` with `LAND_S`, rate-aware `seek` (FLUSH|KEY_UNIT), `skip`, `toggle`, `speed`, `snooze`, `store` (every 5 s), and the 250 ms `tick` (sponsor skip from `sponsorblock_chapters` minus `skipkeep`, plus Podcasts' ad-title skip; sleep; labels).

**Bus handlers:**
- eos → end card;
- error → 403 retry, else `failed`.

**Hardware decode:**
- Measured on the phone (4 Dec 2026): `v4l2vp9dec` hangs forever on a 720p VP9 clip and `v4l2h264dec` fails with a poll error, so Venus is unusable on this kernel. Software `avdec_vp9` decodes 10 s of 720p30 in 1.5 s (about 390% CPU over that time), fast enough.
- So `GST_PLUGIN_FEATURE_RANK` sets `v4l2vp9dec:NONE,v4l2h264dec:NONE` before `Gst.init`, and decoding is software. Hardware decode waits for a Venus fix (wishlist).
- Fallbacks, in order:
  1. software `vp9dec` at 720p (A75 cores; UNVERIFIED at 2x);
  2. `height<=480`;
  3. Clapper with an HLS H.264 manifest (a second extraction and needs deno; last resort).

**Background audio:**
- On focus loss while playing: note the position, set the pipeline to NULL (frees Venus and GL), and `load(at, video=False)` with only the A branch. In the vm, Podcasts' playbin on the opus URL prerolled in 0.35 s and seeked in 0.08 s. The gap is about 0.5 s (UNVERIFIED as acceptable).
- On focus regain: `load(at, video=True)`.
- If it was paused: NULL.
- The "Audio only" setting uses the same path while focused. It also saves data: roughly 50 MB/h of Opus against about 260 MB/h at 720p.

**Other players:** starting a video calls `pause_music` and `pause_podcast` over org.gtk.Actions. Podcasts and Music call `pause_video` in return (control_video action pause), about 3 lines each.

**Full screen:** Sway fullscreen of the Videos window (D2b), with the theatre widget's rotation; `output transform` is not used, because it breaks `U` and `SCREEN`, which are read once.

**Buffering (4 Dec 2026).** googlevideo throttles any request over 10 MiB to about 2x the bitrate (open-ended ranges, souphttpsrc's single GET, uridecodebin3 `download=true`), while bounded ranges of 10 MiB or less arrive at link speed. So `Buffer` in videos.py is a small HTTP server on 127.0.0.1 that the pipelines play from (`/v`, `/a`, sized by the URL's `clen`; direct URLs if it is missing, and for live). It serves 10 MiB chunk files in `~/.cache/phoneos/videos/ahead`, fetching a missing chunk at once and streaming it as it grows, and a fill thread keeps a rolling window of up to 60 min ahead of the lowest open read (at most 768 MiB per stream, only with 1 GiB free) and deletes chunks more than about 2 min (at least one chunk) behind it. A seek further back streams again. Only streams being read are filled, so background audio only fetches audio. Download-ahead runs only on Wi-Fi: `Gio.NetworkMonitor`'s `network-metered` (NetworkManager counts modem connections as metered) pauses and resumes it live; on mobile data only the chunk being played is fetched. A failed chunk returns its HTTP status (403 still re-resolves; chunk names include the video and `clen`, so a re-resolve keeps them). The folder is wiped at start, on another video and at the end. The progress line (and theatre's) shows the buffered part in grey. In the vm (Q10_srZ-pbs, 33 min, 120 MB): the whole video in about 10 s; a 2 h 6 min lecture held 26 video chunks (about 61 min, 311 MB) and rolled forward after a seek; with googlevideo blocked, playback and seeks inside the buffer carried on, a seek outside it failed with "Couldn't play: Bad Gateway" and retried once the network was back.

## 8. Scope and lines of code
**Shared helpers.** Move `fetch, key, background, label, clock, length, day, stamp, sections, highlight/reveal, draw_bar` and the undo-row base from podcasts.py and music.py into `phoneos.py`. Net change ≤ 0.

**v1, `videos.py` ≈ 690 lines:**

| Part | Lines |
|---|---|
| build and CSS | 60 |
| data and save | 30 |
| Atom feeds, flat cross-check, refresh | 45 |
| home / channel / search lists, undo, once-per-touch | 140 |
| resolve, cache, prefetch, errors | 55 |
| player: pipe, load, seek, rate, skip, background swap, 403 retry, end card | 105 |
| theatre widget and scrub overlay | 45 |
| tick: sponsor skip and undo, sleep, bar mark, state | 65 |
| hints, gestures, slide, sheet | 75 |
| tools | 70 |

Other v1 changes: `videos.tools.json` (~45 lines), `pause_video` calls in Podcasts and Music (~6 lines), a Podcasts bar mark (~6 lines), and the apk list.

**v1.1, ~160 lines:**
- offline download through `Gio.Subprocess` with `--newline --progress-template "download:%(progress._percent_str)s"` and `-o "~/Videos/%(channel)s/%(title)s [%(id)s].%(ext)s"`, keeping sponsors in the file so chapter times and undo stay true; a chip, a bar mark and list marks (+70);
- `summarise_video` to Notes through the home brain (+70);
- tools (+20).

**Later:**
- live frame-follow scrub;
- captions overlay;
- topic jump and ask-about-video;
- PeerTube channels;
- NewPipe / OPML import;
- channel groups;
- auto-download Up next on Wi-Fi while charging;
- "Share to Up next" from Texts and Notes;
- media keys.

**v0 option.** YouTube channels as audio-only shows in Podcasts: ~120 lines, about a day.

## 9. Risks and open questions
1. **Venus VP9 and gtk4paintablesink are UNVERIFIED.** Measure on the phone first, about 1 hour with a 20-line script. If both fail, it is software decode at 480p.
2. **YouTube fragility:** PO tokens, bot checks, 429s per IP. Mitigations: RSS polling, one yt-dlp call at a time, prefetch only after an 800 ms rest, visible errors, and `apk upgrade` on deploy. No cookies, because they need a Google account. It breaks YouTube's terms, in the same grey zone as WhatsApp, with no account to ban.
3. **Alfred context budget.** 44 tools (10.7 KB) plus 8 more, against a slot of probably 4096 tokens (`-c 8192 -np 2`, alfred.py:110). Measure prompt tokens in the llama-server log before merging. If it is over, raise `-c` (UNVERIFIED: about 460 MB for +4096 tokens) or merge Podcasts' tools the same way.
4. **The 403 on fresh URLs** has an unknown cause. Prefetch and retry should cover it.
5. **The UULF feed is undocumented** (verified today; 404s were reported in Dec 2025). The fallback is `channel_id` feeds plus the `/shorts/` and flat-list filters.
6. **Theatre rotation widget** (snapshot.rotate with a paintable) is UNVERIFIED. The fallback `videoflip` costs CPU.
7. **The background swap gap** of about 0.5 s is UNVERIFIED as acceptable.
8. **Battery cost** of 720p VP9 streaming is UNVERIFIED.

## Decisions for the owner
1. **Large view:** decided (Andy, 4 Dec 2026): theatre inside the band, and full screen on a swipe down as a deliberate exception.
2. **Hold on the player:** decided: the sheet (sleep is in it).
3. **Ship order:** v0 (audio inside Podcasts, 1 day), or go straight to v1 (~690 lines)? **Recommend v1 directly**, but measure Venus first.
4. **Summaries leave the phone for the home brain** (your own hardware). Acceptable? **Recommend yes, in v1.1.**
5. **Background play by default when you leave the app** (shown in the bar)? **Recommend yes**, as Podcasts does.
6. **Default skips:** sponsor, selfpromo, interaction, intro, outro and preview, with filler kept. **Recommend as listed.**
7. **Shorts:** never, even from your own channels? **Recommend never.**
8. **New window:** 7 days at 15 per channel. **Recommend 7 days.**
9. **Sources:** YouTube only in v1? **Recommend yes**, with PeerTube later (open API, same pipeline).

Relevant files:
- /Users/andrewbrown/LocalStorage/PhoneOS-v2/apps/podcasts.py
- /Users/andrewbrown/LocalStorage/PhoneOS-v2/apps/phoneos.py
- /Users/andrewbrown/LocalStorage/PhoneOS-v2/apps/pad.py (`travel()` at line 624)
- /Users/andrewbrown/LocalStorage/PhoneOS-v2/apps/alfred.py (`TOOL_S` at line 45, llama-server flags at line 110)
- /Users/andrewbrown/LocalStorage/PhoneOS-v2/apps/statusbar.py
- /Users/andrewbrown/LocalStorage/PhoneOS-v2/apps/podcasts.tools.json