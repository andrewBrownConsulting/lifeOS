#!/bin/sh
cd "$(dirname "$0")"
V=$PWD/voice
X=$PWD/exchange
mkdir -p $X/inbox $X/outbox
echo "$(date): start"
if [ -f $X/inbox/forget ]; then
	echo "$(date): forgetting every recording"
	cp $X/inbox/forget $X/forgot
	docker run --rm -v $V:/voice -v $X/outbox:/outbox alpine sh -c 'rm -rf /voice/heard /voice/exam /voice/models /voice/out /voice/history.jsonl /voice/learned.json /outbox/*.bin'
	find $X/inbox -type f ! -name context.txt ! -newer $X/inbox/forget ! -name forget -delete
	rm $X/inbox/forget
	printf '{"right": null, "clips": 0, "when": "", "models": {}, "forgot": "%s"}' "$(cat $X/forgot)" > $X/outbox/learned.json
fi
mkdir -p $V/heard $V/exam $V/out
for f in $X/inbox/*; do
	[ -f "$f" ] || continue
	name=$(basename "$f")
	case $name in
		heard-*) mv "$f" "$V/heard/${name#heard-}" ;;
		exam-*) mv "$f" "$V/exam/${name#exam-}" ;;
		context.txt) mv "$f" "$V/context.txt" ;;
		*) rm "$f" ;;
	esac
done
docker build -q -t voice-tune . >/dev/null && docker run --rm -v $V:/voice -v $PWD/cache:/root/.cache voice-tune
mv $V/out/*.bin $X/outbox/ 2>/dev/null
python3 -c "
import json, os, time
learned = json.load(open('$V/learned.json'))
learned['forgot'] = open('$X/forgot').read() if os.path.exists('$X/forgot') else None
learned['models'] = {f: int(os.path.getmtime('$X/outbox/' + f)) for f in os.listdir('$X/outbox') if f.endswith('.bin')}
json.dump(learned, open('$X/outbox/learned.json', 'w'))
"
echo "$(date): end"
