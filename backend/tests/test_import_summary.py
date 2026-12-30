from concurrent.futures import ThreadPoolExecutor

import pytest

from dga.laboratory.public import LaboratoryError, LaboratoryReports, StaleReportClaim
from dga.laboratory.report_worker import ReportWorker
from dga.laboratory.trends import LaboratoryTrendSource
from dga.shared.auth.public import AuditTrail
from tests.test_laboratory_import_publication import prepared, preview, publish
from tests.test_laboratory_reports import MemoryFileStore
from tests.test_laboratory_workbench import make_workbench
from tests.test_sample_reception import TRANSFORMER_ID


def imported(database_url, target='FINALIZE'):
    state, rows = prepared(database_url)
    engine, _, actor, imports, _, batch, *_ = state
    receipt = publish(imports, actor, batch, preview(imports, actor, batch, rows, target))
    store = MemoryFileStore()
    reports = LaboratoryReports(engine, AuditTrail(), store)
    return state, reports, store, receipt['items'][0]['barcode']


def test_concurrent_summary_requests_queue_one_frozen_adopted_result(database_url):
    (engine, identity, actor, *_), reports, _, barcode = imported(database_url)
    status = reports.get_report_by_barcode(actor, barcode)
    assert status.unavailable_reason == 'report_not_requested'
    assert reports.claim_next_report('empty', lease_seconds=30) is None
    source = LaboratoryTrendSource(engine)
    before = source.finalized_measurements(actor, TRANSFORMER_ID)
    assert len(before) == 1
    assert status.summary_key
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(reports.request_summary, actor, barcode, status.summary_key) for _ in range(2)]
        first, second = [f.result() for f in futures]
    assert first.state == second.state == 'QUEUED'
    assert first.requested_at == second.requested_at
    claim = reports.claim_next_report('worker', lease_seconds=30)
    assert claim.finalization_token == before[0].finalization_token
    assert reports.request_summary(actor, barcode, status.summary_key).state == 'GENERATING'
    assert reports.claim_next_report('duplicate', lease_seconds=30) is None
    assert source.finalized_measurements(actor, TRANSFORMER_ID) == before
    actions = [event['action_code'] for event in identity.audit_events(actor)]
    assert actions.count('LAB_SUMMARY_REQUESTED') == 1
    engine.dispose()


def test_summary_request_http_authorization_csrf_and_currentness(database_url):
    from fastapi.testclient import TestClient
    from dga.main import create_app
    from dga.shared.config import Settings
    from tests.identity_seed import seed_legacy_user
    from tests.test_sample_reception import CHANGED_PASSWORD

    (engine, identity, admin, *_), reports, store, barcode = imported(database_url)
    seed_legacy_user(database_url, 'summary-reader', 'Summary reader', 'Initial summary password 55!', ['analyst'])
    identity.change_password(identity.login('summary-reader', 'Initial summary password 55!').token,
                             'Initial summary password 55!', CHANGED_PASSWORD)
    settings = Settings(database_url=database_url, cookie_secure=False, auth_allowed_origins='http://testserver')
    root = '/api/laboratory/reports/by-barcode/' + barcode
    origin = {'Origin': 'http://testserver'}
    with TestClient(create_app(settings, file_store=store)) as client:
        for name, expected in [('summary-reader', 403), ('reception-admin', 200)]:
            login = client.post('/api/auth/login', headers=origin, json=dict(username=name, password=CHANGED_PASSWORD))
            headers = origin | {'X-CSRF-Token': login.json()['csrf_token']}
            key = client.get(root).json()['summary_key']
            payload = {'summary_key': key}
            assert client.post(root+'/summary', headers=origin, json=payload).status_code == 403
            result = client.post(root+'/summary', headers=headers, json=payload)
            assert result.status_code == expected, result.text
            if expected == 403:
                assert reports.get_report_by_barcode(admin, barcode).unavailable_reason == 'report_not_requested'
            else:
                assert result.json()['state'] == 'QUEUED'
                assert client.post(root+'/summary', headers=headers, json={}).status_code == 422
            client.cookies.clear()
    engine.dispose()


