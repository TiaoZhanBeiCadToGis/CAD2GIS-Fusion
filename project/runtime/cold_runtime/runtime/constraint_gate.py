"""Final evidence is bound to the current design and the complete contract."""
import hashlib
import json

DESIGN_KEYS=('layers','schema','relationships','association_expectations','physical_design',
    'full_service_contract','fixed_indoor_contract','service_zone_design','cost_policy',
    'goal_candidate','goal_delivery','group_entry_design','service_roles')

def design_digest(package):
    value={k:package[k] for k in DESIGN_KEYS if k in package}
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()

def proof_matches(proof, package, contract_digest):
    return (proof.get('current_design_sha256')==design_digest(package)
        and proof.get('constraint_contract_sha256')==contract_digest)

def bind_proof(proof, package, contract_digest):
    return dict(proof,current_design_sha256=design_digest(package),constraint_contract_sha256=contract_digest)

def can_select(categories):
    return set(categories)=={str(i) for i in range(1,10)} and all(v in {'PASS','PASS_WITH_DISCLOSED_GAPS'} for v in categories.values())

def select_length(rows):
    return min((r for r in rows if r['mode']=='LENGTH'),key=lambda r:(r['length_objective_m'],r.get('cable_field_m',0),r['variant'],r['candidate']))
