# mediaOS

A finite, balanced daily mix of YouTube videos — built to make your time worth it, not to maximise it.

## Run it

1. Get a free YouTube Data API key: Google Cloud Console → create a project → enable **YouTube Data API v3** → Credentials → Create API key.
2. Put it in `.env.local`: `YOUTUBE_API_KEY=...`
3. `npm install && npm run dev`, open http://localhost:3000, and add intentions and channels.

## How the mix works (version 1)

`lib/mix.ts` — pure functions, tested in `lib/mix.test.ts` (`npm test`).

1. **Candidates**: new uploads from your channels (free RSS feeds) plus one search per intention per day (`lib/youtube.ts`).
2. **Filter**: no Shorts, nothing over an hour, nothing you've watched or skipped.
3. **Score**: intention match + how often the channel was "worth it" + freshness + sensible length − clickbait, with a small bonus for channels you haven't tried.
4. **Select a set, not a ranking**: greedily fill the daily budget while hitting category targets (a third each, leaning against whatever the week has had too much of), max two per channel, max 12 videos.
5. **Order**: interleave categories; learning earlier in the day.
6. **Learn**: only from "Worth it?" answers and skips — never from watch time.

## Discovery: "Something new each day"

- **Sources**: channels featured by your best-rated channels (`channelSections`, 1 unit each), plus today's rotating intention search (one intention a day, wording varied over time — `lib/discovery.ts`).
- **Filters**: only your browser's language, no Shorts, nothing muted.
- **Slot**: 1–2 videos, about 20% of the budget. It grows toward 30% when discoveries are worth it and shrinks toward 10% when they aren't.
- **Trial**: "Worth it" on a discovery offers **Keep <channel>**; two "Not worth it" answers mute it. Muted channels can be unmuted in setup.

## Where data lives

Settings, history and today's mix are in the browser's localStorage (`lib/store.ts`). The API key stays on the server.

## Quota

Free tier is 10,000 units/day. RSS is free, `videos.list` is 1 unit per 50 videos, a channel lookup is 1 unit, and each intention search is 100 units (cached for a day, max 5 intentions).
