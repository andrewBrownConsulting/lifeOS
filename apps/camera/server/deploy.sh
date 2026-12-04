#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
HOST=${HOST:-andrew@192.168.1.158}
rsync -a --delete --exclude .git --exclude .env --exclude data --exclude test-out ./ "$HOST:photo-pipeline/enhancer/"
ssh "$HOST" 'cd ~/photo-pipeline/enhancer && mkdir -p data && docker compose up -d --build'
