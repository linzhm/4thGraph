"""Explicit byte-role attribution and same-fixture comparisons."""
from hashlib import sha256


def ranges(raw, declared):
    """Validate nonoverlapping explicitly named half-open child ranges.

    No inferred cross-layout correspondence or parent/child summation is made.
    """
    declarations = {}
    for name, start, stop in declared:
        if not isinstance(name, str) or not name or name in declarations:
            raise ValueError('duplicate or invalid component name')
        if type(start) is not int or type(stop) is not int or not 0 <= start < stop <= len(raw):
            raise ValueError('invalid component range')
        declarations[name] = start, stop
    end, components, gaps = 0, {}, []
    for name, (start, stop) in sorted(declarations.items(), key=lambda item: item[1]):
        if start < end:
            raise ValueError('overlapping component ranges')
        if start > end:
            gaps.append({'start': end, 'end': start, 'bytes': start-end})
        part = raw[start:stop]
        components[name] = {'start': start, 'end': stop, 'bytes': len(part), 'sha256': sha256(part).hexdigest()}
        end = stop
    if end < len(raw):
        gaps.append({'start': end, 'end': len(raw), 'bytes': len(raw)-end})
    return {'bytes': len(raw), 'sha256': sha256(raw).hexdigest(), 'components': components,
            'unmapped': gaps, 'accounting': 'components are child ranges; do not add to parent'}


def compare(current, baseline):
    """Compare only explicit shared names; never infer a mapping from offsets."""
    if baseline is None:
        return {'status': 'baseline_unavailable', 'components': {}, 'totals': {}}
    if current['fixture'] != baseline['fixture'] or current['case_id'] != baseline['case_id']:
        raise ValueError('fixture case differs from baseline')
    now, old = current['lock']['components'], baseline['lock']['components']
    components = {}
    for name in sorted(now.keys() | old.keys()):
        a, b = now.get(name), old.get(name)
        components[name] = {'status': 'matched' if a and b else 'unmapped',
                            'bytes_delta': a['bytes']-b['bytes'] if a and b else None}
    totals = {name: (current['ledger'][name]-baseline['ledger'][name]
                     if name in current['ledger'] and name in baseline['ledger'] else None)
              for name in sorted(current['ledger'].keys() | baseline['ledger'].keys())}
    return {'status': 'matched', 'components': components, 'totals': totals}
