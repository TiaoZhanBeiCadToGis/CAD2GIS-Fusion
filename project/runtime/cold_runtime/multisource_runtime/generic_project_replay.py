"""Rebuild a complete multi-PM candidate once, with one global cost ledger."""
from copy import deepcopy
from itertools import product
import hashlib
import json
from pathlib import Path
import sys

from pyproj import CRS,Transformer
from shapely.geometry import shape
from shapely.ops import transform,unary_union

from generic_project_import import read,write,sha


def read_upstream_request(request):
    path=Path(request['upstream_request_path'])
    if not path.is_file()or sha(path)!=request.get('upstream_request_sha256'):raise ValueError('UPSTREAM_REQUEST_CHANGED')
    value=read(path)
    import eja_solver
    eja_solver.verify_pins(value)
    value['engine_root']=request['runtime_root']
    return value


def select_formal_upstream(package,family,price_catalog,*,profile,solver,mode,finalize_package,candidate_validator,building_roofs):
    """Compare complete formal packages; a routing proxy cannot win delivery."""
    from generic_upstream_package import build_upstream_package,validate_upstream_package
    if not callable(candidate_validator):raise ValueError('UPSTREAM_FINAL_GEOMETRY_VALIDATOR_REQUIRED')
    if family.get('status')!='PASS':raise ValueError('UPSTREAM_NO_ADMITTED_ROUTES:'+str(family.get('rejected')))
    best=None;ledger=[]
    for candidate in family['candidates']:
        try:
            out,audit=build_upstream_package(package,candidate,price_catalog,profile=profile,engine=solver.module,mode=mode,finalize_package=finalize_package,building_roofs=building_roofs)
            out,geometry=candidate_validator(out,candidate)
            if geometry.get('status')!='PASS':raise ValueError('UPSTREAM_FINAL_GEOMETRY_NOT_PASS')
            audit['actual_final_geometry']=geometry
            validate_upstream_package(out)
            quote=solver.module('full_service_candidates').verify_and_quote(out)
            cost=sum(quote['cost_components'].values());length=quote['length_objective_m']
            audit['known_total_cost']=cost
            audit['full_known_cost_components']=deepcopy(quote['cost_components'])
            audit['added_known_cost_components']={key:value-audit['downstream_cost_components'][key]for key,value in quote['cost_components'].items()}
            key=(length,candidate['candidate_id'])if mode=='LENGTH'else(cost,length,candidate['candidate_id'])
            row=dict(status='PASS',candidate=candidate['candidate_id'],known_total_cost=cost,length_objective_m=length,
                requirements=audit['capacity']['requirements'],bundles=audit['bundles'])
            if best is None or key<best[0]:best=(key,out,audit)
        except Exception as error:row=dict(status='REJECTED',candidate=candidate['candidate_id'],error=str(error))
        ledger.append(row)
    if best is None:raise ValueError('UPSTREAM_NO_FORMAL_CANDIDATE:'+str(ledger))
    audit=best[2];audit.update(candidate_trials=ledger,route_search=family.get('audit',{}),route_rejected=family.get('rejected',[]),
        selection_basis='COMPLETE_PRICE_FREE_CABLE_PLUS_UNION_INFRA_LENGTH'if mode=='LENGTH'else'COMPLETE_KNOWN_NETWORK_COST',
        route_proxy_used_as_final_quote=False,global_optimum_claimed=False)
    return best[1],audit


def complete_geometry_raw(raw,record,*,metric_crs):
    """Use all frozen project faces, not the first district's subset."""
    if not CRS.from_user_input(record['crs']).equals(CRS.from_user_input(metric_crs)):
        raise ValueError('GLOBAL_GEOMETRY_ROOF_CRS')
    roofs=[deepcopy(row['geometry'])for role in ('buildings','obstacles_static')for row in record.get('layers',{}).get(role,[])]
    output=deepcopy(raw)
    output.setdefault('access_evidence',{}).setdefault('__surface__',{})['roofs']=roofs
    output['complete_geometry_roofs']=dict(metric_crs=metric_crs,
        building_count=len(record.get('layers',{}).get('buildings',[])),
        static_count=len(record.get('layers',{}).get('obstacles_static',[])),
        source='CURRENT_FROZEN_PROJECT_SURFACES',child_raw_modified=False,
        geometry_sha256=hashlib.sha256(json.dumps(roofs,sort_keys=True,ensure_ascii=False,allow_nan=False).encode('utf8')).hexdigest())
    return output


