from datetime import datetime, timezone
from uuid import uuid4
import pytest
from dga.assets.public import AssetDirectory
from dga.laboratory.public import LaboratoryError, SampleRegistry, LaboratoryOperations
from dga.laboratory.trends import LaboratoryTrendSource
from dga.shared.auth.public import AuditTrail
from tests.laboratory_import_fixtures import setup, receive, queued
from tests.test_laboratory_workbench import make_workbench, RecordingObjectStore
from tests.test_sample_reception import TRANSFORMER_ID


def prepared(database_url, *, physical=False, extra_tests=(), extra_samples=()):
    state = setup(database_url)
    engine, identity, actor, imports, files, batch, sample, test, method = state
    sample.update(sampled_at='2025-06-01T12:00:00Z',sampling_context='SITE',
        physical_received='TRUE' if physical else 'FALSE',container_count='2' if physical else '0',
        received_at='2025-06-02T12:00:00Z' if physical else '')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports,actor,batch,[sample,*extra_samples],[test,*extra_tests])
    queued(imports,actor,batch)
    assert imports.process_next('publish-fixture')
    rows = imports.samples(actor,batch['id'])['items']
    return state, rows


def preview(imports,actor,batch,rows,target='OPEN'):
    return imports.publication_preview(actor,batch['id'],expected_revision=imports.get(actor,batch['id'])['revision'],
        sample_row_ids=[r['id'] for r in rows],target=target)


def publish(imports,actor,batch,review,key=None):
    return imports.publish(actor,batch['id'],idempotency_key=key or str(uuid4()),
        expected_revision=review['revision'],sample_row_ids=review['sample_row_ids'],target=review['target'],
        preview_digest=review['preview_digest'],acknowledged_warning_ids=review['warning_ids'])


@pytest.mark.parametrize('target',['OPEN','FINALIZE'])
@pytest.mark.parametrize('physical',[False,True])
def test_publish_complete_sample_with_exact_source_and_receipt(database_url,target,physical):
    state, rows = prepared(database_url,physical=physical)
    engine, identity, actor, imports, files, batch, raw, test, method = state
    review=preview(imports,actor,batch,rows,target)
    assert review['can_publish'] and review['counts']['new_samples']==1
    key=str(uuid4());result=publish(imports,actor,batch,review,key)
    barcode=result['items'][0]['barcode']
    bench=make_workbench(engine,RecordingObjectStore())
    loaded=bench.load(actor,barcode)
    assert loaded.sample.physical_received is physical
    assert len(loaded.sample.containers)==(2 if physical else 0)
    assert (loaded.sample.received_at is not None) is physical
    assert loaded.sample.purpose=='HISTORICAL'
    assert loaded.tests[0].analyst_user_id is None
    assert loaded.tests[0].source_evidence['source_analyst']==test['source_analyst']
    assert loaded.sample.import_provenance['source_note']==raw['source_note']
    assert loaded.testing_status.value==('FINALIZED' if target=='FINALIZE' else 'OPEN')
    points=LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID)
    assert len(points)==(1 if target=='FINALIZE' else 0)
    assert publish(imports,actor,batch,review,key)==result
    assert imports.operation(actor,key)['result']==result
    registry=SampleRegistry(engine,AssetDirectory(engine),AuditTrail())
    metrics=LaboratoryOperations(engine,registry,AssetDirectory(engine),AuditTrail()).dashboard(actor)['metrics']
    assert metrics['samples_created_total']==1
    assert metrics['samples_created_today']==metrics['tests_created_today']==0
    engine.dispose()


def test_same_source_retry_and_open_to_finalize_never_create_a_second_sample(database_url):
    state,rows=prepared(database_url)
    engine,_,actor,imports,_,batch,*_=state
    first=publish(imports,actor,batch,preview(imports,actor,batch,rows))
    second=publish(imports,actor,batch,preview(imports,actor,batch,rows))
    assert second['items'][0]['outcome']=='SKIPPED'
    assert second['items'][0]['sample_id']==first['items'][0]['sample_id']
    final=publish(imports,actor,batch,preview(imports,actor,batch,rows,'FINALIZE'))
    assert final['items'][0]['outcome']=='FINALIZED'
    assert final['items'][0]['sample_id']==first['items'][0]['sample_id']
    engine.dispose()


