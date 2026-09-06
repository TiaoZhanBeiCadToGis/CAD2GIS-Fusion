"""Explicit, offline-by-default address/postcode lookup and GPKG copy utility."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cad2gis.address_batch import enrich_gpkg
from cad2gis.reverse_geocoding import ReverseGeocoder, evaluate_samples


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--point', nargs=2, type=float, metavar=('LAT', 'LON'))
    group.add_argument('--input', type=Path, help='GPKG: dry-run unless --write')
    group.add_argument('--samples', type=Path, help='JSON labelled benchmark samples')
    parser.add_argument('--network', action='store_true')
    parser.add_argument('--country', help='Expected ISO two-letter country')
    parser.add_argument('--nominatim-url', default='', help='Explicit private/commercial or public reverse endpoint')
    parser.add_argument('--accept-public-nominatim-policy', action='store_true')
    parser.add_argument('--user-agent', default='')
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--limit', type=int, default=100)
    args = parser.parse_args(argv)
    if args.write and not args.input:
        parser.error('--write is only allowed for --input GPKG')
    client = ReverseGeocoder(network_enabled=args.network, nominatim_url=args.nominatim_url,
        accept_public_policy=args.accept_public_nominatim_policy, user_agent=args.user_agent,
        cache_path=args.cache, interval=15 if args.input or args.samples else 1.1)
    if args.point:
        result = client.lookup(*args.point, expected_country=args.country).to_dict()
    elif args.samples:
        result = evaluate_samples(client, json.loads(args.samples.read_text(encoding='utf-8')))
    else:
        result = enrich_gpkg(args.input, client, output=args.output, write=args.write, country=args.country, limit=args.limit)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
