# HomeOS

Everything that runs the house. Plan for merging with PhoneOS: [ROADMAP.md](ROADMAP.md). Sub-repos are git submodules; the rest lives here directly.

| Folder | What it is | Runs on |
|---|---|---|
| `home-assistant/` | Home Assistant config + local add-ons (submodule) | HA VM (192.168.1.216) |
| `home-music/` | Home Music + Navidrome + slskd, one Docker package (submodule) | ubuntu-server (192.168.1.158) |
| `tv-ready/` | HA add-on that converts media for the Philips TV (submodule) | HA VM |
| `homelab-addons/` | explo, get_a_song, slskd add-ons | ubuntu-server |
| `~/LocalStorage/mediaOS` | mediaOS daily YouTube mix at media.andrewb.site (Next.js, Docker, port 3400; deploy with its `deploy.sh`) | ubuntu-server (192.168.1.158) |
| `alfred-brain/` | llama.cpp server with Qwen3-4B for PhoneOS's Alfred, port 8092 | ubuntu-server (192.168.1.158) |
| `landing/` | HomeOS landing page: phone app ↔ server pairs with live status, port 3500 (`landing/deploy.sh`) | ubuntu-server (192.168.1.158) |
| `infra/storage/` | Auto-remount of the 1 TB USB drive at /mnt/storage + restart of containers using it | ubuntu-server (192.168.1.158) |
| `blinds/` | `tuya/` local Tuya scan, `motor-pcb/` KiCad board for the blinds motor | — |
| `backups/` | HA backups and HAOS image (not in git) | — |

Not in git: `.env` files, `backups/` (includes `podcasts.opml`, the old PinePods subscriptions).

Clone with everything:

    git clone --recurse-submodules git@github.com:andrewBrownConsulting/HomeOS.git

Pull the latest of every sub-repo:

    git submodule update --remote --merge
