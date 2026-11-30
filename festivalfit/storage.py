"""Durable session snapshots; writes commit before a snapshot is published."""
import json
import sqlite3

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, body TEXT NOT NULL)")

    def load(self):
        return {key: json.loads(body) for key, body in self.db.execute("SELECT id, body FROM sessions")}

    def save(self, session):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?)",
                            (session["id"], json.dumps(session, ensure_ascii=False)))
