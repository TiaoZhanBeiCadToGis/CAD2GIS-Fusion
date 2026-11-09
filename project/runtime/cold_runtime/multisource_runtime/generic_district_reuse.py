"""Read-only reuse of fully replayed districts with identical frozen inputs.

Changing the treatment of inherited upstream *context* does not change a PM's
downstream graph. No prior candidate is called globally feasible here: the new
job still rebuilds and verifies the whole project and its quote from scratch.
"""
from copy import deepcopy
from contextlib import contextmanager
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

from generic_project_import import read,sha

ASSEMBLY_ONLY_FILES={
    'multisource_runtime/generic_project_import.py',
    'multisource_runtime/generic_project_model.py',
    'multisource_runtime/generic_project_job.py',
    'multisource_runtime/generic_project_replay.py',
    'multisource_runtime/generic_native_export.py',
    'multisource_runtime/generic_source_context.py',
    'multisource_runtime/generic_assignment_portfolio.py',
    'multisource_runtime/generic_district_reuse.py',
}
READ_ONLY_WELL_TARGETS={
    'goal_well_review':('review_goal_wells','_review_goal_wells','_physical','_workers'),
    'shared_well_optimization':('optimize_shared_wells','package_from_shared_wells',
        'immutable_indoor_sidecar','_validated_indoor_sidecar'),
}
# Exact, reviewed release transitions only. Values are filled after the zone
# geometry and native round-trip regression passes; callers cannot supply them.
# No routing/capacity/price module is excluded from byte comparison.
REVIEWED_ZONE_GEOMETRY_RELEASES = {
    'cad2gis/design/generic_service_zones.py': {('59b3035e1d788d2a66294041803b19eb6fcdd4b4117729972e1ea651933eb92a', 'e1f47dfc1a1f9110746ae5a02a636d6c561d7ad13468b5d944059831ae2400f9')},
    'cad2gis/design/design_service_zones.py': {('7adae8fbdc51adb9ccd34f3440c3cff47d0d872357865e59ab95afd0686cc1fb', 'cb025f0799e49e53a2bee83ca7dc0a2815c559f429f55bcdae7a189e7b4b8b0c')},
    'cad2gis/design/eight_layer_output.py': {('2d99b9db1d1fdad0c8b435a97c4e2e577d6894bef81b47d6ff0d8a8a61c31f26', 'fa2c22932785e31c4ea1cfa5b296909b5cce94ad1db16eb602ba145924a0c96b')},
    'cad2gis/design/owned_asset_service_zones.py': {(None, 'c75d6e5f8e037621ead3920bcee939794d544a231b841229019396acd275f72e')},
    'scripts/qgis_eight_layer_design.py': {('43c90f53eee30f6862e4718703c4abb9310180fd6ed9da4694c2c3fa8a089790', '4a388a721da8d8432420c5c77187a572ff77e61a349f74d8cdce7f6b9a1ff3ed')},
}
ZONE_GEOMETRY_MODULES = {
    'cad2gis/design/generic_service_zones.py',
    'cad2gis/design/design_service_zones.py',
    'cad2gis/design/eight_layer_output.py',
    'cad2gis/design/owned_asset_service_zones.py',
    'scripts/qgis_eight_layer_design.py',
}
# These are deliberately separate from the ordinary reuse release gate. Only
# the explicit upstream-proposal migration path consults them. Fill exact bytes
# after reviewing the dormant insertions and new whole-project-only modules.
REVIEWED_UPSTREAM_DORMANT_INSERTIONS = {
    'cad2gis/design/full_service_plan.py': {
        ('e5742ee3980b2ecee58eda3dc0ed4c9f32d45ea34e38c2ea3a074f8f1d58486d',
         'adff77086bc40aec6dfefb5f85b4c53ce5aa18e662b02e02c413b97184b753ee'): [
            dict(function='capacity_check',statement="minimum = e.get('minimum_required_fibres', 0)"),
            dict(function='capacity_check',statement="""if e.get('upstream_requirement'):
    required[e['code']] = minimum
    if e['capacity'] < minimum:
        errors.append(dict(reason='UPSTREAM_CAPACITY', code=e['code'], required=minimum))"""),
        ],
    },
    'cad2gis/design/full_service_candidates.py': {
        ('732b6558b0bb29170f8cc15d4b58b0d0b60bd18813e81bf04c1be7f5b847975e',
         '6221f3d85c2c1a1f0da79c6b02d20e09fc36690ea6000aa24c9f9e5c614f117f'): [
            dict(function='verify_and_quote',statement='upstream_metadata = {}'),
            dict(function='verify_and_quote',statement="""if p.get('planned_upstream_contract') is not None:
    from generic_upstream_package import validate_upstream_package
    upstream = validate_upstream_package(p)
    if upstream['status'] != 'PASS':
        raise ValueError('UPSTREAM_CONTRACT_NOT_VERIFIED')
    upstream_metadata = upstream['cable_capacity_metadata']
    catalogue = p['planned_upstream_contract']['catalogue_cable_unit_prices']
    if any((CABLE_PRICES.get(int(cap)) != price for cap, price in catalogue.items())):
        raise ValueError('UPSTREAM_QUOTE_CATALOG_CHANGED')"""),
            dict(function='verify_and_quote',statement="""if edge['code'] in upstream_metadata:
    if edge['code'] in indoor_contract['minimum_fibres']:
        raise ValueError('UPSTREAM_INDOOR_PARALLEL_GROUP_CONFLICT')
    edge.update(upstream_metadata[edge['code']])"""),
        ],
    },
    'cad2gis/design/design_service_zones.py': {
        ('7adae8fbdc51adb9ccd34f3440c3cff47d0d872357865e59ab95afd0686cc1fb',
         'd449afb3c864a89da705ef7a5251c9a7a9e34b276b980316caaab37e6064c61f'): [
            dict(function='validate_service_zones',statement="""if package.get('service_zone_design', {}).get('policy') == 'CONTIGUOUS_CLOSED_REGION':
    from .contiguous_service_zones import validate_contiguous_service_zones
    return validate_contiguous_service_zones(package)"""),
            dict(function='validate_service_zones',statement="""if package.get('service_zone_design', {}).get('policy') == 'OWNED_ASSET_FOOTPRINT':
    from .owned_asset_service_zones import validate_owned_asset_service_zones
    return validate_owned_asset_service_zones(package)"""),
        ],
        ('cb025f0799e49e53a2bee83ca7dc0a2815c559f429f55bcdae7a189e7b4b8b0c',
         'd449afb3c864a89da705ef7a5251c9a7a9e34b276b980316caaab37e6064c61f'): [
            dict(function='validate_service_zones',statement="""if package.get('service_zone_design', {}).get('policy') == 'CONTIGUOUS_CLOSED_REGION':
    from .contiguous_service_zones import validate_contiguous_service_zones
    return validate_contiguous_service_zones(package)"""),
        ],
    },
}
# These optimizer changes are phase-bound, not dormant final-package changes.
# The dedicated proposal CLI forbids optimizer execution and rechecks the final
# fixed-indoor contract; whole-project replay must rebuild and review all wells.
REVIEWED_WELL_OPTIMIZER_INSERTIONS = {
    'cad2gis/design/goal_well_review.py': {
        ('699012dc3594059041c2af30fbfc80f8e2cf16b2d83104bd61dc24c54ec95095', 'fb74aeed41caed7f675abd5e581d6424973da6f829012ddd8d618f74a8343465'): [
            {'function': '_physical', 'statement': 'sidecar=_shared.immutable_indoor_sidecar(package,metric)'},
            {'function': '_physical', 'statement': "if sidecar is not None and row['properties']['CODE']in sidecar['infrastructure']:continue"},
            {'function': '_physical', 'statement': "if sidecar is not None:\n        return dict(status='PASS',points=points,links=links,metric_crs=metric,\n            policy=dict(max_span_m=span),counts=dict(Counter(r['type']for r in points.values())),\n            civil_m=quote['civil_unique_m'],cost=deepcopy(package['physical_design']['cost']),\n            optical_splices_created=False,fixed_indoor_sidecar=sidecar)"},
            {'function': '_workers', 'statement': "if package.get('fixed_indoor_contract'):\n            explicit=deepcopy(profile);explicit['price_catalog']=dict(cable=deepcopy(CABLE_PRICES),ptech=deepcopy(_shared.POINT_PRICES))\n            return _workers(package,explicit)"},
            {'function': '_workers', 'statement': "if parent.get('fixed_indoor_sidecar')is not None:\n            fixed=parent['fixed_indoor_sidecar']['links'];all_links=[*candidate['links'],*fixed]\n            civil=unary_union([shape(row['geometry'])for row in all_links]).length\n            quoted=quote_infrastructure([(row.get('installation_mode','SOUTERRAIN'),shape(row['geometry']))for row in all_links],unit_prices=unit_prices)\n            candidate['civil_m']=civil"},
            {'function': '_review_goal_wells', 'statement': "if physical.get('fixed_indoor_sidecar')is not None:\n        audit['fixed_indoor_sidecar']=dict(cable_count=len(physical['fixed_indoor_sidecar']['cables']),\n            carrier_count=len(physical['fixed_indoor_sidecar']['infrastructure']),all_real_ptech_in_review_scope=True,\n            fixed_source_geometry_and_ordered_associations_preserved=True,complete_cable_and_mode_civil_price_included=True,\n            invented_technical_points=0)\n        current['goal_well_review']=deepcopy(audit)"},
        ],
    },
    'cad2gis/design/shared_well_optimization.py': {
        ('9885bcfb92540dba063f287634d97944c1fedd4c50b4c7c8f038d8eb46b953db', '1c077df55ec9b336dd508380951642b29107a6460aea2b3d92f9116e122ee632'): [
            {'function': None, 'definition_name': 'immutable_indoor_sidecar', 'statement': 'def immutable_indoor_sidecar(package,metric):\n    """A projection of verified fixed routes, never extra physical facilities."""\n    if not package.get(\'fixed_indoor_contract\'):return None\n    from .fixed_indoor_contract import validate_fixed_indoor_contract\n    checked=validate_fixed_indoor_contract(package)\n    members=set(checked[\'minimum_fibres\']);carriers={r[\'carrier_code\']for r in package[\'fixed_indoor_contract\'][\'links\']}\n    index={layer:{r[\'properties\'][\'CODE\']:r for r in package[\'layers\'][layer]}for layer in(\'PTECH\',\'IMB\',\'BOITE\',\'CABLE\',\'INFRASTRUCTURE\')}\n    models={(r[\'layer\'],r[\'code\']):r[\'model_id\']for r in package[\'relationships\'][\'model_codes\']}\n    paths=package[\'association_expectations\'][\'cable_paths\']\n    if any(code not in members and carriers.intersection(keys)for code,keys in paths.items()):raise ValueError(\'SHARED_WELL_FIXED_CARRIER_HAS_UNDECLARED_CABLE\')\n    project=Transformer.from_crs(package[\'crs\'],metric,always_xy=True).transform\n    links=[];protected=set()\n    for code in sorted(carriers):\n        row=index[\'INFRASTRUCTURE\'][code];p=row[\'properties\'];ends=[]\n        declared=next(r for r in package[\'fixed_indoor_contract\'][\'links\']if r[\'carrier_code\']==code)\n        expected_a=index[\'BOITE\'][declared[\'from_code\']][\'properties\'][\'CODE_PTC\']\n        expected_b=declared[\'to_code\']if declared[\'to_code\']in checked[\'terminal_imb_codes\']else index[\'BOITE\'][declared[\'to_code\']][\'properties\'][\'CODE_PTC\']\n        if (p[\'ORIGINE\'],p[\'EXTREMITE\'])!=(expected_a,expected_b):raise ValueError(\'SHARED_WELL_FIXED_CARRIER_TYPED_ENDPOINT\')\n        for endpoint in(p[\'ORIGINE\'],p[\'EXTREMITE\']):\n            if endpoint in index[\'PTECH\']:\n                key=models[\'PTECH\',endpoint];protected.add(key);ends.append(key)\n            elif endpoint in checked[\'terminal_imb_codes\']and(\'IMB\',endpoint)in models:\n                ends.append((\'IMB\',models[\'IMB\',endpoint]))\n            else:raise ValueError(\'SHARED_WELL_UNKNOWN_FIXED_TYPED_ENDPOINT\')\n        line=transform(project,_g(row[\'geometry\']))\n        links.append(dict(link_id=models[\'INFRASTRUCTURE\',code],from_id=ends[0],to_id=ends[1],geometry=mapping(line),\n            length_m=line.length,installation_mode=p[\'TYPE\'],source_carriers=[dict(parent_code=code)]))\n    return dict(version=\'1\',cables={code:deepcopy(index[\'CABLE\'][code])for code in sorted(members)},\n        infrastructure={code:deepcopy(index[\'INFRASTRUCTURE\'][code])for code in sorted(carriers)},\n        paths={code:deepcopy(paths[code])for code in sorted(members)},\n        relations=[deepcopy(r)for r in package[\'relationships\'][\'cable_infrastructure\']if r[\'cable_code\']in members],\n        links=links,protected_point_ids=sorted(protected),source_contract_digest=fingerprint(dict(\n            contract=package[\'fixed_indoor_contract\'],inventory=package[\'fixed_indoor_source_inventory\'])),\n        actual_ptech_only=True,additional_physical_facilities=0)'},
            {'function': None, 'definition_name': '_validated_indoor_sidecar', 'statement': "def _validated_indoor_sidecar(package,physical):\n    sidecar=physical.get('fixed_indoor_sidecar')\n    if sidecar is None:return None\n    expected=immutable_indoor_sidecar(package,physical['metric_crs'])\n    if expected is None or fingerprint(sidecar)!=fingerprint(expected):raise ValueError('SHARED_WELL_FIXED_INDOOR_SIDECAR_CHANGED')\n    return sidecar"},
            {'function': '_routes', 'statement': 'sidecar=_validated_indoor_sidecar(package,physical)'},
            {'function': '_routes', 'statement': "if sidecar is not None and row['properties']['CODE']in sidecar['cables']:\n            props=row['properties'];result[props['CODE']]=dict(keys=[],start=None,end=None,\n                capacity=props['CAPACITE'],old_length=props['LONGUEUR'],immutable_indoor=True)\n            continue"},
            {'function': '_new_contacts', 'statement': "if parent.get('fixed_indoor_sidecar')is not None:\n        if fingerprint(candidate.get('fixed_indoor_sidecar'))!=fingerprint(parent['fixed_indoor_sidecar']):return False\n        current=[*current,*parent['fixed_indoor_sidecar']['links']]\n        before.update({r['link_id']:r for r in parent['fixed_indoor_sidecar']['links']})"},
            {'function': 'optimize_shared_wells', 'statement': "if parent_physical.get('fixed_indoor_sidecar')is not None:\n        sidecar=_validated_indoor_sidecar(parent_package,parent_physical)\n        protected.update(sidecar['protected_point_ids'])"},
            {'function': 'package_from_shared_wells', 'statement': 'sidecar=_validated_indoor_sidecar(parent,parent_physical)'},
            {'function': 'package_from_shared_wells', 'statement': "if sidecar is not None:\n        if fingerprint(candidate.get('fixed_indoor_sidecar'))!=fingerprint(sidecar):raise ValueError('SHARED_WELL_FIXED_INDOOR_SIDECAR_CHANGED')\n        for key in sidecar['protected_point_ids']:\n            if aliases.get(key)!=key or key not in candidate['points']or candidate['points'][key]!=parent_physical['points'][key]:\n                raise ValueError('SHARED_WELL_FIXED_INDOOR_SUPPORT_CHANGED')"},
            {'function': 'package_from_shared_wells', 'statement': "if sidecar is not None:\n        fixed_segments=[deepcopy(r)for r in parent['relationships'].get('cable_installation_segments',[])if r['cable_code']in sidecar['cables']]\n        if fixed_segments:p['relationships']['cable_installation_segments']=fixed_segments"},
            {'function': 'package_from_shared_wells', 'statement': "if sidecar is not None and row['properties']['CODE']in sidecar['cables']:\n            p['relationships']['cable_infrastructure'].extend(deepcopy(old_rels[row['properties']['CODE']]))\n            continue"},
        ],
        ('1c077df55ec9b336dd508380951642b29107a6460aea2b3d92f9116e122ee632', 'd743cc17119577b1cc431234313bc623a7091eb0d74c9b5f6ac7ca0706005819'): [
            {'function': '_routes', 'statement': 'support_geometries=None'},
            {'function': '_routes', 'statement': "def _support(point,points):\n        nonlocal support_geometries\n        if support_geometries is None:\n            support_geometries={key:_g(row['geometry'])for key,row in points.items()}\n        rows=sorted((point.distance(geometry),key)for key,geometry in support_geometries.items())\n        if not rows or rows[0][0]>TOL or (len(rows)>1 and abs(rows[1][0]-rows[0][0])<1e-8):\n            raise ValueError('SHARED_WELL_DEVICE_SUPPORT')\n        return rows[0][1]"},
        ],
        ('9885bcfb92540dba063f287634d97944c1fedd4c50b4c7c8f038d8eb46b953db', 'd743cc17119577b1cc431234313bc623a7091eb0d74c9b5f6ac7ca0706005819'): [
            {'function': None, 'definition_name': 'immutable_indoor_sidecar', 'statement': 'def immutable_indoor_sidecar(package,metric):\n    """A projection of verified fixed routes, never extra physical facilities."""\n    if not package.get(\'fixed_indoor_contract\'):return None\n    from .fixed_indoor_contract import validate_fixed_indoor_contract\n    checked=validate_fixed_indoor_contract(package)\n    members=set(checked[\'minimum_fibres\']);carriers={r[\'carrier_code\']for r in package[\'fixed_indoor_contract\'][\'links\']}\n    index={layer:{r[\'properties\'][\'CODE\']:r for r in package[\'layers\'][layer]}for layer in(\'PTECH\',\'IMB\',\'BOITE\',\'CABLE\',\'INFRASTRUCTURE\')}\n    models={(r[\'layer\'],r[\'code\']):r[\'model_id\']for r in package[\'relationships\'][\'model_codes\']}\n    paths=package[\'association_expectations\'][\'cable_paths\']\n    if any(code not in members and carriers.intersection(keys)for code,keys in paths.items()):raise ValueError(\'SHARED_WELL_FIXED_CARRIER_HAS_UNDECLARED_CABLE\')\n    project=Transformer.from_crs(package[\'crs\'],metric,always_xy=True).transform\n    links=[];protected=set()\n    for code in sorted(carriers):\n        row=index[\'INFRASTRUCTURE\'][code];p=row[\'properties\'];ends=[]\n        declared=next(r for r in package[\'fixed_indoor_contract\'][\'links\']if r[\'carrier_code\']==code)\n        expected_a=index[\'BOITE\'][declared[\'from_code\']][\'properties\'][\'CODE_PTC\']\n        expected_b=declared[\'to_code\']if declared[\'to_code\']in checked[\'terminal_imb_codes\']else index[\'BOITE\'][declared[\'to_code\']][\'properties\'][\'CODE_PTC\']\n        if (p[\'ORIGINE\'],p[\'EXTREMITE\'])!=(expected_a,expected_b):raise ValueError(\'SHARED_WELL_FIXED_CARRIER_TYPED_ENDPOINT\')\n        for endpoint in(p[\'ORIGINE\'],p[\'EXTREMITE\']):\n            if endpoint in index[\'PTECH\']:\n                key=models[\'PTECH\',endpoint];protected.add(key);ends.append(key)\n            elif endpoint in checked[\'terminal_imb_codes\']and(\'IMB\',endpoint)in models:\n                ends.append((\'IMB\',models[\'IMB\',endpoint]))\n            else:raise ValueError(\'SHARED_WELL_UNKNOWN_FIXED_TYPED_ENDPOINT\')\n        line=transform(project,_g(row[\'geometry\']))\n        links.append(dict(link_id=models[\'INFRASTRUCTURE\',code],from_id=ends[0],to_id=ends[1],geometry=mapping(line),\n            length_m=line.length,installation_mode=p[\'TYPE\'],source_carriers=[dict(parent_code=code)]))\n    return dict(version=\'1\',cables={code:deepcopy(index[\'CABLE\'][code])for code in sorted(members)},\n        infrastructure={code:deepcopy(index[\'INFRASTRUCTURE\'][code])for code in sorted(carriers)},\n        paths={code:deepcopy(paths[code])for code in sorted(members)},\n        relations=[deepcopy(r)for r in package[\'relationships\'][\'cable_infrastructure\']if r[\'cable_code\']in members],\n        links=links,protected_point_ids=sorted(protected),source_contract_digest=fingerprint(dict(\n            contract=package[\'fixed_indoor_contract\'],inventory=package[\'fixed_indoor_source_inventory\'])),\n        actual_ptech_only=True,additional_physical_facilities=0)'},
            {'function': None, 'definition_name': '_validated_indoor_sidecar', 'statement': "def _validated_indoor_sidecar(package,physical):\n    sidecar=physical.get('fixed_indoor_sidecar')\n    if sidecar is None:return None\n    expected=immutable_indoor_sidecar(package,physical['metric_crs'])\n    if expected is None or fingerprint(sidecar)!=fingerprint(expected):raise ValueError('SHARED_WELL_FIXED_INDOOR_SIDECAR_CHANGED')\n    return sidecar"},
            {'function': '_routes', 'statement': 'sidecar=_validated_indoor_sidecar(package,physical)'},
            {'function': '_routes', 'statement': "if sidecar is not None and row['properties']['CODE']in sidecar['cables']:\n            props=row['properties'];result[props['CODE']]=dict(keys=[],start=None,end=None,\n                capacity=props['CAPACITE'],old_length=props['LONGUEUR'],immutable_indoor=True)\n            continue"},
            {'function': '_new_contacts', 'statement': "if parent.get('fixed_indoor_sidecar')is not None:\n        if fingerprint(candidate.get('fixed_indoor_sidecar'))!=fingerprint(parent['fixed_indoor_sidecar']):return False\n        current=[*current,*parent['fixed_indoor_sidecar']['links']]\n        before.update({r['link_id']:r for r in parent['fixed_indoor_sidecar']['links']})"},
            {'function': 'optimize_shared_wells', 'statement': "if parent_physical.get('fixed_indoor_sidecar')is not None:\n        sidecar=_validated_indoor_sidecar(parent_package,parent_physical)\n        protected.update(sidecar['protected_point_ids'])"},
            {'function': 'package_from_shared_wells', 'statement': 'sidecar=_validated_indoor_sidecar(parent,parent_physical)'},
            {'function': 'package_from_shared_wells', 'statement': "if sidecar is not None:\n        if fingerprint(candidate.get('fixed_indoor_sidecar'))!=fingerprint(sidecar):raise ValueError('SHARED_WELL_FIXED_INDOOR_SIDECAR_CHANGED')\n        for key in sidecar['protected_point_ids']:\n            if aliases.get(key)!=key or key not in candidate['points']or candidate['points'][key]!=parent_physical['points'][key]:\n                raise ValueError('SHARED_WELL_FIXED_INDOOR_SUPPORT_CHANGED')"},
            {'function': 'package_from_shared_wells', 'statement': "if sidecar is not None:\n        fixed_segments=[deepcopy(r)for r in parent['relationships'].get('cable_installation_segments',[])if r['cable_code']in sidecar['cables']]\n        if fixed_segments:p['relationships']['cable_installation_segments']=fixed_segments"},
            {'function': 'package_from_shared_wells', 'statement': "if sidecar is not None and row['properties']['CODE']in sidecar['cables']:\n            p['relationships']['cable_infrastructure'].extend(deepcopy(old_rels[row['properties']['CODE']]))\n            continue"},
            {'function': '_routes', 'statement': 'support_geometries=None'},
            {'function': '_routes', 'statement': "def _support(point,points):\n        nonlocal support_geometries\n        if support_geometries is None:\n            support_geometries={key:_g(row['geometry'])for key,row in points.items()}\n        rows=sorted((point.distance(geometry),key)for key,geometry in support_geometries.items())\n        if not rows or rows[0][0]>TOL or (len(rows)>1 and abs(rows[1][0]-rows[0][0])<1e-8):\n            raise ValueError('SHARED_WELL_DEVICE_SUPPORT')\n        return rows[0][1]"},
        ],
    },
}
# These exact reverse-AST proofs are separate from dormant insertions: their
# prepared derived values are used normally, never as cached validation PASS.
REVIEWED_EQUIVALENT_PREPARATION_TRANSFORMS = {
    'multisource_runtime/generic_candidate_constraints.py': {
        ('5f285e57e295a9a178c9c4874c41ee7d879de5ff7702b393b2a248b9abe4d3b3', '44fd5a31ffdff8f6d58e8458b3f9d44da5eef0dd464fe3112e4b9a6ce897afb2'): [
            {'operation': 'remove_statement', 'function': 'build_candidate_validator', 'statement': 'allowed_buffer=allowed.buffer(NUMERIC_EPSILON_M)'},
            {'operation': 'remove_statement', 'function': 'build_candidate_validator', 'statement': 'building_interiors={owner:polygon.buffer(-BOUNDARY_ROUNDTRIP_IDENTITY_M,join_style=2)for owner,polygon in buildings.items()}'},
            {'operation': 'replace_expression', 'function': 'build_candidate_validator', 'current': 'allowed_buffer', 'previous': 'allowed.buffer(NUMERIC_EPSILON_M)'},
            {'operation': 'replace_expression', 'function': 'build_candidate_validator', 'current': 'building_interiors[owner]', 'previous': 'polygon.buffer(-BOUNDARY_ROUNDTRIP_IDENTITY_M,join_style=2)'},
        ],
    },
    'cad2gis/design/contiguous_service_zones.py': {
        ('7486ada3e21e60fac795aeb5e215356e89881af45500cc5aefbd0f81f0ef1bc7', '981ddb75f2391ef7eff33715f8ef3cfc77815def4635c77b451bf3e278584972'): [
            {'operation': 'remove_statement', 'function': '_derive', 'statement': "service_contract=package.get('full_service_contract')"},
            {'operation': 'remove_statement', 'function': '_derive', 'statement': "if isinstance(service_contract,dict):service_contract={key:value for key,value in service_contract.items()if key!='verified_quote'}"},
            {'operation': 'replace_expression', 'function': '_derive', 'current': 'service_contract', 'previous': "package.get('full_service_contract')"},
        ],
    },
}
# An explicit nonempty-roofs generation path may differ; current read-only
# quotation must retain the identical original empty-roofs default algorithm.
REVIEWED_DEFAULT_ROOF_GUARD_TRANSFORMS = {
    'cad2gis/design/full_service_geometry.py': {
        ('6f0de9f5c50d5f9e8047adfdb9f52e73577c35fa48131b898b1ab7930354d003', '6d1c045d936bec1b84b571bb7d81c02159a52123e5216ccb881c20bb8b3f0274'): [
            {'operation': 'remove_statement', 'function': None, 'definition_name': '_roof_interiors', 'statement': 'def _roof_interiors(building_roofs):\n    # This is the existing coordinate-identity allowance, never permission to\n    # route within a building. Existing private leads remain original facts.\n    return STRtree([(shape(g)if isinstance(g,dict)else g).buffer(-1e-7,join_style=2)for g in building_roofs])'},
            {'operation': 'remove_statement', 'function': None, 'definition_name': '_no_new_roof_interior', 'statement': 'def _no_new_roof_interior(before,after,interiors):\n    if after.equals_exact(before,0):return True\n    for i in interiors.query(after):\n        interior=interiors.geometries[int(i)]\n        after_inside=after.intersection(interior)\n        if after_inside.is_empty:continue\n        before_inside=before.intersection(interior)\n        if before_inside.is_empty or not after_inside.difference(before_inside.buffer(1e-7)).is_empty:return False\n    return True'},
            {'operation': 'remove_statement', 'function': None, 'definition_name': '_roof_safe_line_union', 'statement': 'def _roof_safe_line_union(lines,*,tolerance_m,anchor_points,building_roofs):\n    """Keep lawful original bends if numerical snapping creates roof transit.\n\n    The default union above remains the quotation algorithm. Only physical\n    noding with explicit frozen roofs activates this guarded proposal path.\n    """\n    lines=list(lines)\n    if not lines:return unary_union([])\n    anchors={tuple(p[:2])for p in anchor_points}\n    coords=sorted({tuple(p[:2])for g in lines for p in g.coords}|anchors,key=lambda p:(p not in anchors,p))\n    points=[Point(x)for x in coords];index=STRtree(points);representatives={}\n    for i,c in enumerate(coords):\n        if c in representatives:continue\n        for j in index.query(points[i],predicate=\'dwithin\',distance=tolerance_m):\n            representatives.setdefault(coords[int(j)],c)\n    refs=MultiPoint(sorted(set(representatives.values())));normalized=[];interiors=_roof_interiors(building_roofs)\n    for before in lines:\n        xy=[]\n        for p in before.coords:\n            value=representatives[tuple(p[:2])]\n            if not xy or value!=xy[-1]:xy.append(value)\n        after=snap(LineString(xy),refs,tolerance_m)if len(xy)>1 else None\n        if after is None or not _no_new_roof_interior(before,after,interiors):after=before\n        normalized.append(after)\n    return unary_union(normalized)'},
            {'operation': 'remove_statement', 'function': 'canonical_line_union', 'statement': 'if building_roofs:\n        return _roof_safe_line_union(lines,tolerance_m=tolerance_m,anchor_points=anchor_points,building_roofs=building_roofs)'},
            {'operation': 'remove_statement', 'function': 'stabilize_underground', 'statement': 'if building_roofs:building_roofs=tuple(building_roofs)'},
            {'operation': 'remove_statement', 'function': 'node_underground', 'statement': 'if building_roofs:building_roofs=tuple(building_roofs)'},
            {'operation': 'remove_statement', 'function': 'node_underground', 'statement': 'interiors=_roof_interiors(building_roofs)if building_roofs else None'},
            {'operation': 'remove_statement', 'function': 'node_underground', 'statement': 'if interiors is not None:return tuple(xy[:2])'},
            {'operation': 'replace_expression', 'function': 'node_underground', 'current': "canonical_line_union([transform(project, shape(r['geometry'])) for r in underground], anchor_points=positions.values(), building_roofs=building_roofs)", 'previous': "canonical_line_union([transform(project, shape(r['geometry'])) for r in underground], anchor_points=positions.values())"},
            {'operation': 'remove_statement', 'function': 'node_underground', 'statement': "if interiors is not None and not _no_new_roof_interior(before,after,interiors):raise ValueError('UNDERGROUND_NEW_BUILDING_INTERIOR:'+code)"},
            {'operation': 'remove_kwonly_parameter', 'function': 'canonical_line_union', 'argument': 'building_roofs', 'default': '()'},
        ],
    },
}
REVIEWED_WHOLE_FEATURE_RELEASES = {
    'multisource_runtime/generic_upstream_downstream_proposals.py': {('b2fb8438e3dd579f8b81e852880b595dff1c471aacd2682deb8fcf8adc95bd2c', 'f1f1a87c0f9e00b794d300b8c9415afb6e81170b18a9101ee335c9c9f4dabb1e')},
    'multisource_runtime/generic_upstream_package.py': {('7f8f6cbe6c5396ab315278d048f52b4f65147416696747cea59ec8baaf8267f9', 'f9ba26347e70d9b6dfc231b1708c5f94f590e65ee53096c22f6427db9e1b586a')},
}
REVIEWED_UPSTREAM_WHOLE_MODULE_ADDITIONS = {
    'multisource_runtime/generic_upstream_contract.py': '769e4a8ccbd3dc8d18bfa44b2da4647f1d5f8f5f2336df536320ebb3fe80c98e',
    'multisource_runtime/generic_upstream_routing.py': 'b368cce956ec6fc2668c255e66103582e0d8333b036a01b9b68f92ba16b302c5',
    'multisource_runtime/generic_upstream_downstream_proposals.py': 'f1f1a87c0f9e00b794d300b8c9415afb6e81170b18a9101ee335c9c9f4dabb1e',
    'multisource_runtime/generic_upstream_package.py': 'f9ba26347e70d9b6dfc231b1708c5f94f590e65ee53096c22f6427db9e1b586a',
    'cad2gis/design/contiguous_service_zones.py': '981ddb75f2391ef7eff33715f8ef3cfc77815def4635c77b451bf3e278584972',
    'multisource_runtime/generic_replay_parallel.py': 'a5ca50ca3c5ad5b05cf5162e81a47c7fd214bdbcbbb781ac43c4feade8b78177',
}
_NAMESPACE_MODULE='cad2gis/design/fixed_indoor_survey.py'
_DORMANT_RESERVATION="""if (out.get('source_upstream_context') or {}).get('excluded_from_design_estimate') is True:
    used.update(props(row)['CODE'] for rows in source['layers'].values() for row in rows)
    used.update(identifier for codes in out['source_upstream_context'].get('excluded_design_codes',{}).values() for identifier in codes)
"""


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
        separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()


