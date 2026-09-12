"""Page-stable PDF extraction for standards evidence."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from pypdf import PdfReader

from .models import StandardChunk, StandardDocument


def _parts(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    cursor = 0
    while cursor < len(text):
        end = min(cursor + limit, len(text))
        if end < len(text):
            split = text.rfind("\n", cursor, end)
            if split > cursor:
                end = split
        part = text[cursor:end].strip()
        if part:
            parts.append(part)
        cursor = max(end, cursor + 1)
    return parts or [""]


def extract_pdf_chunks(
    pdf: str | Path,
    document: StandardDocument,
    *,
    max_characters: int = 2800,
) -> tuple[StandardChunk, ...]:
    source = Path(pdf).resolve()
    if not source.is_file():
        raise ValueError("PDF source is missing")
    if sha256(source.read_bytes()).hexdigest() != document.sha256:
        raise ValueError("PDF hash does not match the document catalog")
    if max_characters < 256:
        raise ValueError("max_characters is too small")

    chunks: list[StandardChunk] = []
    reader = PdfReader(source)
    for page_number, page in enumerate(reader.pages, start=1):
        extracted = (page.extract_text() or "").strip()
        page_parts = _parts(extracted, max_characters) if extracted else [""]
        for part_number, text in enumerate(page_parts, start=1):
            identity = (
                f"{document.document_id}\0{document.sha256}\0{page_number}\0"
                f"{part_number}\0{sha256(text.encode('utf-8')).hexdigest()}"
            )
            chunks.append(StandardChunk.create(
                chunk_id="KCH-" + sha256(identity.encode("utf-8")).hexdigest()[:24],
                document=document,
                section=f"page-{page_number}",
                page_start=page_number,
                page_end=page_number,
                text=text,
                extraction_status="EXTRACTED" if text else "NO_TEXT",
            ))
    return tuple(chunks)


__all__ = ["extract_pdf_chunks"]
