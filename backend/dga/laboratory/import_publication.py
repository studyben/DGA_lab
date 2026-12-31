"""Reviewable atomic publication of complete, verified laboratory source samples."""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from uuid import UUID
import json
from pydantic import ValidationError
from sqlalchemy import text
from dga.shared.auth.public import require_permission
from dga.assets.public import AssetQueryError
from .imports import dumped,digest,fail,ImportAction
from .errors import LaboratoryError
from .import_contracts import PublicationPreviewInput,PublishImport
from .import_jobs import ValidationJobs
from .import_tables import read_xlsx_tables,read_csv_pair,ImportFileError
from .import_pdf import is_pdf, fits_limits
from .import_validation import validate_tables
from .import_reconcile import mapping_for, assess_change, same_tests, apply_change
from .import_content import canonical_content
from .import_materialization import materialize,submission
from .public import SampleRegistry
from .reports import LaboratoryReports
from .workbench import LaboratoryWorkbench,FinalizationReportPolicy


class TransactionAssets:
    """Bind only public asset queries to the publication transaction."""
    def __init__(self,assets,connection): self.assets,self.connection=assets,connection
    def lookup_physical_transformer(self,actor,**values):
        return self.assets.lookup_physical_transformer(actor,connection=self.connection,**values)
    def resolve_sampling_context(self,actor,asset_id,**values):
        return self.assets.resolve_sampling_context(actor,asset_id,connection=self.connection,**values)


