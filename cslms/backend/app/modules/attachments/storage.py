"""Blob storage abstraction + content validation (COM-03, SEC-T07, F-13).

* Storage keys are random UUIDs — the filename is metadata only and never
  becomes a path (no traversal, no guessable URLs).
* Local private volume by default; nothing in storage is web-served.
* Content type is decided by MAGIC BYTES against an allow-list, never by the
  client's declared Content-Type.
"""

from __future__ import annotations

import hashlib
import re
import socket
import uuid
from pathlib import Path

from app.core.config import get_settings

CHUNK = 64 * 1024


class LocalStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        uuid.UUID(key.replace("/", ""))  # keys are UUID-derived only
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise ValueError("invalid storage key")
        return p

    def new_key(self) -> str:
        u = uuid.uuid4().hex
        return f"{u[:2]}/{u[2:]}"

    def write(self, key: str, data: bytes) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(p)

    def path(self, key: str) -> Path:
        return self._path(key)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


def get_storage() -> LocalStorage:
    return LocalStorage(get_settings().storage_path)


# ------------------------------------------------------------ content sniffing

_SIGNATURES: list[tuple[bytes, int, str]] = [
    (b"\x89PNG\r\n\x1a\n", 0, "image/png"),
    (b"\xff\xd8\xff", 0, "image/jpeg"),
    (b"GIF87a", 0, "image/gif"),
    (b"GIF89a", 0, "image/gif"),
    (b"%PDF-", 0, "application/pdf"),
    (b"PK\x03\x04", 0, "application/zip"),          # zip, docx, xlsx, pptx
]
_EXT_FOR = {
    "image/png": {".png"}, "image/jpeg": {".jpg", ".jpeg"}, "image/gif": {".gif"},
    "application/pdf": {".pdf"}, "application/zip": {".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods"},
    "text/plain": {".txt", ".log", ".csv", ".json", ".md", ".xml", ".yaml", ".yml", ".har"},
}
_TEXT_EXTS = _EXT_FOR["text/plain"]


def sniff(data: bytes, filename: str) -> str | None:
    """Return the detected allowed MIME type, or None if the content is not allowed."""
    ext = Path(filename).suffix.lower()
    for sig, off, mime in _SIGNATURES:
        if data[off:off + len(sig)] == sig:
            return mime if ext in _EXT_FOR[mime] else None
    if ext in _TEXT_EXTS:
        head = data[:8192]
        if b"\x00" in head:
            return None
        try:
            head.decode("utf-8")
        except UnicodeDecodeError as e:
            if e.start < len(head) - 4:  # a truncated multibyte char at the cut is fine
                return None
        return "text/plain"
    return None


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]")


def safe_filename(name: str) -> str:
    base = Path(name.replace("\\", "/")).name.strip() or "file"
    base = _SAFE_NAME.sub("_", base)[:200]
    return base.lstrip(".") or "file"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clamav_scan(data: bytes) -> str:
    """INSTREAM to clamd (GPL tool used as a separate service). Returns clean|infected."""
    s = get_settings()
    with socket.create_connection((s.clamav_host, s.clamav_port), timeout=30) as sock:
        sock.sendall(b"zINSTREAM\0")
        for i in range(0, len(data), CHUNK):
            chunk = data[i:i + CHUNK]
            sock.sendall(len(chunk).to_bytes(4, "big") + chunk)
        sock.sendall(b"\0\0\0\0")
        reply = sock.recv(4096)
    return "clean" if reply.rstrip(b"\0").endswith(b"OK") else "infected"
