from uuid import uuid4
import pytest
from dga.laboratory.public import LaboratoryError
from tests.test_laboratory_import_publication import prepared, preview, publish
from tests.laboratory_import_fixtures import setup, receive, queued
from tests.test_site_import import context, upload


def test_stop_queued_or_leased_validation_retains_files(database_url):
    engine,_,actor,imports,_,batch,sample,test,_=setup(database_url)
    files=receive(imports,actor,batch,[sample],[test])
    queued(imports,actor,batch)
    claim=imports.claim_validation('worker-before-stop')
    key=str(uuid4())
    args=dict(expected_revision=2,reason='Wrong delivery',idempotency_key=key)
    result=imports.cancel(actor,batch['id'],**args)
    assert result==imports.cancel(actor,batch['id'],**args)
    assert imports.operation(actor,key)['result']['outcome']=='CANCELLED'
    assert imports.get(actor,batch['id'])['cancel_reason']=='Wrong delivery'
    with pytest.raises(LaboratoryError,match='stale_validation_claim'):
        imports.fail_validation(claim,'validation_unavailable')
    with pytest.raises(LaboratoryError,match='import_cancelled'):
        queued(imports,actor,batch)
    assert imports.list_files(actor,batch['id'])['total']==2
    engine.dispose()


def test_stop_remaining_preserves_completed_samples(database_url):
    engine,_,actor,imports,_,batch,sample,test,_=setup(database_url)
    sample.update(sampling_context='SITE')
    receive(imports,actor,batch,[sample,sample|dict(external_sample_id='B')],[test,test|dict(external_sample_id='B')])
    queued(imports,actor,batch)
    imports.process_next('stop')
    rows=imports.samples(actor,batch['id'])['items']
    publish(imports,actor,batch,preview(imports,actor,batch,rows[:1],'FINALIZE'))
    pending=preview(imports,actor,batch,rows[1:])
    imports.cancel(actor,batch['id'],expected_revision=2,reason='Stop remainder',idempotency_key=str(uuid4()))
    with pytest.raises(LaboratoryError,match='import_cancelled'):
        publish(imports,actor,batch,pending)
    state=imports.get(actor,batch['id'])
    assert state['progress']['finalized']==1 and state['business_state']=='PARTIAL'
    engine.dispose()


def test_cancel_site_before_claim_and_replay(database_url):
    engine,_,actor,_,imports=context(database_url)
    batch=upload(imports,actor)
    key=str(uuid4())
    args=dict(expected_revision=0,reason='Superseded source',idempotency_key=key)
    result=imports.cancel(actor,batch['id'],**args)
    assert result==imports.cancel(actor,batch['id'],**args)
    assert not imports.validate_next()
    assert imports.get(actor,batch['id'])['state']=='CANCELLED'
    assert imports.source_file(actor,batch['id'])
    engine.dispose()


def test_receipt_cannot_succeed_if_provider_dropped_bytes(database_url):
    from dga.shared.files import ObjectStorageError
    from tests.test_laboratory_imports import Files
    class DroppingStore(Files):
        def put(self,**kwargs):
            pass
    engine,_,actor,imports,_,batch,*_=setup(database_url,files=DroppingStore())
    key=str(uuid4())
    with pytest.raises(ObjectStorageError):
        imports.receive_file(actor,batch['id'],role='SAMPLES',filename='lost.csv',
            content_type='text/csv',content=b'example',idempotency_key=key)
    assert imports.operation(actor,key)['state']=='RETRYABLE'
    engine.dispose()


def test_cancel_racing_publication_uses_the_same_batch_lock(database_url):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    (engine,_,actor,imports,files,batch,*_),rows=prepared(database_url)
    reviewed=preview(imports,actor,batch,rows)
    entered,release=Event(),Event()
    original=files.get
    def blocked(**kw):
        entered.set()
        assert release.wait(15)
        return original(**kw)
    files.get=blocked
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(publish,imports,actor,batch,reviewed)
        try:
            assert entered.wait(10)
            imports.cancel(actor,batch['id'],expected_revision=2,reason='Stop',idempotency_key=str(uuid4()))
        finally:
            release.set()
        with pytest.raises(LaboratoryError,match='import_cancelled'):
            future.result()
    assert imports.get(actor,batch['id'])['progress']['created']==0
    engine.dispose()


def test_stale_cancel_is_a_durable_rejection_not_an_unrecoverable_request(database_url):
    (engine,_,actor,imports,_,batch,*_),_=prepared(database_url)
    key=str(uuid4())
    for _ in range(2):
        with pytest.raises(LaboratoryError,match='import_stale_revision'):
            imports.cancel(actor,batch['id'],expected_revision=1,reason='Stale tab',idempotency_key=key)
        assert imports.operation(actor,key)['state']=='REJECTED'
    assert not imports.get(actor,batch['id'])['cancel_reason']
    engine.dispose()


@pytest.mark.parametrize('action', ['PUBLISH', 'RECEIVE'])
def test_stale_tab_after_cancel_can_recover_definitive_rejection(database_url,action):
    (engine,_,actor,imports,_,batch,*_),rows=prepared(database_url)
    review=preview(imports,actor,batch,rows)
    imports.cancel(actor,batch['id'],expected_revision=review['revision'],
                   reason='Superseded',idempotency_key=str(uuid4()))
    key=str(uuid4())
    for _ in range(2):
        with pytest.raises(LaboratoryError,match='import_cancelled'):
            if action=='PUBLISH':
                publish(imports,actor,batch,review,key)
            else:
                imports.receive_file(actor,batch['id'],role='TESTS',filename='late.csv',
                    content_type='text/csv',content=b'late',idempotency_key=key)
        op=imports.operation(actor,key)
        assert op['state']=='REJECTED' and op['result']['code']=='import_cancelled'
    assert imports.list_files(actor,batch['id'])['total']==2
    assert imports.get(actor,batch['id'])['progress']['created']==0
    engine.dispose()