def _project_without_context_setting(value,*,_upstream_proposal=False):
    if _upstream_proposal:
        from generic_upstream_downstream_proposals import _normalized_project
        return _normalized_project(value)
    value=deepcopy(value)
    value.setdefault('settings',{}).pop('source_upstream_policy',None)
    for group in value.get('groups',[]):
        # Older already-projected group geometries implicitly used this same
        # project-metre frame. An explicit *different* frame still rejects reuse.
        group.setdefault('geometry_crs',value.get('metric_crs'))
    return value


def _runtime_pins(runtime):
    runtime=Path(runtime).resolve()
    return {p.relative_to(runtime).as_posix():sha(p)for p in runtime.rglob('*')
        if p.is_file() and '__pycache__'not in p.parts and p.suffix not in {'.pyc','.pyo'}
        and p.relative_to(runtime).as_posix()not in ASSEMBLY_ONLY_FILES}


def _only_dormant_reservation_added(before,after):
    previous=ast.parse(before);current=ast.parse(after)
    expected=ast.dump(ast.parse(_DORMANT_RESERVATION).body[0],include_attributes=False)
    removed=0
    for function in current.body:
        if not isinstance(function,ast.FunctionDef)or function.name!='configure_fixed_indoor':continue
        body=[]
        for statement in function.body:
            if ast.dump(statement,include_attributes=False)==expected:removed+=1
            else:body.append(statement)
        function.body=body
    return removed==1 and ast.dump(previous,include_attributes=False)==ast.dump(current,include_attributes=False)


