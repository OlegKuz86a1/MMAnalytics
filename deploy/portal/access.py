"""Server-side sessions. Only an opaque random token goes to the browser."""
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

DAY = 86400
PROJECTS = 2


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**16,
                          r=8, p=2, maxmem=128 * 1024**2).hex()


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Store:
    def __init__(self, base: Path, clock=time.time):
        self.base = base
        self.clock = clock
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.accounts = json.loads((base / "accounts.json").read_text())
        if not self.accounts:
            raise RuntimeError("Provision an account first")
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS spaces (
                id TEXT PRIMARY KEY, owner TEXT UNIQUE, expires INTEGER, uploads INTEGER DEFAULT 0,
                CHECK ((owner IS NULL) = (expires IS NOT NULL))
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY, space TEXT REFERENCES spaces(id) ON DELETE CASCADE,
                deadline INTEGER NOT NULL, tag TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS budgets (
                kind TEXT NOT NULL, client TEXT NOT NULL, until INTEGER NOT NULL, used INTEGER,
                PRIMARY KEY(kind,client)
            );
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.base / "access.sqlite")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def verify(self, name, password):
        record = self.accounts.get(name, next(iter(self.accounts.values())))
        actual = password_hash(password, record["salt"])
        return hmac.compare_digest(actual, record["hash"]) and name in self.accounts

    def issue(self, owner=None):
        token, space = secrets.token_urlsafe(32), uuid4().hex
        deadline = int(self.clock()) + (DAY if owner is None else 12 * 3600)
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO spaces(id,owner,expires) VALUES (?,?,?)",
                       (space, owner, None if owner else deadline))
            if owner:
                space = db.execute("SELECT id FROM spaces WHERE owner=?", (owner,)).fetchone()[0]
            db.execute("INSERT INTO sessions VALUES (?,?,?,?)",
                       (digest(token), space, deadline, secrets.token_hex(16)))
        return token, deadline

    def lookup(self, token):
        if not token or len(token) != 43:
            return None
        now = self.clock()
        with self.db() as db:
            row = db.execute("""SELECT id, owner, expires, uploads, deadline, tag
              FROM sessions JOIN spaces ON space=id WHERE token=? AND deadline>?
              AND (expires IS NULL OR expires>?)""", (digest(token), now, now)).fetchone()
        if row and (not row["owner"] or row["owner"] in self.accounts):
            return dict(row)
        return None

    def logout(self, token):
        with self.db() as db:
            db.execute("DELETE FROM sessions WHERE token=?", (digest(token),))

    def expired(self):
        now = self.clock()
        with self.db() as db:
            db.execute("DELETE FROM sessions WHERE deadline<=?", (now,))
            db.execute("DELETE FROM budgets WHERE until<=?", (now,))
            return [r[0] for r in db.execute("SELECT id FROM spaces WHERE expires<=?", (now,))]

    def forget(self, space):
        with self.db() as db:
            db.execute("DELETE FROM spaces WHERE id=? AND expires<=?", (space, self.clock()))

    def reserve(self, space):
        with self.db() as db:
            return db.execute("""UPDATE spaces SET uploads=uploads+1 WHERE id=?
                AND expires>? AND uploads<?""", (space, self.clock(), PROJECTS)).rowcount == 1

    def refund(self, space):
        with self.db() as db:
            db.execute("UPDATE spaces SET uploads=max(0,uploads-1) WHERE id=?", (space,))

    def allow(self, kind, client, maximum, seconds):
        now = int(self.clock())
        with self.db() as db:
            return db.execute("""INSERT INTO budgets VALUES (?,?,?,1)
                ON CONFLICT(kind,client) DO UPDATE SET
                used=CASE WHEN until<=? THEN 1 ELSE used+1 END,
                until=CASE WHEN until<=? THEN excluded.until ELSE until END
                WHERE until<=? OR used<?""", (kind, digest(client), now+seconds,
                                              now, now, now, maximum)).rowcount == 1
