ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apk add --no-cache python3 py3-pip \
    && pip install --no-cache-dir --break-system-packages paho-mqtt==2.1.0

COPY app /app
COPY run.sh /run.sh
RUN chmod a+x /run.sh
WORKDIR /app

CMD ["/run.sh"]