def test_generated_pdf_cites_external_adopted_evidence_and_retry_keeps_analysis(database_url):
    from reportlab.lib.rl_accel import escapePDF
    (engine, identity, actor, *_), reports, files, barcode = imported(database_url)
    key = reports.get_report_by_barcode(actor, barcode).summary_key
    reports.request_summary(actor, barcode, key)
    files.fail_put = True
    worker = ReportWorker(reports, files)
    assert worker.process_one('fail')
    assert reports.request_summary(actor, barcode, key).state == 'FAILED'
    assert len(LaboratoryTrendSource(engine).finalized_measurements(actor, TRANSFORMER_ID)) == 1
    files.fail_put = False
    reports.retry_report(actor, barcode, summary_key=key)
    assert worker.process_one('retry')
    pdf = reports.read_report_file(actor, barcode).content
    assert pdf.startswith(b'%PDF-')
    actions = [event['action_code'] for event in identity.audit_events(actor)]
    assert actions.count('LAB_REPORT_DOWNLOADED') == 1
    assert actions.count('REPORT_GENERATION_RETRIED') == 1
    for literal in ('系统汇总报告', '第三方实验室', 'Explicit source', '00017', 'T-0001',
                    'Original source scientist', 'Source evidence only', 'Source instrument',
                    '原始来源', 'test evidence', '已核实', '1.230000 TEST-UNIT', 'Supplied source method'):
        assert escapePDF(literal.encode('utf-16-be')).encode('latin1') in pdf, literal
    assert reports.request_summary(actor, barcode, key).state == 'READY'
    assert not worker.process_one('no-duplicate')
    engine.dispose()


def test_summary_trace_and_withdrawal_never_retarget_a_request(database_url):
    (engine, _, actor, *_), reports, files, barcode = imported(database_url, 'OPEN')
    bench = make_workbench(engine, files)
    assert not reports.get_report_by_barcode(actor, barcode).summary_key
    warnings = bench.load(actor, barcode).finalization_assessment.warning_codes
    bench.finalize(actor, barcode, warnings)
    status = reports.get_report_by_barcode(actor, barcode)
    assert status.trace['asset_id'] == str(TRANSFORMER_ID)
    assert status.trace['sample']['row_number'] == 2
    adopted, = status.trace['adopted']
    assert adopted['row_number'] == 2 and adopted['external_test_id'] == 'T-0001'
    assert adopted['test_id'] == str(bench.load(actor, barcode).tests[0].id)
    reports.request_summary(actor, barcode, status.summary_key)
    late = reports.claim_next_report('late', lease_seconds=30)
    bench.withdraw_finalization(actor, barcode, 'Replace selected results')
    with pytest.raises(LaboratoryError, match='summary_not_current'):
        reports.request_summary(actor, barcode, status.summary_key)
    bench.finalize(actor, barcode, warnings)
    current = reports.get_report_by_barcode(actor, barcode)
    assert current.unavailable_reason == 'report_not_requested'
    with pytest.raises(LaboratoryError, match='summary_not_current'):
        reports.request_summary(actor, barcode, status.summary_key)
    reports.request_summary(actor, barcode, current.summary_key)
    with pytest.raises(StaleReportClaim):
        reports.complete_report(late, object_key='old.pdf', content_sha256='c'*64, byte_size=7,
                                generated_at=late.started_at)
    assert reports.get_report_by_barcode(actor, barcode).state == 'QUEUED'
    with pytest.raises(LaboratoryError, match='report_not_ready'):
        reports.read_report_file(actor, barcode)
    engine.dispose()


