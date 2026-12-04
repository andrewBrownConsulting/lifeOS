#!/usr/bin/with-contenv bashio
export SLSKD_API_KEY="$(bashio::config slskd_api_key)"
export NAVIDROME_USERNAME="$(bashio::config navidrome_username)" NAVIDROME_PASSWORD="$(bashio::config navidrome_password)"
export MA_PROVIDER="$(bashio::config music_assistant_provider)"
export MQTT_HOST="$(bashio::services mqtt host)" MQTT_PORT="$(bashio::services mqtt port)"
export MQTT_USER="$(bashio::services mqtt username)" MQTT_PASSWORD="$(bashio::services mqtt password)"
exec python3 -u /app/main.py
