"""Opt-in reverse geocoding. Provider access never runs in the CAD pipeline.

Google results are transient and cannot be exported by this adapter. The OSM
public endpoint requires informed policy acceptance, identification and cache.
Confidence is a conservative heuristic, not a calibrated accuracy probability.
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen


@dataclass
class LookupResult:
    latitude: float
    longitude: float
    status: str
    provider: str = ''
    postcode: str | None = None
    country_code: str | None = None
    address: str | None = None
    city: str | None = None
    locality: str | None = None
    confidence: float = 0.0
    confidence_basis: str = 'Unverified nearest-address lookup, not field survey'
    source_ref: str = ''
    attribution: str = ''
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    export_allowed: bool = False
    attempts: list[dict] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def _http_json(url, headers, timeout):
    with urlopen(Request(url, headers=headers), timeout=timeout) as response:
        return json.load(response)


class ReverseGeocoder:
    def __init__(self, *, network_enabled=False, google_key=None, nominatim_url='',
                 accept_public_policy=False, user_agent='', cache_path=None,
                 transport=None, sleep=time.sleep, interval=1.1, timeout=15):
        self.network_enabled = network_enabled
        self.google_key = google_key if google_key is not None else os.environ.get('GOOGLE_MAPS_API_KEY', '')
        self.nominatim_url = nominatim_url
        self.public = (urlparse(nominatim_url).hostname or '').lower() == 'nominatim.openstreetmap.org'
        self.accept_public_policy = accept_public_policy
        self.user_agent = user_agent
        self.cache_path = Path(cache_path) if cache_path else None
        self.transport = transport or _http_json
        self.sleep = sleep
        self.interval = max(float(interval), 1.1 if self.public else 0)
        self.timeout = timeout
        self.last_request = None
        self.cache = {}
        if self.cache_path and self.cache_path.exists():
            self.cache = json.loads(self.cache_path.read_text(encoding='utf-8'))
            if not isinstance(self.cache, dict):
                raise ValueError('Invalid geocoder cache format')

    def _request(self, url, headers):
        if self.last_request is not None:
            self.sleep(max(0, self.interval - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        return self.transport(url, headers, self.timeout)

    def _google(self, lat, lon):
        result = LookupResult(lat, lon, 'ERROR', provider='GOOGLE', attribution='Google Maps')
        params = urlencode({'latlng': f'{lat},{lon}', 'key': self.google_key})
        payload = self._request('https://maps.googleapis.com/maps/api/geocode/json?' + params, {})
        if payload.get('status') == 'ZERO_RESULTS':
            result.status = 'NO_RESULT'
            return result
        if payload.get('status') != 'OK':
            return result  # Never echo error_message or request URL containing key.
        rows = payload.get('results') or []
        if not rows:
            result.status = 'NO_RESULT'
            return result
        parsed = []
        for row in rows:
            parts = {kind: part for part in row.get('address_components', []) for kind in part.get('types', [])}
            parsed.append((row, parts))
        postcodes = {p['postal_code'].get('long_name') for _, p in parsed if p.get('postal_code')}
        row, parts = next(((r, p) for r, p in parsed if p.get('postal_code')), parsed[0])
        result.postcode = (parts.get('postal_code') or {}).get('long_name')
        result.country_code = (parts.get('country') or {}).get('short_name')
        result.city = (parts.get('locality') or {}).get('long_name')
        result.locality = (parts.get('sublocality') or {}).get('long_name')
        result.address = row.get('formatted_address')
        result.source_ref = 'place_id:' + str(row.get('place_id', ''))
        result.status = 'OK' if result.postcode else 'NO_POSTCODE'
        if len(postcodes) > 1:
            result.status = 'REVIEW_REQUIRED'
        result.confidence = .65
        return result

    def _osm(self, lat, lon):
        result = LookupResult(lat, lon, 'ERROR', provider='OSM', export_allowed=True,
                              attribution='© OpenStreetMap contributors, ODbL')
        if self.public and not (self.accept_public_policy and self.user_agent and self.cache_path):
            result.status = 'POLICY_REQUIRED'
            return result
        url = urlparse(self.nominatim_url)
        if url.scheme not in {'http', 'https'} or not url.hostname or url.username or url.password or url.query:
            result.status = 'INVALID_PROVIDER_CONFIG'
            return result
        key = f'{self.nominatim_url}|{lat!r},{lon!r}'
        cached = self.cache.get(key)
        if cached and time.time() - cached.get('time', 0) < 86400 * 30:
            payload = cached['payload']
            result.retrieved_at = datetime.fromtimestamp(cached['time'], timezone.utc).isoformat()
        else:
            params = urlencode({'lat': lat, 'lon': lon, 'format': 'jsonv2', 'addressdetails': 1, 'layer': 'address'})
            payload = self._request(self.nominatim_url + '?' + params,
                                    {'User-Agent': self.user_agent or 'CAD2GIS-explicit-private-endpoint'})
            if not isinstance(payload, dict):
                return result
            if payload.get('address') or payload.get('error') == 'Unable to geocode':
                self.cache[key] = {'time': time.time(), 'payload': payload}
                if self.cache_path:
                    self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                    # This cache contains only the permitted OSM provider data.
                    temporary = self.cache_path.with_suffix(self.cache_path.suffix + '.tmp')
                    temporary.write_text(json.dumps(self.cache, ensure_ascii=False), encoding='utf-8')
                    temporary.replace(self.cache_path)
        if payload.get('error'):
            result.status = 'NO_RESULT' if payload['error'] == 'Unable to geocode' else 'ERROR'
            return result
        address = payload.get('address') or {}
        result.postcode = address.get('postcode') or None
        result.country_code = str(address.get('country_code') or '').upper() or None
        result.city = address.get('city') or address.get('town')
        result.locality = address.get('village') or address.get('hamlet') or address.get('suburb')
        result.address = payload.get('display_name')
        result.source_ref = f"osm:{payload.get('osm_type', '')}:{payload.get('osm_id', '')}"
        result.confidence = .6
        result.status = 'OK' if result.postcode else 'NO_POSTCODE'
        return result

    def lookup(self, latitude, longitude, *, expected_country=None, for_export=False):
        try:
            lat, lon = float(latitude), float(longitude)
        except (ValueError, TypeError):
            return LookupResult(0, 0, 'INVALID_COORDINATES')
        if not math.isfinite(lat) or not math.isfinite(lon) or abs(lat) > 90 or abs(lon) > 180:
            return LookupResult(lat, lon, 'INVALID_COORDINATES')
        if not self.network_enabled:
            return LookupResult(lat, lon, 'DISABLED')
        providers = []
        if self.google_key and not for_export:
            providers.append(('GOOGLE', self._google))
        if self.nominatim_url:
            providers.append(('OSM', self._osm))
        result = LookupResult(lat, lon, 'NO_PROVIDER')
        attempts = []
        for name, provider in providers:
            try:
                candidate = provider(lat, lon)
            except Exception as exc:
                # Exception strings can contain a full request URL/API key.
                candidate = LookupResult(lat, lon, 'ERROR', provider=name,
                                         confidence_basis='Request failed: ' + type(exc).__name__)
            if candidate.status in {'OK', 'NO_POSTCODE'}:
                if not candidate.country_code or (expected_country and candidate.country_code.upper() != expected_country.upper()):
                    candidate.status = 'REVIEW_REQUIRED'
            attempts.append({'provider': name, 'status': candidate.status})
            result = candidate
            if candidate.status in {'OK', 'REVIEW_REQUIRED'}:
                break
        result.attempts = attempts
        return result


def evaluate_samples(client, samples):
    """Evaluate only caller-supplied labelled samples; never manufacture truth."""
    rows = []
    for sample in samples:
        if not sample.get('expected_postcode') or not sample.get('country_code'):
            raise ValueError('Each benchmark needs known postcode and country_code')
        result = client.lookup(sample['latitude'], sample['longitude'], expected_country=sample['country_code'], for_export=True)
        rows.append({'status': result.status, 'provider': result.provider,
                     'match': result.status == 'OK' and result.postcode == str(sample['expected_postcode'])})
    return {'sample_count': len(rows), 'postal_matches': sum(r['match'] for r in rows),
            'resolved_count': sum(r['status'] == 'OK' for r in rows), 'results': rows}