def test_stale_reader_and_previous_summary_cannot_operate_on_new_finalization(database_url):
    from tests.identity_seed import seed_legacy_user
    from dga.shared.auth.public import IdentityError
    from tests.test_sample_reception import CHANGED_PASSWORD, INITIAL_PASSWORD

    (engine, identity, actor, *_), reports, files, barcode = imported(database_url)
    member = seed_legacy_user(database_url, 'summary-manager', 'Manager', INITIAL_PASSWORD, ['lab_admin'])
    login = identity.login('summary-manager', INITIAL_PASSWORD)
    manager = identity.change_password(login.token, INITIAL_PASSWORD, CHANGED_PASSWORD).actor
    old = reports.get_report_by_barcode(manager, barcode).summary_key
    identity.set_status(actor, member, 'DISABLED')
    with pytest.raises(IdentityError):
        reports.request_summary(manager, barcode, old)
    with pytest.raises(IdentityError):
        reports.get_report_by_barcode(manager, barcode)
    reports.request_summary(actor, barcode, old)
    worker = ReportWorker(reports, files)
    assert worker.process_one('ready')
    with pytest.raises(IdentityError):
        reports.read_report_file(manager, barcode)
    bench = make_workbench(engine, files)
    bench.withdraw_finalization(actor, barcode, 'Recheck')
    warnings = bench.load(actor, barcode).finalization_assessment.warning_codes
    bench.finalize(actor, barcode, warnings)
    new = reports.get_report_by_barcode(actor, barcode).summary_key
    reports.request_summary(actor, barcode, new)
    def broken(snapshot, generated_at):
        raise ValueError('render failed')
    assert ReportWorker(reports, files, broken).process_one('renderer')
    assert reports.get_report_by_barcode(actor, barcode).error_code == 'report_generation_failed'
    with pytest.raises(LaboratoryError, match='summary_not_current'):
        reports.retry_report(actor, barcode, summary_key=old)
    reports.retry_report(actor, barcode, summary_key=new)
    assert worker.process_one('ready-again')
    with pytest.raises(LaboratoryError, match='summary_not_current'):
        reports.read_report_file(actor, barcode, summary_key=old)
    assert reports.read_report_file(actor, barcode, summary_key=new).content.startswith(b'%PDF')
    engine.dispose()


def test_legacy_import_without_row_locators_stays_readable(database_url):
    from tests.test_import_publication_compatibility import imported_fixture
    from reportlab.lib.rl_accel import escapePDF

    engine, actor, bench, _, sample, *_ = imported_fixture(database_url)
    barcode = sample.barcode_value
    bench.finalize(actor, barcode)
    files = MemoryFileStore()
    reports = LaboratoryReports(engine, AuditTrail(), files)
    current = reports.get_report_by_barcode(actor, barcode)
    assert current.trace['sample'].get('row_number') is None
    reports.request_summary(actor, barcode, current.summary_key)
    assert ReportWorker(reports, files).process_one('legacy')
    pdf = reports.read_report_file(actor, barcode).content
    for text in ('第三方实验室', '未提供', '原分析员', '来源仪器', '来源质量资料'):
        assert escapePDF(text.encode('utf-16-be')).encode('latin1') in pdf
    engine.dispose()


def test_local_retest_is_not_attributed_to_external_lab(database_url):
    from reportlab.lib.rl_accel import escapePDF
    from tests.test_laboratory_workbench import _moisture
    (engine, _, actor, _, _, _, _, _, method), reports, files, barcode = imported(database_url, 'OPEN')
    bench = make_workbench(engine, files)
    retest = bench.add_test(actor, barcode, _moisture(method['id'], value='4'))
    bench.select_report_result(actor, barcode, retest.id)
    bench.finalize(actor, barcode, bench.load(actor, barcode).finalization_assessment.warning_codes)
    status = reports.get_report_by_barcode(actor, barcode)
    adopted, = status.trace['adopted']
    assert adopted['origin'] == 'LOCAL_LAB' and not adopted['imported']
    reports.request_summary(actor, barcode, status.summary_key)
    assert ReportWorker(reports, files).process_one('local')
    pdf = reports.read_report_file(actor, barcode).content
    def encoded(value):
        return escapePDF(value.encode('utf-16-be')).encode('latin1')
    assert encoded('本实验室复测') in pdf and encoded('4.000000 TEST-UNIT') in pdf
    assert encoded('Original source scientist') not in pdf
    assert encoded('1.230000 TEST-UNIT') not in pdf
    engine.dispose()