def test_invalid_test_cannot_be_cut_out_of_selected_sample(database_url):
    state=setup(database_url)
    engine,_,actor,imports,_,batch,sample,test,_=state
    sample.update(sampled_at='2025-06-01T12:00:00Z',sampling_context='SITE')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports,actor,batch,[sample],[test,test|dict(external_test_id='',result_value='bad')])
    queued(imports,actor,batch);imports.process_next('bad-test')
    rows=imports.samples(actor,batch['id'])['items'];review=preview(imports,actor,batch,rows)
    assert not review['can_publish']
    engine.dispose()


def test_last_audit_failure_rolls_back_complete_collection(database_url):
    state=setup(database_url)
    engine,_,actor,imports,_,batch,sample,test,_=state
    sample.update(sampled_at='2025-06-01T12:00:00Z',sampling_context='SITE')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports,actor,batch,[sample,sample|dict(external_sample_id='00018')],
        [test,test|dict(external_sample_id='00018')])
    queued(imports,actor,batch);imports.process_next('two')
    rows=imports.samples(actor,batch['id'])['items'];review=preview(imports,actor,batch,rows,'FINALIZE')
    class BrokenAudit(AuditTrail):
        def append(self,c,actor,action,**kwargs):
            if str(action)=='LAB_IMPORT_PUBLISHED': raise RuntimeError('synthetic audit failure')
            return super().append(c,actor,action,**kwargs)
    imports.audit=BrokenAudit()
    key=str(uuid4())
    with pytest.raises(RuntimeError,match='synthetic audit failure'): publish(imports,actor,batch,review,key)
    registry=SampleRegistry(engine,AssetDirectory(engine),AuditTrail())
    assert LaboratoryOperations(engine,registry,AssetDirectory(engine),AuditTrail()).dashboard(actor)['metrics']['samples_created_total']==0
    assert LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID)==()
    imports.audit=AuditTrail()
    assert len(publish(imports,actor,batch,review,key)['items'])==2
    engine.dispose()


def test_concurrent_same_intent_returns_identical_result(database_url):
    from concurrent.futures import ThreadPoolExecutor
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,*_=state
    review=preview(imports,actor,batch,rows,'FINALIZE');key=str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        outputs=list(pool.map(lambda _:publish(imports,actor,batch,review,key),range(2)))
    assert outputs[0]==outputs[1]
    assert len(LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID))==1
    engine.dispose()


def test_stale_target_revision_and_unknown_response_keep_original_intent(database_url):
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,*_=state
    opened=publish(imports,actor,batch,preview(imports,actor,batch,rows))
    review=preview(imports,actor,batch,rows,'FINALIZE')
    bench=make_workbench(engine,RecordingObjectStore())
    from tests.test_laboratory_workbench import _moisture
    method=next(m for m in bench.load(actor,opened['items'][0]['barcode']).methods if m.version_label.startswith('S2-'))
    bench.add_test(actor,opened['items'][0]['barcode'],_moisture(method.id,value='2'))
    key=str(uuid4())
    with pytest.raises(LaboratoryError,match='import_preview_changed'): publish(imports,actor,batch,review,key)
    assert imports.operation(actor,key)['state']=='REJECTED'
    assert LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID)==()
    engine.dispose()


