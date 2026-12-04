#!/bin/bash
set -e
opt() { jq -r --arg k "$1" ".[\$k] // empty" /data/options.json; }
for key in soulseek_username soulseek_password web_password api_key; do
  if [ -z "$(opt $key)" ]; then
    echo "Set $key in the add-on Configuration tab, then start the add-on again."
    exit 1
  fi
done
export SLSKD_SLSK_USERNAME="$(opt soulseek_username)" SLSKD_SLSK_PASSWORD="$(opt soulseek_password)"
export SLSKD_USERNAME="$(opt web_username)" SLSKD_PASSWORD="$(opt web_password)"
# Explo talks to slskd over the add-on network with this key
export SLSKD_API_KEY="role=ReadWrite;cidr=172.30.32.0/23,127.0.0.1/32;$(opt api_key)"
mkdir -p "$SLSKD_DOWNLOADS_DIR" "$SLSKD_INCOMPLETE_DIR"
exec /entrypoint.sh ./slskd
