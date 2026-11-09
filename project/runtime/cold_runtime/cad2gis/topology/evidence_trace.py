"""Follow explicit evidence associations and derivation anchors, without I/O."""

from collections import defaultdict, deque

from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import check_cancelled

from .assembly import REFERENCE_GRADES, STRUCTURED_GRADES


def trace_evidence(package, start, limit, stop, *, cancelled=None):
    tables = [
        ("OBJECT", package.objects),
        ("TOPOLOGY_RELATION", package.topology),
        ("CARRIER_RELATION", package.carriers),
        ("PORT", package.ports),
        ("FIBRE", package.fibres),
        ("SPLICE", package.splices),
        ("ISSUE", package.issues),
    ]
    anchors = {row.fw_uuid: (kind, row) for kind, rows in tables for row in rows}
    evidence = {x.fw_uuid: x for x in package.evidence}
    attached = defaultdict(set)
    claims = defaultdict(set)
    for item in package.evidence:
        attached[item.object_uuid].add(item.fw_uuid)
        if item.grade in REFERENCE_GRADES and item.normalized_value is not None:
            claims[(item.object_uuid, item.field_name.casefold())].add(
                fingerprint({"value": item.normalized_value})
            )
    conflicting = {key for (key, _), values in claims.items() if len(values) > 1}
    visited, proof_ids, members = set(), set(), set()
    pending = deque([start])
    truncated = False
    while pending:
        check_cancelled(cancelled)
        key = pending.popleft()
        if key in evidence:
            item = evidence[key]
            if key not in proof_ids:
                if len(visited) + len(proof_ids) >= limit:
                    truncated = True
                    break
                proof_ids.add(key)
                members.add(("EVIDENCE", key))
                if not item.confirmed or item.grade not in STRUCTURED_GRADES:
                    stop(item.object_uuid, None, "EVIDENCE_NOT_CONFIRMED")
            pending.append(item.object_uuid)
            continue
        if key in visited:
            continue
        chain = set()
        while key is not None:
            check_cancelled(cancelled)
            if key in chain:
                stop(key, None, "DERIVATION_CYCLE")
                break
            if key in visited:
                break
            if len(visited) + len(proof_ids) >= limit:
                truncated = True
                break
            chain.add(key)
            visited.add(key)
            anchor = anchors.get(key)
            if anchor is None:
                stop(key, None, "EVIDENCE_ANCHOR_NOT_FOUND")
                break
            kind, row = anchor
            if key in conflicting:
                stop(key, None, "EVIDENCE_CLAIMS_CONFLICT")
            members.add((row.object_type if kind == "OBJECT" else kind, key))
            refs = set(getattr(row, "evidence_uuids", [])) | attached[key]
            if not refs and not getattr(row, "derived_from_uuid", None):
                stop(key, None, "SOURCE_EVIDENCE_MISSING")
            pending.extend(sorted(refs, key=str))
            key = getattr(row, "derived_from_uuid", None)
        if truncated:
            break
    return visited, proof_ids, members, truncated
