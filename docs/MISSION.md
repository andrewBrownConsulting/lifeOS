# PhoneOS V2

A Linux-based phone OS where gestures and AI are fully supported input methods.

## Why PhoneOS (Andy, 4 Dec 2026)

The power of a phone isn't in the phone. It is in its connection to other computers: the ability to control
the world from the palm of your hand. Apple and Google give you that control with a catch: they sell access
to you, your data and what you are allowed to do on their platforms. PhoneOS takes back control. It exists to
make your life better, not to sell your screen time to the highest bidder. No half measures.

1. **The phone controls other computers.** Alfred's tools reach beyond the phone: home, servers, car, desktop,
   through open protocols (Home Assistant, MQTT, SSH, CalDAV, Matrix), never through a vendor's cloud.
2. **Your data is yours.** Plain files (Markdown, photos in folders), AI on the phone or on hardware you own.
   Nothing leaves the device without the user seeing it.
3. **No attention economy.** No ads, no engagement metrics, no infinite feeds. Success is time saved and
   things done, not screen time.
4. **No gatekeeper.** Anyone can write an app and its tools.json; nobody approves it or takes a cut.

## Messaging: route around the moat (Andy, 4 Dec 2026)

WhatsApp's moat is its network, not its app: nobody has beaten it by building a better messenger, and EU
interoperability (live since November 2025) has not moved users on its own. Moats like this fall to whoever
owns the inbox and the platform default (iMessage, RCS). So:

1. **Leaving costs nothing.** Every WhatsApp, Signal and SMS chat lives in Texts: groups, media, voice notes,
   later calls. Bridges today, official interoperability wherever the law allows.
2. **Better than WhatsApp's own app.** Alfred across all your messages, on the device ("what did the family
   decide about Sunday?", "summarise what I missed"), one-thumb Pad control, no ads, one inbox for every network.
3. **The phone is the distribution.** People get Texts because they use PhoneOS, as iMessage came with the iPhone.
4. **Our own network as the destination.** PhoneOS-to-PhoneOS chats run over Matrix, open and owned by no one;
   WhatsApp becomes one bridge among several. The moat drains instead of being breached.
5. **Pressure.** UK interoperability on the EU's terms plus group chats, with every lockout recorded as evidence.

Texts plus Alfred is the headline feature of PhoneOS: your messages, every network, one thumb, an assistant
that is actually yours.

## Priorities (Andy, 1 Dec 2026)

1. **Time to market.** Ship working features fast. Use known-good, off-the-shelf software for everything
   that is not PhoneOS's own (OS, kernel, drivers, display session, camera stack, media, keyboard, power,
   sensors). Write the least code that gets there. Custom code is only for what makes PhoneOS PhoneOS:
   the gesture Pad, the app screens, and the AI tools.
2. **Performance.** Every interaction feels instant. Heavy work runs in native, GPU-accelerated libraries
   (GStreamer, libcamera, Mesa), never in our glue code. Measure on the phone.

## Tenets (kept from V1)

1. **Always show the state of the device.** What is playing, recording, listening, uploading, offline or
   failing is always visible where you are looking. A state with no visible sign is a bug.
2. **A general OS.** Nothing above the hardware layer assumes one phone. The OnePlus 6 is the first device.
3. **Usability heuristics, for power users.** Nielsen's 10 heuristics: undo for destructive actions,
   errors that say what failed and offer a way out, hints on the Pad.
4. **Everything from the Pad.** The bottom third of the screen is the gesture Pad. Every action can be done
   with the thumb on the Pad; touching content is only a shortcut.
5. **AI has full control.** Every feature is also usable by the assistant through a tool the app declares.
6. **Animations show state, never delay it.**

## The screen: three programs (Andy, 1 Dec 2026)

The compositor shows three bands, each its own program: the status bar at the top, the focused app in the
middle, and the gesture Pad in the bottom third. The status bar and the Pad are always there and never
change size; switching apps only changes the middle. The Pad sends gestures to the focused app.

## The Pad (universal mapping, from V1)

The Pad is always exactly the bottom third of the screen. Never change its size, for any app or any reason
(Andy, 1 Dec 2026). Apps fit their content into the space above it. The one exception: Videos full screen hides the
bar and the Pad while you watch (Andy, 4 Dec 2026). One exception (Andy, 4 Dec 2026): Videos full
screen hides the bar and the Pad; a touch on the video shows the time, a swipe or the power key leaves it.


Quick swipe up = back, a swipe up that starts on the Pad's bottom edge = home (Andy, 1 Dec 2026),
quick swipe down and left/right = the app's own, middle tap = action,
middle hold = long action. Sliding off the Pad cancels an action (not navigation). Invisible 45-degree
edge zones: a still tap on an edge = that edge's swipe. Hold-to-confirm fills the Pad's border.
Undo takes the top half of the Pad while it is available.
