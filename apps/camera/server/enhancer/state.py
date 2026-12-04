import json
import sqlite3
import time

FINAL = ("done",)


class State:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "create table if not exists bursts (key text primary key, status text, frames text, attempts int default 0,"
            " next_try real default 0, error text, outputs text, updated real)"
        )
        self.db.commit()

    def get(self, key):
        row = self.db.execute("select status, attempts, next_try, outputs, frames from bursts where key=?",
                              (key,)).fetchone()
        if not row:
            return None
        return {"status": row[0], "attempts": row[1], "next_try": row[2], "outputs": json.loads(row[3] or "{}"),
                "frames": json.loads(row[4] or "[]")}

    def due(self, key, dry_run=False):
        row = self.get(key)
        if row is None:
            return True
        if row["status"] in FINAL:
            return False
        if row["status"] == "dry-run":
            return not dry_run
        return row["next_try"] <= time.time()

    def set(self, key, status, frames=None, error=None, outputs=None, retry_after=None):
        prev = self.get(key) or {"attempts": 0, "outputs": {}}
        attempts = prev["attempts"] + (1 if status == "failed" else 0)
        next_try = time.time() + (retry_after if retry_after is not None else min(3600 * 6, 300 * 2 ** attempts))
        self.db.execute(
            "insert into bursts (key, status, frames, attempts, next_try, error, outputs, updated) values (?,?,?,?,?,?,?,?)"
            " on conflict(key) do update set status=excluded.status, frames=coalesce(excluded.frames, frames),"
            " attempts=excluded.attempts, next_try=excluded.next_try, error=excluded.error, outputs=excluded.outputs,"
            " updated=excluded.updated",
            (key, status, json.dumps(frames) if frames else None, attempts, next_try, error,
             json.dumps({**prev["outputs"], **(outputs or {})}), time.time()),
        )
        self.db.commit()

    def with_status(self, status):
        return [r[0] for r in self.db.execute("select key from bursts where status=?", (status,)).fetchall()]

    def rows(self):
        rows = self.db.execute("select key, status, attempts, error, outputs from bursts order by updated").fetchall()
        return [(k, st, n, err, ",".join(json.loads(out or "{}").get("missing") or []) or "-")
                for k, st, n, err, out in rows]