class Publication:
    def __init__(self,owner):
        self.o=owner
        self.bench=LaboratoryWorkbench(owner.engine,SampleRegistry(owner.engine,owner.assets,owner.audit),
            owner.audit,owner.files,LaboratoryReports(owner.engine,owner.audit,owner.files),clock=owner.clock)

    def authorize(self,c,actor,target):
        actor=self.o._authorize(c,actor)
        if target=='FINALIZE':
            require_permission(actor,'laboratory.finalize')
            actor=self.o.identity.authorize_current(c,actor,'laboratory.finalize')
        return actor

    def originals(self,actor,batch_id,*,for_publish=False):
        with self.o.engine.begin() as c:
            self.o._authorize(c,actor)
            batch=self.o._locked(c,batch_id,allow_cancelled=for_publish)
            if batch['cancelled_at']:
                # Return to the intent transaction so this refusal is recoverable.
                return None
            snapshot=ValidationJobs(self.o).snapshot(c,batch)
        if not fits_limits([f for f in snapshot['files'] if f['role']=='PDF']):
            fail('pdf_batch_limit',413)
        content={}
        for file in snapshot['files']:
            try: data=self.o.files.get(object_key=file['object_key'])
            except Exception: fail('object_storage_unavailable',503)
            if not isinstance(data,bytes) or len(data)!=file['byte_size'] or sha256(data).hexdigest()!=file['sha256']:
                fail('import_original_integrity_failed',503)
            if file['role']=='PDF':
                if not is_pdf(data): fail('import_original_integrity_failed',503)
                del data
            else:
                content[file['role']]=(file['id'],data)
        try:
            if snapshot['input_format']=='XLSX':
                fid,data=content['WORKBOOK'];tables=read_xlsx_tables(data,file_id=fid)
            else:
                sid,sd=content['SAMPLES'];tid,td=content['TESTS']
                tables=read_csv_pair(sd,td,sample_file_id=sid,test_file_id=tid)
        except (KeyError,ImportFileError): fail('import_not_ready',409)
        return snapshot,tables

    def plan(self,c,actor,batch_id,command,originals):
        o=self.o
        actor=self.authorize(c,actor,command.target)
        o.assets.lock_sampling_context(actor,c)
        catalog=o.configuration.import_catalog(actor,connection=c)
        batch=o._locked(c,batch_id)
        if batch['revision']!=command.expected_revision: fail('import_stale_revision',409)
        if not ValidationJobs(o).status(c,batch)['validation_current']: fail('import_not_ready',409)
        snapshot=ValidationJobs(o).snapshot(c,batch)
        if digest(snapshot)!=digest(originals[0]): fail('import_stale_revision',409)
        assets=TransactionAssets(o.assets,c)
        checked=validate_tables(originals[1],snapshot,catalog,assets,actor)
        samples={r['id']:r for r in checked['rows'] if r['sheet']=='油样信息'}
        if any(str(i) not in samples for i in command.sample_row_ids): fail('import_row_not_found',404)
        related=defaultdict(list)
        for r in checked['rows']:
            if r['sheet'] != '检测结果':
                continue
            for candidate in samples.values():
                # Invalid external_test_id must not detach a bad test from an otherwise valid sample.
                same_source = (r['source_lab_id'] is not None and r['source_lab_id'] == candidate['source_lab_id'])
                same_alias = r['parsed_values'].get('source_lab_key') == candidate['parsed_values'].get('source_lab_key')
                if r['sample_row_id'] == candidate['id'] or ((same_source or same_alias)
                        and r['external_sample_id'] is not None and r['external_sample_id'] == candidate['external_sample_id']):
                    related[candidate['id']].append(r)
        chosen=[samples[str(i)] for i in sorted(command.sample_row_ids,key=str)]
        for key in sorted({(r['source_lab_id'] or '')+'\0'+(r['external_sample_id'] or '') for r in chosen}):
            c.execute(text('SELECT pg_advisory_xact_lock(530053,hashtext(:key))'),{'key':key.replace('\0','|')})
        sources={s['source_lab_id']:s for s in snapshot['bindings']}
        prepared=[];public=[];warnings=[]
        seen_targets=set()
        for row in chosen:
            p=row['parsed_values'];tests=related[row['id']]
            errors=[i['code'] for r in [row,*tests] for i in r['issues'] if i['severity']=='ERROR']
            local_warnings=[dict(id=i['id'],code=i['id'],message=i['message']) for r in [row,*tests] for i in r['issues'] if i['severity']=='WARNING']
            context=None
            from .import_time import sampling_context
            declared={r['filename'] for r in p['reports']}
            evidence_files=[{k:v for k,v in f.items() if k!='object_key'} for f in snapshot['files']
                            if f['role']!='PDF' or f['filename'] in declared]
            if p.get('asset') and p['asset']['historical_context']['status']=='VERIFIED':
                context=sampling_context(assets,actor,UUID(p['asset']['id']),p['temporal']['sampled_at'])
            elif p.get('asset'):
                if not command.history_reason.strip():
                    errors.append('history_confirmation_required')
            else:
                errors.append('asset_identity_required')
            for t in tests:
                tp=t['parsed_values'];t['publication_warnings']=[dict(code=i['id'],message=i['message']) for i in t['issues'] if i['severity']=='WARNING']
                method=next((m for m in catalog['methods'] if m['id']==tp.get('method_version_id')),None)
                if method and method['configuration']:
                    for qa in method['configuration'].get('qa_checks',[]):
                        code=digest(dict(row=t['id'],method=method['id'],qa=qa))[:24]
                        warning=dict(code=code,message='来源 QA/QC 未提供结构化执行证据：'+qa['label'])
                        t['publication_warnings'].append(warning);local_warnings.append(dict(id=code,**warning))
            content=canonical_content(batch['purpose'],row,tests)
            mapping=c.execute(text('''SELECT * FROM laboratory_import_sample_sources
                WHERE source_lab_id=:source AND external_sample_id=:external'''),
                dict(source=row['source_lab_id'],external=row['external_sample_id'])).mappings().first()
            publication=c.execute(text('SELECT oil_sample_id,source_evidence FROM laboratory_import_publications WHERE batch_id=:batch AND row_id=:row'),
                dict(batch=batch['id'],row=row['id'])).mappings().first()
            if publication and (mapping is None or publication['oil_sample_id'] != mapping['oil_sample_id']):
                errors.append('published_row_identity_conflict')
            target=None;target_evidence=None;outcome='NEW';current_tests=[]
            if publication:
                prior=publication['source_evidence']
                if {f['id'] for f in prior['files'] if f['role']=='PDF'} != {f['id'] for f in evidence_files if f['role']=='PDF'}:
                    errors.append('published_pdf_conflict')
            mapped={}
            if mapping:
                target=dict(c.execute(text('SELECT * FROM oil_samples WHERE id=:id FOR UPDATE'),{'id':mapping['oil_sample_id']}).mappings().one())
                if command.link_barcode.strip() and command.link_barcode.strip().upper()!=target['barcode_value']:
                    errors.append('target_identity_mismatch')
            elif command.link_barcode:
                found=c.execute(text('SELECT * FROM oil_samples WHERE barcode_value=:barcode FOR UPDATE'),
                    dict(barcode=command.link_barcode.strip().upper())).mappings().first()
                if not found: errors.append('target_not_found')
                else: target=dict(found)
            if target:
                if target['id'] in seen_targets: errors.append('multiple_changes_to_target')
                seen_targets.add(target['id'])
                mapped=mapping_for(c,row)
                methods=self.bench._methods(c,target['id'])
                records=tuple(self.bench._record(c,r,methods) for r in c.execute(text("SELECT * FROM laboratory_tests WHERE oil_sample_id=:id AND record_status='ACTIVE' ORDER BY id"),{'id':target['id']}).mappings())
                current_tests=[asdict(r) for r in records]
                target_evidence=dict(sample=target,tests=current_tests,mappings=list(sorted(mapped)))
                if not mapping or (mapping['content_digest']!=content and not same_tests(batch,row,tests,mapped)):
                    outcome='CORRECT' if mapping else 'LINK'
                    assess_change(batch,row,tests,target,mapped,command,errors)
                    if command.target=='FINALIZE':
                        local_warnings.extend(dict(id=w['code'],code=w['code'],message=w['message'])
                            for record in records for w in (record.quality_snapshot or {}).get('warnings',[]))
                else:
                    outcome='FINALIZE_EXISTING' if command.target=='FINALIZE' and target['testing_status']=='OPEN' else 'SKIP'
                if outcome=='FINALIZE_EXISTING':
                    assessment=self.bench._assessment(target['identity_status'],records,target['package_snapshot'])
                    errors.extend(assessment.blocking_codes)
                    local_warnings.extend(dict(id=w['code'],code=w['code'],message=w['message']) for record in records for w in (record.quality_snapshot or {}).get('warnings',[]))
            warning_ids=sorted({w['id'] for w in local_warnings})
            warnings.extend(local_warnings)
            prepared.append(dict(mapped=mapped,row=row,tests=tests,context=context,history_reason=command.history_reason.strip() if context is None else None,source=sources.get(row['source_lab_id']),
                content_digest=content,target=target,outcome=outcome,warning_ids=warning_ids,target_evidence=target_evidence,
                files=evidence_files))
            public.append(dict(row_id=row['id'],external_sample_id=row['external_sample_id'],outcome=outcome,
                sample_id=str(target['id']) if target else None,barcode=target['barcode_value'] if target else None,
                incoming=[t['reviewed_values'] for t in tests] if target else [],test_count=len(tests),errors=sorted(set(errors)),warning_ids=warning_ids,current_tests=current_tests))
        payload=dict(change_reason=command.change_reason,link_barcode=command.link_barcode,history_reason=command.history_reason,revision=batch['revision'],sample_row_ids=[str(i) for i in command.sample_row_ids],target=command.target,
            items=public,warnings=list({w['id']:w for w in warnings}.values()),warning_ids=sorted({w['id'] for w in warnings}),
            can_publish=not any(i['errors'] for i in public),counts=dict(selected_samples=len(public),
                new_samples=sum(i['outcome']=='NEW' for i in public),skipped=sum(i['outcome']=='SKIP' for i in public)))
        payload=json.loads(dumped(payload))
        payload['preview_digest']=digest(dict(public=payload,snapshot=snapshot,catalog=catalog,
            contexts=[asdict(i['context']) if i['context'] else None for i in prepared],targets=[i['target_evidence'] for i in prepared]))
        return actor,batch,prepared,payload

    def preview(self,actor,batch_id,**values):
        try: command=PublicationPreviewInput(**values)
        except ValidationError: fail('invalid_import_input')
        originals=self.originals(actor,batch_id)
        with self.o.engine.begin() as c:
            return self.plan(c,actor,batch_id,command,originals)[3]

    def publish(self,actor,batch_id,*,idempotency_key,**values):
        o=self.o
        try: command=PublishImport(**values)
        except ValidationError: fail('invalid_import_input')
        payload=dict(batch_id=str(o._uuid(batch_id)),**command.model_dump(mode='json'))
        for field in ('history_reason','change_reason','link_barcode'):
            if not payload[field]: payload.pop(field)
        # Completed intents remain queryable without requiring source bytes to be available again.
        with o.engine.begin() as c:
            self.authorize(c,actor,command.target)
            key,fingerprint,old=o._intent(c,actor,idempotency_key,'PUBLISH',payload)
            if old:
                if old['state']=='REJECTED': fail(old['result']['code'],old['result']['status'])
                return old['result']
        originals=self.originals(actor,batch_id,for_publish=True)
        rejected=None;result=None
        with o.engine.begin() as c:
            actor=self.authorize(c,actor,command.target)
            key,fingerprint,old=o._intent(c,actor,idempotency_key,'PUBLISH',payload)
            if old:
                if old['state']=='REJECTED': fail(old['result']['code'],old['result']['status'])
                return old['result']
            try:
                with c.begin_nested():
                    if originals is None:
                        fail('import_cancelled',409)
                    actor,batch,items,review=self.plan(c,actor,batch_id,command,originals)
                    if review['preview_digest']!=command.preview_digest: fail('import_preview_changed',409)
                    if not review['can_publish']: fail('import_publication_blocked',409)
                    if set(command.acknowledged_warning_ids)!=set(review['warning_ids']): fail('warnings_not_acknowledged')
                    now=o.clock();results=[]
                    for item in items:
                        target=item['target']
                        if target is None: target=materialize(o,self.bench,c,actor,batch,item,now)
                        outcome='IMPORTED' if item['outcome']=='NEW' else 'SKIPPED'
                        evidence=dict(history_reason=item['history_reason'],sample=item['row']['reviewed_values'],
                            tests=[t['reviewed_values'] for t in item['tests']],files=item['files'])
                        if item['outcome'] in ('CORRECT','LINK'):
                            evidence=apply_change(c,self.bench,actor,batch,item,now,command.change_reason)
                            outcome='UPDATED'
                        if command.target=='FINALIZE' and target['testing_status']=='OPEN':
                            self.bench._finalize_in_transaction(c,actor,target,tuple(command.acknowledged_warning_ids),FinalizationReportPolicy.NO_REQUEST)
                            outcome='FINALIZED'
                        c.execute(text('''INSERT INTO laboratory_import_publications(batch_id,row_id,oil_sample_id,source_evidence,published_by,published_at)
                            VALUES(:batch,:row,:sample,CAST(:source AS jsonb),:actor,:now) ON CONFLICT(batch_id,row_id) DO NOTHING'''),
                            dict(batch=batch['id'],row=item['row']['id'],sample=target['id'],source=dumped(evidence),actor=actor.user_id,now=now))
                        results.append(dict(row_id=item['row']['id'],sample_id=str(target['id']),barcode=target['barcode_value'],outcome=outcome))
                    remaining=c.execute(text('''SELECT count(*) FROM lab_import_rows r WHERE batch_id=:batch AND sheet='油样信息'
                        AND parsed_values->>'_validation_job_id'=:job AND NOT EXISTS
                        (SELECT 1 FROM laboratory_import_publications p WHERE p.batch_id=r.batch_id AND p.row_id=r.id)'''),
                        dict(batch=batch['id'],job=str(batch['current_job_id']))).scalar_one()
                    c.execute(text('UPDATE lab_import_batches SET business_state=:state,updated_by=:actor,updated_at=:now WHERE id=:id'),
                        dict(id=batch['id'],state='PARTIAL' if remaining or batch['summary'].get('unassigned_test_count') else 'COMPLETE',actor=actor.user_id,now=now))
                    result=dict(batch_id=str(batch['id']),target=command.target,items=results)
                    if command.change_reason: result['change_reason']=command.change_reason
                    if command.history_reason: result['history_reason']=command.history_reason
                    o._complete(c,actor,key,'PUBLISH',payload,fingerprint,batch['id'],result)
                    o.audit.append(c,actor,ImportAction.PUBLISHED,entity_id=batch['id'],details=result)
            except LaboratoryError as error:
                rejected=dict(code=error.code,status=error.status,details=error.details)
                operation_id=o._complete(c,actor,key,'PUBLISH',payload,fingerprint,None,rejected,state='REJECTED')
                o.audit.append(c,actor,ImportAction.PUBLISHED,entity_id=operation_id,result='FAILURE',details=dict(code=error.code))
        if rejected: raise LaboratoryError(rejected['code'],rejected['status'],details=rejected['details'])
        return result
