from uuid import uuid4

import pytest
from dga.laboratory.public import LaboratoryError
from tests.laboratory_import_fixtures import setup, receive, queued
from tests.test_laboratory_import_publication import preview, publish


def staged(database_url):
    state = setup(database_url)
    _, _, actor, imports, _, batch, sample, test, _ = state
    sample.update(sampled_at='2025-06-01T12:00:00Z', sampling_context='SITE')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports, actor, batch,
            [sample, sample | dict(external_sample_id='B'),
             sample | dict(external_sample_id='C', formal_asset_id='', sampled_at='2025-06-01')],
            [test, test | dict(external_sample_id='B'), test | dict(external_sample_id='C', method_version_id='')])
    queued(imports, actor, batch)
    assert imports.process_next('review')
    return state


def test_resume_partial_then_finalize_without_counting_the_same_sample_twice(database_url):
    engine, _, actor, imports, _, batch, *_ = staged(database_url)
    key = batch['id']
    ready = imports.samples(actor, key, disposition='READY')['items']
    assert [r['external_sample_id'] for r in ready] == ['00017', 'B']
    assert imports.samples(actor, key, disposition='BLOCKED', severity='ERROR')['total'] == 1
    publish(imports, actor, batch, preview(imports, actor, batch, ready[:1]))
    assert imports.get(actor, key)['progress'] == dict(created=1, referenced=0, skipped=0,
                                                     open=1, finalized=0, pending=2)
    assert imports.samples(actor, key, disposition='DUPLICATE')['items'][0]['testing_status'] == 'OPEN'
    publish(imports, actor, batch, preview(imports, actor, batch, ready[:1]))
    publish(imports, actor, batch, preview(imports, actor, batch, ready, 'FINALIZE'))
    history = imports.list_batches(actor, q=key)['items'][0]
    assert history['business_state'] == 'PARTIAL'
    assert history['progress'] == dict(created=2, referenced=0, skipped=1, open=0, finalized=2, pending=1)
    with pytest.raises(LaboratoryError, match='invalid_import_input'):
        imports.samples(actor, key, disposition='bad')
    engine.dispose()


def test_review_current_catalog_and_recheck_explicit_scope_with_audit(database_url):
    engine, identity, actor, imports, _, batch, sample, test, method = staged(database_url)
    key = batch['id']
    methods = imports.review_methods(actor, key)
    assert next(m for m in methods if m['id']==str(method['id']))['fields'][0]['unit_code']=='TEST-UNIT'
    row = imports.samples(actor,key,disposition='BLOCKED')['items'][0]
    child = imports.sample(actor,key,row['id'])['tests']['items'][0]
    command = dict(expected_revision=2, reason='Verified original', idempotency_key=str(uuid4()),
                   changes=[dict(row_id=row['id'],values=dict(formal_asset_id=sample['formal_asset_id'],
                                    sampled_at='2025-06-01T00:00:00Z')),
                            dict(row_id=child['id'],values=dict(method_version_id=str(method['id']), result_unit='unknown'))])
    assert imports.revise(actor,key,**command)==imports.revise(actor,key,**command)
    with pytest.raises(LaboratoryError, match='import_not_ready'):
        imports.export_issues(actor,key,expected_revision=3)
    queued(imports,actor,batch)
    assert imports.process_next('recheck')
    issues = imports.export_issues(actor,key,expected_revision=3)
    assert {i['code'] for i in issues['items']} >= {'date_midnight_placeholder','unit_mismatch'}
    unit = next(i for i in issues['items'] if i['code']=='unit_mismatch')
    assert unit['original_value']=='TEST-UNIT' and unit['reviewed_value']=='unknown'
    assert unit['row_number']==4 and unit['source_note']==test['source_note']
    assert 'object_key' not in str(issues) and '单位' in unit['suggestion']
    assert not preview(imports,actor,batch,[row])['can_publish']
    assert any(e['action_code']=='LAB_IMPORT_ISSUES_EXPORTED' for e in identity.audit_events(actor))
    with pytest.raises(LaboratoryError,match='import_stale_revision'):
        imports.export_issues(actor,key,expected_revision=2)
    engine.dispose()


def test_other_batch_reference_and_no_false_ready_for_changed_source(database_url):
    from tests.test_laboratory_import_publication import prepared, second_batch
    state, rows = prepared(database_url)
    engine, _, actor, imports, _, batch, sample, test, _ = state
    first = publish(imports,actor,batch,preview(imports,actor,batch,rows))
    other, again = second_batch(imports,actor,batch,sample,test)
    assert again[0]['disposition']=='DUPLICATE'
    assert again[0]['barcode']==first['items'][0]['barcode']
    publish(imports,actor,other,preview(imports,actor,other,again,'FINALIZE'))
    assert imports.get(actor,other['id'])['progress']==dict(
        created=0,referenced=1,skipped=0,open=0,finalized=1,pending=0)
    assert imports.get(actor,batch['id'])['progress']['finalized']==1
    conflict, changed = second_batch(imports,actor,batch,sample,test | dict(result_value='9'))
    assert changed[0]['disposition']=='BLOCKED'
    assert not preview(imports,actor,conflict,changed)['can_publish']
    engine.dispose()


