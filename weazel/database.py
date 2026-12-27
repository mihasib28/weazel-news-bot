from __future__ import annotations

import hashlib
import time
from contextlib import asynccontextmanager

import asyncpg

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
 id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, username TEXT NOT NULL,
 reporter_name TEXT NOT NULL, ingame_name TEXT NOT NULL, cid TEXT NOT NULL,
 title TEXT NOT NULL, description TEXT NOT NULL, links TEXT NOT NULL DEFAULT '',
 fingerprint TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending'
 CHECK (status IN ('Pending','Under Review','Approved','Rejected')),
 submitted_at BIGINT NOT NULL, handled_by BIGINT, handled_at BIGINT, reason TEXT,
 message_id BIGINT, delivered BOOLEAN NOT NULL DEFAULT FALSE,
 notify_pending BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE UNIQUE INDEX IF NOT EXISTS reports_unique_story ON reports (fingerprint) WHERE status <> 'Rejected';
CREATE TABLE IF NOT EXISTS evidence (
 id BIGSERIAL PRIMARY KEY, report_id BIGINT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
 category TEXT NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL, size BIGINT NOT NULL,
 sha256 TEXT NOT NULL, message_id BIGINT
);
CREATE TABLE IF NOT EXISTS status_history (
 id BIGSERIAL PRIMARY KEY, report_id BIGINT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
 old_status TEXT, new_status TEXT NOT NULL, actor_id BIGINT NOT NULL, actor_name TEXT NOT NULL,
 reason TEXT, changed_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
 user_id BIGINT PRIMARY KEY, reporter_name TEXT NOT NULL, ingame_name TEXT NOT NULL,
 cid TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

DRAFT_FIELDS = ("reporter_name", "ingame_name", "cid", "title", "description")
TRANSITIONS = {"Under Review": ("Pending",), "Approved": ("Pending", "Under Review"),
               "Rejected": ("Pending", "Under Review")}


class DuplicateReport(Exception):
    def __init__(self, report_id: int):
        super().__init__(format_report_id(report_id))
        self.report_id = report_id


def format_report_id(report_id: int) -> str:
    return f"WN-{report_id:04d}"


def fingerprint(title: str, description: str) -> str:
    return hashlib.sha256(" ".join(f"{title}\n{description}".casefold().split()).encode()).hexdigest()


class Database:
    """Supabase PostgreSQL storage backed by an async connection pool."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        if not self.database_url:
            raise RuntimeError("DATABASE_URL is missing from .env")
        self._pool = await asyncpg.create_pool(dsn=self.database_url, min_size=1, max_size=5,
                                               command_timeout=60)
        async with self._pool.acquire() as conn:
            await conn.execute(SCHEMA)

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()
            self._pool = None

    def _require_pool(self) -> asyncpg.Pool:
        if not self._pool:
            raise RuntimeError("Database is not connected")
        return self._pool

    @asynccontextmanager
    async def _tx(self):
        async with self._require_pool().acquire() as conn:
            async with conn.transaction():
                yield conn

    async def _one(self, sql: str, *args):
        async with self._require_pool().acquire() as conn:
            return await conn.fetchrow(sql, *args)

    async def _all(self, sql: str, *args):
        async with self._require_pool().acquire() as conn:
            return await conn.fetch(sql, *args)

    async def _run(self, sql: str, *args) -> None:
        async with self._require_pool().acquire() as conn:
            await conn.execute(sql, *args)

    async def get_setting(self, key: str) -> str | None:
        row = await self._one("SELECT value FROM settings WHERE key=$1", key)
        return row["value"] if row else None

    async def set_setting(self, key: str, value: str) -> None:
        await self._run("INSERT INTO settings (key,value) VALUES ($1,$2) "
                        "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", key, value)

    async def save_draft(self, user_id: int, data: dict) -> None:
        await self._run(
            "INSERT INTO drafts (user_id,reporter_name,ingame_name,cid,title,description,updated_at) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7) ON CONFLICT (user_id) DO UPDATE SET "
            "reporter_name=EXCLUDED.reporter_name,ingame_name=EXCLUDED.ingame_name,cid=EXCLUDED.cid,"
            "title=EXCLUDED.title,description=EXCLUDED.description,updated_at=EXCLUDED.updated_at",
            user_id, *(data[field] for field in DRAFT_FIELDS), int(time.time()))

    async def get_draft(self, user_id: int): return await self._one("SELECT * FROM drafts WHERE user_id=$1", user_id)
    async def delete_draft(self, user_id: int) -> None: await self._run("DELETE FROM drafts WHERE user_id=$1", user_id)

    async def find_duplicate(self, title: str, description: str, hashes: list[str] | None = None) -> int | None:
        row = await self._one("SELECT id FROM reports WHERE fingerprint=$1 AND status <> 'Rejected'",
                              fingerprint(title, description))
        if not row and hashes:
            row = await self._one("SELECT r.id FROM reports r JOIN evidence e ON e.report_id=r.id "
                                  "WHERE r.status <> 'Rejected' AND e.sha256 = ANY($1::text[]) LIMIT 1", hashes)
        return row["id"] if row else None

    async def create_report(self, user_id: int, username: str, data: dict, links: str,
                            files: list[dict], submitted_at: int) -> int:
        duplicate = await self.find_duplicate(data["title"], data["description"], [f["sha256"] for f in files])
        if duplicate: raise DuplicateReport(duplicate)
        try:
            async with self._tx() as conn:
                report_id = await conn.fetchval(
                    "INSERT INTO reports (user_id,username,reporter_name,ingame_name,cid,title,description,links,fingerprint,submitted_at) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id",
                    user_id, username, *(data[field] for field in DRAFT_FIELDS), links,
                    fingerprint(data["title"], data["description"]), submitted_at)
                if files:
                    await conn.executemany("INSERT INTO evidence (report_id,category,filename,path,size,sha256) VALUES ($1,$2,$3,$4,$5,$6)",
                        [(report_id, f["category"], f["filename"], f["path"], f["size"], f["sha256"]) for f in files])
                await conn.execute("INSERT INTO status_history (report_id,new_status,actor_id,actor_name,changed_at) VALUES ($1,'Pending',$2,$3,$4)",
                                   report_id, user_id, username, submitted_at)
                await conn.execute("DELETE FROM drafts WHERE user_id=$1", user_id)
        except asyncpg.UniqueViolationError:
            duplicate = await self.find_duplicate(data["title"], data["description"])
            if duplicate: raise DuplicateReport(duplicate) from None
            raise
        return report_id

    async def set_evidence_path(self, report_id: int, old_dir: str, new_dir: str) -> None:
        await self._run("UPDATE evidence SET path=replace(path,$1,$2) WHERE report_id=$3", old_dir, new_dir, report_id)
    async def get_report(self, report_id: int): return await self._one("SELECT * FROM reports WHERE id=$1", report_id)
    async def get_evidence(self, report_id: int): return await self._all("SELECT * FROM evidence WHERE report_id=$1 ORDER BY id", report_id)
    async def get_history(self, report_id: int): return await self._all("SELECT * FROM status_history WHERE report_id=$1 ORDER BY id", report_id)
    async def user_reports(self, user_id: int, limit: int = 10):
        return await self._all("SELECT * FROM reports WHERE user_id=$1 ORDER BY id DESC LIMIT $2", user_id, limit)

    async def change_status(self, report_id: int, new: str, actor_id: int, actor_name: str, reason: str | None = None) -> bool:
        now = int(time.time())
        async with self._tx() as conn:
            row = await conn.fetchrow("SELECT status FROM reports WHERE id=$1 FOR UPDATE", report_id)
            if not row or row["status"] not in TRANSITIONS[new]: return False
            await conn.execute("UPDATE reports SET status=$1,handled_by=$2,handled_at=$3,reason=$4,notify_pending=$5 WHERE id=$6",
                               new, actor_id, now, reason, new in ("Approved", "Rejected"), report_id)
            await conn.execute("INSERT INTO status_history (report_id,old_status,new_status,actor_id,actor_name,reason,changed_at) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                               report_id, row["status"], new, actor_id, actor_name, reason, now)
        return True

    async def set_report_message(self, report_id: int, message_id: int) -> None: await self._run("UPDATE reports SET message_id=$1 WHERE id=$2", message_id, report_id)
    async def set_evidence_message(self, evidence_id: int, message_id: int) -> None: await self._run("UPDATE evidence SET message_id=$1 WHERE id=$2", message_id, evidence_id)
    async def mark_delivered(self, report_id: int) -> None: await self._run("UPDATE reports SET delivered=TRUE WHERE id=$1", report_id)
    async def undelivered(self) -> list[int]: return [r["id"] for r in await self._all("SELECT id FROM reports WHERE delivered=FALSE ORDER BY id")]
    async def pending_notifications(self) -> list[int]: return [r["id"] for r in await self._all("SELECT id FROM reports WHERE notify_pending=TRUE")]
    async def clear_notification(self, report_id: int) -> None: await self._run("UPDATE reports SET notify_pending=FALSE WHERE id=$1", report_id)
