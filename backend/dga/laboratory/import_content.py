from decimal import Decimal
from .imports import digest


def temporal_key(value):
    if value['precision']=='DATE':
        return dict(day=value['business_date'], zone=value['source_timezone'])
    return value['utc_instant']


def canonical_content(purpose, row, tests):
    """Compare interpreted business values; retain source lexemes separately."""
    p = row['parsed_values']
    sample = dict(source_lab_id=row['source_lab_id'], external_sample_id=row['external_sample_id'],
        asset_id=(p.get('asset') or {}).get('id'), sampling_context=p.get('sampling_context'),
        sampled_at=temporal_key(p['temporal']['sampled_at']),
        received_at=p['temporal']['received_at']['utc_instant'],
        physical_received=p['physical_received'], container_count=p['container_count'], notes=p.get('notes') or None)
    records = []
    for test in tests:
        t = test['parsed_values']
        records.append(dict(external_test_id=t.get('external_test_id'), test_type=t.get('test_type'),
            method_version_id=t.get('method_version_id'), measured_at=temporal_key(t['temporal']['measured_at']),
            selected=t['report_selection'] in ('SINGLE_CANDIDATE', 'EXPLICIT_SELECTED'),
            notes=t.get('notes') or None, source={k:v or None for k,v in t['source_evidence'].items()},
            measurements={k:dict(qualifier=v['qualifier'], unit=v['unit'],
                value=format(Decimal(v['value']).normalize(), 'f') if v['value'] is not None else None)
                for k,v in t['measurements'].items()}))
    return digest(dict(version=1, purpose=purpose, sample=sample,
        tests=sorted(records, key=lambda r:r['external_test_id'] or '')))
