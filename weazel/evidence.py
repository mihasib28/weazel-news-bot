"""Validate modal uploads and save them to disk (Discord's attachment URLs expire)."""
from __future__ import annotations

import hashlib
import re
import shutil
import uuid
from pathlib import Path

import discord

MAX_FILES = {"image": 5, "video": 3, "additional": 5}
BLOCKED = {".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".js", ".vbs", ".ps1", ".jar", ".lnk", ".sh"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi"}


class EvidenceError(Exception):
    """Message is safe to show to the reporter."""


def safe_name(name: str) -> str:
    path = Path(re.sub(r"[^A-Za-z0-9._-]", "_", name))
    return (path.stem[:60].strip("._") or "file") + path.suffix.lower()[:10]


def validate(category: str, filename: str, size: int, limit: int) -> None:
    ext = Path(filename).suffix.lower()
    if ext in BLOCKED:
        raise EvidenceError(f"`{safe_name(filename)}`: that file type isn't allowed.")
    if category == "image" and ext not in IMAGE_EXT:
        raise EvidenceError(f"`{safe_name(filename)}` isn't a supported image (PNG, JPG, GIF, WEBP).")
    if category == "video" and ext not in VIDEO_EXT:
        raise EvidenceError(f"`{safe_name(filename)}` isn't a supported video (MP4, MOV, WEBM, MKV, AVI).")
    if size > limit:
        raise EvidenceError(
            f"`{safe_name(filename)}` is over the {limit // 1_048_576} MB upload limit. "
            "Compress it, or paste a link (YouTube, Streamable, Drive) instead."
        )


async def save_uploads(uploads: dict[str, list[discord.Attachment]], root: Path,
                       limit: int) -> tuple[Path, list[dict]]:
    """Download everything into a staging folder. All or nothing."""
    for category, attachments in uploads.items():
        if len(attachments) > MAX_FILES[category]:
            raise EvidenceError(f"Too many {category} files (maximum {MAX_FILES[category]}).")
        for attachment in attachments:
            validate(category, attachment.filename, attachment.size, limit)

    staging = root / f"staging-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    files: list[dict] = []
    try:
        for category, attachments in uploads.items():
            for attachment in attachments:
                data = await attachment.read()
                name = safe_name(f"{len(files) + 1:02d}_{attachment.filename}")
                (staging / name).write_bytes(data)
                files.append({
                    "category": category, "filename": name, "path": str(staging / name),
                    "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                })
    except (discord.HTTPException, OSError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise EvidenceError("A file couldn't be downloaded. Please upload your evidence again.") from exc
    return staging, files


def parse_links(text: str) -> str:
    links = text.split()
    if any(not re.match(r"https?://\S+\.\S+", link) for link in links):
        raise EvidenceError("Links must be full URLs starting with http:// or https://, one per line.")
    return "\n".join(links)
