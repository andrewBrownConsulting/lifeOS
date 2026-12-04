ARG BUILD_FROM
FROM ${BUILD_FROM}

# Settings and cache live in the add-on config folder; downloads go into the Navidrome library
ENV TZ=Europe/London \
    WEB_ENV_PATH=/config/.env \
    WEB_DATA_PATH=/config/data/ \
    DOWNLOAD_DIR=/media/Music/Explo/

COPY run.sh /run.sh
RUN chmod a+x /run.sh

CMD ["/run.sh"]
