"""New laboratory receipt workflow over the existing opt-in isolated provider adapters."""
from hashlib import sha256
from uuid import uuid4
from dga.laboratory.public import LaboratoryImports
from tests.storage_fixtures import storage_case
from tests.test_sample_reception import reception_context


def test_staged_original_uses_configured_provider_and_reopens_exact_bytes(storage_case):
    case=storage_case
    engine,identity,actor=reception_context(case.settings.database_url.get_secret_value())
    imports=LaboratoryImports(engine,case.store)
    batch=imports.create(actor,idempotency_key=str(uuid4()),input_format='CSV_PAIR',purpose='HISTORICAL')['batch']
    key=str(uuid4())
    content=b'source_lab_key,external_sample_id\nLAB_A,00017\n'
    internal=None
    try:
        receipt=imports.receive_file(actor,batch['id'],idempotency_key=key,role='SAMPLES',
            filename='原始 samples.csv',content_type='text/csv',content=content)
        file=receipt['file']
        internal=f"lab-imports/{batch['id']}/{file['id']}/source"
        assert case.store.get(object_key=internal)==content
        assert file['sha256']==sha256(content).hexdigest()
        assert LaboratoryImports(engine,case.store).original(actor,batch['id'],file['id'])['content']==content
        again=imports.receive_file(actor,batch['id'],idempotency_key=key,role='SAMPLES',
            filename='原始 samples.csv',content_type='text/csv',content=content)
        assert again['operation']['result']==receipt['operation']['result']
        assert imports.get(actor,batch['id'])['revision']==1
        assert imports.list_files(actor,batch['id'])['total']==1
    finally:
        if internal:
            case.store.delete(object_key=internal)  # owned ephemeral provider fixture cleanup only
        engine.dispose()



import pytest
@pytest.mark.parametrize('format',['CSV_PAIR','XLSX'])
def test_configured_provider_runs_complete_staging_validation_job(storage_case,format):
    from tests.laboratory_import_fixtures import setup,receive,queued
    case=storage_case
    engine,_,actor,imports,_,batch,sample,test,_=setup(case.settings.database_url.get_secret_value(),format=format,files=case.store)
    originals=[]
    try:
        originals=receive(imports,actor,batch,[sample],[test,test|dict(external_test_id='RETEST-0002',result_value='0')])
        queued(imports,actor,batch)
        assert imports.process_next('configured-'+case.settings.object_store_provider+'-'+format)
        current=imports.get(actor,batch['id'])
        assert current['validation_current'] and current['current_job']['state']=='COMPLETE'
        row=imports.samples(actor,batch['id'])['items'][0]
        assert row['raw_values']['external_sample_id']=='00017'
        results=imports.sample(actor,batch['id'],row['id'])['tests']
        assert results['total']==2
        assert {x['raw_values']['external_test_id'] for x in results['items']}=={'T-0001','RETEST-0002'}
        assert {x['parsed_values']['measurements']['MOISTURE']['value'] for x in results['items']}=={'1.230000','0'}
        for original in originals:
            downloaded=imports.original(actor,batch['id'],original['file']['id'])
            assert sha256(downloaded['content']).hexdigest()==original['file']['sha256']
    finally:
        for item in originals:case.store.delete(object_key=f"lab-imports/{batch['id']}/{item['file']['id']}/source")
        engine.dispose()



@pytest.mark.parametrize('format',['CSV_PAIR','XLSX'])
def test_published_source_reopens_configured_provider_original(storage_case,format):
    from tests.laboratory_import_fixtures import setup,receive,queued
    from tests.test_laboratory_import_publication import preview,publish
    from dga.laboratory.public import SampleRegistry
    from dga.assets.public import AssetDirectory
    from dga.shared.auth.public import AuditTrail
    case=storage_case
    engine,_,actor,imports,_,batch,sample,test,_=setup(case.settings.database_url.get_secret_value(),format=format,files=case.store)
    originals=[]
    try:
        sample.update(sampled_at='2025-06-01T12:00:00Z',sampling_context='SITE')
        test.update(measured_at='2025-06-02T13:00:00Z')
        from tests.test_laboratory_import_pdf import PDF
        sample['report_filenames']='["source.pdf"]'
        originals=receive(imports,actor,batch,[sample],[test])
        originals.append(imports.receive_file(actor,batch['id'],role='PDF',filename='source.pdf',
            content_type='application/pdf',content=PDF,idempotency_key=str(uuid4())))
        queued(imports,actor,batch);assert imports.process_next('provider-publication')
        rows=imports.samples(actor,batch['id'])['items']
        result=publish(imports,actor,batch,preview(imports,actor,batch,rows,'FINALIZE'))
        barcode=result['items'][0]['barcode']
        assert SampleRegistry(engine,AssetDirectory(engine),AuditTrail()).find_by_barcode(actor,barcode).received_at is None
        for item in originals:
            downloaded=imports.published_original(actor,barcode,item['file']['id'])
            assert sha256(downloaded['content']).hexdigest()==item['file']['sha256']
    finally:
        for item in originals:case.store.delete(object_key=f"lab-imports/{batch['id']}/{item['file']['id']}/source")
        engine.dispose()
