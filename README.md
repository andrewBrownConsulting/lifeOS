# photo-enhancer

Background service for the home server. It finds PhoneOS camera bursts in Immich (stacks of `frame-NN.dng` from the OnePlus 6), aligns and merges the frames into one low-noise raw, develops it with darktable, uploads the JPEG and the merged DNG as a new stack, then permanently deletes the original frames to save space (`DELETE_FRAMES=trash` moves them to the Immich trash instead, `DELETE_FRAMES=keep` leaves them alone).

Every burst gives three JPEGs, uploaded with the merged DNG as one Immich stack in the order enhanced, superres, upscaled, merged DNG, with the enhanced JPEG on top:

- `-enhanced.jpg` (A): align + merge into a Bayer DNG, developed by darktable with the `pretty` style.
- `-superres.jpg` (B): handheld multi-frame super-resolution (Wronski et al. 2019, as in the IPOL 2023 open version by Lafenetre et al.), ported to the CPU with numba (`enhancer/superres.py`). The raw Bayer frames are aligned (DIS optical flow, a RANSAC homography refined with ECC, local flow kept where the scene moves), then every output pixel gathers the nearby raw samples of all frames with anisotropic kernels shaped by the local structure tensor and a per-frame robustness weight. Demosaic, merge and upscale happen in that one step. The result (`SR_SCALE`, default 2) is written as a LinearRaw DNG with the same ColorMatrix and the white balance of A and developed with the same style. darktable cannot develop a 64 MP image inside the 4.5 GB cap (it is killed in local contrast), so images over `DT_TILE_MP` (8) are developed in full-width strips that overlap and are feathered together (12 strips, about 5 min, darktable peak about 2.2 GB at 16 MP input; 12 MP strips were 4 min but 3.2 GB).
- `-upscaled.jpg` (C): A run through Real-ESRGAN `realesr-general-x4v3` (converted to ONNX by `docker/convert_realesrgan.py`, output scaled to 2x) with OpenVINO on the Intel UHD 630 (`/dev/dri`), falling back to the CPU. `UPSCALER_MODEL=realplksr` uses darktable 5.6's RealPLKSR model instead (better detail, about 15 min per burst).

The super-resolution maths and the upscaler run in a short-lived child process, so the service does not keep numba's compiled code or the OpenVINO model in memory between bursts, and the 2x image reaches the darktable strips through a file on disk rather than RAM.

`OUTPUT_SUPERRES` and `OUTPUT_UPSCALED` (default on) switch B and C off. A and the DNG always ship first; if B or C fails it is retried after `EXTRA_RETRY_SECONDS` (1800) up to `EXTRA_MAX_ATTEMPTS` (3, a crash counts as an attempt), and the state records what is missing (`outputs.missing`). Frames are not deleted while an extra is still waiting for a retry. Uploads that are already confirmed in Immich are never sent again.

Colour is not calibrated yet: `config/color.json` holds a placeholder ColorMatrix. Swap it after calibrating the IMX371; the merged DNGs keep the linear raw data so old bursts can be redeveloped.

## Run

    ./deploy.sh            # from the Mac: rsync to ~/photo-pipeline/enhancer on 192.168.1.158, compose up
    cp .env.example .env   # on the host, set IMMICH_API_KEY, then: docker compose up -d

## How it notices new photos

No polling. The service keeps a socket.io connection to Immich (`/api/socket.io`, `x-api-key` header) and listens for `on_upload_success` (sent once a new asset's thumbnails are made, with its EXIF) and `on_asset_stack_update` (sent with no payload whenever a stack is created, changed or deleted). A frame upload or any stack change starts a `QUIET_SECONDS` (45) quiet timer; when it runs out one scan runs on a single worker thread, so the 8 uploads and the stack of one burst give one job. Stack events carry no payload, so every one is checked; the service's own output stack costs one extra empty scan. Other uploads and the service's own outputs are ignored.

A catch-up scan runs on every (re)connect, so uploads during downtime are found. Lone `frame-01.dng` shots, failed bursts waiting to retry and bursts younger than `SETTLE_SECONDS` (30) get a one-shot timer, recomputed by every scan. The socket reconnects with backoff (up to `RECONNECT_MAX_SECONDS`, 300). If Immich refuses it (the socket needs an API key with the `all` permission) the log says so and a catch-up scan runs every `FALLBACK_SCAN_SECONDS` (3600) instead.

Without `IMMICH_API_KEY` the service logs `waiting for IMMICH_API_KEY` and idles. `DRY_RUN=true` processes bursts into `data/dry-run/` without writing to Immich; they are processed for real once it is off.

Safety: only stacks of `frame-NN.dng` with EXIF make/model containing `OnePlus 6` count as bursts (a lone unstacked `frame-01.dng` after 6 h). Originals are deleted only after both uploads and the stack are confirmed, and both outputs are checked again right before the delete. In `trash` mode they go to the Immich trash, only while its trash feature is on. Every stage and every darktable run (including each strip of B) starts only when the host has `MIN_FREE_MB` (4000) available, which is above the measured peak of any one step; otherwise the burst waits 5 minutes and resumes without using up a retry; the container has `oom_score_adj` 1000 so the kernel kills it before Immich. One run at a time (`data/enhancer.lock`); an interrupted burst resumes where it stopped without re-uploading.

API key permissions: `all`. Immich 3.4 authorises `/api/socket.io` against the `all` permission; with a narrower key (`asset.read`, `asset.download`, `asset.upload`, `asset.delete`, `stack.read`, `stack.create`) the REST calls work but the service falls back to hourly scans.

One-off and local commands:

    docker compose exec photo-enhancer python -m enhancer once
    docker compose exec photo-enhancer python -m enhancer status
    docker compose run --rm -v $PWD/in:/in photo-enhancer python -m enhancer enhance /in/frame-*.dng --out /in/out

## Tests

    ./run-tests.sh   # on the host; needs ~/photo-pipeline/in/op6.dng and IMG_2251.dng (iPhone ProRAW, held out)

`python -m tests.bench service WORK OUT` sends two 16 MP bursts through the real service against the mock Immich and records time and memory per stage (`bench_service.json`).

`python -m tests.compare OUT WORK [bench jsons...]` builds the A/B/C comparison on two scenes: op6.dng (lightly denoised; the SR parameters were tuned on it) and an iPhone ProRAW that was never used for tuning. 8 low-resolution Bayer frames are made from each truth with shifts, rotation and noise. A' is the merged burst demosaiced at 1x, Lanczos-upscaled in linear light and developed through the same LinearRaw path as B and the truth, so A' and B differ only in the merge. The linear scores (before darktable) are the main result; the developed ones mostly show how much leftover noise the style amplifies (`compare.json`, `compare_crops.jpg`, `compare_crops_heldout.jpg`).
