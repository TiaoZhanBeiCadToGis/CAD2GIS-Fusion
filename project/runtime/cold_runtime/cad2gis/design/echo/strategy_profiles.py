"""Register three preference profiles over an identical engineering catalog."""

from .network import NetworkReview
from .projection import EchoResearchPolicy
from .strategy_models import StrategyFamily, StrategyProfile, StrategyRules

LABELS = {'ECONOMY':'少建设', 'CONSTRUCTION':'少分支设备／优先已确认资源', 'EXPANSION':'模型容量扩展'}


def _capacity_prices(specifications, power, *, indoor=False):
    usable = lambda s:s.capacity-s.reserve if indoor else s.capacity
    reference = min(usable(s) for s in specifications)
    for specification in specifications:
        specification.cost = float(specification.cost) * (reference / usable(specification)) ** power


def make_strategy_family(policy, network, rules):
    policy = EchoResearchPolicy.model_validate(policy.to_record())
    network = NetworkReview.model_validate(network.to_record())
    rules = StrategyRules.model_validate(rules.to_record())
    if network.policy_ref != policy.policy_ref or not network.physical_access or not network.physical_access.indoor:
        raise ValueError('ECHO_STRATEGY_LOCAL_INDOOR_BASE_REQUIRED')
    profiles = {}
    for key, label in LABELS.items():
        p = policy.model_copy(deep=True); n = network.model_copy(deep=True)
        p.policy_ref += ':strategy:' + key.lower(); n.policy_ref = p.policy_ref
        p.provenance_ref = rules.provenance_ref + ':' + key
        p.cost_unit = 'STRATEGY_PREFERENCE_SCORE'
        physical = n.physical_access
        if key == 'CONSTRUCTION':
            for s in physical.branch_specifications:
                s.cost *= rules.branch_weight
            for line in n.lines:
                if line.mode == 'REUSE' and line.reuse_cost_per_m is not None:
                    line.reuse_cost_per_m *= rules.reuse_factor
        elif key == 'EXPANSION':
            _capacity_prices(p.corridor_specs, rules.capacity_power)
            _capacity_prices(physical.branch_specifications, rules.capacity_power)
            _capacity_prices(physical.indoor.specifications, rules.capacity_power, indoor=True)
        profiles[key] = StrategyProfile(key=key, label=label, policy=p, network=n)
    # Revalidate weighted costs against existing finite model bounds.
    return StrategyFamily.model_validate({'base_policy':policy.to_record(), 'base_network':network.to_record(),
        'rules':rules.to_record(), 'profiles':{k:v.to_record() for k,v in profiles.items()}})
