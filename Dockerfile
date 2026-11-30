FROM python:3.12-slim-bookworm

ARG DT_VERSION=5.6.2
ARG DT_SHA256=4b0d1c737a2a18c7d8afb81aa3daaf25930bbe541dda98e6354dabd5c2e4dc36

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl libgl1 libegl1 libx11-6 libx11-xcb1 libxcb1 libxext6 libxrender1 \
      libfontconfig1 libfreetype6 libharfbuzz0b libglib2.0-0 libgomp1 libdrm2 libgbm1 libxkbcommon0 \
      libxi6 libxrandr2 libxcursor1 libxinerama1 libxfixes3 libxdamage1 libxcomposite1 libwayland-client0 \
      libwayland-cursor0 libwayland-egl1 libasound2 libnss3 libexpat1 libuuid1 libfribidi0 libusb-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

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
    HOME=/tmp

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY docker/ docker/
RUN python docker/make_style.py /opt/dtconfig && rm -f /opt/dtconfig/data.db-pre-* && chmod -R a+rX /opt/dtconfig && rm -rf /tmp/.config /tmp/.cache /tmp/.local

COPY config/ config/
COPY enhancer/ enhancer/
COPY tests/ tests/
COPY README.md .

CMD ["nice", "-n", "10", "python", "-m", "enhancer", "serve"]
