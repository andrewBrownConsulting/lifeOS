#!/bin/sh
set -e
cd "$(dirname "$0")"
HOST=andrew@192.168.1.158
rsync -az --delete --exclude node_modules --exclude .next --exclude .cache --exclude data --exclude '.env*' --exclude '*.tsbuildinfo' ./ "$HOST:mediaos/"
ssh "$HOST" 'cd mediaos && test -f .env && docker compose up -d --build'
