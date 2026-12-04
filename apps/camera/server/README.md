# photo-enhancer

Background service for the home server. It finds PhoneOS camera bursts in Immich (stacks of `frame-NN.dng` from the OnePlus 6), aligns and merges the frames into one low-noise raw, develops it with darktable, uploads the JPEG and the merged DNG as a new stack, then permanently deletes the original frames to save space (`DELETE_FRAMES=trash` moves them to the Immich trash instead, `DELETE_FRAMES=keep` leaves them alone).

Every burst gives three JPEGs, uploaded with the merged DNG as one Immich stack in the order enhanced, superres, upscaled, merged DNG, with the enhanced JPEG on top:

- `-enhanced.jpg` (A): align + merge into a Bayer DNG, then AI denoise around the unchanged `pretty` darktable develop (`DENOISE=nind`, the default, see below).
- `-superres.jpg` (B): handheld multi-frame super-resolution (Wronski et al. 2019, as in the IPOL 2023 open version by Lafenetre et al.), ported to the CPU with numba (`enhancer/superres.py`). The raw Bayer frames are aligned (DIS optical flow, a RANSAC homography refined with ECC, local flow kept where the scene moves), then every output pixel gathers the nearby raw samples of all frames with anisotropic kernels shaped by the local structure tensor and a per-frame robustness weight. Demosaic, merge and upscale happen in that one step. The result (`SR_SCALE`, default 2) is written as a LinearRaw DNG with the same ColorMatrix and the white balance of A and developed with the same style. darktable cannot develop a 64 MP image inside the 4.5 GB cap (it is killed in local contrast), so images over `DT_TILE_MP` (8) are developed in full-width strips that overlap and are feathered together (12 strips, about 5 min, darktable peak about 2.2 GB at 16 MP input; 12 MP strips were 4 min but 3.2 GB).
- `-upscaled.jpg` (C): A run through Real-ESRGAN `realesr-general-x4v3` (converted to ONNX by `docker/convert_realesrgan.py`, output scaled to 2x) with OpenVINO on the Intel UHD 630 (`/dev/dri`), falling back to the CPU. `UPSCALER_MODEL=realplksr` uses darktable 5.6's RealPLKSR model instead (better detail, about 15 min per burst).

The super-resolution maths and the upscaler run in a short-lived child process, so the service does not keep numba's compiled code or the OpenVINO model in memory between bursts, and the 2x image reaches the darktable strips through a file on disk rather than RAM.

### Denoise of A

`DENOISE=nind` (default) is the "rawnind_nindpost" variant Andy picked from 100% crops in the denoise trials (`~/photo-pipeline/denoise-trials` on the host):