def _runtime_comparison(old,new,oldcode,newcode,*,no_source_context):
    if oldcode==newcode:return dict(status='BYTE_IDENTICAL')
    changed={k for k in set(oldcode)|set(newcode)if oldcode.get(k)!=newcode.get(k)}
    reviewed={}
    for relative in sorted(changed):
        if relative not in ZONE_GEOMETRY_MODULES:continue
        pair=(oldcode.get(relative),newcode.get(relative))
        if pair not in REVIEWED_ZONE_GEOMETRY_RELEASES.get(relative,set()):continue
        before=Path(old)/relative;after=Path(new)/relative
        if (sha(before)if before.is_file()else None)!=pair[0] or (sha(after)if after.is_file()else None)!=pair[1]:
            raise ValueError('REUSE_ROUTING_OR_CONSTRAINT_RUNTIME_CHANGED')
        reviewed[relative]=dict(old_sha256=pair[0],new_sha256=pair[1])
    remaining=changed-set(reviewed)
    if reviewed and not remaining:
        return dict(status='REVIEWED_ZONE_GEOMETRY_RELEASE_ONLY',changed_modules=reviewed,
            current_engine_revalidation_required=True,full_project_replay_required=True,
            routing_capacity_price_and_other_constraints_byte_identical=True)
    if reviewed and remaining=={_NAMESPACE_MODULE}:
        namespace=_runtime_comparison(old,new,{k:v for k,v in oldcode.items()if k not in reviewed},
            {k:v for k,v in newcode.items()if k not in reviewed},no_source_context=no_source_context)
        return dict(status='REVIEWED_ZONE_GEOMETRY_RELEASE_ONLY',changed_modules=reviewed,
            namespace_compatibility=namespace,current_engine_revalidation_required=True,
            full_project_replay_required=True,routing_capacity_price_and_other_constraints_byte_identical=True)
    if changed!={_NAMESPACE_MODULE}or not no_source_context:
        raise ValueError('REUSE_ROUTING_OR_CONSTRAINT_RUNTIME_CHANGED')
    oldfile=Path(old)/_NAMESPACE_MODULE;newfile=Path(new)/_NAMESPACE_MODULE
    if not _only_dormant_reservation_added(oldfile.read_text('utf-8-sig'),newfile.read_text('utf-8-sig')):
        raise ValueError('REUSE_ROUTING_OR_CONSTRAINT_RUNTIME_CHANGED')
    return dict(status='DORMANT_CONTEXT_ID_RESERVATION_ONLY',module=_NAMESPACE_MODULE,
        old_module_sha256=sha(oldfile),new_module_sha256=sha(newfile),
        complete_module_ast_identical_after_removing_reviewed_single_if=True,
        all_child_bootstraps_and_accepted_packages_have_no_source_context=True,
        geometry_capacity_quote_and_other_constraint_ast_unchanged=True)


