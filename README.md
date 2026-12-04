# lifeOS

PhoneOS, a Linux phone you run from a gesture Pad and an assistant that is yours, and HomeOS, the house and the
home server behind it, in one repo organised by app.

| Folder | What it is |
|---|---|
| `apps/<name>/phone/` | The PhoneOS app (Python + GTK4) and its Alfred tools |
| `apps/<name>/server/` | Its server half on the home server, where it has one |
| `os/` | PhoneOS core: the Pad, status bar, session, keyboard, dev scripts and tests |
| `infra/` | The HomeOS landing page and the storage remount |
| `house/` | Home Assistant and tv-ready (submodules), the blinds |
| `docs/` | Mission, roadmap, wishlist, testing and designs |

Clone with everything:

    git clone --recurse-submodules git@github.com:andrewBrownConsulting/lifeOS.git

Deploy the phone with `os/scripts/deploy.sh`; each server half deploys with its own `deploy.sh` or compose file.