def test_review_http_export_revision_csrf_and_no_storage_metadata(database_url):
    from fastapi.testclient import TestClient
    from dga.main import create_app
    from dga.shared.config import Settings
    from tests.test_sample_reception import CHANGED_PASSWORD
    engine, _, actor, imports, files, batch, sample, test, method = staged(database_url)
    route = '/api/laboratory/imports/'+batch['id']
    url = route+'/issues/export?expected_revision=2'
    settings = Settings(database_url=database_url,cookie_secure=False,auth_allowed_origins='http://testserver')
    with TestClient(create_app(settings,file_store=files)) as client:
        for suffix in ('/review-methods','/issues/export?expected_revision=2','/samples?disposition=BLOCKED'):
            assert client.get(route+suffix).status_code==401
        session=client.post('/api/auth/login',headers={'Origin':'http://testserver'},
            json=dict(username='reception-admin',password=CHANGED_PASSWORD)).json()
        assert client.get(route+'/review-methods').json()==imports.review_methods(actor,batch['id'])
        response=client.get(url)
        assert response.status_code==200 and 'attachment' in response.headers['content-disposition']
        assert 'no-store' in response.headers['cache-control'] and 'object_key' not in response.text
        assert response.json()['items']==imports.export_issues(actor,batch['id'],expected_revision=2)['items']
        blocked=client.get(route+'/samples?disposition=BLOCKED').json()['items']
        assert len(blocked)==1
        body=dict(expected_revision=2,reason='Matched by asset number',
                  changes=[dict(row_id=blocked[0]['id'],values=dict(system_asset_number='SYS-TX-002'))])
        headers={'Origin':'http://testserver','Idempotency-Key':str(uuid4())}
        assert client.post(route+'/revisions',headers=headers,json=body).status_code==403
        headers['X-CSRF-Token']=session['csrf_token']
        for _ in range(2):
            reply=client.post(route+'/revisions',headers=headers,json=body)
            assert reply.status_code==200 and reply.json()['batch']['revision']==3
        assert client.get(url).status_code==409
    engine.dispose()


def test_test_time_issue_reaches_parent_filter_and_expired_preview_is_not_ready(database_url):
    engine, _, actor, imports, _, batch, sample, test, _ = setup(database_url)
    key=batch['id']
    sample.update(sampled_at='2025-06-01T12:00:00Z', sampling_context='SITE')
    receive(imports,actor,batch,[sample],[test])
    queued(imports,actor,batch)
    imports.process_next('date-only')
    rows=imports.samples(actor,key,severity='INFO',disposition='BLOCKED')
    assert rows['total']==1 and rows['items'][0]['issue_counts']['INFO']==1
    child=imports.sample(actor,key,rows['items'][0]['id'])['tests']['items'][0]
    imports.revise(actor,key,idempotency_key=str(uuid4()),expected_revision=2,reason='Time from source',
                   changes=[dict(row_id=child['id'],values=dict(measured_at='2025-06-02T12:00:00Z'))])
    queued(imports,actor,batch)
    imports.process_next('resolved')
    assert imports.samples(actor,key,disposition='READY')['total']==1
    imports.revise(actor,key,idempotency_key=str(uuid4()),expected_revision=3,reason='New evidence',
                   changes=[dict(row_id=child['id'],values=dict(result_unit='unknown'))])
    assert imports.samples(actor,key,disposition='READY')['total']==0
    assert imports.samples(actor,key)['items'][0]['stale']
    engine.dispose()


def test_asset_only_role_cannot_access_review_actions(database_url):
    from tests.identity_seed import seed_legacy_user
    from tests.test_sample_reception import INITIAL_PASSWORD,CHANGED_PASSWORD
    from dga.shared.auth.public import IdentityError
    engine, identity, _, imports, _, batch, *_ = staged(database_url)
    seed_legacy_user(database_url,'reader-review','Field reader',INITIAL_PASSWORD,['field_engineer'])
    session=identity.login('reader-review',INITIAL_PASSWORD)
    actor=identity.change_password(session.token,INITIAL_PASSWORD,CHANGED_PASSWORD).actor
    for f, options in ((imports.export_issues,dict(expected_revision=2)),(imports.review_methods,{})):
        with pytest.raises(IdentityError,match='permission_denied'):
            f(actor,batch['id'],**options)
    engine.dispose()


def test_new_table_after_completion_reopens_pending_work_without_losing_first_publication(database_url):
    from tests.test_laboratory_import_publication import prepared
    state, rows = prepared(database_url)
    engine, _, actor, imports, _, batch, sample, test, _ = state
    publish(imports,actor,batch,preview(imports,actor,batch,rows))
    assert imports.get(actor,batch['id'])['business_state']=='COMPLETE'
    files=receive(imports,actor,batch,[sample | dict(external_sample_id='new')],
                  [test | dict(external_sample_id='new')])
    imports.revise(actor,batch['id'],idempotency_key=str(uuid4()),expected_revision=4,
                   reason='New corrected original tables',
                   active_files={f['file']['role']:f['file']['id'] for f in files})
    queued(imports,actor,batch)
    assert imports.process_next('replacement')
    current=imports.get(actor,batch['id'])
    assert current['progress']['pending']==current['progress']['created']==1
    assert current['business_state']=='PARTIAL'
    assert imports.list_batches(actor,q=batch['id'])['items'][0]['business_state']=='PARTIAL'
    engine.dispose()