def test_source_conflict_blocks_after_revised_file_without_overwriting(database_url):
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,*_=state
    first=publish(imports,actor,batch,preview(imports,actor,batch,rows))
    testrow=imports.sample(actor,batch['id'],rows[0]['id'])['tests']['items'][0]
    imports.revise(actor,batch['id'],idempotency_key=str(uuid4()),expected_revision=imports.get(actor,batch['id'])['revision'],
        reason='Explicit source correction',changes=[dict(row_id=testrow['id'],values=dict(result_value='3'))])
    queued(imports,actor,batch);imports.process_next('revised')
    review=preview(imports,actor,batch,rows)
    assert not review['can_publish'] and 'source_record_conflict' in review['items'][0]['errors']
    loaded=make_workbench(engine,RecordingObjectStore()).load(actor,first['items'][0]['barcode'])
    assert str(loaded.tests[0].result.result.value)=='1.230000'
    engine.dispose()


def test_http_publish_requires_csrf_and_explicit_finalizer_permission(database_url):
    from fastapi.testclient import TestClient
    from dga.main import create_app
    from dga.shared.config import Settings
    from tests.identity_seed import seed_legacy_user
    from tests.test_sample_reception import CHANGED_PASSWORD
    state,rows=prepared(database_url);engine,identity,admin,imports,files,batch,*_=state
    seed_legacy_user(database_url,'publishing-analyst','Publishing analyst','Initial publishing password 53!',['analyst'])
    login=identity.login('publishing-analyst','Initial publishing password 53!')
    identity.change_password(login.token,'Initial publishing password 53!','Changed publishing password 53!')
    app=create_app(Settings(database_url=database_url,cookie_secure=False,auth_allowed_origins='http://testserver'),file_store=files)
    with TestClient(app) as client:
        session=client.post('/api/auth/login',headers={'Origin':'http://testserver'},json=dict(username='publishing-analyst',password='Changed publishing password 53!')).json()
        headers={'Origin':'http://testserver','X-CSRF-Token':session['csrf_token'],'Idempotency-Key':str(uuid4())}
        route='/api/laboratory/imports/'+batch['id']
        request=dict(expected_revision=imports.get(admin,batch['id'])['revision'],sample_row_ids=[r['id'] for r in rows],target='OPEN')
        assert client.post(route+'/publication-preview',json=request).status_code==403
        response=client.post(route+'/publication-preview',json=request,headers=headers)
        assert response.status_code==200,response.text
        review=response.json()
        body=request|dict(preview_digest=review['preview_digest'],acknowledged_warning_ids=review['warning_ids'])
        assert client.post(route+'/publications',json=body|dict(target='FINALIZE'),headers=headers).status_code==403
        result=client.post(route+'/publications',json=body,headers=headers)
        assert result.status_code==200,result.text
        barcode=result.json()['items'][0]['barcode']
        evidence=client.get('/api/laboratory/imports/published/'+barcode+'/sources')
        assert evidence.status_code==200 and 'object_key' not in evidence.text
        file_id=evidence.json()['publications'][0]['source_evidence']['files'][0]['id']
        original=client.get('/api/laboratory/imports/published/'+barcode+'/files/'+file_id)
        assert original.status_code==200 and original.headers['cache-control']=='private, no-store'
        assert client.get('/api/laboratory/imports/published/'+barcode+'/files/'+str(uuid4())).status_code==404
    engine.dispose()


def test_confirmed_warning_ids_are_required_and_method_changes_invalidate_preview(database_url):
    state=setup(database_url);engine,_,actor,imports,_,batch,sample,test,method=state
    sample.update(sampled_at='2025-06-01T12:00:00Z',sampling_context='SITE')
    test.update(measured_at='2025-06-02T13:00:00Z',source_analyst='',source_instrument='',source_qa='')
    receive(imports,actor,batch,[sample],[test]);queued(imports,actor,batch);imports.process_next('warnings')
    rows=imports.samples(actor,batch['id'])['items'];review=preview(imports,actor,batch,rows,'FINALIZE')
    assert len(review['warning_ids'])==3
    with pytest.raises(LaboratoryError,match='warnings_not_acknowledged'):
        imports.publish(actor,batch['id'],idempotency_key=str(uuid4()),expected_revision=review['revision'],
            sample_row_ids=review['sample_row_ids'],target='FINALIZE',preview_digest=review['preview_digest'],acknowledged_warning_ids=[])
    from dga.laboratory.public import LaboratoryConfiguration
    LaboratoryConfiguration(engine).set_method_active(actor,method['id'],False)
    with pytest.raises(LaboratoryError,match='import_preview_changed'):publish(imports,actor,batch,review)
    engine.dispose()


