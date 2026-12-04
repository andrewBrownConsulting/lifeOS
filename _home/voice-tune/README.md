# Voice tune

Alfred on PhoneOS learns Andy's voice by self-training, on ubuntu-server in ~/voice-tune.

The phone uploads every clip Alfred hears (heard-<when>.wav and .json with the phone's transcript and whether
the summon was cancelled), the lines read in Settings › Train my voice (exam-NNN.wav/.txt) and its app context
(context.txt) to https://ai.andrewb.site/voice/inbox/, a WebDAV inbox (rclone, `voice-inbox`) behind the
ollama-proxy Caddy and its bearer key. It fetches outbox/learned.json and any model listed there.

`nightly.sh` (cron, 03:00) files the inbox into voice/ and runs `learn.py`:

1. Labels each new clip with whisper large-v3 (faster-whisper, int8), nudged with Andy's vocabulary. A label
   is used only when every word is confident: mean word probability ≥ 95%, lowest ≥ 60%, speech detected,
   and no silence hallucination ("Thank you.").
2. Scores the real world: how many words of the new sure clips the phone heard right (Settings shows a
   7-night average). That's the "have we learned the voice" number.
3. Retrains whisper tiny.en (live words) and base.en (final) from stock on all sure clips, the ones the phone
   got wrong counted three times, every 10th held back. Waits for 20 sure clips.
4. Puts a model in the outbox only if it beats the installed one on the exam (true text) and the held-back
   clips.

Setup: `docker compose up -d`, the `handle_path /voice/*` route in ollama-proxy's Caddyfile, and
`0 3 * * * ~/voice-tune/nightly.sh >> ~/voice-tune/nightly.log 2>&1` in andrew's crontab.
