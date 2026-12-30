"""Laboratory-internal transaction materialization. No cross-module persistence."""
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
from sqlalchemy import text
from .imports import dumped
from .public import _snapshot
from .workbench import (TestSubmission,TestType,QualifiedMeasurement,ResultQualifier,
    DgaResultInput,MoistureResultInput,BreakdownVoltageResultInput,FinalizationReportPolicy)


def submission(row):
    p=row['parsed_values']
    values={k:QualifiedMeasurement(ResultQualifier(v['qualifier']),Decimal(v['value']) if v['value'] is not None else None)
            for k,v in p['measurements'].items()}
    kind=TestType(p['test_type'])
    result=(DgaResultInput(**{k.lower():v for k,v in values.items()}) if kind==TestType.DGA else
            (MoistureResultInput if kind==TestType.MOISTURE else BreakdownVoltageResultInput)(next(iter(values.values()))))
    return TestSubmission(kind,UUID(p['method_version_id']),datetime.fromisoformat(p['temporal']['measured_at']['utc_instant']),
        p['source_evidence'].get('source_instrument'),p.get('notes'),result)


def materialize(owner,bench,c,actor,batch,item,now):
    row=item['row'];p=row['parsed_values'];sample_id=uuid4()
    received=p['temporal']['received_at']['utc_instant']
    sequence=c.execute(text("SELECT nextval('oil_sample_number_seq')")).scalar_one()
    number=f"DGA-{now.astimezone(ZoneInfo('America/Chicago')):%Y%m%d}-{sequence:06d}"
    provenance=dict(batch_id=str(batch['id']),row_id=row['id'],source_lab_id=p['source_lab_id'],
        external_sample_id=p['external_sample_id'],source_lab_name=item['source']['display_name'],
        source_kind=item['source']['source_kind'],purpose=batch['purpose'],source_note=p.get('source_note'),
        source_values=row['reviewed_values'],file_id=row['file_id'],files=item['files'])
    snapshot=asdict(_snapshot(item['context']))
    c.execute(text("""INSERT INTO oil_samples(id,sample_number,barcode_value,identity_status,sampled_at,received_at,
      site_name,equipment_serial,notes,formal_asset_id,asset_snapshot,created_by,created_at,
      capture_channel,purpose,physical_received,import_provenance)
      VALUES(:id,:number,:number,'ASSOCIATED',:sampled,:received,:site,:serial,:notes,:asset,CAST(:snapshot AS jsonb),
        :actor,:now,'BULK',:purpose,:physical,CAST(:provenance AS jsonb))"""),
      dict(id=sample_id,number=number,sampled=datetime.fromisoformat(p['temporal']['sampled_at']['utc_instant']),
        received=datetime.fromisoformat(received) if received else None,site=item['context'].site_name,
        serial=item['context'].asset.serial_number,notes=p.get('notes'),asset=item['context'].asset.id,
        snapshot=dumped(snapshot),actor=actor.user_id,now=now,purpose=batch['purpose'],
        physical=p['physical_received'],provenance=dumped(provenance)))
    for ordinal in range(1,p['container_count']+1):
        c.execute(text('INSERT INTO sample_containers(id,oil_sample_id,container_number,ordinal) VALUES(:id,:sample,:number,:ordinal)'),
            dict(id=uuid4(),sample=sample_id,number=f'{number}-C{ordinal:02d}',ordinal=ordinal))
    c.execute(text('''INSERT INTO laboratory_import_sample_sources
        (source_lab_id,external_sample_id,oil_sample_id,content_digest,created_at) VALUES(:source,:external,:sample,:digest,:now)'''),
        dict(source=p['source_lab_id'],external=p['external_sample_id'],sample=sample_id,digest=item['content_digest'],now=now))
    for test in item['tests']:
        tp=test['parsed_values'];cmd=submission(test);test_id=uuid4()
        method=bench._method(c,cmd.method_version_id,cmd.test_type)
        bench._validate_submission(cmd);bench._validate_configured_precision(cmd,method)
        bench._insert_header(c,test_id,sample_id,actor,cmd,now)
        bench._replace_result(c,test_id,cmd)
        quality=dict(calibration=dict(status='NOT_LINKED'),instrument=None,
            qa_results=[dict(q,status='NOT_RUN') for q in method.qa_checks],
            warnings=test['publication_warnings'],source_qa=tp['source_evidence'].get('source_qa'))
        evidence=dict(tp['source_evidence'],source_note=tp.get('source_note'),external_test_id=tp['external_test_id'],
            source_lab_id=tp['source_lab_id'],source_kind=item['source']['source_kind'],row_id=test['id'],file_id=test['file_id'])
        c.execute(text('''UPDATE laboratory_tests SET analyst_user_id=NULL,source_evidence=CAST(:source AS jsonb),
            quality_snapshot=CAST(:quality AS jsonb),selected_for_report=:selected WHERE id=:id'''),
            dict(id=test_id,source=dumped(evidence),quality=dumped(quality),
                selected=tp['report_selection'] in ('SINGLE_CANDIDATE','EXPLICIT_SELECTED')))
        c.execute(text('''INSERT INTO laboratory_import_test_sources(source_lab_id,external_sample_id,external_test_id,test_id)
            VALUES(:source,:sample,:external,:id)'''),dict(source=p['source_lab_id'],sample=p['external_sample_id'],external=tp['external_test_id'],id=test_id))
    return dict(id=sample_id,barcode_value=number,testing_status='OPEN',identity_status='ASSOCIATED',
        package_snapshot=None,capture_channel='BULK')