def actual_upstream_portal_policy(package,policy,downstream_selected_gates,metric):
    """Admit only fresh exact cores selected by the final joined physical lines."""
    from generic_portal_routing import selected_portal_policy
    import networkx as nx
    graph=nx.Graph();to_metric=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    for i,row in enumerate(package['layers']['INFRASTRUCTURE']):
        if row['properties']['TYPE']=='SOUTERRAIN':graph.add_edge(2*i,2*i+1,geometry=transform(to_metric,shape(row['geometry'])).__geo_interface__)
    gates={g['id']:g for g in policy.get('_project_portal_gates',[])}
    gates.update({g['id']:g for g in downstream_selected_gates})
    selected=selected_portal_policy(dict(policy,_project_portal_gates=list(gates.values())),list(gates.values()),tree=graph)
    selected['_project_portal_gates']=[gates[key]for key in selected.get('_selected_project_portal_ids',[])]
    return selected


def verify_inputs(request):
    folder=Path(request['fixed_input_directory']).resolve()
    if not request.get('fixed_files_sha256'):raise ValueError('WHOLE_PROJECT_INPUT_PINS_REQUIRED')
    for name,digest in request['fixed_files_sha256'].items():
        path=(folder/name).resolve()
        if not path.is_relative_to(folder)or not path.is_file()or sha(path)!=digest:raise ValueError('WHOLE_PROJECT_INPUT_CHANGED:'+name)
    for path,digest in request['root_requests_sha256'].items():
        if sha(path)!=digest:raise ValueError('DISTRICT_REQUEST_CHANGED')
        import eja_solver
        eja_solver.verify_pins(read(path))
    from generic_source_contract import validate_input_contract
    validate_input_contract(read(folder/'original-records.json'),read(folder/'buildings.json'),read(folder/'source-contract.json'))
    from generic_district_reuse import verify_receipt
    for receipt in request.get('reused_districts',[]):
        if receipt.get('status')=='DOWNSTREAM_PROPOSALS_REVALIDATED_CURRENT_ENGINE':
            from generic_upstream_downstream_proposals import verify_proposals
            verify_proposals(receipt)
        else:verify_receipt(receipt)
    from generic_upstream_contract import resolve_upstream_plan
    if resolve_upstream_plan(request['project'])['enabled']:read_upstream_request(request)


def source_context_for_replay(request,original,seed,profile):
    """Bind an explicit delivery scope to the full external frozen source."""
    from generic_source_context import source_upstream_policy,validate_source_context,source_context_metadata,context_sha256,PENDING
    policy=source_upstream_policy(request['project']['settings'].get('source_upstream_policy','STRICT_VERIFIED'))
    if profile.get('source_upstream_policy','STRICT_VERIFIED')!=policy:raise ValueError('SOURCE_UPSTREAM_CONTEXT_POLICY_CHANGED')
    folder=Path(request['fixed_input_directory']);path=folder/'source-upstream-context.json'
    has_upstream=any(row['properties'].get('TYPE_CABLE')=='TRANSPORT'for row in original['layers']['CABLE'])
    if not path.is_file():
        if policy==PENDING and has_upstream or seed.get('source_upstream_context'):
            raise ValueError('SOURCE_UPSTREAM_CONTEXT_REQUIRED')
        return None,None,None
    if path.name not in request['fixed_files_sha256']or sha(path)!=request['fixed_files_sha256'][path.name]:
        raise ValueError('SOURCE_UPSTREAM_CONTEXT_UNPINNED_OR_CHANGED')
    context=read(path);audit=validate_source_context(context,original,policy=policy);metadata=source_context_metadata(context)
    if context_sha256(seed.get('source_upstream_context'))!=context_sha256(metadata):raise ValueError('SOURCE_UPSTREAM_CONTEXT_SEED_CHANGED')
    if metadata['excluded_from_design_estimate']:
        for layer,codes in metadata['excluded_design_codes'].items():
            if set(codes)&{row['properties']['CODE']for row in seed['layers'][layer]}:
                raise ValueError('SOURCE_CONTEXT_ASSET_IN_VERIFIED_NETWORK:'+layer)
    audit.update(file=path.name,file_sha256=sha(path))
    return context,metadata,audit


