#!/bin/sh
set -e
cd "$(dirname "$0")"
rsync -az --delete ./ andrew@192.168.1.158:homeos-landing/
ssh andrew@192.168.1.158 'cd homeos-landing && docker compose up -d && docker compose restart web'
