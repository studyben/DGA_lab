from uuid import uuid4
from decimal import Decimal
import pytest
from tests.test_laboratory_import_publication import prepared, second_batch, preview, publish
from tests.test_laboratory_workbench import make_workbench, RecordingObjectStore
from tests.laboratory_import_fixtures import receive, queued
from dga.laboratory.public import LaboratoryError


def decide(imports,actor,batch,rows,**decision):
    params=dict(expected_revision=imports.get(actor,batch['id'])['revision'],
        sample_row_ids=[rows[0]['id']],target='OPEN',**decision)
    view=imports.publication_preview(actor,batch['id'],**params)
    assert view['can_publish'],view['items']
    return imports.publish(actor,batch['id'],idempotency_key=str(uuid4()),**params,
        preview_digest=view['preview_digest'],acknowledged_warning_ids=view['warning_ids'])


def test_correction_requires_withdrawal_and_preserves_test_identity(database_url):
    state, rows=prepared(database_url)
    engine, _, actor, imports, _, batch, sample, test, _=state
    item=publish(imports,actor,batch,preview(imports,actor,batch,rows,'FINALIZE'))['items'][0]
    bench=make_workbench(engine,RecordingObjectStore())
    before=bench.load(actor,item['barcode']).tests[0]
    other,changed=second_batch(imports,actor,batch,sample,test|dict(result_value='5'))
    blocked=preview(imports,actor,other,changed)
    assert 'withdraw_required' in blocked['items'][0]['errors']
    bench.withdraw_finalization(actor,item['barcode'],'check original')
    assert not preview(imports,actor,other,changed)['can_publish']
    decide(imports,actor,other,changed,change_reason='Source corrected result')
    after,=bench.load(actor,item['barcode']).tests
    assert after.id==before.id and after.result.result.value==Decimal(5)
    evidence=imports.published_sources(actor,item['barcode'])
    assert len(evidence['publications'])==2
    assert evidence['publications'][-1]['source_evidence']['before_tests'][0]['id']==str(before.id)
    assert preview(imports,actor,other,changed)['items'][0]['outcome']=='SKIP'
    assert not preview(imports,actor,batch,rows)['can_publish']
    publish(imports,actor,other,preview(imports,actor,other,changed,'FINALIZE'))
    from dga.laboratory.public import LaboratoryTrendSource
    from tests.test_sample_reception import TRANSFORMER_ID
    point,=LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID)
    assert point.value==Decimal(5)
    engine.dispose()


def test_retest_or_explicit_link_keeps_original_and_other_source_mapping(database_url):
    state, rows=prepared(database_url)
    engine, _, actor, imports, _, batch, sample, test, _=state
    item=publish(imports,actor,batch,preview(imports,actor,batch,rows))['items'][0]
    other,changed=second_batch(imports,actor,batch,sample,test|dict(external_test_id='repeat'))
    assert not preview(imports,actor,other,changed)['can_publish']
    decide(imports,actor,other,changed,change_reason='Confirmed retest')
    later,newrows=second_batch(imports,actor,batch,sample|dict(external_sample_id='B'),test|dict(external_sample_id='B'))
    assert preview(imports,actor,later,newrows)['items'][0]['outcome']=='NEW'
    result=decide(imports,actor,later,newrows,link_barcode=item['barcode'],change_reason='Confirmed matching bottle')
    assert result['items'][0]['sample_id']==item['sample_id']
    records=make_workbench(engine,RecordingObjectStore()).load(actor,item['barcode']).tests
    assert len(records)==3 and sum(r.selected_for_report for r in records)==1
    assert preview(imports,actor,later,newrows)['items'][0]['outcome']=='SKIP'
    engine.dispose()

def test_link_does_not_substitute_another_sampling_day(database_url):
    state, rows=prepared(database_url)
    engine, _, actor, imports, _, batch, sample, test, _=state
    item=publish(imports,actor,batch,preview(imports,actor,batch,rows))['items'][0]
    later,newrows=second_batch(imports,actor,batch,sample|dict(external_sample_id='B',sampled_at='2025-06-01'),
                              test|dict(external_sample_id='B'))
    review=imports.publication_preview(actor,later['id'],expected_revision=2,
        sample_row_ids=[newrows[0]['id']],target='OPEN',link_barcode=item['barcode'],change_reason='Check')
    assert 'target_identity_mismatch' in review['items'][0]['errors']
    engine.dispose()
