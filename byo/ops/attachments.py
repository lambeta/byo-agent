"""Chat attachments — files the person uploads for MinerU to parse on demand.

Mechanism: the dashboard's multipart route hands each file here; save() sanitizes
the name the way _static guards paths, writes it under
<home>/attachments/<session>/<random>-<name> and enforces the active MinerU
mode's published ceilings at receive time, so a file the server would refuse
never touches the disk. resolve() turns the id a chat request carries back into
(name, path), refusing anything that escapes the session's folder. Parsing
itself is not here: the model calls mineru__parse_documents with the local path
when an answer needs the document (on-demand, the accepted plan).

Rejected alternative: a global upload folder. Attachments belong to the chat
that sent them; a per-session folder keeps retention and cleanup answerable in
one path and makes cross-session id reuse a miss, not a leak.
"""

from __future__ import annotations

import re
import secrets
from pathlib import Path

from byo.mcp.config import (
    MINERU_FLASH_MAX_BYTES,
    MINERU_PRECISION_MAX_BYTES,
    MINERU_SERVER_NAME,
    mineru_mode,
)

# MinerU's documented input formats: PDF and Office documents, plus images.
ALLOWED_SUFFIXES = {
    ".pdf",
    ".docx",
    ".pptx",
    ".xlsx",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
}

# The Flash path (no MINERU_API_TOKEN) also caps a PDF at 20 pages; precision
# allows 200. The count is read best-effort from the PDF's page objects.
MODE_LIMITS = {
    "flash": {"bytes": MINERU_FLASH_MAX_BYTES, "pages": 20, "label": "无 token（10 MB / 20 页）"},
    "precision": {
        "bytes": MINERU_PRECISION_MAX_BYTES,
        "pages": 200,
        "label": "有 token（200 MB / 200 页）",
    },
}

MAX_NAME_CHARS = 80
_PAGE_OBJECT = re.compile(rb"/Type\s*/Page(?![s/\w])")


class AttachmentRejected(ValueError):
    """A refusal the person reads: it names the reason, the mode and the numbers."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def active_mode(settings) -> str:
    """The MinerU mode uploads are held to; without a mineru server, the safer one."""
    for server in getattr(settings, "mcp_servers", ()) or ():
        if server.name == MINERU_SERVER_NAME:
            return mineru_mode(server.env)
    return "flash"


def sanitize_filename(name: str) -> str:
    """Keep letters (any script), digits and '._- ()'; replace the rest, drop dots
    at the front so the result can never be a hidden file or a path segment."""
    base = Path(name.replace("\\", "/")).name
    cleaned = "".join(
        ch if (ch.isalnum() or ch in "._- ()") else "_" for ch in base
    ).strip(" .")
    return cleaned[:MAX_NAME_CHARS] or "file"


def pdf_page_count(data: bytes) -> int | None:
    """Best-effort page count from the raw PDF; None when it cannot be told."""
    count = len(_PAGE_OBJECT.findall(data))
    return count or None


def _dir_for(settings, session_id: str) -> Path:
    safe_session = sanitize_filename(session_id or "default")
    return settings.home / "attachments" / safe_session


def save(settings, session_id: str, filename: str, data: bytes) -> dict:
    """Write one uploaded file under its session's folder, or refuse it by name."""
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        allowed = "、".join(sorted(ALLOWED_SUFFIXES))
        raise AttachmentRejected(
            "bad_type", f"不支持的文件类型「{suffix or '无扩展名'}」；支持：{allowed}"
        )
    mode = active_mode(settings)
    limits = MODE_LIMITS[mode]
    if len(data) > limits["bytes"]:
        raise AttachmentRejected(
            "too_large",
            f"文件 {len(data) / 1024 / 1024:.1f} MB，超过当前 MinerU 模式"
            f"（{limits['label']}）的单文件上限 "
            f"{limits['bytes'] // 1024 // 1024} MB",
        )
    if suffix == ".pdf":
        pages = pdf_page_count(data)
        if pages is not None and pages > limits["pages"]:
            raise AttachmentRejected(
                "too_many_pages",
                f"PDF 共 {pages} 页，超过当前 MinerU 模式（{limits['label']}）的 "
                f"{limits['pages']} 页上限",
            )
    folder = _dir_for(settings, session_id)
    folder.mkdir(parents=True, exist_ok=True)
    stored = f"{secrets.token_hex(4)}-{sanitize_filename(filename)}"
    target = folder / stored
    target.write_bytes(data)
    return {"id": stored, "name": sanitize_filename(filename), "size": len(data)}


def resolve(settings, session_id: str, attachment_id: str) -> dict:
    """Turn a chat request's attachment id back into (name, path); never escape."""
    folder = _dir_for(settings, session_id).resolve()
    candidate = (folder / str(attachment_id)).resolve()
    if (
        not str(attachment_id)
        or ".." in Path(str(attachment_id)).parts
        or candidate.parent != folder
        or not candidate.is_file()
    ):
        raise AttachmentRejected("not_found", f"附件不存在：{attachment_id}")
    name = candidate.name.split("-", 1)[-1]
    return {"id": candidate.name, "name": name, "path": str(candidate)}


def manifest_text(attachments: list[dict]) -> str:
    """The block appended to the user's message so the model can find the files."""
    lines = [
        "",
        "",
        "[Attachments]",
        *[f"- {item['name']}: {item['path']}" for item in attachments],
        (
            "To read an attachment, call mineru__parse_documents with its local "
            "path above, and cite the page numbers of the parsed text in your "
            "answer."
        ),
    ]
    return "\n".join(lines)
