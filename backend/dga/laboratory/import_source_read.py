"""Authorized formal-source read projection; staging access is not granted to readers."""
from hashlib import sha256
from sqlalchemy import text
from .imports import dumped,fail,ImportAction
import json


class PublishedSources:
    def __init__(self,owner): self.o=owner

    def sources(self,actor,barcode):
        with self.o.engine.begin() as c:
            self.o.identity.authorize_current(c,actor,'laboratory.read')
            sample=c.execute(text('SELECT id,import_provenance FROM oil_samples WHERE barcode_value=:barcode'),
                {'barcode':barcode.strip().upper()}).mappings().first()
            if sample is None: fail('sample_not_found',404)
            rows=c.execute(text('''SELECT batch_id,row_id,source_evidence,published_by,published_at
                FROM laboratory_import_publications WHERE oil_sample_id=:id ORDER BY published_at,batch_id,row_id'''),
                {'id':sample['id']}).mappings().all()
            publications=json.loads(dumped([dict(r) for r in rows]))
            for publication in publications:
                files = publication['source_evidence'].get('files', [])
                metadata = c.execute(text('''SELECT id,filename,content_type FROM lab_import_files
                    WHERE batch_id=:batch AND id=ANY(:ids) AND state='RECEIVED' '''),
                    dict(batch=publication['batch_id'], ids=[self.o._uuid(f['id']) for f in files])).mappings()
                by_id = {str(f['id']): f for f in metadata}
                for evidence in files:
                    file = by_id.get(evidence['id'])
                    if not file: fail('import_file_not_found',404)
                    evidence.update(filename=file['filename'],content_type=file['content_type'])
            changes=[dict(r) for r in c.execute(text('''SELECT batch_id,row_id,decision,actor_id,changed_at
                FROM lab_source_changes WHERE oil_sample_id=:id ORDER BY changed_at,id'''),dict(id=sample['id'])).mappings()]
            return json.loads(dumped(dict(provenance=sample['import_provenance'],publications=publications,changes=changes)))

    def original(self,actor,barcode,file_id):
        file_id=self.o._uuid(file_id)
        with self.o.engine.begin() as c:
            self.o.identity.authorize_current(c,actor,'laboratory.read')
            row=c.execute(text('''SELECT f.* FROM lab_import_files f WHERE f.id=:file AND f.state='RECEIVED' AND EXISTS(
                SELECT 1 FROM laboratory_import_publications p JOIN oil_samples s ON s.id=p.oil_sample_id,
                    jsonb_array_elements(p.source_evidence->'files') evidence
                WHERE s.barcode_value=:barcode AND evidence->>'id'=f.id::text AND p.batch_id=f.batch_id)'''),
                dict(file=file_id,barcode=barcode.strip().upper())).mappings().first()
            if row is None: fail('import_file_not_found',404)
        try: content=self.o.files.get(object_key=row['object_key'])
        except Exception: fail('object_storage_unavailable',503)
        if not isinstance(content,bytes) or len(content)!=row['byte_size'] or sha256(content).hexdigest()!=row['sha256']:
            fail('object_storage_unavailable',503)
        with self.o.engine.begin() as c:
            self.o.identity.authorize_current(c,actor,'laboratory.read')
            self.o.audit.append(c,actor,ImportAction.SOURCE,entity_id=file_id)
        return dict(content=content,filename=row['filename'],content_type=row['content_type'])
