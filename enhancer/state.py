import json
import sqlite3
import time


class State:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute(
            "create table if not exists bursts (key text primary key, status text, frames text, attempts int default 0,"
            " next_try real default 0, error text, outputs text, updated real)"
        )
        self.db.commit()

    def get(self, key):
        row = self.db.execute("select status, attempts, next_try, outputs from bursts where key=?", (key,)).fetchone()
        if not row:
            return None
        return {"status": row[0], "attempts": row[1], "next_try": row[2], "outputs": json.loads(row[3] or "{}")}

    def due(self, key):
        row = self.get(key)
        if row is None:
            return True
        return row["status"] == "failed" and row["next_try"] <= time.time()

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

    def rows(self):
        return self.db.execute("select key, status, attempts, error from bursts order by updated").fetchall()
