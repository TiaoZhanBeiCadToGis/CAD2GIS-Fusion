#!/usr/bin/env python3
"""Create a read-only DXF evidence inventory for CAD-to-GIS audits."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import ezdxf


SEMANTIC = re.compile(
    r"(?i)\b(PBO|BPE|PTECH|FDT|FAT|ODF|RACK|CABLE|FO|DUCT|LEGEND|SRO|NRO|PM)\b"
)


def audit(path: Path) -> dict:
    doc = ezdxf.readfile(path)
    model = doc.modelspace()
    entity_types = Counter(entity.dxftype() for entity in model)
    texts: list[str] = []
    attributes: list[dict[str, str]] = []
    for entity in model:
        if entity.dxftype() in {"TEXT", "MTEXT"}:
            value = entity.plain_text() if entity.dxftype() == "MTEXT" else entity.dxf.text
            texts.append(str(value))
        elif entity.dxftype() == "INSERT":
            attributes.extend(
                {"block": entity.dxf.name, "tag": attr.dxf.tag, "value": attr.dxf.text}
                for attr in entity.attribs
            )
    return {
        "source": str(path.resolve()),
        "dxf_version": doc.dxfversion,
        "model_entity_count": len(model),
        "entity_types": dict(sorted(entity_types.items())),
        "layer_count": len(doc.layers),
        "block_definition_count": len(doc.blocks),
        "text_count": len(texts),
        "semantic_texts": [text for text in texts if SEMANTIC.search(text)],
        "insert_attribute_count": len(attributes),
        "insert_attributes": attributes,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.input), ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