def test_published_row_cannot_change_source_identity(database_url):
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,*_=state
    first=publish(imports,actor,batch,preview(imports,actor,batch,rows))
    testrow=imports.sample(actor,batch['id'],rows[0]['id'])['tests']['items'][0]
    imports.revise(actor,batch['id'],idempotency_key=str(uuid4()),expected_revision=imports.get(actor,batch['id'])['revision'],
        reason='Attempt to rewrite published identity',changes=[dict(row_id=r,values=dict(external_sample_id='CHANGED')) for r in [rows[0]['id'],testrow['id']]])
    queued(imports,actor,batch);imports.process_next('identity-change')
    review=preview(imports,actor,batch,rows)
    assert not review['can_publish'] and 'published_row_identity_conflict' in review['items'][0]['errors']
    with pytest.raises(LaboratoryError,match='import_publication_blocked'): publish(imports,actor,batch,review)
    assert imports.published_sources(actor,first['items'][0]['barcode'])['publications']
    engine.dispose()


def test_semantically_equal_source_values_skip_and_keep_original_evidence(database_url):
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,*_=state
    first=publish(imports,actor,batch,preview(imports,actor,batch,rows))
    testrow=imports.sample(actor,batch['id'],rows[0]['id'])['tests']['items'][0]
    imports.revise(actor,batch['id'],idempotency_key=str(uuid4()),expected_revision=imports.get(actor,batch['id'])['revision'],
        reason='Equivalent source notation',changes=[
            dict(row_id=rows[0]['id'],values=dict(sampled_at='2025-06-01T07:00:00-05:00',physical_received='false',container_count='',source_note='new provenance note')),
            dict(row_id=testrow['id'],values=dict(result_value='1.23',measured_at='2025-06-02T08:00:00-05:00',report_selected='true'))])
    queued(imports,actor,batch);imports.process_next('equivalent')
    review=preview(imports,actor,batch,rows)
    assert review['can_publish'],review
    skipped=publish(imports,actor,batch,review)
    assert skipped['items'][0]['outcome']=='SKIPPED'
    assert skipped['items'][0]['sample_id']==first['items'][0]['sample_id']
    engine.dispose()


def second_batch(imports,actor,batch,sample,test):
    source=imports.get(actor,batch['id'])['source_labs'][0]
    other=imports.create(actor,idempotency_key=str(uuid4()),input_format='CSV_PAIR',purpose='HISTORICAL',
        source_labs=[dict(key='LAB_A',decision='REFERENCE',source_lab_id=source['source_lab_id'],reason='Same confirmed source')])['batch']
    receive(imports,actor,other,[sample],[test]);queued(imports,actor,other);imports.process_next('second-batch')
    return other,imports.samples(actor,other['id'])['items']


def test_competing_batches_same_source_require_fresh_review_then_skip(database_url):
    from concurrent.futures import ThreadPoolExecutor
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,sample,test,_=state
    other,other_rows=second_batch(imports,actor,batch,sample,test)
    reviews=[preview(imports,actor,b,rs,'FINALIZE') for b,rs in [(batch,rows),(other,other_rows)]]
    def attempt(pair):
        b,r=pair
        try:return publish(imports,actor,b,r)
        except LaboratoryError as error:return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,zip([batch,other],reviews)))
    assert sum(isinstance(r,dict) for r in results)==1
    assert 'import_preview_changed' in results
    loser=[batch,other][results.index('import_preview_changed')]
    loser_rows=rows if loser is batch else other_rows
    skipped=publish(imports,actor,loser,preview(imports,actor,loser,loser_rows,'FINALIZE'))
    assert skipped['items'][0]['outcome']=='SKIPPED'
    evidence=imports.published_sources(actor,skipped['items'][0]['barcode'])
    assert len(evidence['publications'])==2
    assert len(LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID))==1
    engine.dispose()