def _context_absent(package):
    value=package.get('source_upstream_context')
    return value is None or isinstance(value,dict)and not value


def _snapshot_input(folder):
    path=Path(folder)/'source-bundle/data/project-input.json'
    if not path.is_file():raise ValueError('REUSE_SOURCE_PROJECT_SNAPSHOT_REQUIRED')
    manifest=Path(folder)/'source-bundle/project.json'
    if manifest.is_file():
        expected=read(manifest).get('project_data_sha256',{}).get('project-input.json')
        if not expected or sha(path)!=expected:raise ValueError('REUSE_PROJECT_SNAPSHOT_PIN_CHANGED')
    return path.resolve()


def _project_evidence(source_job,project,*,_upstream_proposal=False):
    source_job=Path(source_job).resolve()
    status=read(source_job/'run-status.json')
    if status.get('status')not in {'COMPLETE','FAILED','CANCELLED'}:
        raise ValueError('REUSE_REQUIRES_TERMINAL_SOURCE_JOB')
    previous=_snapshot_input(source_job);old=read(previous)
    oldpolicy=old.get('settings',{}).get('source_upstream_policy','STRICT_VERIFIED')
    newpolicy=project.get('settings',{}).get('source_upstream_policy','STRICT_VERIFIED')
    if oldpolicy!=newpolicy and (oldpolicy,newpolicy)!=('STRICT_VERIFIED','PRESERVE_PENDING_CONTEXT'):
        raise ValueError('REUSE_SCOPE_CHANGE_NOT_SUPPORTED')
    normalize=lambda value:_project_without_context_setting(value,_upstream_proposal=_upstream_proposal)
    if _digest(normalize(old))!=_digest(normalize(project)):
        raise ValueError('REUSE_PROJECT_DEMAND_GROUND_OWNERSHIP_OR_PRICES_CHANGED')
    return dict(source_job=str(source_job),source_project_input=str(previous),
        source_project_sha256=sha(previous),project_semantic_sha256=_digest(normalize(project)),
        old_upstream_policy=oldpolicy,new_upstream_policy=newpolicy,source_job_status=status['status'])


