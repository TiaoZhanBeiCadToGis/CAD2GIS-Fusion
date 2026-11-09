"""Explicit new upstream intent, independent of how old source lines are retained."""

PLANNED_SCOPE='NEW_NRO_PM_PLUS_PM_DOWNSTREAM_RESEARCH'


def resolve_upstream_plan(project):
    settings=project.get('settings',{})
    enabled=settings.get('plan_nro_upstream',False)
    if type(enabled)is not bool:raise ValueError('UPSTREAM_PLAN_MUST_BE_BOOLEAN')
    if not enabled:return dict(enabled=False,pm_nro_assignments={})
    layers=project['original']['layers']
    sites={r.get('properties',r)['CODE']:r.get('properties',r)for r in layers['SITE']}
    nros={code for code,p in sites.items()if p.get('TYPE')=='NRO'}
    roots=set(project['root_assignments'].values())
    if not nros:raise ValueError('UPSTREAM_FIXED_NRO_REQUIRED')
    if not roots or any(sites.get(code,{}).get('TYPE')not in {'PM','SRO','FDT'}for code in roots):
        raise ValueError('UPSTREAM_ACTIVE_PM_REQUIRED')
    declared=settings.get('pm_nro_assignments')
    if declared is None:
        if len(nros)!=1:raise ValueError('UPSTREAM_EXPLICIT_PM_NRO_ASSIGNMENTS_REQUIRED')
        mapping={pm:next(iter(nros))for pm in sorted(roots)};basis='SINGLE_FIXED_NRO'
    else:
        if not isinstance(declared,dict)or set(declared)!=roots or any(nro not in nros for nro in declared.values()):
            raise ValueError('UPSTREAM_PM_NRO_ASSIGNMENTS_INVALID_OR_INCOMPLETE')
        mapping=dict(sorted(declared.items()));basis='EXPLICIT_PM_NRO_ASSIGNMENTS'
    source_transport=any(r.get('properties',r).get('TYPE_CABLE')=='TRANSPORT'for r in layers.get('CABLE',[]))
    if source_transport and settings.get('source_upstream_policy','STRICT_VERIFIED')!='PRESERVE_PENDING_CONTEXT':
        raise ValueError('UPSTREAM_NEW_DESIGN_REQUIRES_SOURCE_TRANSPORT_AS_CONTEXT')
    return dict(enabled=True,pm_nro_assignments=mapping,mapping_basis=basis,
        optical_model='DIRECT_NRO_TO_EACH_PM_PARALLEL_BUNDLES',
        fibre_demand_basis='SUM_PLANNED_DOWNSTREAM_PBO_PORTS_NO_UNCONFIRMED_SPLITTER_RATIO',
        existing_source_transport_reused=False,actual_nro_available_capacity_confirmed=False,
        unknown_nro_equipment_cost_included=False)


def estimate_scope(project,context_metadata=None):
    if resolve_upstream_plan(project)['enabled']:return PLANNED_SCOPE
    return context_metadata['design_scope']if context_metadata else'FULL_NETWORK_STRICT'
