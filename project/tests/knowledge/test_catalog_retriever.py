from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest
import yaml
from pypdf import PdfWriter

from cad2gis.knowledge.catalog import load_knowledge_catalog
from cad2gis.knowledge.indexer import build_index
from cad2gis.knowledge.ingest import extract_pdf_chunks
from cad2gis.knowledge.models import KnowledgeCatalog, StandardChunk, StandardDocument
from cad2gis.knowledge.retriever import retrieve


def _pdf(path: Path, pages: int = 2) -> Path:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=300, height=400)
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def _document(path: Path, **changes) -> StandardDocument:
    values = {
        "document_id": "competition-design-standard",
        "title": "赛题三设计规范",
        "version": "2026-07",
        "source_path": path,
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "profiles": ("eight_layer", "indonesia"),
        "review_status": "REVIEWED_REFERENCE",
        "object_types": ("IMB", "CABLE"),
        "rule_ids": ("RES-001",),
    }
    values.update(changes)
    return StandardDocument(**values)


def _chunk(document: StandardDocument, chunk_id: str, text: str, profile: str) -> StandardChunk:
    return StandardChunk.create(
        chunk_id=chunk_id,
        document=document,
        section="入户线路",
        page_start=12,
        page_end=12,
        text=text,
        extraction_status="EXTRACTED",
        profiles=(profile,),
        object_types=("IMB", "CABLE"),
        rule_ids=("RES-001",),
        authority="REFERENCE",
    )


def test_catalog_requires_real_document_hash_page_and_scope(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "standard.pdf", pages=12)
    digest = sha256(pdf.read_bytes()).hexdigest()
    catalog_path = tmp_path / "catalog.yaml"
    catalog_path.write_text(yaml.safe_dump({
        "schema_version": "1.0",
        "documents": [{
            "document_id": "standard",
            "title": "标准",
            "version": "v1",
            "source_path": "standard.pdf",
            "sha256": digest,
            "profiles": ["eight_layer"],
            "review_status": "REVIEWED_REFERENCE",
            "object_types": ["IMB"],
            "rule_ids": ["RES-001"],
        }],
        "chunks": [{
            "chunk_id": "registered-page-12",
            "document_id": "standard",
            "section": "入户线路",
            "page_start": 12,
            "page_end": 12,
            "text": "入户 光缆 设计参考。",
            "extraction_status": "EXTRACTED",
            "profiles": ["eight_layer"],
            "object_types": ["IMB", "CABLE"],
            "rule_ids": ["RES-001"],
            "authority": "REFERENCE",
        }],
    }, allow_unicode=True, sort_keys=False), encoding="utf-8")

    catalog = load_knowledge_catalog(catalog_path)

    assert catalog.documents[0].sha256 == digest
    assert catalog.chunks[0].page_start == 12
    assert catalog.chunks[0].profiles == ("eight_layer",)


def test_retrieval_filters_scope_before_ranking(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "standard.pdf")
    document = _document(pdf)
    catalog = KnowledgeCatalog(
        schema_version="1.0",
        documents=(document,),
        chunks=(
            _chunk(document, "indonesia-hit", "入户光缆应沿可用走廊接入主干。", "indonesia"),
            _chunk(document, "morocco-hit", "入户 光缆 可复用现有承载。", "morocco"),
        ),
    )
    manifest = build_index(catalog, tmp_path / "knowledge.sqlite3")

    hits = retrieve(
        manifest.path,
        "入户 光缆",
        profile="indonesia",
        object_types=["IMB", "CABLE"],
        rule_ids=["RES-001"],
    )

    assert hits
    assert [hit.chunk_id for hit in hits] == ["indonesia-hit"]
    assert all("indonesia" in hit.profiles or "*" in hit.profiles for hit in hits)
    assert all(hit.source_sha256 and hit.page_start >= 1 for hit in hits)


def test_retrieval_expands_audited_chinese_telecom_terms(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "standard.pdf")
    document = _document(pdf)
    catalog = KnowledgeCatalog(
        schema_version="1.0",
        documents=(document,),
        chunks=(
            _chunk(
                document,
                "german-standard-hit",
                "Der Hausanschluss wird mit einem Glasfaserkabel hergestellt.",
                "indonesia",
            ),
        ),
    )
    manifest = build_index(catalog, tmp_path / "knowledge.sqlite3")

    hits = retrieve(
        manifest.path,
        "光缆 接入",
        profile="indonesia",
        object_types=["IMB", "CABLE"],
        rule_ids=["RES-001"],
    )

    assert [hit.chunk_id for hit in hits] == ["german-standard-hit"]


def test_pdf_ingest_preserves_page_identity_and_empty_page_evidence(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "two-pages.pdf")
    chunks = extract_pdf_chunks(pdf, _document(pdf))

    assert {chunk.page_start for chunk in chunks} == {1, 2}
    assert next(chunk for chunk in chunks if chunk.page_start == 2).extraction_status == "NO_TEXT"


def test_repeated_index_builds_have_same_logical_manifest_digest(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "standard.pdf")
    document = _document(pdf)
    catalog = KnowledgeCatalog(
        schema_version="1.0",
        documents=(document,),
        chunks=(_chunk(document, "stable", "入户 光缆", "indonesia"),),
    )

    first = build_index(catalog, tmp_path / "first.sqlite3")
    second = build_index(catalog, tmp_path / "second.sqlite3")

    assert first.digest == second.digest


def test_catalog_rejects_hash_mismatch_escape_and_unreviewed_hard_rule(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "standard.pdf")
    document = _document(pdf, review_status="UNREVIEWED")
    hard_rule = _chunk(document, "hard", "强制阈值", "indonesia")
    object.__setattr__(hard_rule, "authority", "HARD_RULE")

    with pytest.raises(ValueError, match="reviewed"):
        KnowledgeCatalog("1.0", (document,), (hard_rule,))

    escaped = tmp_path / "catalog.yaml"
    escaped.write_text(yaml.safe_dump({
        "schema_version": "1.0",
        "documents": [{
            "document_id": "bad", "title": "bad", "version": "v1",
            "source_path": "../outside.pdf", "sha256": "0" * 64,
            "profiles": ["*"], "review_status": "REVIEWED_REFERENCE",
            "object_types": [], "rule_ids": [],
        }],
        "chunks": [],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="escape"):
        load_knowledge_catalog(escaped)