def _copy_ref_normalized(value,path,digest):
    """Rebase only the exact, already-proven project snapshot provenance pair."""
    if isinstance(value,list):return [_copy_ref_normalized(v,path,digest)for v in value]
    if not isinstance(value,dict):return value
    result={k:_copy_ref_normalized(v,path,digest)for k,v in value.items()}
    if result.get('path')==str(path)and result.get('sha256')==digest:
        result.update(path='VERIFIED_EQUIVALENT_PROJECT_INPUT_SNAPSHOT',sha256='CONTEXT_SCOPE_ONLY_CHANGED')
    return result


def _verified_project_aliases(value,project,aliases,*,_upstream_proposal=False):
    if isinstance(value,list):return [_verified_project_aliases(v,project,aliases,_upstream_proposal=_upstream_proposal)for v in value]
    if not isinstance(value,dict):return value
    result={k:_verified_project_aliases(v,project,aliases,_upstream_proposal=_upstream_proposal)for k,v in value.items()}
    if result.get('provider')!='IMPORTED_VECTOR_PROJECT_INPUT' or result.get('hash_scope')!='FILE_BYTES':return result
    path=Path(result.get('path','')).resolve();expected=result.get('sha256')
    if aliases.get(str(path))==expected:
        # Repeated per-feature references share the same proven file. The
        # receipt rehashes it after matching and again around global replay.
        result.update(path='VERIFIED_EQUIVALENT_PROJECT_INPUT_SNAPSHOT',sha256='CONTEXT_SCOPE_ONLY_CHANGED')
        return result
    if path.name!='project-input.json'or not path.is_file()or sha(path)!=expected:
        raise ValueError('REUSE_PREPARED_SOURCE_ALIAS_PIN_CHANGED')
    original=read(path)
    if _digest(_project_without_context_setting(original,_upstream_proposal=_upstream_proposal))!=_digest(_project_without_context_setting(project,_upstream_proposal=_upstream_proposal)):
        raise ValueError('REUSE_PREPARED_SOURCE_ALIAS_PROJECT_CHANGED')
    oldpolicy=original.get('settings',{}).get('source_upstream_policy','STRICT_VERIFIED')
    newpolicy=project.get('settings',{}).get('source_upstream_policy','STRICT_VERIFIED')
    if oldpolicy!=newpolicy and (oldpolicy,newpolicy)!=('STRICT_VERIFIED','PRESERVE_PENDING_CONTEXT'):
        raise ValueError('REUSE_PREPARED_SOURCE_ALIAS_SCOPE_CHANGED')
    aliases[str(path)]=expected
    result.update(path='VERIFIED_EQUIVALENT_PROJECT_INPUT_SNAPSHOT',sha256='CONTEXT_SCOPE_ONLY_CHANGED')
    return result


