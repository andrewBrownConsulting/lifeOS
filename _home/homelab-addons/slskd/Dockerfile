ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update && apt-get install --no-install-recommends -y jq && rm -rf /var/lib/apt/lists/*

# Settings and database in the add-on config folder; nothing shared back to the network
ENV PUID=0 \
    PGID=0 \
    TZ=Europe/London \
    SLSKD_APP_DIR=/config \
    SLSKD_DOWNLOADS_DIR=/media/Music/Soulseek \
    SLSKD_INCOMPLETE_DIR=/media/slskd/incomplete \
    SLSKD_REMOTE_CONFIGURATION=true \
    SLSKD_NO_HTTPS=true

COPY run.sh /run.sh
RUN chmod a+x /run.sh

ENTRYPOINT ["/usr/bin/tini", "--", "/run.sh"]