def test_committed_publication_survives_lost_delivery_and_unavailable_originals(database_url):
    state,rows=prepared(database_url);engine,_,actor,imports,files,batch,*_=state
    review=preview(imports,actor,batch,rows,'FINALIZE');key=str(uuid4())
    def lost_delivery():
        publish(imports,actor,batch,review,key)  # Real transaction exits successfully before delivery fails.
        raise ConnectionError('response lost after commit')
    with pytest.raises(ConnectionError):lost_delivery()
    recorded=imports.operation(actor,key)
    assert recorded['state']=='COMPLETED'
    class Unavailable:
        def get(self,**kwargs):raise RuntimeError('offline')
    imports.files=Unavailable()
    assert publish(imports,actor,batch,review,key)==recorded['result']
    assert len(LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID))==1
    engine.dispose()


def test_partial_collection_retains_pending_samples_and_all_retests(database_url):
    from tests.laboratory_import_fixtures import dga_method,dga_row
    from dga.laboratory.public import LaboratoryConfiguration,MethodVersionInput
    state=setup(database_url);engine,_,actor,imports,_,batch,sample,test,_=state
    sample.update(sampled_at='2025-06-01T12:00:00Z',sampling_context='SITE')
    test.update(measured_at='2025-06-02T13:00:00Z',report_selected='TRUE')
    dg=dga_row(test,dga_method(engine,actor))|dict(external_test_id='DGA-1')
    bd=LaboratoryConfiguration(engine).create_method(actor,MethodVersionInput(test_type='BREAKDOWN_VOLTAGE',
        display_name='Synthetic breakdown',version_label='BD-'+uuid4().hex,fields=[dict(code='BREAKDOWN_VOLTAGE',display_name='BD',unit_code='TEST-UNIT')]))
    breakdown=test|dict(external_test_id='BD-1',test_type='BREAKDOWN_VOLTAGE',method_version_id=str(bd['id']))
    receive(imports,actor,batch,[sample,sample|dict(external_sample_id='SECOND')],
        [test,test|dict(external_test_id='RETEST',report_selected='FALSE',result_value='9'),dg,breakdown,test|dict(external_sample_id='SECOND')])
    queued(imports,actor,batch);imports.process_next('mixed')
    rows=imports.samples(actor,batch['id'])['items']
    first=next(r for r in rows if r['external_sample_id']=='00017')
    result=publish(imports,actor,batch,preview(imports,actor,batch,[first],'FINALIZE'))
    assert imports.get(actor,batch['id'])['business_state']=='PARTIAL'
    loaded=make_workbench(engine,RecordingObjectStore()).load(actor,result['items'][0]['barcode'])
    assert len(loaded.tests)==4 and sum(t.selected_for_report for t in loaded.tests)==3
    assert len(LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID))==9
    publish(imports,actor,batch,preview(imports,actor,batch,[r for r in rows if r is not first]))
    assert imports.get(actor,batch['id'])['business_state']=='COMPLETE'
    engine.dispose()


def test_imported_source_basics_and_test_removal_need_source_review(database_url):
    from dga.laboratory.public import UpdateSampleBasics
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,*_=state
    result=publish(imports,actor,batch,preview(imports,actor,batch,rows));barcode=result['items'][0]['barcode']
    bench=make_workbench(engine,RecordingObjectStore());loaded=bench.load(actor,barcode)
    with pytest.raises(LaboratoryError,match='import_source_requires_review'):
        bench.remove_test(actor,barcode,loaded.tests[0].id,'Remove original source')
    with pytest.raises(LaboratoryError,match='import_source_requires_review'):
        bench.update_sample(actor,barcode,UpdateSampleBasics(sampled_at=datetime(2025,6,1,tzinfo=timezone.utc),
            received_at=datetime(2025,6,2,tzinfo=timezone.utc),site_name=loaded.sample.site_name,
            equipment_serial=loaded.sample.equipment_serial,notes='rewrite'))
    assert bench.load(actor,barcode).sample.received_at is None
    engine.dispose()


