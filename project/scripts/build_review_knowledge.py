"""Build the local, page-traceable FTS5 index for design/review standards."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.knowledge import (  # noqa: E402
    KnowledgeCatalog,
    build_index,
    extract_pdf_chunks,
    load_knowledge_catalog,
)


def _source_root() -> Path:
    if REPO_ROOT.parent.name == ".worktrees":
        return REPO_ROOT.parent.parent
    return REPO_ROOT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=PROJECT_ROOT / "config" / "knowledge" / "review_catalog.yaml",
    )
    parser.add_argument("--source-root", type=Path, default=_source_root())
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "data" / "temp" / "knowledge" / "review-knowledge.sqlite3",
    )
    parser.add_argument("--max-characters", type=int, default=2800)
    args = parser.parse_args(argv)

    registered = load_knowledge_catalog(args.catalog, source_root=args.source_root)
    chunks = list(registered.chunks)
    registered_ids = {item.chunk_id for item in chunks}
    for document in registered.documents:
        for chunk in extract_pdf_chunks(
            document.source_path,
            document,
            max_characters=args.max_characters,
        ):
            if chunk.chunk_id not in registered_ids:
                chunks.append(chunk)
    catalog = KnowledgeCatalog(
        registered.schema_version,
        registered.documents,
        tuple(chunks),
    )
    manifest = build_index(catalog, args.output)
    statuses = Counter(item.extraction_status for item in chunks)
    print(json.dumps({
        **manifest.to_record(),
        "documents": len(catalog.documents),
        "pages_recorded": len({(item.document_id, item.page_start) for item in chunks}),
        "extraction_status": dict(sorted(statuses.items())),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
