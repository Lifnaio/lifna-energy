"""Versioned supplier-term baselines, not account-specific EV billing allocation.

REST interval prices remain authoritative. These rules only resolve separate
day/night resources for recognised tariff families and verified terms periods.
Do not extrapolate current terms backwards across their publication boundary.
"""
import re

SOURCE = 'https://octopus.energy/policies/smart-tariffs-terms-and-condition/'


def supplier_schedule(tariff, local_date):
    product = tariff[5:-2] if re.fullmatch(r'E-1R-.+-[A-P]', tariff) else ''
    if re.match(r'^(IOG-|INTELLI-(?!FLUX))', product):
        since, low, high, version = '2026-02-16', '23:30', '05:30', '2.6'
    elif product.startswith('GO-'):
        since, low, high, version = '2025-04-10', '00:30', '05:30', '1.6'
    else:
        return None
    if local_date < since:
        return None
    return {'start': low, 'end': high, 'timezone': 'Europe/London',
            'effective_from': since, 'source': SOURCE, 'version': version,
            'basis': 'published_terms_baseline', 'verified_on': '2026-10-15'}