1. darktable-ai `rawdenoise-nind` (UtNet2, `model_bayer.onnx`) on the merged Bayer CFA, run with OpenVINO on the CPU at full precision with 4 threads (the iGPU's fp16 gives NaN, activations reach 1e6). Input is the 4 RGGB planes of `cfa / 65535` times the as-shot white balance `[1/n0, 1, 1/n2]` (a ColorMatrix daylight WB gives a magenta maze), in 512 px tiles with 32 px overlap and reflect padding; the 3-channel full-resolution output is rescaled to the input mean, divided by the WB and put through a least-squares 3x3 colour matrix fitted against an EA demosaic at 1/16 scale. It is written as a LinearRaw DNG, like B.
2. The unchanged `pretty` darktable develop of that DNG, to a 16-bit TIFF.
3. darktable-ai `denoise-nind` (UNet) on the developed 16-bit image (768 px tiles, 64 px overlap) on the iGPU in fp16, again on the CPU if it returns NaN. RawNIND alone loses blue saturation (a blue jacket goes teal); this pass brings it back.
4. Colour guard: a 1024 px plain `pretty` develop of the merged DNG (`--hq false`, 4 s) is compared with the result at 512 px in Lab. If the 95th percentile dE is over 12 (the fast reference adds about 1 dE), or (with at least 200 saturated-blue pixels) blue b* drifts by more than 8 or blue chroma drops by more than 30 %, the result is thrown away. On the cached bursts the result sits at p95 dE 5-8, blue b* +2.3..+3.9, blue chroma -9..-16 %; RawNIND alone was b* +17 and -66 %.

If the guard trips or anything in the AI path fails, A falls back to `DENOISE=darktable`: the `pretty-denoise` style (`pretty` with contrast equalizer "denoise & sharpen" and a 1-iteration diffuse sharpness instead of "sharpness | normal", "atrousdn_light" in the trials). If that fails too, A is the plain `pretty` develop (`DENOISE=off`). The path taken and why are logged and kept in the state (`outputs.report.denoise.path`, `fallback`, `guard`). A memory shortage is not a failure: the burst waits as usual. If the kernel kills darktable or a model child (out of memory under the container cap), the nind path is tried once more, then A falls back; an out-of-memory kill anywhere else defers the burst. Bursts above `NIND_MAX_MP` (default 8) go straight to the darktable denoise: a 16 MP burst took 9-10 minutes in the nind path and its 16-bit develop needs over 3 GB. Both models run in short-lived child processes. On a 4 MP burst A takes about 33 s instead of 12.5 s (reference 4 s, RawNIND 2.3 s, 16-bit develop 13 s, NIND 12 s); peaks are 0.53 GB (RawNIND child), 1.19 GB (darktable) and 0.5-0.64 GB (NIND child). C is made from the new A.

Models: darktable-ai release-5.6.0 (GPL-3.0, models by Benoit Brummer, UCLouvain), downloaded in the Dockerfile and checked by sha256:

- https://github.com/darktable-org/darktable-ai/releases/download/release-5.6.0/rawdenoise-nind.dtmodel `d71b5f1e727c85a359e6f74dca9e2016c9d8fc3e2f7ac3e9b347d80ceca969af` (source https://github.com/trougnouf/rawnind_jddc)
- https://github.com/darktable-org/darktable-ai/releases/download/release-5.6.0/denoise-nind.dtmodel `825b3657cbb5193a67432a2f0b44ab86531cc7337f89e8e6c17d93db9665708a` (source https://github.com/trougnouf/nind-denoise)

The bottom 20 rows of every PhoneOS frame are zeros (below the black level). They used to come out as a black strip along one edge (the right edge for orientation 8). Edge rows or columns that never rise above black are trimmed, in pairs to keep the Bayer phase, with one crop for the whole burst (the dead band every frame with signal shares), so frames never disagree in size. Merged DNGs made before this fix also have a few darkened, zippered rows next to the band (the old merge pulled the zero rows of shifted frames in), so when such a DNG is re-used another 8 px is trimmed on that side.

### Reprocess

    docker compose exec photo-enhancer python -m enhancer reprocess [--force] [--since 2026-12-01T00:00] [PhoneOS-20261201-085751 ...]

Re-runs A (and C from it) for bursts already `done`. When the burst's frames are still in Immich (`DELETE_FRAMES=keep`) it re-merges them, so A is exactly what a new burst gets; otherwise it works from the merged DNG, trimmed locally with the 8 px margin (the DNG in Immich is not touched). Bursts whose A already came from the current `DENOISE` mode, or that were reprocessed with it, answer `already`; `--force` redoes them, and changing `DENOISE` redoes them too. Old enhanced and upscaled JPEGs are found from the state and from the burst's stack (by exact file name); an old C is trashed even when `OUTPUT_UPSCALED` is off now, since it was made from the old A. Bursts left `partial` are not reprocessed. It uploads the new enhanced and upscaled JPEGs, stacks them with the new A on top (merging the old stack in), then moves only the old enhanced and upscaled JPEGs of that burst to the Immich trash; the frames, the DNG and B are never touched. Progress is kept in the state (`outputs.reprocess`) after every step, so it is safe to kill and run again: finished bursts say `already`, half-done ones resume without uploading twice. It refuses to start a burst while the Immich trash is off, takes the same lock as the service per burst, and with `DRY_RUN=true` only writes previews to `data/dry-run/reprocess/`.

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

The real-burst test and `python -m tests.bench_denoise SRC OUT WORK [bursts...]` use the cached PhoneOS frames in `~/photo-pipeline/denoise-trials/frames/<burst>/` (`REAL_BURSTS`), mounted at `/real-bursts`; the bench records time and memory per stage and the guard path for every burst (`denoise/denoise_bench.json`).

`python -m tests.bench service WORK OUT` sends two 16 MP bursts through the real service against the mock Immich and records time and memory per stage (`bench_service.json`).

`python -m tests.compare OUT WORK [bench jsons...]` builds the A/B/C comparison on two scenes: op6.dng (lightly denoised; the SR parameters were tuned on it) and an iPhone ProRAW that was never used for tuning. 8 low-resolution Bayer frames are made from each truth with shifts, rotation and noise. A' is the merged burst demosaiced at 1x, Lanczos-upscaled in linear light and developed through the same LinearRaw path as B and the truth, so A' and B differ only in the merge. The linear scores (before darktable) are the main result; the developed ones mostly show how much leftover noise the style amplifies (`compare.json`, `compare_crops.jpg`, `compare_crops_heldout.jpg`).
