import json
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

TOKEN = next(line.split()[1] for line in open("/etc/mautrix-whatsapp/doublepuppet.yaml") if line.startswith("as_token:"))
SERVER = "phone.local"
USER = f"@user:{SERVER}"
NAMES = {"sam": "Sam", "mum": "Mum"}
HOUR = 3600000


def mx(who, path, body=None, method=None, ts=None, data=None, kind="application/json"):
    query = urllib.parse.urlencode({"user_id": f"@{who}:{SERVER}"} | ({"ts": ts} if ts else {}))
    request = urllib.request.Request(f"http://127.0.0.1:6167/_matrix/{path}{'&' if '?' in path else '?'}{query}",
                                     data or (None if body is None else json.dumps(body).encode()),
                                     {"Authorization": f"Bearer {TOKEN}", "Content-Type": kind}, method=method)
    try:
        return json.load(urllib.request.urlopen(request, timeout=10))
    except urllib.error.HTTPError as error:
        return json.load(error)


def say(who, room, text, ts=None):
    return mx(who, f"client/v3/rooms/{room}/send/m.room.message/{time.time_ns()}", {"msgtype": "m.text", "body": text}, "PUT", ts)


def png(width=320, height=240):
    rows = b"".join(b"\0" + bytes(v for x in range(width) for v in (x * 255 // width, y * 255 // height, 160)) for y in range(height))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def rooms(who):
    return sorted(mx(who, "client/v3/joined_rooms")["joined_rooms"], key=lambda room: len(mx(who, f"client/v3/rooms/{room}/joined_members")["joined"]))


def setup():
    for who, name in NAMES.items():
        mx(who, "client/v3/register", {"type": "m.login.application_service", "username": who})
        mx(who, f"client/v3/profile/@{who}:{SERVER}/displayname", {"displayname": name}, "PUT")
    if mx("sam", "client/v3/joined_rooms")["joined_rooms"]:
        return print("already set up:", rooms("sam"))
    now = int(time.time() * 1000)
    dm = mx("sam", "client/v3/createRoom", {"is_direct": True, "invite": [USER], "preset": "trusted_private_chat"})["room_id"]
    family = mx("mum", "client/v3/createRoom", {"name": "Family", "invite": [USER, f"@sam:{SERVER}"], "preset": "private_chat"})["room_id"]
    for who, room in (("user", dm), ("user", family), ("sam", family)):
        mx(who, f"client/v3/join/{room}", {}, "POST")
    for who, room, ago, text in (
            ("mum", family, 26, "Sunday lunch at ours, 1 o'clock. Who's coming?"),
            ("sam", family, 25.5, "Me! Can I bring Jo?"),
            ("user", family, 25, "Count me in, I'll bring pudding"),
            ("mum", family, 24, "Lovely. Roast chicken unless anyone objects"),
            ("sam", dm, 5, "Are you still on for the cinema tonight?"),
            ("user", dm, 4.8, "Yes, 7:30 at the Odeon?"),
            ("sam", dm, 4.7, "Perfect. I'll get the tickets"),
            ("mum", family, 1, "Don't forget Grandad's birthday on Friday"),
            ("sam", dm, 0.2, "Running 10 minutes late, sorry!")):
        say(who, room, text, now - int(ago * HOUR))
    url = mx("mum", "media/v3/upload?filename=garden.png", data=png(), kind="image/png")["content_uri"]
    mx("mum", f"client/v3/rooms/{family}/send/m.room.message/{time.time_ns()}",
       {"msgtype": "m.image", "body": "garden.png", "url": url, "info": {"mimetype": "image/png", "w": 320, "h": 240}}, "PUT", now - int(0.9 * HOUR))
    say("mum", family, "The garden this morning", now - int(0.9 * HOUR) + 1000)
    print("dm", dm, "family", family)


if sys.argv[1:2] == ["say"]:
    who, text = sys.argv[2], sys.argv[3]
    room = rooms(who)[-1 if sys.argv[4:] else 0]
    print(say(who, room, text))
else:
    setup()
