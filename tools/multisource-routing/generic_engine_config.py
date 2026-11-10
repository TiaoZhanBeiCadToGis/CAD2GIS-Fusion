"""Explicit per-worker engineering catalogue; no global machine settings."""
from copy import deepcopy
import importlib
import json
from pathlib import Path


def configure_catalogue(catalogue):
    if isinstance(catalogue,str):catalogue=json.loads(Path(catalogue).read_text('utf8'))
    if not isinstance(catalogue,dict):raise ValueError('ENGINE_CATALOGUE_REQUIRED')
    def module(name):return importlib.import_module('cad2gis.design.'+name)
    prices={int(k):float(v)for k,v in catalogue['cable'].items()}
    pbo={int(k):float(v)for k,v in catalogue['pbo'].items()}
    full=module('full_service_candidates');full.CABLE_PRICES.clear();full.CABLE_PRICES.update(prices)
    full.PBO_PRICES.clear();full.PBO_PRICES.update(pbo)
    full.PM_SPECS[:]=[tuple(row)for row in catalogue['pm']]
    optical=module('joint_distribution_tree');optical.FO_PRICES.clear();optical.FO_PRICES.update(prices)
    supports=module('construction_support_choices');supports.PRICES.update(catalogue['ptech'])
    return dict(currency=catalogue['currency'],cost_policy=dict(infrastructure_unit_prices_mad=deepcopy(catalogue['infrastructure']),
        technical_point_unit_prices_mad=deepcopy(catalogue['ptech']),bpe_per_144=catalogue.get('bpe_per_144',650.),
        currency=catalogue['currency'],catalogue_basis=catalogue.get('basis','USER_DECLARED')))
