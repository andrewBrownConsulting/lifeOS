#!/bin/sh
while true; do
  out='{'
  for u in $(jq -r '[.apps[], .server[]] | .[] | .check // empty' /site/services.json); do
    code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$u")
    out="$out\"$u\":$code,"
  done
  if [ -d /host-mnt/storage/immich/library ] && ls /host-mnt/storage/immich >/dev/null 2>&1; then
    free=$(df -Pk /host-mnt/storage | awk 'NR==2{print $4}')
    size=$(df -Pk /host-mnt/storage | awk 'NR==2{print $2}')
    out="$out\"storage\":{\"ok\":true,\"freeKB\":$free,\"sizeKB\":$size},"
  else
    out="$out\"storage\":{\"ok\":false},"
  fi
  printf '%s"at":"%s"}' "$out" "$(date -u +%FT%TZ)" > /status/status.json.tmp
  mv /status/status.json.tmp /status/status.json
  sleep 60
done