def test_daily_import_counts_actual_chicago_creation_day(database_url):
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,*_=state
    imports.revise(actor,batch['id'],idempotency_key=str(uuid4()),expected_revision=imports.get(actor,batch['id'])['revision'],
        reason='Confirmed daily purpose',metadata=dict(purpose='DAILY'))
    queued(imports,actor,batch);imports.process_next('daily')
    imports.clock=lambda:datetime(2026,12,17,5,59,tzinfo=timezone.utc)
    publish(imports,actor,batch,preview(imports,actor,batch,rows))
    assets=AssetDirectory(engine);registry=SampleRegistry(engine,assets,AuditTrail())
    before=LaboratoryOperations(engine,registry,assets,AuditTrail(),clock=imports.clock).dashboard(actor)
    assert before['business_date']=='2026-12-16'
    assert before['metrics']['tests_created_today']==before['metrics']['samples_created_today']==1
    after=LaboratoryOperations(engine,registry,assets,AuditTrail(),clock=lambda:datetime(2026,12,17,6,0,tzinfo=timezone.utc)).dashboard(actor)
    assert after['metrics']['samples_created_total']==1
    assert after['metrics']['tests_created_today']==after['metrics']['samples_created_today']==0
    engine.dispose()


def test_imported_finalization_enters_public_alarm_and_withdrawal_invalidates_source(database_url):
    from tests.test_health_rules import rules,command
    from tests.test_alarm_center import center
    state,rows=prepared(database_url);engine,_,actor,imports,_,batch,_,_,method=state
    rule=rules(engine).create(actor,command(method,threshold='1',effective_from='2024-01-01T00:00:00Z'))
    rules(engine).activate(actor,rule['id'],0,'Isolated synthetic policy only')
    opened=publish(imports,actor,batch,preview(imports,actor,batch,rows))
    assert center(engine).query(actor)['total']==0
    publish(imports,actor,batch,preview(imports,actor,batch,rows,'FINALIZE'))
    alarm=center(engine).query(actor)['items'][0]
    assert alarm['trigger']['measurement']['barcode']==opened['items'][0]['barcode']
    assert center(engine).query(actor)['items'][0]['id']==alarm['id']
    make_workbench(engine,RecordingObjectStore()).withdraw_finalization(actor,opened['items'][0]['barcode'],'Source under review')
    assert LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID)==()
    detail=center(engine).detail(actor,alarm['id'])
    assert detail['state']=='UNACKNOWLEDGED'
    assert detail['trigger_currently_finalized'] is False
    engine.dispose()


def test_permission_revocation_after_preview_rejects_stale_actor(database_url):
    from tests.identity_seed import seed_legacy_user
    from dga.shared.auth.public import IdentityError
    state,rows=prepared(database_url)
    engine,identity,admin,imports,_,batch,*_=state
    user=seed_legacy_user(database_url,'publication-revoked','Publication author','Synthetic publication password 53!', ['lab_admin'])
    login=identity.login('publication-revoked','Synthetic publication password 53!')
    author=identity.change_password(login.token,'Synthetic publication password 53!','Changed publication password 53!').actor
    review=preview(imports,author,batch,rows,'FINALIZE')
    identity.change_roles(admin,user,add=['field_engineer'],remove=['lab_admin'],expected_revision=0)
    with pytest.raises(IdentityError):publish(imports,author,batch,review)
    metrics=LaboratoryOperations(engine,SampleRegistry(engine,AssetDirectory(engine),AuditTrail()),AssetDirectory(engine),AuditTrail()).dashboard(admin)['metrics']
    assert metrics['samples_created_total']==0
    assert preview(imports,admin,batch,rows)['counts']['new_samples']==1
    engine.dispose()
