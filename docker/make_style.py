import os
import sqlite3
import subprocess
import sys
import tempfile

import numpy as np
import tifffile

STYLE = "pretty"
ITEMS = [
    ("toneequal", "compress shadows/highlights | EIGF | medium"),
    ("colorbalancergb", "basic colorfulness | vibrant colors"),
    ("bilat", "clarity"),
    ("diffuse", "dehaze | default"),
    ("diffuse", "sharpness | normal"),
]


def init_config(configdir):
    os.makedirs(configdir, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "seed.tif")
        tifffile.imwrite(src, np.full((16, 16, 3), 128, np.uint8), photometric="rgb")
        subprocess.run(
            [os.environ["DARKTABLE_CLI"], src, os.path.join(tmp, "seed.jpg"),
             "--core", "--configdir", configdir, "--library", ":memory:", "--disable-opencl"],
            check=True,
        )


def make_style(configdir):
    db = sqlite3.connect(os.path.join(configdir, "data.db"))
    cur = db.cursor()
    cur.execute("delete from style_items where styleid in (select id from styles where name=?)", (STYLE,))
    cur.execute("delete from styles where name=?", (STYLE,))
    cur.execute("insert into styles (name, description) values (?, 'photo-enhancer')", (STYLE,))
    sid = cur.execute("select id from styles where name=?", (STYLE,)).fetchone()[0]
    seen = {}
    for num, (op, preset) in enumerate(ITEMS):
        prio = seen.get(op, 0)
        seen[op] = prio + 1
        cur.execute(
            "insert into style_items select ?, ?, op_version, operation, op_params, 1, blendop_params, "
            "blendop_version, ?, ?, 0 from presets where operation=? and name=?",
            (sid, num, prio, preset if prio > 0 else "", op, "_builtin_" + preset),
        )
        if cur.rowcount != 1:
            sys.exit(f"preset not found: {op} {preset}")
    db.commit()
    for row in cur.execute("select num, operation, multi_priority, multi_name from style_items where styleid=?", (sid,)):
        print(row)


if __name__ == "__main__":
    target = sys.argv[1]
    init_config(target)
    make_style(target)
