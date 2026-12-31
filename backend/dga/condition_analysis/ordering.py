"""Partial order of sampling evidence. Sorting for display does not resolve ties."""
from dga.shared.business_time import bounds


def span(point):
    if isinstance(point, dict):
        return bounds(point['sampled_at'], (point.get('sampling_time') or {}).get('source_timezone'))
    return bounds(point.sampled_at, (point.sampling_time or {}).get('source_timezone'))


def latest(points):
    if not points:
        return []
    cutoff = max(span(p)[0] for p in points)
    return [p for p in points if span(p)[1] >= cutoff]


def unique_latest(points):
    candidates = latest(points)
    return candidates[0] if len(candidates)==1 else None
