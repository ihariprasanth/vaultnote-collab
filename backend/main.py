"""VaultNote Collab backend: RBAC notes, revision diffs, SQLite FTS5 search, audit log."""

from __future__ import annotations

import base64
import difflib
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK(role IN ('viewer','editor','admin')),
    salt TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(title, content, content='notes', content_rowid='id');

CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, title, content) VALUES (new.id, new.title, new.content);
END;
CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, content) VALUES('delete', old.id, old.title, old.content);
    INSERT INTO notes_fts(rowid, title, content) VALUES (new.id, new.title, new.content);
END;
CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, content) VALUES('delete', old.id, old.title, old.content);
END;

CREATE TABLE IF NOT EXISTS note_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    edited_by TEXT NOT NULL,
    edited_at TEXT NOT NULL,
    FOREIGN KEY(note_id) REFERENCES notes(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target_id INTEGER,
    created_at TEXT NOT NULL
);
"""


def _db_path() -> str:
    raw = os.getenv("DATABASE_URL", "sqlite:///./vaultnote.db")
    return raw.replace("sqlite:///", "", 1) if raw.startswith("sqlite:///") else raw


def init_db() -> None:
    path = _db_path()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(SCHEMA_SQL)
        conn.commit()


@contextmanager
def db_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode((s + "=" * ((4 - len(s) % 4) % 4)).encode("ascii"))


def _hash_pw(pw: str, salt: str | None = None) -> tuple[str, str]:
    s = salt or secrets.token_hex(16)
    return s, hashlib.pbkdf2_hmac("sha256", pw.encode(), s.encode(), 100_000).hex()


def _secret() -> bytes:
    return os.getenv("JWT_SECRET", "dev-vaultnote-secret").encode("utf-8")


def _issue_token(uid: int, username: str, role: str) -> str:
    now = int(time.time())
    hdr = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    pld = _b64(json.dumps({"sub": uid, "username": username, "role": role, "exp": now + 7200}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_secret(), f"{hdr}.{pld}".encode(), hashlib.sha256).digest())
    return f"{hdr}.{pld}.{sig}"


def _decode_token(token: str) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid token")
    hdr, pld, sig = parts
    exp_sig = _b64(hmac.new(_secret(), f"{hdr}.{pld}".encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, exp_sig):
        raise ValueError("Signature mismatch")
    data = json.loads(_b64d(pld).decode())
    if int(data["exp"]) < int(time.time()):
        raise ValueError("Token expired")
    return data


bearer = HTTPBearer(auto_error=False)


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if not creds:
        raise HTTPException(status_code=401, detail="Missing token")
    try:
        return _decode_token(creds.credentials)
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def require_role(*roles: str):
    def _dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail=f"Requires role in {roles}")
        return user
    return _dep


class RegisterIn(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    role: Literal["viewer", "editor", "admin"] = "editor"


class LoginIn(BaseModel):
    username: str
    password: str


class NoteIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=20_000)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="VaultNote Collab API", version="1.0.0", lifespan=lifespan)
origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "vaultnote-collab"}


@app.post("/auth/register", status_code=201)
def register(body: RegisterIn) -> dict:
    salt, pw_hash = _hash_pw(body.password)
    with db_conn() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users (username, role, salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (body.username.lower(), body.role, salt, pw_hash, _now()),
            )
            uid = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Username exists") from exc
    return {"id": uid, "username": body.username.lower(), "role": body.role, "access_token": _issue_token(uid, body.username.lower(), body.role)}


@app.post("/auth/login")
def login(body: LoginIn) -> dict:
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (body.username.lower(),)).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    _, cand = _hash_pw(body.password, salt=row["salt"])
    if not hmac.compare_digest(cand, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"id": row["id"], "username": row["username"], "role": row["role"], "access_token": _issue_token(row["id"], row["username"], row["role"])}


@app.get("/notes")
def list_notes(q: str | None = Query(default=None), _user: dict = Depends(current_user)) -> list[dict]:
    with db_conn() as conn:
        if q and q.strip():
            safe_q = q.strip().replace('"', "")
            rows = conn.execute(
                """
                SELECT n.* FROM notes n
                JOIN notes_fts f ON f.rowid = n.id
                WHERE notes_fts MATCH ?
                ORDER BY n.updated_at DESC
                """,
                (safe_q,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM notes ORDER BY updated_at DESC").fetchall()
    return [dict(r) for r in rows]


@app.post("/notes", status_code=201)
def create_note(body: NoteIn, user: dict = Depends(require_role("editor", "admin"))) -> dict:
    ts = _now()
    with db_conn() as conn:
        cur = conn.execute(
            "INSERT INTO notes (title, content, version, updated_by, updated_at) VALUES (?, ?, 1, ?, ?)",
            (body.title.strip(), body.content, user["username"], ts),
        )
        nid = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO note_revisions (note_id, version, title, content, edited_by, edited_at) VALUES (?, 1, ?, ?, ?, ?)",
            (nid, body.title.strip(), body.content, user["username"], ts),
        )
        conn.execute("INSERT INTO audit_log (actor, action, target_id, created_at) VALUES (?, 'CREATE_NOTE', ?, ?)", (user["username"], nid, ts))
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
    return dict(row)


@app.put("/notes/{note_id}")
def update_note(note_id: int, body: NoteIn, user: dict = Depends(require_role("editor", "admin"))) -> dict:
    ts = _now()
    with db_conn() as conn:
        existing = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Note not found")
        next_ver = existing["version"] + 1
        conn.execute(
            "UPDATE notes SET title = ?, content = ?, version = ?, updated_by = ?, updated_at = ? WHERE id = ?",
            (body.title.strip(), body.content, next_ver, user["username"], ts, note_id),
        )
        conn.execute(
            "INSERT INTO note_revisions (note_id, version, title, content, edited_by, edited_at) VALUES (?, ?, ?, ?, ?, ?)",
            (note_id, next_ver, body.title.strip(), body.content, user["username"], ts),
        )
        conn.execute("INSERT INTO audit_log (actor, action, target_id, created_at) VALUES (?, 'UPDATE_NOTE', ?, ?)", (user["username"], note_id, ts))
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    return dict(row)


@app.get("/notes/{note_id}/revisions")
def note_revisions(note_id: int, _user: dict = Depends(current_user)) -> dict:
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM note_revisions WHERE note_id = ? ORDER BY version ASC", (note_id,)).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="Note not found")
    revs = [dict(r) for r in rows]
    diff_lines: list[str] = []
    if len(revs) >= 2:
        diff_lines = list(
            difflib.unified_diff(
                revs[-2]["content"].splitlines(),
                revs[-1]["content"].splitlines(),
                fromfile=f"v{revs[-2]['version']}",
                tofile=f"v{revs[-1]['version']}",
                lineterm="",
            )
        )
    return {"revisions": revs, "latest_diff": "\n".join(diff_lines)}


@app.delete("/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response, response_model=None)
def delete_note(note_id: int, user: dict = Depends(require_role("admin"))):
    with db_conn() as conn:
        cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Note not found")
        conn.execute("INSERT INTO audit_log (actor, action, target_id, created_at) VALUES (?, 'DELETE_NOTE', ?, ?)", (user["username"], note_id, _now()))


@app.get("/audit")
def audit_log(user: dict = Depends(require_role("admin"))) -> list[dict]:
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 50").fetchall()
    return [dict(r) for r in rows]
