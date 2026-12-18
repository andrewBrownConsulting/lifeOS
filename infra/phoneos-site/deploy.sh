#!/bin/sh
set -e
cd "$(dirname "$0")"
npm ci --silent
npx astro build
rsync -a --delete dist/ andrew@192.168.1.158:apps/phoneos-site/site/
scp -q Caddyfile andrew@192.168.1.158:apps/phoneos-site/Caddyfile
