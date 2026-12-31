from datetime import date, datetime, timezone
from dataclasses import replace
import pytest
from dga.assets.public import AssetDirectory, AssetQueryError
from dga.laboratory.public import LaboratoryTrendSource
from dga.condition_analysis.public import TransformerTrends, TrendQuery
from tests.test_laboratory_import_publication import prepared, preview, publish, TRANSFORMER_ID
from tests.laboratory_import_fixtures import setup, receive, queued
from tests.test_laboratory_workbench import make_workbench, RecordingObjectStore


def test_sampling_period_must_be_covered(database_url):
    engine, _, actor, *_ = setup(database_url)
    assets = AssetDirectory(engine)
    day = date(2025, 6, 1)
    assert assets.resolve_sampling_context(actor, TRANSFORMER_ID, sampled_at=day).site_name
    with pytest.raises(AssetQueryError):
        assets.resolve_sampling_context(actor, TRANSFORMER_ID, sampled_at=date(1901, 5, 1))
    engine.dispose()


def test_overlapping_business_day_keeps_numeric_facts_without_order(database_url):
    (engine, _, actor, imports, _, batch, *_), rows = prepared(database_url)
    publish(imports, actor, batch, preview(imports, actor, batch, rows, 'FINALIZE'))
    point, = LaboratoryTrendSource(engine).finalized_measurements(actor, TRANSFORMER_ID)
    class Mixed:
        def finalized_measurements(self, *args):
            return point, replace(point, sampled_at=date(2025, 6, 1), sampled_at_precision='DATE')
    trend = TransformerTrends(AssetDirectory(engine), Mixed()).query(actor, TRANSFORMER_ID,
        TrendQuery(test_type=point.test_type, analyte=point.analyte))
    assert trend['numeric_count'] == 2 and trend['statistics']['mean']['value'] == point.value
    assert trend['latest'] is None and trend['latest_time_tied']
    assert trend['statistics']['delta']['reason'] == 'uncertain_order'
    assert trend['statistics']['regression_slope']['reason'] == 'date_precision'
    engine.dispose()


@pytest.mark.parametrize("day", ["2025-06-01","1901-06-01"])
def test_publish_date_only_with_explicit_history_review(database_url,day):
    engine, _, actor, imports, _, batch, sample, test, _ = setup(database_url)
    sample.update(sampled_at=day,sampling_context='SITE')
    receive(imports,actor,batch,[sample],[test])
    queued(imports,actor,batch)
    imports.process_next('date-review')
    rows=imports.samples(actor,batch['id'])['items']
    review=preview(imports,actor,batch,rows,'FINALIZE')
    decision={}
    if day.startswith('19'):
        assert 'history_confirmation_required' in review['items'][0]['errors']
        decision=dict(history_reason='Confirmed physical nameplate only')
        review=imports.publication_preview(actor,batch['id'],expected_revision=review['revision'],
            sample_row_ids=review['sample_row_ids'],target='FINALIZE',**decision)
    assert review['can_publish'], review['items']
    from uuid import uuid4
    result=imports.publish(actor,batch['id'],idempotency_key=str(uuid4()),expected_revision=review['revision'],
        sample_row_ids=review['sample_row_ids'],target='FINALIZE',preview_digest=review['preview_digest'],
        acknowledged_warning_ids=review['warning_ids'],**decision)
    bench=make_workbench(engine,RecordingObjectStore())
    loaded=bench.load(actor,result['items'][0]['barcode'])
    assert loaded.sample.sampled_at == date.fromisoformat(day)
    assert loaded.tests[0].measured_at == date(2026,1,16)
    point,=LaboratoryTrendSource(engine).finalized_measurements(actor,TRANSFORMER_ID)
    assert point.sampled_at==loaded.sample.sampled_at and point.measured_at_precision=='DATE'
    assert point.sampling_time['utc_instant'] is None
    assert point.sampling_context_verification==('PHYSICAL_IDENTITY_ONLY' if decision else 'VERIFIED')
    if decision:
        assert not point.sampling_context['site_id'] and not point.sampling_context['equipment_path']
    engine.dispose()


def test_date_outside_representable_window_is_a_row_error():
    from dga.laboratory.import_time import decode_time
    for day in ('0001-01-01','9999-12-31'):
        assert decode_time(day)['issue_codes']==['timestamp_invalid']
