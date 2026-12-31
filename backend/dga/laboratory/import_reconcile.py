"""Resolve only explicit source links. Never infer identity from equal numbers."""
from uuid import UUID, uuid4
from sqlalchemy import text
from .import_content import canonical_content
from .import_materialization import write_tests
from .import_time import observed
from .imports import dumped


def mapping_for(c,row):
    return {r['external_test_id']:dict(r) for r in c.execute(text("""
        SELECT m.*,t.test_type,t.oil_sample_id,t.record_status FROM laboratory_import_test_sources m
        JOIN laboratory_tests t ON t.id=m.test_id
        WHERE source_lab_id=:source AND external_sample_id=:sample"""),
        dict(source=row['source_lab_id'],sample=row['external_sample_id'])).mappings()}


def assess_change(batch, row, tests, target, mapped, command, errors):
    p=row['parsed_values']
    when=p['temporal']['sampled_at']
    provenance=target['import_provenance'] or {}
    if target['testing_status']!='OPEN':
        errors.append('withdraw_required')
    if not command.change_reason.strip():
        errors.append('source_record_conflict')
    if (target['capture_channel']!='BULK' or target['purpose']!=batch['purpose']
            or str(target['formal_asset_id'])!=(p.get('asset') or {}).get('id')
            or when['precision'] not in ('INSTANT','DATE')
            or observed(when)!=(target['sampled_at'] or target['sampled_date'])
            or (when['precision']=='DATE' and when['source_timezone']!=provenance.get('sampling_time',{}).get('source_timezone'))
            or p['physical_received']!=target['physical_received']
            or (p['physical_received'] and str(p['container_count'])!=str(provenance.get('source_values',{}).get('container_count')))
            or (p['physical_received'] and (not p['temporal']['received_at']['utc_instant']
                or observed(p['temporal']['received_at'])!=target['received_at']))
            or p.get('notes')!=target['notes']
            or p['sampling_context']!=provenance.get('source_values',{}).get('sampling_context')):
        errors.append('target_identity_mismatch')
    for t in tests:
        previous=mapped.get(t['external_test_id'])
        if previous and (previous['test_type']!=t['parsed_values']['test_type']
                or previous['oil_sample_id']!=target['id'] or previous['record_status']!='ACTIVE'):
            errors.append('test_identity_mismatch')


def same_tests(batch,row,tests,mapped):
    return bool(tests) and all(mapped.get(t['external_test_id'],{}).get('content_key')==
        canonical_content(batch['purpose'],row,[t]) for t in tests)


def apply_change(c,bench,actor,batch,item,now,reason):
    row=item['row']
    target=item['target']
    sample=target['id']
    params=dict(source=row['source_lab_id'],external=row['external_sample_id'],sample=sample,
                digest=item['content_digest'],now=now)
    if item['outcome']=='LINK':
        c.execute(text("""INSERT INTO laboratory_import_sample_sources
            (source_lab_id,external_sample_id,oil_sample_id,content_digest,created_at)
            VALUES(:source,:external,:sample,:digest,:now)"""),params)
    else:
        c.execute(text("""UPDATE laboratory_import_sample_sources SET content_digest=:digest
            WHERE source_lab_id=:source AND external_sample_id=:external AND oil_sample_id=:sample"""),params)
    kinds=sorted({t['parsed_values']['test_type'] for t in item['tests']})
    c.execute(text("""UPDATE laboratory_tests SET selected_for_report=false,updated_at=:now,updated_by=:actor
        WHERE oil_sample_id=:sample AND test_type=ANY(:types) AND selected_for_report AND record_status='ACTIVE'"""),
        dict(sample=sample,types=kinds,now=now,actor=actor.user_id))
    write_tests(bench,c,actor,batch,item,now,sample)
    evidence=dict(reason=reason,action=item['outcome'],before_tests=item['target_evidence']['tests'],
        sample=row['reviewed_values'],tests=[t['reviewed_values'] for t in item['tests']],files=item['files'])
    c.execute(text("""INSERT INTO lab_source_changes(id,batch_id,row_id,oil_sample_id,decision,actor_id,changed_at)
        VALUES(:id,:batch,:row,:sample,CAST(:decision AS jsonb),:actor,:now)"""),
        dict(id=uuid4(),batch=batch['id'],row=row['id'],sample=sample,decision=dumped(evidence),actor=actor.user_id,now=now))
    return evidence