def _new_job_input(fixed):
    for parent in [fixed,*fixed.parents]:
        path=parent/'source-bundle/data/project-input.json'
        if path.is_file():return _snapshot_input(parent)
    raise ValueError('REUSE_CURRENT_PROJECT_SNAPSHOT_REQUIRED')


def find_reusable_district(source_job,*,project,fixed_directory,root_code,assignment_id,runtime_root,_upstream_proposal=False):
    migration=None
    if _upstream_proposal:
        import generic_upstream_downstream_proposals as migration
        migration._validate_intent(project)
    source_job=Path(source_job).resolve();fixed=Path(fixed_directory).resolve()
    if migration and fixed.is_relative_to(source_job):
        raise ValueError('PROPOSAL_CURRENT_INPUTS_MUST_BE_SEPARATE_FROM_SOURCE_JOB')
    evidence=_project_evidence(source_job,project,_upstream_proposal=_upstream_proposal)
    current=_new_job_input(fixed)
    if _digest(read(current))!=_digest(project):raise ValueError('REUSE_CURRENT_PROJECT_SNAPSHOT_MISMATCH')
    if not re.fullmatch(r'[A-Za-z0-9_-]+',assignment_id):raise ValueError('REUSE_ASSIGNMENT_ID_INVALID')
    works=[source_job/'assignment-variants'/assignment_id]
    if assignment_id=='BASELINE':works.append(source_job)
    candidates=[]
    for work in works:
        for p in (work/'districts').glob('PM_*/request.json'):
            if read(p).get('root_code')==root_code:candidates.append(p.resolve())
    if len(candidates)!=1:raise ValueError('REUSE_COMPLETED_DISTRICT_NOT_FOUND_OR_AMBIGUOUS')
    path=candidates[0];request=read(path);previous=Path(request['input_directory']).resolve();solve=Path(request['output_directory']).resolve()
    if not previous.is_relative_to(source_job)or not solve.is_relative_to(source_job):raise ValueError('REUSE_DISTRICT_ESCAPES_SOURCE_JOB')
    old_files={p.name:p for p in previous.glob('*.json')};new_files={p.name:p for p in fixed.glob('*.json')}
    if set(old_files)!=set(new_files):raise ValueError('REUSE_FIXED_INPUT_FILE_SET_CHANGED')
    old_project=Path(evidence['source_project_input']);old_sha=evidence['source_project_sha256'];new_sha=sha(current)
    signatures={};aliases={}
    for name in sorted(old_files):
        previous_value=read(old_files[name]);current_value=read(new_files[name])
        if migration:
            migration._require_contract_absent(previous_value,pre_well=True)
            migration._require_contract_absent(current_value,pre_well=True)
        before=_verified_project_aliases(previous_value,project,aliases,_upstream_proposal=_upstream_proposal)
        after=_verified_project_aliases(current_value,project,aliases,_upstream_proposal=_upstream_proposal)
        before=_copy_ref_normalized(before,old_project,old_sha)
        after=_copy_ref_normalized(after,current,new_sha)
        if name=='source-profile.json':
            before.pop('source_upstream_policy',None);after.pop('source_upstream_policy',None)
        if _digest(before)!=_digest(after):raise ValueError('REUSE_FROZEN_DOWNSTREAM_INPUT_CHANGED:'+name)
        signatures[name]=_digest(after)
    oldruntime=Path(request['engine_root']).resolve()
    oldcode=_runtime_pins(oldruntime);newcode=_runtime_pins(runtime_root)
    no_context=_context_absent(read(previous/'schema-bootstrap.json'))and _context_absent(read(fixed/'schema-bootstrap.json'))
    pins=read(solve/'graph/input-pins.json')
    if not pins:raise ValueError('REUSE_GRAPH_INPUT_PINS_REQUIRED')
    for item,digest in pins.items():
        p=Path(item).resolve()
        if not p.is_relative_to(previous)or not p.is_file()or sha(p)!=digest:
            raise ValueError('REUSE_GRAPH_INPUT_PIN_CHANGED')
    if not {str(p.resolve())for p in old_files.values()if p.name in {
        'buildings.json','original-records.json','source-profile.json','schema-bootstrap.json',
        'source-contract.json','design-surfaces.json'}}<=set(pins):
        raise ValueError('REUSE_GRAPH_REQUIRED_INPUT_PIN_MISSING')
    accepted={};accepted_records=[]
    for mode in ['COST','LENGTH']:
        rows=read(solve/'replays'/mode/'ledger.json')
        passed=[r for r in rows if r.get('status')=='PASS']
        if not passed:raise ValueError('REUSE_BOTH_GOALS_MUST_HAVE_ACCEPTED_REPLAY:'+mode)
        for row in passed:
            directory=Path(row['directory']).resolve()
            if not directory.is_relative_to(solve/'replays'/mode):raise ValueError('REUSE_CANDIDATE_ESCAPES_SOURCE_JOB')
            for required in ['network.json','design-records.json','solver-proof.json','accounting.json']:
                if not(directory/required).is_file():raise ValueError('REUSE_CANDIDATE_PROOF_MISSING')
            if read(directory/'solver-proof.json').get('status')!='PASS':raise ValueError('REUSE_CANDIDATE_PROOF_NOT_PASS')
            if migration:
                migration._require_contract_absent(read(directory/'design-records.json'))
                migration._require_contract_absent(read(directory/'network.json'),pre_well=True)
                accepted_records.append((mode,row['candidate']))
            no_context=no_context and _context_absent(read(directory/'design-records.json'))
        accepted[mode]=len(passed)
    compare=migration._compare_runtimes if migration else _runtime_comparison
    compatibility=compare(oldruntime,runtime_root,oldcode,newcode,no_source_context=no_context)
    current_validation=None
    if compatibility.get('current_engine_revalidation_required'):
        validation_path=fixed.parent/'current-engine-downstream-validation.json'
        command=[sys.executable,'-B',str(Path(runtime_root)/'multisource_runtime/generic_district_reuse.py'),
            '--validate-district',str(path),'--runtime',str(runtime_root),'--output',str(validation_path)]
        nonce=None
        if migration:
            nonce=uuid.uuid4().hex
            command+=['--require-downstream-proposal-contract','--validation-nonce',nonce]
        checked=subprocess.run(command,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=300)
        if checked.returncode or not validation_path.is_file():
            raise ValueError('REUSE_CURRENT_ENGINE_REVALIDATION_FAILED:'+checked.stderr[-1500:]+checked.stdout[-1500:])
        current_validation=read(validation_path)
        if current_validation.get('status')!='PASS':raise ValueError('REUSE_CURRENT_ENGINE_REVALIDATION_FAILED')
        if migration:
            migration._validate_current_report(current_validation,path,runtime_root,newcode,accepted_records,nonce)
            if _runtime_pins(runtime_root)!=newcode:raise ValueError('PROPOSAL_CURRENT_RUNTIME_CHANGED')
    files={str(p.resolve()):sha(p)for p in path.parent.rglob('*.json')if p.is_file()}
    files.update({str(p.resolve()):sha(p)for p in new_files.values()});files.update(aliases)
    files.update({str(source_job/'run-status.json'):sha(source_job/'run-status.json'),
        str(old_project):old_sha,str(current):new_sha})
    if current_validation is not None:
        files[str(validation_path.resolve())]=sha(validation_path)
        for relative in compatibility['changed_modules']:
            for base in [oldruntime,Path(runtime_root)]:
                code_path=base/relative
                if code_path.is_file():files[str(code_path.resolve())]=sha(code_path)
    result=dict(status=migration.STATUS if migration else 'REUSABLE_DOWNSTREAM_ONLY',request_path=str(path),root_code=root_code,assignment_id=assignment_id,
        source_job_modified=False,graph_or_imagery_copied=False,both_goals_have_accepted_replay=True,
        full_global_replay_required=True,globally_feasible_claimed=False,
        accepted_replays=accepted,input_semantic_sha256=signatures,files_sha256=files,
        verified_project_snapshot_aliases=aliases,
        constraint_runtime_comparison=compatibility,new_constraint_runtime_sha256=_digest(newcode),
        current_engine_revalidation=current_validation,constraint_runtime_sha256=_digest(oldcode),**evidence)
    if migration:
        result.update(current_engine_revalidation_file=str(validation_path.resolve()),validation_nonce=nonce)
    return result


