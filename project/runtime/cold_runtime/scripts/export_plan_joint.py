"""Strict G53 fixed-manual-PM eight-layer exporter.

No legacy freeze/proof is synthesized. A PASS case proof must pin every input
used below; canonical PM and transport verification runs again before export.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import argparse
import json
import math
import subprocess
import sys

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK))
sys.dont_write_bytecode = True
from cad2gis.design.independent_runs import read, dump, sha
from cad2gis.scene.models import fingerprint
from cad2gis.design.eight_layer_output import adapt_design, validate_package, load_schema, _new_code, _line_geometry


def verified_pins(values, relative_to):
    """Accept path->hash or label->{path,sha256}; never trust claimed PASS alone."""
    if not isinstance(values, dict) or not values:
        raise ValueError("G53_SOURCE_PINS_REQUIRED")
    verified = {}
    for name, value in values.items():
        if isinstance(value, dict):
            path, digest = Path(value.get("path", name)), value.get("sha256", value.get("digest"))
        else:
            path, digest = Path(name), value
        if not path.is_absolute():
            path = relative_to / path
        path = path.resolve()
        if not isinstance(digest, str) or not path.is_file() or sha(path) != digest:
            raise ValueError("G53_PIN_MISMATCH:" + str(path))
        if path in verified and verified[path] != digest:
            raise ValueError("G53_PIN_CONFLICT:" + str(path))
        verified[path] = digest
    return verified


def verify_source_binding(case, proof):
    """Return an independently pinned external catalog after physical binding.

    Costs can vary by objective; geometry, source access and physical carrier
    identity cannot, in either global or PM district catalogs. This helper is
    shared with saved-case verification.
    """
    case = Path(case).resolve()
    parent_pins = verified_pins(proof.get("parent_source_pins"), case)
    source_pins = verified_pins(proof.get("source_pins"), case)
    parent_value = proof.get("source_geometry_aligned_parent")
    if not isinstance(parent_value, str) or not parent_value:
        raise ValueError("G53_EXTERNAL_ALIGNED_PARENT_REQUIRED")
    parent = Path(parent_value)
    if not parent.is_absolute(): parent = case / parent
    parent = parent.resolve()
    source_path = (parent / "static-catalog.json").resolve()
    if source_path.is_relative_to(case):
        raise ValueError("G53_SOURCE_PARENT_MUST_BE_EXTERNAL")
    if source_path not in source_pins:
        raise ValueError("G53_EXTERNAL_PARENT_CATALOG_UNPINNED")
    source = read(source_path)
    physical_fields = ("carrier_id", "from_node", "to_node", "length_m", "surface_kind",
        "private_building_nodes", "construction_base_id", "construction_mode", "permission_confirmed",
        "capacity", "alignment_parent_carriers", "public_contact_parent")
    def physical_index(catalog):
        rows = catalog["problem"]["carriers"]
        index = {row["carrier_id"]: {k: row[k] for k in physical_fields if k in row} for row in rows}
        if len(index) != len(rows): raise ValueError("G53_SOURCE_DUPLICATE_CARRIER_ID")
        return index
    source_physical = physical_index(source)
    for label, path in [("global", case / "static-catalog.json"),
            ("pm-1", case / "pm-1/catalog.json"), ("pm-2", case / "pm-2/catalog.json")]:
        candidate = read(path)
        prefix = "G53_EXTERNAL_SOURCE_BINDING:" if label == "global" else "G53_EXTERNAL_DISTRICT_SOURCE_BINDING:" + label + ":"
        for field in ("metric_crs", "geometries", "points", "access_evidence"):
            if candidate.get(field) != source.get(field):
                raise ValueError(prefix + field)
        if physical_index(candidate) != source_physical:
            raise ValueError(prefix + "physical_carriers")
    # Recheck pins after decoding both documents, so a changed source cannot
    # acquire authority through an earlier successful hash comparison.
    if any(sha(path) != digest for path, digest in {**parent_pins, **source_pins}.items()):
        raise ValueError("G53_SOURCE_CHANGED_DURING_BINDING")
    return source


def verify_minimum_cable_specs(case):
    """Gate selected capacity against canonical loads, including indoor arcs."""
    from cad2gis.design.echo.facility_optical import check_facility
    case = Path(case)
    counts = Counter()
    def check(specs, selected, demand, model):
        by_id = {spec["spec_id"]: spec for spec in specs}
        adequate = [spec for spec in specs if spec["capacity"] >= demand]
        if selected not in by_id or not adequate:
            raise ValueError("G53_CABLE_SPEC_INADEQUATE:" + model)
        smallest = min(spec["capacity"] for spec in adequate)
        if by_id[selected]["capacity"] != smallest:
            raise ValueError("G53_CABLE_SPEC_NOT_MINIMUM_ADEQUATE:" + model)
    for j in (1, 2):
        d = case / ("pm-" + str(j))
        catalog, result = read(d / "catalog.json"), read(d / "result.json")
        problem, solution = catalog["problem"], result["solution"]
        checked = check_facility(problem, solution)
        if checked["status"] != "PASS": raise ValueError("G53_MINIMUM_SPEC_CANONICAL_CHECK_FAILED")
        arcs = {a["arc_id"]: a for a in problem["arcs"]}
        for arc, selected in solution["cables"].items():
            check(problem["cable_specs"], selected, checked["budget"]["cable_loads"][arc], "pm-"+str(j)+":"+arc)
            counts["indoor" if arcs[arc].get("kind") == "INDOOR_PASS_THROUGH" else "outdoor"] += 1
    base, transport = read(case / "static-catalog.json"), read(case / "transport.json")
    for i, segment in enumerate(transport["segments"]):
        check(base["problem"]["cable_specs"], segment["spec_id"], segment["cores"], "transport:"+str(i))
        counts["transport"] += 1
    return dict(status="PASS", minimum_adequate_capacity=True, canonical_pm_loads_recomputed=True, cable_counts=dict(counts))


def check_gate(case, run, proof_path, site_registry, field_profile):
    proof = read(proof_path)
    if proof.get("status") != "PASS":
        raise ValueError("G53_CASE_INDEPENDENT_VERIFICATION_REQUIRED")
    pins = {}
    for key in ("source_pins", "pins", "case_pins"):
        if proof.get(key):
            pins.update(verified_pins(proof[key], case))
    if not pins:
        raise ValueError("G53_SOURCE_PINS_REQUIRED")
    required = [case / n for n in ("summary.json", "assignment.json", "sites.json", "transport.json", "static-catalog.json")]
    required += [run / n for n in ("source-input.json", "source-rules.json", "source-prices.json", "cost-prices.json", "policy.json")]
    for j in (1, 2):
        required += [case / ("pm-" + str(j)) / (n + ".json") for n in ("input", "rules", "prices", "catalog", "result")]
    missing = [str(path.resolve()) for path in required if path.resolve() not in pins]
    if missing:
        raise ValueError("G53_UNPINNED_INPUTS:" + json.dumps(missing, ensure_ascii=True))
    source_catalog = verify_source_binding(case, proof)
    pins.update(verified_pins(proof["parent_source_pins"], case))
    # Registry/profile are explicit provenance inputs, pinned locally before use.
    pins.update({site_registry.resolve(): sha(site_registry), field_profile.resolve(): sha(field_profile), proof_path.resolve(): sha(proof_path)})
    profile = read(field_profile)
    pins.update(verified_pins(profile["source_pins"], field_profile.parent))
    registry = read(site_registry)
    if not registry.get("manually_selected_site_codes") or len(registry["sites"]) != 2:
        raise ValueError("G53_EXACT_FIXED_MANUAL_PM_REGISTRY_REQUIRED")
    sites = read(case / "sites.json")
    if {s["node"] for s in sites} != {s["node"] for s in registry["sites"]}:
        raise ValueError("G53_FIXED_PM_SET_CHANGED")
    from scripts.verify_auto_pm import verify_case
    check = verify_case(case, read(run / "policy.json"), read(run / "source-input.json"), read(run / "cost-prices.json"), source_catalog, site_registry=registry)
    if check["status"] != "PASS":
        raise ValueError("G53_RECOMPUTED_CASE_INVALID")
    check["minimum_adequate_cable_specs"] = verify_minimum_cable_specs(case)
    return proof, pins, check


def reservation_row(code, capacity, demand, basis, source):
    if type(capacity) is not int or type(demand) is not int or not 0 <= demand <= capacity:
        raise ValueError("G53_RESERVATION_CAPACITY:" + code)
    return dict(cable_code=code, cable_capacity_cores=capacity, planned_reserved_cores=demand,
        planned_unreserved_cores=capacity-demand, actual_deployed_used_cores=0,
        official_NB_FIBRE_UTIL=0, official_NB_FIBRE_DISP=capacity,
        capacity_basis=basis, source_model=source, installation_confirmed=False,
        reservation_status="RESEARCH_PLANNED_CORE_RESERVATION_NOT_DEPLOYED_UTILIZATION")


def assemble(case, run, registry, profile, verified_digest):
    from shapely.geometry import shape, mapping
    from shapely.ops import transform, unary_union
    from pyproj import Transformer
    from cad2gis.design.site_permissions import require_site_layer_permissions
    from cad2gis.design.design_field_convergence import enrich_design_fields, validate_field_convergence
    summary = read(case / "summary.json")
    base, sites, transport = [read(case / n) for n in ("static-catalog.json", "sites.json", "transport.json")]
    value = read(run / "source-input.json")
    geoms = {n: shape(g) for n, g in base["geometries"].items()}
    points = {n: shape(g) for n, g in base["points"].items()}
    cs = {c["carrier_id"]: c for c in base["problem"]["carriers"]}
    tf = Transformer.from_crs(base["metric_crs"], 4326, always_xy=True)
    geo = lambda g: mapping(transform(tf.transform, g))
    canonical = {k: _new_code("INF", "G53", k) for k in sorted(summary["selected_carriers"])}
    packs, reservations, lineage = [], [], []
    for j, site in enumerate(sites, 1):
        d = case / ("pm-" + str(j))
        catalog, result = read(d / "catalog.json"), read(d / "result.json")
        pack = adapt_design(read(d / "input.json"), catalog, result, namespace="G53P"+str(j), outside_mode="SOUTERRAIN")
        remap = {r["code"]: canonical[r["model_id"]] for r in pack["relationships"]["model_codes"] if r["layer"] == "INFRASTRUCTURE"}
        by_code = {r["properties"]["CODE"]: r for r in pack["layers"]["CABLE"]}
        for rel in pack["relationships"]["model_codes"]:
            if rel["layer"] == "CABLE":
                model = rel["model_id"]
                reservations.append(reservation_row(rel["code"], by_code[rel["code"]]["properties"]["CAPACITE"], result["check"]["budget"]["cable_loads"][model],
                    "SERVICE_UNIT_CORE_PROXY_NOT_PON", dict(pm=j, node=site["node"], model_arc_id=model, result_path=str((d/"result.json").resolve()))))
            lineage.append(dict(layer=rel["layer"], code=remap.get(rel["code"], rel["code"]), model_id=rel["model_id"], pm=j,
                fixed_pm_node=site["node"], identity_basis=rel["identity_basis"], catalog_path=str((d/"catalog.json").resolve())))
        for layer, rows in pack["layers"].items():
            for row in rows:
                for key, val in row["properties"].items():
                    if isinstance(val, str) and val in remap:
                        row["properties"][key] = remap[val]
                if layer == "SITE":
                    row["properties"].update(TYPE="PM", COMMENT="FIXED_SOURCE_SITE;RESEARCH_DESIGN")
                elif "REF_PM" in row["properties"]:
                    row["properties"]["REF_PM"] = site["site"]["code"]
        for rel in pack["relationships"]["cable_infrastructure"]:
            rel["infrastructure_code"] = remap[rel["infrastructure_code"]]
        for code, path in pack["association_expectations"]["cable_paths"].items():
            pack["association_expectations"]["cable_paths"][code] = [remap[k] for k in path]
        packs.append(pack)
    package = deepcopy(packs[0])
    package.update(input_digest=value["input_digest"], catalog_digest=fingerprint([base["catalog_digest"], verified_digest]),
        source_totals=dict(premises=len(value["premises"]), units=value["total_units"]))
    for other in packs[1:]:
        for layer in package["layers"]:
            package["layers"][layer].extend(other["layers"][layer])
        for key in package["relationships"]:
            package["relationships"][key].extend(other["relationships"][key])
        package["association_expectations"]["cable_paths"].update(other["association_expectations"]["cable_paths"])
    package["association_expectations"]["premise_pbo"] = deepcopy(package["relationships"]["premise_pbo"])
    package["layers"]["INFRASTRUCTURE"] = []
    package["relationships"]["model_codes"] = [r for r in package["relationships"]["model_codes"] if r["layer"] != "INFRASTRUCTURE"]
    def emit(layer, model, code, geometry, props, basis="PROVISIONAL_GENERATED_DESIGN_ID"):
        p = dict.fromkeys(package["schema"][layer])
        p.update(CODE=code, **props)
        if geometry is not None and "X" in p:
            p["X"], p["Y"] = geometry["coordinates"][:2]
        package["layers"][layer].append(dict(geometry=geometry, properties=p))
        package["relationships"]["model_codes"].append(dict(layer=layer, model_id=model, code=code, identity_basis=basis))
        lineage.append(dict(layer=layer, code=code, model_id=model, identity_basis=basis, catalog_path=str((case/"static-catalog.json").resolve())))
    for key, code in canonical.items():
        if not math.isclose(geoms[key].length, cs[key]["length_m"], abs_tol=1e-5):
            raise ValueError("G53_INFRASTRUCTURE_LENGTH:" + key)
        emit("INFRASTRUCTURE", key, code, geo(geoms[key]), dict(NOM=code, TYPE="SOUTERRAIN", LONGUEUR=geoms[key].length, COMMENT="PLANNED;SHARED_CARRIER;FILL_UNCONFIRMED"))
    root = base["problem"]["root"]
    source_to_metric = Transformer.from_crs(value["crs"], base["metric_crs"], always_xy=True)
    root_sources = [s for s in value["known_sites"] if transform(source_to_metric.transform, shape(s["geometry"])).distance(points[root]) < 1e-4
        and profile.get("source_properties", {}).get("SITE", {}).get(s["code"], {}).get("TYPE") == "NRO"]
    if len(root_sources) != 1: raise ValueError("G53_UNIQUE_SOURCE_NRO_GEOMETRY_BINDING")
    nro = root_sources[0]
    codes = {root: nro["code"], **{s["node"]: s["site"]["code"] for s in sites}}
    emit("SITE", root, nro["code"], nro["geometry"], dict(TYPE="NRO", COMMENT="PRESERVED_SOURCE_SITE"), basis="SURVEY_SOURCE")
    for node in transport["junctions"]:
        codes[node] = _new_code("BPE", "G53T", node)
    segment_model = lambda s: fingerprint({k: s[k] for k in ("from_node", "to_node", "carriers")})
    cablecodes = {segment_model(s): _new_code("CBL", "G53T", segment_model(s)) for s in transport["segments"]}
    incoming = {s["to_node"]: cablecodes[segment_model(s)] for s in transport["segments"]}
    for node in transport["junctions"]:
        emit("BOITE", "transport:"+node, codes[node], geo(points[node]), dict(TYPE="BPE", CAPACITE=144, CABLE_AMONT=incoming[node], COMMENT="PLANNED;TRANSPORT_AGGREGATION_RESEARCH"))
    for segment in transport["segments"]:
        model = segment_model(segment)
        code = cablecodes[model]
        keys = [canonical[k] for k in segment["carriers"]]
        line = _line_geometry(base["problem"], points, geoms, segment)
        if not math.isclose(line.length, segment["length_m"], abs_tol=1e-5):
            raise ValueError("G53_TRANSPORT_LENGTH")
        capacity = next(s["capacity"] for s in base["problem"]["cable_specs"] if s["spec_id"] == segment["spec_id"])
        emit("CABLE", "transport:"+model, code, geo(line), dict(NOM=code, ORIGINE=codes[segment["from_node"]], EXTREMITE=codes[segment["to_node"]],
            CAPACITE=capacity, CODE_INFRA=keys[0] if len(keys)==1 else None, MODE_POSE="SOUTERRAIN", LONGUEUR=line.length, COMMENT="PLANNED;DECLARED_PON_AGGREGATION_RESEARCH"))
        reservations.append(reservation_row(code, capacity, segment["cores"], "10PCT_DIRECT_PLUS_DECLARED_1_TO_32_AGGREGATION", dict(model_segment_id=model, transport_path=str((case/"transport.json").resolve()))))
        package["association_expectations"]["cable_paths"][code] = keys
        for order, key in enumerate(segment["carriers"]):
            package["relationships"]["cable_infrastructure"].append(dict(cable_code=code, infrastructure_code=canonical[key], order=order,
                model_carrier_kind=cs[key].get("surface_kind"), proposed_mode="SOUTERRAIN", model_core_demand=segment["cores"],
                capacity_basis="10PCT_DIRECT_PLUS_DECLARED_1_TO_32_AGGREGATION", installation_confirmed=False))
    permissions = require_site_layer_permissions(package["layers"]["SITE"], registry)
    sourcecodes = {p["code"] for p in value["premises"]} | {nro["code"]} | {s["code"] for s in registry["sites"]}
    refs = {(r["layer"], r["code"]): r["model_id"] for r in package["relationships"]["model_codes"]}
    package["field_evidence"] = [dict(layer=layer, code=row["properties"]["CODE"], field=field, value=val,
        basis="MISSING" if val is None else "SURVEY_FACT" if row["properties"]["CODE"] in sourcecodes and field in {"CODE", "TYPE", "NB_LOC_TOT"} else "GENERATED_DESIGN",
        source_model_id=refs[layer,row["properties"]["CODE"]], review_status="UNCONFIRMED_DESIGN")
        for layer, rows in package["layers"].items() for row in rows for field, val in row["properties"].items()]
    package["pending"] = sorted(set(package["pending"] + ["FIXED_MANUAL_PM_RESEARCH_JOINT_DESIGN_NOT_GLOBAL_OPTIMUM", "PLANNED_CORE_RESERVATIONS_ARE_NOT_DEPLOYED_UTILIZATION"]))
    package["quality"] = validate_package(package)
    package = enrich_design_fields(package, profile)
    validate_field_convergence(package)
    assert package["schema"] == load_schema() and sum(map(len, package["schema"].values())) == 141
    cable_rows = {r["properties"]["CODE"]:r for r in package["layers"]["CABLE"]}
    assert {r["cable_code"] for r in reservations} == set(cable_rows)
    for row in reservations:
        props = cable_rows[row["cable_code"]]["properties"]
        assert props["NB_FIBRE_UTIL"] == 0 and props["NB_FIBRE_DISP"] == props["CAPACITE"]
    measured = sum(r["properties"]["LONGUEUR"] or 0.0 for r in cable_rows.values())
    civil = unary_union([geoms[k] for k in canonical]).length
    if not math.isclose(measured, summary["cable_m"], abs_tol=1e-4) or not math.isclose(civil, summary["civil_m"], abs_tol=1e-4):
        raise ValueError("G53_EXPORTED_QUANTITY_BINDING")
    reverse = defaultdict(list)
    for row in lineage:
        reverse[row["layer"]+":"+row["code"]].append(row)
    return package, reservations, dict(reverse), dict(site_permission_gate=permissions, measured_cable_m=measured, measured_civil_m=civil,
        unmeasured_indoor_cables=sum(r["geometry"] is None for r in cable_rows.values()), exact_official_field_count=141)


def render_map(package, output, metric_crs, *, focus_nro=False):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from shapely.geometry import shape
    from shapely.ops import transform
    from pyproj import Transformer
    tf = Transformer.from_crs(package["crs"], metric_crs, always_xy=True)
    fig, axes = plt.subplots(1, 2, figsize=(13, 7))
    palette = ["#0277bd", "#e09a17", "#ae398c"]
    pms = sorted(r["properties"]["CODE"] for r in package["layers"]["SITE"] if r["properties"]["TYPE"] == "PM")
    for ax in axes:
        ax.set_aspect("equal"); ax.axis("off")
        for row in package["layers"]["IMB"]:
            pt = transform(tf.transform, shape(row["geometry"]))
            ax.scatter(pt.x, pt.y, s=10, c="#c3cbd2", zorder=3)
    for row in package["layers"]["CABLE"]:
        if row["geometry"] is None: continue
        line = transform(tf.transform, shape(row["geometry"]))
        owner = row["properties"]["REF_PM"]
        color = palette[pms.index(owner)] if owner in pms else palette[2]
        axes[0].plot(*line.xy, color=color, linewidth=1.2, alpha=.85)
    usage = Counter(r["infrastructure_code"] for r in package["relationships"]["cable_infrastructure"])
    for row in package["layers"]["INFRASTRUCTURE"]:
        line = transform(tf.transform, shape(row["geometry"]))
        shared = usage[row["properties"]["CODE"]] >= 2
        axes[1].plot(*line.xy, color="#008d96" if shared else "#81909b", linewidth=2.0 if shared else .8)
    for ax in axes:
        for row in package["layers"]["SITE"]:
            pt = transform(tf.transform, shape(row["geometry"]))
            ax.scatter(pt.x, pt.y, marker="D", s=50, c="#152738", zorder=5)
            ax.annotate(row["properties"]["TYPE"]+" "+row["properties"]["CODE"], (pt.x,pt.y), xytext=(5,5), textcoords="offset points", fontsize=7)
    if focus_nro:
        roots = [r for r in package["layers"]["SITE"] if r["properties"]["TYPE"] == "NRO"]
        if len(roots) != 1: raise ValueError("G53_MAP_UNIQUE_NRO_REQUIRED")
        root = transform(tf.transform, shape(roots[0]["geometry"]))
        for ax in axes: ax.set_xlim(root.x-100, root.x+100); ax.set_ylim(root.y-100, root.y+100)
    axes[0].set_title("NRO detail: measured optical paths" if focus_nro else "Complete measured optical paths")
    axes[1].set_title("Physical carriers: teal = shared by multiple cables")
    fig.suptitle("Fixed manual PM sites | whole-building joint research design")
    fig.text(.5,.025,"Unmeasured indoor cables remain NULL geometry. Planned reservations are separate from deployed use (0).",ha="center",fontsize=9)
    fig.tight_layout(rect=(0,.05,1,.94)); fig.savefig(output, dpi=160); plt.close(fig)


def export(case, output, site_registry, field_profile, *, run=None, proof=None, maps=True, qgis_python=None, native_output=None, imagery=None):
    case, output, site_registry, field_profile = map(lambda p: Path(p).resolve(), (case, output, site_registry, field_profile))
    run = Path(run).resolve() if run else case.parent
    proof_path = Path(proof).resolve() if proof else case / "independent-verification.json"
    if output.exists(): raise ValueError("G53_OUTPUT_ALREADY_EXISTS")
    proof_doc, pins, check = check_gate(case, run, proof_path, site_registry, field_profile)
    package, reservations, lineage, measures = assemble(case, run, read(site_registry), read(field_profile), fingerprint(proof_doc))
    if any(sha(path) != digest for path, digest in pins.items()): raise ValueError("G53_INPUT_CHANGED_DURING_EXPORT")
    output.mkdir(parents=True, exist_ok=False)
    dump(output / "design-records.json", package)
    dump(output / "independent-verification.json", proof_doc)
    dump(output / "planned-core-reservations.json", dict(status="PLANNED_NOT_DEPLOYED", cables=reservations))
    dump(output / "reverse-lineage.json", lineage)
    for name, rows in package["relationships"].items(): dump(output / (name+".json"), rows)
    audit = dict(status="PASS", quality=package["quality"], canonical_case_recheck=check, source_pins={str(p):h for p,h in pins.items()},
        source_pm_coordinates_used=True, site_positions_changed=False, manual_optical_routes_used=False,
        full_network_global_optimum_claimed=False, source_script_sha256=sha(Path(__file__)), **measures)
    dump(output / "audit.json", audit)
    if maps:
        metric_crs = read(case / "static-catalog.json")["metric_crs"]
        render_map(package, output / "measured-route-map.png", metric_crs)
        render_map(package, output / "nro-route-detail.png", metric_crs, focus_nro=True)
    native_script = WORK / "scripts/qgis_eight_layer_design.py"
    native_folder = Path(native_output).resolve() if native_output else output.parent / (output.name+"-native")
    command = [str(qgis_python or "<QGIS_PYTHON>"), str(native_script), str(output/"design-records.json"), str(native_folder)]
    if imagery: command.append(str(Path(imagery).resolve()))
    dump(output / "native-export-command.json", dict(argv=command, executed=qgis_python is not None, expected_official_layers=list(package["layers"])))
    if qgis_python:
        subprocess.run(command, check=True, timeout=300)
        if read(native_folder / "native-verification.json")["status"] != "PASS": raise ValueError("G53_NATIVE_EXPORT_FAILED")
    print("G53_EIGHT_LAYER_READY", package["quality"]["counts"], flush=True)
    return audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("case", "output", "site-registry", "field-profile"):
        parser.add_argument("--"+name, type=Path, required=True)
    for name in ("run", "proof", "qgis-python", "native-output", "imagery"):
        parser.add_argument("--"+name, type=Path)
    parser.add_argument("--no-map", action="store_true")
    a = parser.parse_args()
    export(a.case, a.output, a.site_registry, a.field_profile, run=a.run, proof=a.proof, maps=not a.no_map, qgis_python=a.qgis_python, native_output=a.native_output, imagery=a.imagery)
