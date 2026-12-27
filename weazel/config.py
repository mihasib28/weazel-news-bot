from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    token: str
    reporter_channel_id: int
    management_channel_id: int
    management_role_ids: frozenset[int]
    lock_management_channel: bool
    database_url: str
    evidence_dir: Path
    log_dir: Path


def _int(name: str, default: str) -> int:
    raw = (os.getenv(name) or default).strip()
    if not raw.isdigit():
        raise ConfigError(f"{name} must be a numeric Discord ID")
    return int(raw)


def load_config() -> Config:
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise ConfigError("DISCORD_TOKEN is missing (copy .env.example to .env)")
    roles = [r.strip() for r in os.getenv("MANAGEMENT_ROLE_IDS", "").split(",") if r.strip()]
    if not roles or not all(r.isdigit() for r in roles):
        raise ConfigError("MANAGEMENT_ROLE_IDS must list at least one numeric role ID")
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url.startswith(("postgres://", "postgresql://")):
        raise ConfigError("DATABASE_URL must be a Supabase PostgreSQL connection string")
    return Config(
        token=token,
        reporter_channel_id=_int("REPORTER_CHANNEL_ID", "1585847136019288254"),
        management_channel_id=_int("MANAGEMENT_CHANNEL_ID", "1586592156510986270"),
        management_role_ids=frozenset(map(int, roles)),
        lock_management_channel=os.getenv("LOCK_MANAGEMENT_CHANNEL", "true").strip().lower() == "true",
        database_url=database_url,
        evidence_dir=Path(os.getenv("EVIDENCE_DIR") or "data/evidence"),
        log_dir=Path(os.getenv("LOG_DIR") or "logs"),
    )


def setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers = [
        logging.StreamHandler(),
        RotatingFileHandler(log_dir / "bot.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        handlers=handlers,
    )
