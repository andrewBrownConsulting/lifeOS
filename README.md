# photo-enhancer

Background service for the home server. It finds PhoneOS camera bursts in Immich (stacks of `frame-NN.dng` from the OnePlus 6), aligns and merges the frames into one low-noise raw, develops it with darktable, uploads the JPEG and the merged DNG as a new stack, then moves the original frames to the Immich trash.

Colour is not calibrated yet: `config/color.json` holds a placeholder ColorMatrix. Swap it after calibrating the IMX371; the merged DNGs keep the linear raw data so old bursts can be redeveloped.

## Run

    ./deploy.sh            # from the Mac: rsync to ~/photo-pipeline/enhancer on 192.168.1.158, compose up
    cp .env.example .env   # on the host, set IMMICH_API_KEY, then: docker compose up -d

Without `IMMICH_API_KEY` the service logs `waiting for IMMICH_API_KEY` and idles. `DRY_RUN=true` processes bursts into `data/dry-run/` without writing to Immich; they are processed for real once it is off.

Safety: only stacks of `frame-NN.dng` with EXIF make/model containing `OnePlus 6` count as bursts (a lone unstacked `frame-01.dng` after 6 h). Originals go to the Immich trash only after both uploads and the stack are confirmed, and only while Immich's trash feature is on. A burst starts only when the host has `MIN_FREE_MB` (4000) available; the container has `oom_score_adj` 1000 so the kernel kills it before Immich. One run at a time (`data/enhancer.lock`); an interrupted burst resumes where it stopped without re-uploading.

API key permissions: `asset.read`, `asset.download`, `asset.upload`, `asset.delete`, `stack.read`, `stack.create`.

One-off and local commands:

    docker compose exec photo-enhancer python -m enhancer once
    docker compose exec photo-enhancer python -m enhancer status
    docker compose run --rm -v $PWD/in:/in photo-enhancer python -m enhancer enhance /in/frame-*.dng --out /in/out

## Tests

    ./run-tests.sh   # on the host; needs ~/photo-pipeline/in/op6.dng