def find_reusable_district_from_sources(sources,**kwargs):
    """Try explicitly named sources without bypassing any per-source gate."""
    if isinstance(sources,(str,Path)):sources=[sources]
    if not isinstance(sources,list)or not 1<=len(sources)<=8 or any(not isinstance(p,(str,Path))for p in sources):
        raise ValueError('REUSE_SOURCE_LIST_REQUIRES_ONE_TO_EIGHT_PATHS')
    if kwargs.get('_upstream_proposal')and any(Path(kwargs['fixed_directory']).resolve().is_relative_to(Path(source).resolve())for source in sources):
        raise ValueError('PROPOSAL_CURRENT_INPUTS_MUST_BE_SEPARATE_FROM_ALL_SOURCE_JOBS')
    tried=[]
    for source in sources:
        try:receipt=find_reusable_district(source,**kwargs)
        except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError)as error:
            tried.append(dict(source=str(source),status='NOT_REUSED',reason=str(error)))
        else:
            tried.append(dict(source=str(source),status='REUSED'))
            receipt['source_jobs_tried']=tried
            return receipt
    raise ValueError('NO_REUSABLE_SOURCE:'+json.dumps(tried,ensure_ascii=False))


def verify_receipt(receipt):
    if receipt.get('status')!='REUSABLE_DOWNSTREAM_ONLY' or not receipt.get('files_sha256'):
        raise ValueError('REUSE_RECEIPT_REQUIRED')
    for name,digest in receipt['files_sha256'].items():
        p=Path(name)
        if not p.is_file()or sha(p)!=digest:raise ValueError('REUSE_ARTIFACT_CHANGED:'+name)
    return True


