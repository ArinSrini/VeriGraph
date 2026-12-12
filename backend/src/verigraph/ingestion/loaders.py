"""Document loaders: Markdown, plain text and PDF → (title, text)."""

from __future__ import annotations

import io
import re
from pathlib import Path

from verigraph.domain.models import DocumentIn
from verigraph.errors import ValidationFailed

_FRONT = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def _title_from_markdown(text: str, fallback: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def parse_markdown(raw: str, fallback_title: str, source: str) -> DocumentIn:
    meta: dict[str, str] = {}
    m = _FRONT.match(raw)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        raw = raw[m.end() :]
    title = meta.pop("title", "") or _title_from_markdown(raw, fallback_title)
    return DocumentIn(title=title, text=raw, source=source, metadata=meta)


def load_bytes(name: str, data: bytes, source: str = "upload") -> DocumentIn:
    suffix = Path(name).suffix.lower()
    stem = Path(name).stem.replace("-", " ").replace("_", " ").strip() or "Untitled"
    if suffix in {".md", ".markdown", ".txt", ""}:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ValidationFailed("text files must be UTF-8") from e
        return parse_markdown(text, stem.title(), source)
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = [p.extract_text() or "" for p in reader.pages]
        text = "\n\n".join(pages).strip()
        if not text:
            raise ValidationFailed("the PDF has no extractable text (scanned PDFs need OCR first)")
        title = reader.metadata.title if reader.metadata and reader.metadata.title else stem.title()
        return DocumentIn(title=str(title), text=text, source=source)
    raise ValidationFailed(f"unsupported file type {suffix!r}; use .md, .txt or .pdf")


def load_path(path: Path) -> DocumentIn:
    return load_bytes(path.name, path.read_bytes(), source=f"corpus/{path.name}")