def rebuild_owned_service_zones(package,project,fixed_directory,fixed_identity,*,solver,profile=None):
    """Rebuild only declared generated regions; source and physical assets stay fixed."""
    from generic_project_import import service_zone_policy
    zone_policy=service_zone_policy(project.get('settings',{}))
    changed_layers=['ZPM','ZNRO']if zone_policy=='CONTIGUOUS_CLOSED_REGION'else['ZPM']
    def non_zone_digest(value):
        protected=dict(layers={key:rows for key,rows in value.get('layers',{}).items()if key not in changed_layers},
            relationships=value.get('relationships'),associations=value.get('association_expectations'))
        if zone_policy=='CONTIGUOUS_CLOSED_REGION':protected['source_znro']=value.get('design_scope',{}).get('source_znro')
        return hashlib.sha256(json.dumps(protected,sort_keys=True,ensure_ascii=False,
            separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()
    convergence=None;previous=None
    if 'field_convergence'in package:
        if profile is None:raise ValueError('OWNED_ZONE_FIELD_PROFILE_REQUIRED')
        convergence=solver.module('design_field_convergence')
        convergence.validate_field_convergence(package)
        previous=package['field_convergence']['geometry_topology_quantity_digest']
    unchanged=non_zone_digest(package)
    surface=project['surfaces'];layers=surface['layers'];fixed_directory=Path(fixed_directory)
    source_refs=deepcopy(package.get('service_zone_design',{}).get('source_refs',[]))
    evidence=fixed_directory/'design-surfaces.json'
    if evidence.is_file():
        reference=dict(path=str(evidence),sha256=sha(evidence),hash_scope='FILE_BYTES')
        if reference not in source_refs:source_refs.append(reference)
    builder=(solver.module('contiguous_service_zones').build_contiguous_service_zones
        if zone_policy=='CONTIGUOUS_CLOSED_REGION'else solver.module('owned_asset_service_zones').build_owned_asset_service_zones)
    zone_inputs={}
    if zone_policy=='CONTIGUOUS_CLOSED_REGION':
        zone_inputs['source_zpm']=read(fixed_directory/'original-records.json')['layers']['ZPM']
    output,audit=builder(
        package,layers['buildings'],surface_crs=surface.get('crs',surface.get('analysis_crs',project['metric_crs'])),
        boundary_geometry=unary_union([shape(row['geometry'])for row in layers['design_scope']]),
        boundary_crs=surface.get('crs',surface.get('analysis_crs',project['metric_crs'])),source_refs=source_refs,
        input_buildings=read(fixed_directory/'buildings.json'),fixed_source_identity=fixed_identity,
        margin_m=1.,metric_crs=project['metric_crs'],**zone_inputs)
    if non_zone_digest(output)!=unchanged:raise ValueError('OWNED_ZONE_NON_ZONE_CONTRACT_CHANGED')
    if convergence is not None:
        # Validate the old seal first, prove every non-region business layer
        # and physical relationship unchanged, then issue full new evidence.
        output.pop('field_convergence',None);output.pop('quality',None)
        output=convergence.enrich_design_fields(output,profile)
        if non_zone_digest(output)!=unchanged:raise ValueError('OWNED_ZONE_NON_ZONE_CONTRACT_CHANGED')
        convergence.validate_field_convergence(output)
        output['service_zone_update_transaction']=dict(old_field_seal_validated=True,
            non_zone_geometry_attributes_relationships_unchanged=True,non_zone_contract_sha256=unchanged,
            previous_geometry_topology_quantity_digest=previous,
            current_geometry_topology_quantity_digest=output['field_convergence']['geometry_topology_quantity_digest'],
            complete_field_evidence_and_new_seal_validated=True,source_znro_unchanged=True,
            allowed_changed_layers=changed_layers,service_zone_policy=zone_policy)
    return output,audit


def replay(request,mode,choices,label):
    import eja_solver as solver
    root=Path(request['output_directory']);inp=Path(request['fixed_input_directory']);project=request['project']
    metric=project['metric_crs'];engine=dict(engine_root=request['runtime_root'],metric_crs=metric,price_catalog=project['price_catalog'])
    solver.engine(engine)
    original=read(inp/'original-records.json');seed=read(inp/'schema-bootstrap.json');profile=read(inp/'source-profile.json')
    source_context,context_metadata,context_audit=source_context_for_replay(request,original,seed,profile)
    profile.update(pm_distribution_outlet_limit=6,support_image_tolerance_m=1.)
    networks=[read(Path(choice['directory'])/'network.json')for choice in choices]
    network=dict(metric_crs=metric,mode=mode,candidate_id=label,districts=[d for net in networks for d in net['districts']])
    package,adapter=solver.module('goal_network_adapter').adapt_goal_network(seed,original,profile,network)
    # Global replay deduplicates physical construction within each pose, while
    # each optical cable keeps its own fibre capacity and price.
    raw=read(Path(read(request['root_requests'][0])['output_directory'])/'graph/raw-road-catalog.json')
    surface=project['surfaces'];record=solver.conservative_record(surface)
    raw=complete_geometry_raw(raw,record,metric_crs=metric)
    package,_,final=solver.module('goal_finalize').finalize_goal_candidate(package,original,profile,raw)
    if final['status']!='PASS':raise ValueError('GLOBAL_FINALIZATION_REJECTED:'+str(final))
    package,addresses=solver.module('building_address_derivation').derive_building_addresses(package,profile)
    reviewed=solver.module('reviewed_surface_routing')
    from manual_graph_constraints import install_manual_hooks
    install_manual_hooks(reviewed,record)
    policy=reviewed.admit_surfaces(record,tolerance_m=0);road=reviewed.road_policy(policy['roads'],verge_m=1.)
    allowed=policy['public_allowed'];trees=[];private_lines=[];pm_leads={};portal_proofs=[];courtyard_contracts=[];downstream_selected_gates=[]
    for child,choice in zip(request['root_requests'],choices):
        child_request=read(child);selected=read(Path(child_request['output_directory'])/'screens'/mode/'ledger.json')
        row=next(r for r in selected if r['candidate']==choice['candidate'])
        tree=solver.load_graph(row['tree']);trees.append(tree)
        _,_,child_buildings,_,child_policy,child_road=solver.context(child_request)
        solver.audit_tree(tree,child_buildings,child_policy,child_road)
        selected_ids=set(child_policy.get('_selected_project_portal_ids',[]))
        downstream_selected_gates.extend(g for g in child_policy.get('_project_portal_gates',[])if g['id']in selected_ids)
        if child_policy.get('_courtyard_entry_contract'):courtyard_contracts.append(child_policy['_courtyard_entry_contract'])
        cores=child_policy.get('_authorized_portal_cores')
        if cores is not None:allowed=allowed.union(cores)
        portal_proofs.append(dict(pm_code=child_request['root_code'],selected=child_policy.get('_selected_project_portal_ids',[])))
        pm_leads[child_request['root_code']]=[shape(d['geometry'])for _,_,d in tree.edges('root',data=True)]
        private_lines.extend(shape(d['geometry'])for _,_,d in tree.edges(data=True)if d.get('private_building'))
        allowed=allowed.union(unary_union([shape(d['geometry'])for _,_,d in tree.edges(data=True)
            if d.get('private_building')or d.get('source_id')=='FIXED_SOURCE_PM_ACCESS']))
    from generic_candidate_constraints import review_candidate_wells
    from generic_group_constraints import contract as group_contract
    search=project['settings'].get('search',{})
    package,well_review=review_candidate_wells(package,mode,raw,profile,record=record,public_allowed=allowed,
        road_validator=lambda line:solver.check_line(line,road),private_lines=private_lines,
        frozen_pm_leads=pm_leads,
        group_contracts=group_contract(surface['layers']['buildings'],project.get('groups',[])),
        seconds=float(search.get('budgets',{}).get('well_review_seconds',30.)),maxpairs=int(search.get('well_review_maxpairs',30)))
    package['goal_delivery']=dict(scope='PROJECT_PM_TO_IMB_FIXED_OR_PROPOSED_INDOOR',ground_tolerance_m=0,
        building_boundary_tolerance_m=0,road_boundary_band_m=1.,permissions_confirmed=False,ground_survey_confirmed=False)
    package['goal_candidate']=dict(mode_generated=mode,manual_exterior_route_seed=False,old_selected_routes_used=False,
        allocation_generated_from_imb_demand=True,source_pbo_locations_preserved=True,global_optimum_claimed=False)
    package,indoor=solver.module('fixed_indoor_survey').configure_fixed_indoor(package,read(inp/'indoor-planning-inputs.json'),profile,
        resource_policy=dict(fibres_per_unit=1,reserve_fraction=0,max_parallel_cables=1,use_downstream_ports=True),mode=mode)
    planning=read(inp/'indoor-planning-audit.json');indoor['input_planning']=planning
    package['goal_delivery']['indoor_source_and_proposal_counts']=dict(source_fixed=planning['source_fixed_segment_count'],
        proposed=planning['proposed_segment_count'],actual_height_inferred=False)
    from generic_upstream_contract import resolve_upstream_plan,estimate_scope
    upstream_plan=resolve_upstream_plan(project);upstream_planning=None
    if upstream_plan['enabled']:
        from generic_upstream_routing import generate_upstream_routes,audit_upstream_physical_package,load_upstream_context
        from generic_candidate_constraints import build_candidate_validator
        upstream_request=read_upstream_request(request)
        # The full probe retains the same frozen surface/manual/source pins;
        # selected downstream courtyard identities remain part of the union.
        public_graph,upstream_record,upstream_policy,upstream_road=load_upstream_context(upstream_request)
        family=generate_upstream_routes(package,project,upstream_request,public_graph=public_graph,record=upstream_record,policy=upstream_policy,road=upstream_road,
            courtyard_contracts=courtyard_contracts,mode=mode,pm_to_nro=upstream_plan['pm_nro_assignments'],
            seconds=float(search.get('budgets',{}).get('upstream_seconds',30.)),max_candidates=int(search.get('upstream_max_candidates',8)))
        def finalize_upstream(value):
            identity=solver.validate_final_fixed_positions(value,original,indoor)
            return rebuild_owned_service_zones(value,project,inp,identity,solver=solver,profile=profile)
        def selected_policy(value):
            return actual_upstream_portal_policy(value,upstream_policy,downstream_selected_gates,metric)
        def validate_upstream(value,candidate):
            selected=selected_policy(value)
            actual_validator=build_candidate_validator(package,record,public_allowed=selected['public_allowed'],
                road_validator=lambda line:solver.check_line(line,road),private_lines=private_lines,
                frozen_pm_leads=pm_leads,group_contracts=group_contract(surface['layers']['buildings'],project.get('groups',[])))
            actual_validator(value)
            geometry=audit_upstream_physical_package(value,project,upstream_request,record=record,policy=selected,road=upstream_road,
                courtyard_contracts=courtyard_contracts,pm_to_nro=upstream_plan['pm_nro_assignments'])
            value,new_wells=review_candidate_wells(value,mode,raw,profile,record=record,
                public_allowed=selected['public_allowed'],road_validator=lambda line:solver.check_line(line,road),
                private_lines=private_lines,frozen_pm_leads=pm_leads,
                group_contracts=group_contract(surface['layers']['buildings'],project.get('groups',[])),
                seconds=float(search.get('budgets',{}).get('well_review_seconds',30.)),maxpairs=int(search.get('well_review_maxpairs',30)))
            selected=selected_policy(value)
            build_candidate_validator(package,record,public_allowed=selected['public_allowed'],
                road_validator=lambda line:solver.check_line(line,road),private_lines=private_lines,
                frozen_pm_leads=pm_leads,group_contracts=group_contract(surface['layers']['buildings'],project.get('groups',[])))(value)
            geometry['after_well_review']=audit_upstream_physical_package(value,project,upstream_request,record=record,policy=selected,road=upstream_road,
                courtyard_contracts=courtyard_contracts,pm_to_nro=upstream_plan['pm_nro_assignments'])
            geometry['well_review']=new_wells
            return value,geometry
        package,upstream_planning=select_formal_upstream(package,family,project['price_catalog'],profile=profile,solver=solver,mode=mode,
            finalize_package=finalize_upstream,candidate_validator=validate_upstream,
            building_roofs=raw['access_evidence']['__surface__']['roofs'])
        well_review=deepcopy(package['goal_well_review'])
        allowed=selected_policy(package)['public_allowed'].union(unary_union(private_lines)).union(unary_union([line for lines in pm_leads.values()for line in lines]))
        package['goal_delivery']['scope']='NEW_NRO_TO_PM_AND_PM_DOWNSTREAM_PLANNED'
    fixed=solver.validate_final_fixed_positions(package,original,indoor)
    package,owned_zone_audit=rebuild_owned_service_zones(package,project,inp,fixed,solver=solver,profile=profile)
    if context_metadata is not None:
        from generic_source_context import context_sha256
        if context_sha256(package.get('source_upstream_context'))!=context_sha256(context_metadata):
            raise ValueError('SOURCE_UPSTREAM_CONTEXT_DELIVERY_CHANGED')
        if context_metadata['excluded_from_design_estimate']:
            for layer,codes in context_metadata['excluded_design_codes'].items():
                if set(codes)&{row['properties']['CODE']for row in package['layers'][layer]}:
                    raise ValueError('SOURCE_CONTEXT_ASSET_IN_VERIFIED_NETWORK:'+layer)
    # Total household counts cannot detect a PM swap. Check every frozen
    # source PBO after identifier normalization against explicit ownership.
    expected_models=read(inp/'buildings.json')
    boxes={r['properties']['CODE']:r['properties']for r in package['layers']['BOITE']}
    ownership=[]
    for building,model in expected_models.items():
        for source_pbo in model['source_pbo_codes']:
            delivered=fixed['pbo_source_to_delivery'][source_pbo]
            if boxes[delivered].get('REF_PM')!=model['pm_code']:
                raise ValueError('GLOBAL_EXPLICIT_PM_OWNERSHIP_CHANGED:'+building+':'+source_pbo)
            ownership.append(dict(source_imb=building,source_pbo=source_pbo,delivery_pbo=delivered,pm_code=model['pm_code']))
    package['publication_status']='PROVISIONAL'
    contract=solver.validate_export_contract(package)
    # District replays proved all private entries. Recheck final public geometry
    # against their exact permitted paths after global noding/finalization.
    project_coords=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    failed=[];exterior=[]
    source_transport={r['properties']['CODE']for r in original['layers']['CABLE']if r['properties'].get('TYPE_CABLE')=='TRANSPORT'}
    transport_infra={c for key in source_transport for c in seed['association_expectations']['cable_paths'].get(key,[])}
    for row in package['layers']['INFRASTRUCTURE']:
        p=row['properties']
        if p['TYPE']!='SOUTERRAIN' or p['CODE']in transport_infra:continue
        line=transform(project_coords,shape(row['geometry']));exterior.append(line)
        if not allowed.buffer(solver.NUMERIC_EPSILON_M).covers(line)or not solver.check_line(line,road):failed.append(p['CODE'])
    if failed:raise ValueError('GLOBAL_REPLAY_OUTSIDE_ADMITTED_GEOMETRY:'+','.join(failed))
    if project.get('groups'):
        from generic_group_constraints import audit as group_audit,contract as group_contract
        group_proof=group_audit(exterior,group_contract(surface['layers']['buildings'],project['groups']))
        if group_proof['status']!='PASS':raise ValueError('GLOBAL_GROUP_ENTRY_LIMIT:'+str(group_proof))
    from manual_graph_constraints import require_manual_package
    selected_edges=[edge for tree in trees for edge in tree.edges(data=True)]
    if upstream_planning is not None:
        # Final physical edge geometry, not an old district tree, proves which
        # exact portal cores the joined network really selected after noding.
        selected_edges.extend(dict(geometry=transform(project_coords,shape(row['geometry'])).__geo_interface__)
            for row in package['layers']['INFRASTRUCTURE']if row['properties']['TYPE']=='SOUTERRAIN')
    manual=require_manual_package(package,record,selected_edges=selected_edges)
    package['publication_status']='PROVISIONAL'
    quote=solver.catalogue_quote(solver.module('full_service_candidates').verify_and_quote(package))
    if quote['status']!='PASS':raise ValueError('GLOBAL_QUOTE_NOT_PASS')
    expected=(len(original['layers']['IMB']),sum(r['properties'].get('TYPE')=='PBO'for r in original['layers']['BOITE']),sum(r['properties']['NB_LOC_TOT']for r in original['layers']['IMB']))
    if (quote['buildings'],quote['pbo_count'],quote['households'])!=expected:raise ValueError('GLOBAL_COMPLETE_DEMAND_CHANGED')
    catalogue=project['price_catalog'];account=dict(cost_components=quote['cost_components'],total_cost=sum(quote['cost_components'].values()),
        # Retained compatibility key; explicit currency is authoritative.
        total_mad=sum(quote['cost_components'].values()),currency=catalogue['currency'],
        cost_components_mad=quote['cost_components'],contingency_fraction=0,vat_added=False,unknown_vertical_length_included=False,
        cable_field_m=sum(r['properties']['LONGUEUR']for r in package['layers']['CABLE']),
        infra_field_m=sum(r['properties']['LONGUEUR']for r in package['layers']['INFRASTRUCTURE']),civil_unique_m=quote['civil_unique_m'],
        length_objective_m=quote['length_objective_m'],length_objective_basis='SUM_EACH_CABLE_GEOMETRY_PLUS_UNION_ALL_INFRA_GEOMETRY')
    account['joint_field_m']=account['cable_field_m']+account['infra_field_m']
    account['estimate_scope']=estimate_scope(project,context_metadata)
    if upstream_planning is not None:
        from generic_source_context import context_sha256
        account['planned_upstream_contract_sha256']=context_sha256(package['planned_upstream_contract'])
        account['upstream_planning']=deepcopy(upstream_planning)
        account['old_downstream_total_cost']=upstream_planning['old_downstream_total_cost']
        account['unknown_nro_items']=deepcopy(upstream_planning['unknown_nro_items'])
    if context_metadata is not None:
        account['source_upstream_context']=deepcopy(context_metadata)
        account['source_reference_quantities']=deepcopy(source_context['source_quantities'])
        account['source_reference_accounting']=deepcopy(source_context['source_reference_accounting'])
    proof=dict(status='PASS',metric_crs=metric,qgis_export_contract=contract,fixed_source_identity=fixed,
        complete_demand=expected,pm_count=len(network['districts']),district_winners=choices,
        price_free_selection=mode=='LENGTH',all_districts_replayed_together=True,global_optimum_claimed=False,
        geometry_rechecked=True,manual_graph_constraints=manual,actual_height_inferred=False,official_acceptance=False,
        known_upstream_transport_preserved=sorted(source_transport&{r['properties']['CODE']for r in package['layers']['CABLE']}),
        explicit_pm_ownership=ownership,
        exact_shared_boundary_entries=portal_proofs,
        missing_upstream_not_invented=True,source_original_counts={key:len(rows)for key,rows in original['layers'].items()})
    proof['verification_scope']=account['estimate_scope']
    proof['complete_geometry_roofs']=deepcopy(raw['complete_geometry_roofs'])
    proof['delivery_scope']=account['estimate_scope']
    proof['service_zones']=owned_zone_audit
    proof['contiguous_service_zones'if project.get('settings',{}).get('service_zone_policy')=='CONTIGUOUS_CLOSED_REGION'
          else'owned_asset_service_zones']=owned_zone_audit
    if upstream_planning is not None:
        proof['planned_upstream_contract_sha256']=account['planned_upstream_contract_sha256']
        proof['upstream_planning']=deepcopy(upstream_planning)
    proof['service_zone_update_transaction']=package.get('service_zone_update_transaction')
    if context_metadata is not None:
        proof['source_upstream_context']=dict(deepcopy(context_metadata),file=context_audit['file'],file_sha256=context_audit['file_sha256'])
        proof['source_upstream_context_validation']=context_audit
        proof['original_upstream_retained_as_context']=sorted(r['properties']['CODE']for r in source_context['layers']['CABLE'])
    receipts=request.get('reused_districts',[])
    proof['controlled_downstream_reuse']=dict(used=bool(receipts),receipts_rechecked=True,
        source_districts=[{key:receipt.get(key)for key in ('root_code','request_path','old_upstream_policy','new_upstream_policy','constraint_runtime_sha256')}for receipt in receipts],
        reused_downstream_only=True,old_pass_is_not_global_pass=True,full_project_candidate_actually_replayed=True)
    destination=root/'whole-project-replays'/mode/label
    write(destination/'well-review.json',well_review)
    proof['well_review']=dict(review_complete=well_review['review_complete'],pending_pair_count=well_review['pending_pair_count'],
        initial_pair_count=well_review['initial_pair_count'],accepted_count=well_review['accepted_count'],review_file='well-review.json',
        review_sha256=sha(destination/'well-review.json'))
    for name,value in [('network',network),('design-records',package),('verification',quote),('accounting',account),('solver-proof',proof),
        ('adapter-audit',adapter),('finalization-audit',final),('indoor-audit',indoor),('address-audit',addresses)]:write(destination/(name+'.json'),value)
    return dict(status='PASS',candidate=label,mode=mode,directory=str(destination),accounting=account)


def run_mode(request,mode):
    import eja_solver as solver
    root=Path(request['output_directory'])
    if mode not in ('COST','LENGTH'):raise ValueError('WHOLE_REPLAY_MODE')
    families=[]
    for child in request['root_requests']:
        directory=Path(read(child)['output_directory']);rows=read(directory/'replays'/mode/'ledger.json')
        accepted=sorted([r for r in rows if r['status']=='PASS'],key=lambda r:solver.selection_key(r,mode))
        if not accepted:raise ValueError('NO_COMPLETE_DISTRICT_REPLAY')
        families.append(accepted)
    # Baseline independent winners plus one-coordinate alternatives. This
    # keeps search bounded and can uncover cross-PM shared civil savings.
    base=[rows[0]for rows in families];proposals=[base]
    for index,rows in enumerate(families):
        for alternative in rows[1:3]:
            choice=base[:];choice[index]=alternative;proposals.append(choice)
    from generic_upstream_contract import resolve_upstream_plan
    if resolve_upstream_plan(request['project'])['enabled']:
        # Extra complete combinations are bounded and declared, with all
        # accepted upstreams re-quoted together with this downstream set.
        maximum=max(1,min(12,int(request['project']['settings'].get('search',{}).get('upstream_whole_combination_limit',12))))
        known={tuple(row['candidate']for row in choice)for choice in proposals}
        for combination in product(*(rows[:3]for rows in families)):
            identity=tuple(row['candidate']for row in combination)
            if identity not in known:proposals.append(list(combination));known.add(identity)
            if len(proposals)>=maximum:break
        proposals=proposals[:maximum]
    ledger=[]
    for index,choice in enumerate(proposals):
        label='combination-'+str(index)
        try:row=replay(request,mode,choice,label)
        except Exception as error:row=dict(status='REJECTED',candidate=label,error=str(error))
        ledger.append(row);write(root/'whole-project-replays'/mode/'ledger.json',ledger)
    accepted=[r for r in ledger if r['status']=='PASS']
    if not accepted:raise ValueError('NO_ACCEPTED_WHOLE_PROJECT_REPLAY:'+str(ledger))
    winner=min(accepted,key=lambda r:solver.selection_key(r,mode));source=Path(winner['directory']);dest=root/'delivery'/mode
    dest.mkdir(parents=True,exist_ok=True)
    for file in source.glob('*.json'):write(dest/file.name,read(file))
    write(dest/'selection.json',dict(winner=winner,full_replays=len(ledger),feasible=len(accepted),global_optimum_claimed=False,
        selection_basis='COMPLETE_COST'if mode=='COST'else 'PRICE_FREE_CABLE_PLUS_UNION_INFRA_LENGTH'))
    return winner


def run(request):
    from generic_replay_parallel import run_modes
    verify_inputs(request)
    workers=request.get('project',{}).get('settings',{}).get('search',{}).get('whole_replay_workers',2)
    results=run_modes(request,run_mode,workers=workers)
    verify_inputs(request)
    return results


if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf8')
    request=read(sys.argv[1]);sys.path.insert(0,request['runtime_root'])
    print(json.dumps(run(request),ensure_ascii=False),flush=True)
