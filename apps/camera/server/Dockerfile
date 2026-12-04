FROM python:3.12-slim-bookworm

ARG DT_VERSION=5.6.2
ARG DT_SHA256=4b0d1c737a2a18c7d8afb81aa3daaf25930bbe541dda98e6354dabd5c2e4dc36

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl libgl1 libegl1 libx11-6 libx11-xcb1 libxcb1 libxext6 libxrender1 \
      libfontconfig1 libfreetype6 libharfbuzz0b libglib2.0-0 libgomp1 libdrm2 libgbm1 libxkbcommon0 \
      libxi6 libxrandr2 libxcursor1 libxinerama1 libxfixes3 libxdamage1 libxcomposite1 libwayland-client0 \
      libwayland-cursor0 libwayland-egl1 libasound2 libnss3 libexpat1 libuuid1 libfribidi0 libusb-1.0-0 \
      intel-opencl-icd \
    && rm -rf /var/lib/apt/lists/*

ARG PLKSR_SHA256=7f7b4942b2363691628f10c52bce66ff3ac67d07d4d55c3804d3f89fc9cd6ba7
RUN mkdir -p /app/models && curl -fsSL -o /tmp/plksr.zip https://github.com/darktable-org/darktable-ai/releases/download/release-5.6.0/upscale-realplksr.dtmodel \
    && echo "${PLKSR_SHA256}  /tmp/plksr.zip" | sha256sum -c - \
    && python -c "import zipfile; open('/app/models/realplksr_x2.onnx', 'wb').write(zipfile.ZipFile('/tmp/plksr.zip').read('upscale-realplksr/model_x2.onnx'))" \
    && rm /tmp/plksr.zip

ARG RAWNIND_SHA256=d71b5f1e727c85a359e6f74dca9e2016c9d8fc3e2f7ac3e9b347d80ceca969af
ARG NIND_SHA256=825b3657cbb5193a67432a2f0b44ab86531cc7337f89e8e6c17d93db9665708a
RUN curl -fsSL -o /tmp/rawnind.zip https://github.com/darktable-org/darktable-ai/releases/download/release-5.6.0/rawdenoise-nind.dtmodel \
    && curl -fsSL -o /tmp/nind.zip https://github.com/darktable-org/darktable-ai/releases/download/release-5.6.0/denoise-nind.dtmodel \
    && echo "${RAWNIND_SHA256}  /tmp/rawnind.zip" | sha256sum -c - \
    && echo "${NIND_SHA256}  /tmp/nind.zip" | sha256sum -c - \
    && python -c "import zipfile; open('/app/models/rawdenoise-nind-bayer.onnx', 'wb').write(zipfile.ZipFile('/tmp/rawnind.zip').read('rawdenoise-nind/model_bayer.onnx')); open('/app/models/denoise-nind.onnx', 'wb').write(zipfile.ZipFile('/tmp/nind.zip').read('denoise-nind/model.onnx'))" \
    && rm /tmp/rawnind.zip /tmp/nind.zip

WORKDIR /opt
RUN curl -fsSL -o dt.AppImage https://github.com/darktable-org/darktable/releases/download/release-${DT_VERSION}/Darktable-${DT_VERSION}-x86_64.AppImage \
    && echo "${DT_SHA256}  dt.AppImage" | sha256sum -c - \
    && chmod +x dt.AppImage && ./dt.AppImage --appimage-extract >/dev/null \
    && mv squashfs-root darktable && chmod -R a+rX /opt/darktable && rm dt.AppImage

ENV APPDIR=/opt/darktable \
    LD_LIBRARY_PATH=/opt/darktable/usr/lib \
    XDG_DATA_DIRS=/opt/darktable/usr/share:/usr/share \
    DARKTABLE_CLI=/opt/darktable/usr/bin/darktable-cli \
    DT_CONFIG_TEMPLATE=/opt/dtconfig \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    NUMBA_CACHE_DIR=/tmp/numba

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY docker/ docker/
RUN python docker/make_style.py /opt/dtconfig && rm -f /opt/dtconfig/data.db-pre-* && chmod -R a+rX /opt/dtconfig && rm -rf /tmp/.config /tmp/.cache /tmp/.local

COPY config/ config/
COPY models/ models/
COPY enhancer/ enhancer/
COPY tests/ tests/
COPY README.md .

CMD ["nice", "-n", "10", "python", "-m", "enhancer", "serve"]