@contextmanager
def _read_only_well_sentinel(solver):
    """Prove this read-only phase never executes a well optimization path."""
    originals=[]
    proof=dict(status='RUNNING',invocation_attempts=0,functions_restored=False,
        targets=[module+'.'+name for module,names in READ_ONLY_WELL_TARGETS.items()for name in names])
    def forbidden(*args,**kwargs):
        proof['invocation_attempts']+=1
        raise ValueError('PROPOSAL_WELL_OPTIMIZATION_EXECUTED_DURING_READONLY_REVALIDATION')
    try:
        for module,names in READ_ONLY_WELL_TARGETS.items():
            target=solver.module(module)
            for name in names:
                original=getattr(target,name,None)
                if not callable(original):raise ValueError('PROPOSAL_WELL_SENTINEL_TARGET_REQUIRED:'+module+'.'+name)
                originals.append((target,name,original))
                setattr(target,name,forbidden)
        yield proof
    finally:
        changed=any(getattr(target,name,None)is not forbidden for target,name,_ in originals)
        for target,name,original in originals:setattr(target,name,original)
        proof['functions_restored']=True
        if changed:raise ValueError('PROPOSAL_WELL_SENTINEL_CHANGED_DURING_REVALIDATION')
        if proof['invocation_attempts']:
            raise ValueError('PROPOSAL_WELL_OPTIMIZATION_EXECUTED_DURING_READONLY_REVALIDATION')
    proof['status']='PASS'


def revalidate_district(request_path,runtime_root,*,require_downstream_proposal_contract=False,validation_nonce=None):
    if not require_downstream_proposal_contract:
        return _revalidate_district(request_path,runtime_root,validation_nonce=validation_nonce)
    import eja_solver as solver
    child=read(request_path);solver.engine(dict(child,engine_root=str(Path(runtime_root).resolve())))
    with _read_only_well_sentinel(solver)as guard:
        result=_revalidate_district(request_path,runtime_root,
            require_downstream_proposal_contract=True,validation_nonce=validation_nonce)
    result['well_optimizer_execution_guard']=guard
    return result


def _revalidate_district(request_path,runtime_root,*,require_downstream_proposal_contract=False,validation_nonce=None):
    """Read-only current-engine checks; an old PASS is never a new global PASS."""
    from math import isclose
    import eja_solver as solver
    child=read(request_path);child['engine_root']=str(Path(runtime_root).resolve())
    solver.engine(child)
    _,original,buildings,record,policy,road=solver.context(child)
    if require_downstream_proposal_contract:
        from generic_upstream_downstream_proposals import _require_contract_absent
        if not re.fullmatch(r'[0-9a-f]{32}',validation_nonce or ''):raise ValueError('PROPOSAL_VALIDATION_NONCE_REQUIRED')
        _require_contract_absent(read(Path(child['input_directory'])/'schema-bootstrap.json'),pre_well=True)
    out=Path(child['output_directory']);checked=[]
    for mode in ['COST','LENGTH']:
        screens=read(out/'screens'/mode/'ledger.json')
        for row in read(out/'replays'/mode/'ledger.json'):
            if row.get('status')!='PASS':continue
            folder=Path(row['directory']);package=read(folder/'design-records.json')
            if require_downstream_proposal_contract:
                _require_contract_absent(package)
                network=read(folder/'network.json');_require_contract_absent(network,pre_well=True)
                districts=network.get('districts',[])
                if len(districts)!=1 or districts[0].get('pm_code')!=child['root_code']:
                    raise ValueError('PROPOSAL_FROZEN_DISTRICT_IDENTITY_CHANGED')
                from generic_source_contract import validate_input_contract
                frozen=read(Path(child['input_directory'])/'source-contract.json')
                validate_input_contract(original,districts[0].get('buildings',{}),frozen,root_code=child['root_code'])
                validate_input_contract(original,package.get('_input_buildings',{}),frozen,root_code=child['root_code'])
            selected=next(r for r in screens if r['candidate']==row['candidate'])
            tree=solver.load_graph(selected['tree']);solver.audit_tree(tree,buildings,policy,road)
            solver.module('eight_layer_output').validate_package(package)
            zone=solver.module('design_service_zones').validate_service_zones(package)
            if zone.get('status')!='PASS':raise ValueError('REUSE_CURRENT_ZONE_REVALIDATION_FAILED')
            solver.validate_final_fixed_positions(package,original,read(folder/'indoor-audit.json'))
            if require_downstream_proposal_contract:
                fixed=solver.module('fixed_indoor_contract').validate_fixed_indoor_contract(package)
                if fixed.get('status')!='PASS':raise ValueError('PROPOSAL_CURRENT_FIXED_INDOOR_CONTRACT_FAILED')
            from manual_graph_constraints import require_manual_package
            require_manual_package(package,record,selected_edges=list(tree.edges(data=True)))
            solver.validate_export_contract(package)
            quote=solver.catalogue_quote(solver.module('full_service_candidates').verify_and_quote(package))
            expected=(len(original['layers']['IMB']),sum(r['properties'].get('TYPE')=='PBO'for r in original['layers']['BOITE']),
                sum(r['properties']['NB_LOC_TOT']for r in original['layers']['IMB']))
            if quote.get('status')!='PASS'or (quote['buildings'],quote['pbo_count'],quote['households'])!=expected:
                raise ValueError('REUSE_CURRENT_COMPLETE_QUOTE_FAILED')
            old=read(folder/'accounting.json')
            comparisons=[(sum(quote['cost_components'].values()),old.get('total_cost',old.get('total_mad'))),
                (quote['length_objective_m'],old['length_objective_m'])]
            if any(not isclose(a,b,abs_tol=1e-6,rel_tol=1e-10)for a,b in comparisons):
                raise ValueError('REUSE_CURRENT_COMPLETE_QUOTE_CHANGED')
            checked.append(dict(mode=mode,candidate=row['candidate'],status='PASS',quote_recomputed=True,
                tree_ground_and_roads_rechecked=True,source_fixed_points_rechecked=True,
                old_candidate_is_not_final_global_candidate=True))
            if require_downstream_proposal_contract:
                checked[-1].update(frozen_network_building_contract_rechecked=True,upstream_contract_absent=True,
                    fixed_indoor_contract_rechecked=True)
    if not all(any(r['mode']==mode for r in checked)for mode in ['COST','LENGTH']):
        raise ValueError('REUSE_BOTH_GOALS_MUST_HAVE_ACCEPTED_REPLAY')
    result=dict(status='PASS',runtime_root=str(runtime_root),request_path=str(request_path),candidates=checked,
        source_job_modified=False,full_project_replay_required=True,
        new_owned_asset_zone_not_inherited=True,current_global_owned_zones_must_be_rebuilt=True)
    if require_downstream_proposal_contract:
        result.update(validation_nonce=validation_nonce,current_runtime_physical_sha256=_digest(_runtime_pins(runtime_root)))
    return result


if __name__=='__main__':
    import argparse
    from generic_project_import import write
    parser=argparse.ArgumentParser();parser.add_argument('--validate-district',required=True)
    parser.add_argument('--runtime',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--require-downstream-proposal-contract',action='store_true')
    parser.add_argument('--validation-nonce')
    args=parser.parse_args();sys.path.insert(0,args.runtime)
    write(args.output,revalidate_district(args.validate_district,args.runtime,
        require_downstream_proposal_contract=args.require_downstream_proposal_contract,validation_nonce=args.validation_nonce))
