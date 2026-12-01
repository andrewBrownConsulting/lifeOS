import os
import sqlite3
import struct
import subprocess
import sys
import tempfile

import numpy as np
import tifffile

PRETTY = [
    ("toneequal", "compress shadows/highlights | EIGF | medium"),
    ("colorbalancergb", "basic colorfulness | vibrant colors"),
    ("bilat", "clarity"),
    ("diffuse", "dehaze | default"),
    ("diffuse", "sharpness | normal"),
]
LIGHT_SHARPNESS = (2, struct.pack("<ififf4ff4fi", 1, 0.0, 3, 2.94, 0.0, 1, 1, 1, 1, 0.0, 0.0065, -0.25, -0.25,
                                  -0.2774, 0))
STYLES = {
    "pretty": PRETTY,
    "pretty-denoise": [i for i in PRETTY if i[1] != "sharpness | normal"]
    + [("diffuse", "light sharpness", LIGHT_SHARPNESS), ("atrous", "denoise & sharpen")],
}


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


def make_style(configdir, name, items):
    db = sqlite3.connect(os.path.join(configdir, "data.db"))
    cur = db.cursor()
    cur.execute("delete from style_items where styleid in (select id from styles where name=?)", (name,))
    cur.execute("delete from styles where name=?", (name,))
    cur.execute("insert into styles (name, description) values (?, 'photo-enhancer')", (name,))
    sid = cur.execute("select id from styles where name=?", (name,)).fetchone()[0]
    seen = {}
    for num, item in enumerate(items):
        op, label = item[0], item[1]
        prio = seen.get(op, 0)
        seen[op] = prio + 1
        multi_name = label if prio > 0 else ""
        if len(item) == 2:
            cur.execute(
                "insert into style_items select ?, ?, op_version, operation, op_params, 1, blendop_params, "
                "blendop_version, ?, ?, 0 from presets where operation=? and name=?",
                (sid, num, prio, multi_name, op, "_builtin_" + label),
            )
            if cur.rowcount != 1:
                sys.exit(f"preset not found: {op} {label}")
        else:
            version, params = item[2]
            cur.execute("insert into style_items values (?, ?, ?, ?, ?, 1, NULL, 0, ?, ?, 0)",
                        (sid, num, version, op, params, prio, multi_name))
    db.commit()
    for row in cur.execute("select num, operation, multi_priority, multi_name from style_items where styleid=?", (sid,)):
        print(name, row)


if __name__ == "__main__":
    target = sys.argv[1]
    init_config(target)
    for style, items in STYLES.items():
        make_style(target, style, items)
