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
