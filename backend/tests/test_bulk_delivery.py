"""Integration only on conftest-protected dga_test, with synthetic rules."""
import json
from uuid import uuid4
from time import perf_counter

from tests.laboratory_import_fixtures import setup, receive, queued
from tests.test_laboratory_import_publication import prepared, preview, publish, second_batch
from tests.test_bulk_reconcile import decide
from tests.test_laboratory_workbench import make_workbench, RecordingObjectStore
from tests.test_laboratory_import_pdf import upload, PDF
from tests.test_alarm_center import center
from tests.test_health_rules import rules, command
from dga.laboratory.public import LaboratoryReports
from dga.laboratory.report_worker import ReportWorker
from dga.shared.auth.public import AuditTrail


def test_correction_traces_the_new_source_row_after_refinalization(database_url):
    (engine, _, actor, imports, files, batch, sample, test, _),rows=prepared(database_url)
    first=publish(imports,actor,batch,preview(imports,actor,batch,rows,'FINALIZE'))
    barcode=first['items'][0]['barcode']
    reports=LaboratoryReports(engine,AuditTrail(),files)
    def generate():
        status=reports.get_report_by_barcode(actor,barcode)
        reports.request_summary(actor,barcode,status.summary_key)
        assert ReportWorker(reports,files).process_one('integration')
        assert reports.read_report_file(actor,barcode).content.startswith(b'%PDF-')
        return status
    initial=generate()
    other,changed=second_batch(imports,actor,batch,sample,test|dict(result_value='5'))
    make_workbench(engine,RecordingObjectStore()).withdraw_finalization(actor,barcode,'Correction')
    decide(imports,actor,other,changed,change_reason='Original rechecked')
    publish(imports,actor,other,preview(imports,actor,other,changed,'FINALIZE'))
    current=generate()
    assert initial.summary_key!=current.summary_key
    assert current.trace['adopted'][0]['row_number']==2
    assert current.trace['adopted'][0]['file_id']!=initial.trace['adopted'][0]['file_id']
    engine.dispose()


def test_normal_must_be_definitely_later_than_alarm_and_current(database_url):
    (engine, _, actor, imports, files, batch, sample, test, method),rows=prepared(database_url)
    rule=rules(engine).create(actor,command(method,threshold='1',effective_from='2024-01-01T00:00:00Z'))
    rules(engine).activate(actor,rule['id'],0,'Synthetic isolated rule')
    publish(imports,actor,batch,preview(imports,actor,batch,rows,'FINALIZE'))
    alarm=center(engine).query(actor)['items'][0]
    for day,state in [('2024-11-05','UNACKNOWLEDGED'),('2025-06-01','UNACKNOWLEDGED'),
                      ('2026-09-13','UNACKNOWLEDGED'),('2025-06-05','RESOLVED')]:
        other,changed=second_batch(imports,actor,batch,sample|dict(external_sample_id=day,sampled_at=day),
            test|dict(external_sample_id=day,measured_at=day,result_value='0.25'))
        publish(imports,actor,other,preview(imports,actor,other,changed,'FINALIZE'))
        assert center(engine).detail(actor,alarm['id'])['state']==state
    engine.dispose()


def test_largest_combined_lab_delivery(database_url,tmp_path):
    class Local:
        def put(self,*,object_key,content,content_type):
            p=tmp_path/object_key
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(content)
        def get(self,*,object_key):
            return (tmp_path/object_key).read_bytes()
    state=setup(database_url,files=Local())
    engine,_,actor,imports,files,batch,sample,test,_=state
    started=perf_counter()
    names=[f'doc-{n}.pdf' for n in range(100)]
    rows=[sample|dict(external_sample_id=f'S{n}',sampling_context='SITE',source_note='证'*2000,
        report_filenames=json.dumps([names[n%100]])) for n in range(500)]
    records=[test|dict(external_sample_id=f'S{n}',external_test_id=f'T{j}',
        report_selected='TRUE' if j==0 else 'FALSE') for n in range(500) for j in range(4)]
    receive(imports,actor,batch,rows,records)
    sizes=[20_000_000]+[1_800_000]*98+[3_600_000]
    assert sum(sizes)==200_000_000
    for name,size in zip(names,sizes,strict=True):
        upload(state,name,PDF.replace(b'endobj',b' '*(size-len(PDF))+b'endobj'))
    queued(imports,actor,batch)
    assert imports.process_next('limit',lease_seconds=600)
    chosen=[r for page in range(1,26) for r in imports.samples(actor,batch['id'],page=page)['items']]
    assert len(chosen)==500 and all(r['related_test_count']==4 for r in chosen)
    staged=perf_counter()
    review=preview(imports,actor,batch,chosen)
    assert review['can_publish'],review['items'][0]
    key=str(uuid4())
    result=publish(imports,actor,batch,review,key)
    assert imports.operation(actor,key)['result']==result
    assert len({r['barcode'] for r in result['items']})==500
    assert imports.get(actor,batch['id'])['progress']['open']==500
    print('500/2000/100/200MB staging and publication seconds:', staged-started,perf_counter()-staged)
    engine.dispose()
