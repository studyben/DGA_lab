"""Laboratory-internal transaction materialization. No cross-module persistence."""
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
from sqlalchemy import text
from .imports import dumped
from .public import _snapshot
from .import_time import observed
from .workbench import (TestSubmission,TestType,QualifiedMeasurement,ResultQualifier,
    DgaResultInput,MoistureResultInput,BreakdownVoltageResultInput,FinalizationReportPolicy)


def submission(row):
    p=row['parsed_values']
    values={k:QualifiedMeasurement(ResultQualifier(v['qualifier']),Decimal(v['value']) if v['value'] is not None else None)
            for k,v in p['measurements'].items()}
    kind=TestType(p['test_type'])
    result=(DgaResultInput(**{k.lower():v for k,v in values.items()}) if kind==TestType.DGA else
            (MoistureResultInput if kind==TestType.MOISTURE else BreakdownVoltageResultInput)(next(iter(values.values()))))
    return TestSubmission(kind,UUID(p['method_version_id']),observed(p['temporal']['measured_at']),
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
    sampling=p['temporal']['sampled_at']
    asset=p['asset']
    provenance.update(sampling_time=sampling,verification='VERIFIED' if item['context'] else 'PHYSICAL_IDENTITY_ONLY',
        history_reason=item['history_reason'])
    snapshot=asdict(_snapshot(item['context'])) if item['context'] else dict(
        formal_asset_id=asset['id'],customer_id=None,customer_name='',site_id=None,
        site_name='历史归属未核实',site_location=None,location_kind='UNVERIFIED',equipment_path=[])
    c.execute(text("""INSERT INTO oil_samples(id,sample_number,barcode_value,identity_status,sampled_at,sampled_date,received_at,
      site_name,equipment_serial,notes,formal_asset_id,asset_snapshot,created_by,created_at,
      capture_channel,purpose,physical_received,import_provenance)
      VALUES(:id,:number,:number,'ASSOCIATED',:sampled,:day,:received,:site,:serial,:notes,:asset,CAST(:snapshot AS jsonb),
        :actor,:now,'BULK',:purpose,:physical,CAST(:provenance AS jsonb))"""),
      dict(id=sample_id,number=number,sampled=sampling['utc_instant'],day=sampling['business_date'] if sampling['precision']=='DATE' else None,
        received=datetime.fromisoformat(received) if received else None,site=snapshot['site_name'],
        serial=asset['serial_number'],notes=p.get('notes'),asset=UUID(asset['id']),
        snapshot=dumped(snapshot),actor=actor.user_id,now=now,purpose=batch['purpose'],
        physical=p['physical_received'],provenance=dumped(provenance)))
    for ordinal in range(1,p['container_count']+1):
        c.execute(text('INSERT INTO sample_containers(id,oil_sample_id,container_number,ordinal) VALUES(:id,:sample,:number,:ordinal)'),
            dict(id=uuid4(),sample=sample_id,number=f'{number}-C{ordinal:02d}',ordinal=ordinal))
    c.execute(text('''INSERT INTO laboratory_import_sample_sources
        (source_lab_id,external_sample_id,oil_sample_id,content_digest,created_at) VALUES(:source,:external,:sample,:digest,:now)'''),
        dict(source=p['source_lab_id'],external=p['external_sample_id'],sample=sample_id,digest=item['content_digest'],now=now))
    write_tests(bench,c,actor,batch,item,now,sample_id)
    return dict(id=sample_id,barcode_value=number,testing_status='OPEN',identity_status='ASSOCIATED',
        package_snapshot=None,capture_channel='BULK')


def write_tests(bench,c,actor,batch,item,now,sample_id):
    p=item['row']['parsed_values']
    for test in item['tests']:
        tp=test['parsed_values'];cmd=submission(test);test_id=uuid4()
        method=bench._method(c,cmd.method_version_id,cmd.test_type)
        bench._validate_submission(cmd,imported=True);bench._validate_configured_precision(cmd,method)
        previous=item.get('mapped',{}).get(tp['external_test_id'])
        if previous:
            test_id=previous['test_id']
            table=bench._result_table(TestType(previous['test_type']))
            c.execute(text(f'DELETE FROM {table} WHERE test_id=:id'),dict(id=test_id))
            c.execute(text("""UPDATE laboratory_tests SET method_version_id=:method,measured_at=:instant,
                measured_date=:day,instrument_name=:instrument,notes=:notes,updated_by=:actor,updated_at=:now
                WHERE id=:id AND oil_sample_id=:sample"""),
                dict(method=cmd.method_version_id,instant=tp['temporal']['measured_at']['utc_instant'],
                    day=None if isinstance(cmd.measured_at,datetime) else cmd.measured_at,
                    instrument=cmd.instrument_name,notes=cmd.notes,actor=actor.user_id,now=now,id=test_id,sample=sample_id))
        else:
            bench._insert_header(c,test_id,sample_id,actor,cmd,now)
        bench._replace_result(c,test_id,cmd)
        quality=dict(calibration=dict(status='NOT_LINKED'),instrument=None,
            qa_results=[dict(q,status='NOT_RUN') for q in method.qa_checks],
            warnings=test['publication_warnings'],source_qa=tp['source_evidence'].get('source_qa'))
        evidence=dict(tp['source_evidence'],measurement_time=tp['temporal']['measured_at'],source_note=tp.get('source_note'),external_test_id=tp['external_test_id'],
            source_lab_id=tp['source_lab_id'],source_lab_name=item['source']['display_name'],external_sample_id=p['external_sample_id'],source_unit=next(iter(tp['measurements'].values()))['unit'],source_kind=item['source']['source_kind'],row_id=test['id'],file_id=test['file_id'])
        c.execute(text('''UPDATE laboratory_tests SET analyst_user_id=NULL,source_evidence=CAST(:source AS jsonb),
            quality_snapshot=CAST(:quality AS jsonb),selected_for_report=:selected WHERE id=:id'''),
            dict(id=test_id,source=dumped(evidence),quality=dumped(quality),
                selected=tp['report_selection'] in ('SINGLE_CANDIDATE','EXPLICIT_SELECTED')))
        from .import_content import canonical_content
        key=canonical_content(batch['purpose'],item['row'],[test])
        if previous:
            c.execute(text("UPDATE laboratory_import_test_sources SET content_key=:key WHERE test_id=:id"),
                dict(key=key,id=test_id))
        else:
            c.execute(text("""INSERT INTO laboratory_import_test_sources(source_lab_id,external_sample_id,external_test_id,test_id,content_key)
                VALUES(:source,:sample,:external,:id,:key)"""),dict(source=p['source_lab_id'],sample=p['external_sample_id'],
                external=tp['external_test_id'],id=test_id,key=key))
