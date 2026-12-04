#!/bin/sh
opt() { python3 -c "import json,sys; print(json.load(open(\"/data/options.json\")).get(sys.argv[1]) or \"\")" "$1"; }
export UI_USERNAME="$(opt ui_username)" UI_PASSWORD="$(opt ui_password)"
mkdir -p /config/data /media/Music/Explo
touch /config/.env
exec /start.sh
