# Roadmap: one system, phone + home

Goal: HomeOS and PhoneOS become one repo organised by app. Each app has a phone half, a server half (if it needs one) and a contract between them. Deploying an app ships both halves.

This is the lifeOS repo (4 Dec 2026): PhoneOS-v2, HomeOS and photo-enhancer came in with their history, mediaOS as files.

```
apps/<name>/
  phone/        PhoneOS app (Python/GTK4)
  server/       Docker service on ubuntu-server
  CONTRACT.md   endpoint, sign-in, offline behaviour
os/             PhoneOS core: pad, statusbar, session, device profiles
infra/          tunnel, landing page, deploy, backups
house/          Home Assistant, tv-ready (submodules), blinds
```

## Phase 0 — Foundations

- [x] Landing page (`landing/`): every app pair and its live status, at :3500 on ubuntu-server.
- [ ] Publish the landing page as homeos.andrewb.site, behind Cloudflare Access.
- [ ] One way for the phone to reach the server, at home and away: Cloudflare Access service tokens on the tunnel hostnames, or Tailscale. Replaces the LAN IPs (`192.168.1.158:8092`, `:2283`, `:8090`) hard-coded in the phone apps.
- [ ] `CONTRACT.md` template, and one deploy script per app (`apps/<name>/deploy.sh`) that ships both halves.
- [x] Decide how the repos merge: PhoneOS-v2 history into HomeOS (`git subtree`), and whether home-music, home-assistant and tv-ready stay submodules or become folders.

## Phase 1 — Pilot: Videos ↔ mediaOS

Both halves exist and aren't linked, so this proves the layout.

- [x] Move mediaOS into `apps/videos/server/`, PhoneOS `videos.py` into `apps/videos/phone/`.
- [ ] Move mediaOS settings and history from browser localStorage to the server, so the phone and the web share one mix.
- [ ] Videos on the phone reads the daily mix from mediaOS's API; "Worth it?" answers go back to it.
- [ ] Write the contract.

## Phase 2 — Move the already-paired apps

Same layout, no new features. One at a time, each deployable on its own.

- [ ] Gallery ↔ Immich (server half is upstream Immich: compose file + config only)
- [ ] Camera ↔ photo-enhancer (contract: frame naming, EXIF, stacks — already written down in its README)
- [ ] Music ↔ Home Music
- [ ] Alfred ↔ alfred-brain + voice-tune + Ollama
- [ ] Device-only apps (Clock, Settings, Wi-Fi, Sound, Headphones, Buttons, USB stick, Authenticator) → `apps/<name>/phone/` only

## Phase 3 — Link the half-paired apps

- [ ] Home ↔ Home Assistant: phone app talks to HA's API through the contract, not the LAN.
- [ ] Mail ↔ mail server: IMAP/SMTP through the one way in; Roundcube stays as the web view.
- [ ] Texts + Contacts: move mautrix-whatsapp and its homeserver off the phone to ubuntu-server; the phone becomes a Matrix client.

## Phase 4 — Fill the gaps

Each needs a server half picked (prefer an off-the-shelf package):

- [ ] Agenda + Contacts: CalDAV/CardDAV (Radicale is the smallest fit)
- [ ] Podcasts: feed fetching + downloads on the server, the OPML in `backups/` as the start
- [ ] Notes, Files: sync server (check what sync.andrewb.site already is first)
- [ ] Maps: last; self-hosted tiles and routing need a lot of disk

## Constraints to keep in mind

- Storage: 1 TB Seagate USB drive at `/mnt/storage` (805 GB free) for bulk data (Immich library already there); the 238 GB NVMe (74 GB free) for system, databases and models. Put new media and app data on `/mnt/storage`.
- The USB drive can drop off (it did on 4 Dec 22:21 and the mount was lost until remounted by hand). Since then `infra/storage/` remounts it and restarts Immich automatically, and the landing page shows its status.
- PhoneOS stays a general OS: device specifics live in `os/devices/`, never in apps.
- Home Music stays installable on its own (no HA ties).
- The phone does no heavy processing; it hands off to the server.
