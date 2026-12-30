from datetime import datetime, timezone
from dga.assets.public import AssetDirectory
from dga.laboratory.public import SampleRegistry, ReceiveSample, SampleIdentityStatus
from dga.shared.auth.public import AuditTrail
from tests.test_sample_reception import reception_context, TRANSFORMER_ID
from tests.identity_seed import seed_legacy_user


def test_normal_reception_exposes_daily_physical_provenance(database_url):
    engine, identity, actor = reception_context(database_url)
    registry = SampleRegistry(engine, AssetDirectory(engine), AuditTrail())
    sample = registry.receive(actor, ReceiveSample(
        sampled_at=datetime(2025,6,1,tzinfo=timezone.utc),
        received_at=datetime(2025,6,2,tzinfo=timezone.utc),
        site_name='Prairie Sun', equipment_serial='TX-CURRENT-2002', notes=None, container_count=1,
        identity_status=SampleIdentityStatus.ASSOCIATED, formal_asset_id=TRANSFORMER_ID))
    assert sample.capture_channel == 'MANUAL'
    assert sample.purpose == 'DAILY'
    assert sample.physical_received is True
    assert sample.import_provenance is None
    assert sample.received_at is not None and len(sample.containers) == 1
    engine.dispose()


def test_analyst_can_enter_but_no_longer_finalize(database_url):
    engine, identity, actor = reception_context(database_url)
    seed_legacy_user(database_url, 'import-analyst', 'Import analyst', 'Synthetic analyst password 53!', ['analyst'])
    analyst = identity.login('import-analyst', 'Synthetic analyst password 53!').actor
    assert 'laboratory.write' in analyst.permissions
    assert 'laboratory.finalize' not in analyst.permissions
    assert 'laboratory.finalize' in actor.permissions
    engine.dispose()



def imported_fixture(database_url):
    """Seed a formal source record to exercise compatibility before the S2 writer exists."""
    import json
    from uuid import uuid4
    from sqlalchemy import text
    from tests.laboratory_import_fixtures import setup
    from tests.test_laboratory_workbench import make_workbench, RecordingObjectStore, _moisture
    engine, identity, actor, imports, files, batch, raw, test, method = setup(database_url)
    registry = SampleRegistry(engine, AssetDirectory(engine), AuditTrail())
    sample = registry.receive(actor, ReceiveSample(sampled_at=datetime(2025,6,1,tzinfo=timezone.utc),
        received_at=datetime(2025,6,2,tzinfo=timezone.utc),site_name='Prairie Sun',
        equipment_serial='TX-CURRENT-2002',notes=None,container_count=1,
        identity_status=SampleIdentityStatus.ASSOCIATED, formal_asset_id=TRANSFORMER_ID))
    bench = make_workbench(engine, RecordingObjectStore())
    record = bench.add_test(actor, sample.barcode_value, _moisture(method['id'],value='2'))
    provenance = dict(source_lab_id=str(uuid4()),source_kind='THIRD_PARTY',external_sample_id='OLD-001',purpose='HISTORICAL')
    with engine.begin() as c:
        c.execute(text('DELETE FROM sample_containers WHERE oil_sample_id=:id'),dict(id=sample.id))
        c.execute(text("UPDATE oil_samples SET capture_channel='BULK',purpose='HISTORICAL',physical_received=false,received_at=NULL,import_provenance=CAST(:source AS jsonb) WHERE id=:id"),dict(id=sample.id,source=json.dumps(provenance)))
        c.execute(text("UPDATE laboratory_tests SET analyst_user_id=NULL,source_evidence=CAST(:source AS jsonb) WHERE id=:id"),dict(id=record.id,source=json.dumps(dict(source_analyst=None,source_qa=None,source_instrument=None))))
    return engine, actor, bench, registry, sample, record, method


def test_source_fact_without_receipt_is_visible_without_system_pdf(database_url):
    from dga.laboratory.public import LaboratoryReports
    from dga.laboratory.trends import LaboratoryTrendSource
    from tests.test_laboratory_workbench import RecordingObjectStore
    engine, actor, bench, registry, sample, record, method = imported_fixture(database_url)
    loaded = registry.find_by_barcode(actor,sample.barcode_value)
    assert loaded.received_at is None and loaded.containers == ()
    finalized = bench.finalize(actor,sample.barcode_value)
    facts = bench.get_current_finalization(actor,sample.barcode_value)
    assert facts.state == 'AVAILABLE' and facts.schema_version == 3
    points = LaboratoryTrendSource(engine).finalized_measurements(actor, TRANSFORMER_ID)
    assert len(points) == 1 and points[0].result_origin == 'EXTERNAL_LAB'
    assert points[0].sampling_context_verification == 'VERIFIED'
    assert finalized.tests[0].analyst_user_id is None
    assert LaboratoryReports(engine,AuditTrail(),RecordingObjectStore()).claim_next_report('test-source',lease_seconds=30) is None
    bench.withdraw_finalization(actor,sample.barcode_value,'Synthetic source correction')
    assert LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID) == ()
    engine.dispose()


def test_source_original_cannot_be_relabelled_as_local_analyst(database_url):
    import pytest
    from dga.laboratory.public import LaboratoryError
    from tests.test_laboratory_workbench import _moisture
    engine, actor, bench, registry, sample, record, method = imported_fixture(database_url)
    with pytest.raises(LaboratoryError,match='import_source_requires_review'):
        bench.update_test(actor,sample.barcode_value,record.id,_moisture(method['id'],value='3'))
    assert bench.load(actor,sample.barcode_value).tests[0].analyst_user_id is None
    engine.dispose()


def test_local_retest_on_source_sample_retains_local_result_origin(database_url):
    from dga.laboratory.trends import LaboratoryTrendSource
    from tests.test_laboratory_workbench import _moisture
    engine, actor, bench, registry, sample, record, method = imported_fixture(database_url)
    local = bench.add_test(actor,sample.barcode_value,_moisture(method['id'],value='4'))
    bench.select_report_result(actor,sample.barcode_value,local.id)
    bench.finalize(actor,sample.barcode_value)
    point, = LaboratoryTrendSource(engine).finalized_measurements(actor, TRANSFORMER_ID)
    assert point.test_id == local.id and point.result_origin == 'LOCAL_LAB'
    engine.dispose()


def test_historical_imports_do_not_count_in_today_creation_metrics(database_url):
    from dga.laboratory.public import LaboratoryOperations
    engine, actor, bench, registry, sample, record, method = imported_fixture(database_url)
    ops = LaboratoryOperations(engine,registry,AssetDirectory(engine),AuditTrail())
    metrics = ops.dashboard(actor)['metrics']
    assert metrics['samples_created_total'] == 1
    assert metrics['samples_created_today'] == 0
    assert metrics['tests_created_today'] == 0
    engine.dispose()
