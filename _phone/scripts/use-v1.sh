#!/bin/sh
SSH=${SSH:-$HOME/LocalStorage/PhoneOS/scripts/ssh.sh}
"$SSH" 'echo 147147 | sudo -S -p "" sh -c "rc-service phoneos-v2 stop; rc-update del phoneos-v2 default; rc-update add phoneos default; rc-service phoneos start"'
