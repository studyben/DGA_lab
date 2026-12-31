"""Paged read model for current or explicitly stale staged validation evidence."""
import json
from sqlalchemy import text
from .imports import dumped,fail
from .import_jobs import ValidationJobs


class ImportPreview:
    def __init__(self,owner): self.o=owner

    def context(self,c,actor,batch_id):
        self.o._authorize(c,actor)
        batch=c.execute(text('SELECT * FROM lab_import_batches WHERE id=:id FOR SHARE'),
            {'id':self.o._uuid(batch_id)}).mappings().first()
        if not batch: fail('import_not_found',404)
        state=ValidationJobs(self.o).status(c,batch)
        result_id=str(batch['current_job_id']) if state['validation_current'] else batch['summary'].get('last_job_id')
        result=None
        if result_id:
            result=c.execute(text('SELECT * FROM lab_import_jobs WHERE id=:id AND batch_id=:batch'),
                dict(id=self.o._uuid(result_id),batch=batch['id'])).mappings().first()
        return batch,state,result

    @staticmethod
    def page(value):
        if type(value) is not int or not 1<=value<=100000: fail('invalid_import_input')
        return value

    @staticmethod
    def row(row,stale):
        result=json.loads(dumped(dict(row)))
        parsed=result['parsed_values'] or {}
        parsed.pop('_validation_job_id',None)
        parsed.pop('review_digest',None)
        result['parsed_values']=parsed
        result['reviewed_values']={**result['raw_values'],**result['overrides']}
        result['stale']=stale
        result['related_test_count']=parsed.get('related_test_count',0)
        counts={key:sum(x['severity']==key for x in result['issues']) for key in ('ERROR','WARNING','INFO')}
        counts['ERROR']+=parsed.get('related_error_count',0)
        counts['WARNING']+=parsed.get('related_warning_count',0)
        counts['INFO']+=parsed.get('related_info_count',0)
        result['issue_counts']=counts
        return result

    def rows(self,c,batch,result,*,sheet,page=1,sample_id=None,unassigned=False,severity=None,disposition=None,current=True):
        if result is None: return dict(items=[],total=0,page=page,page_size=20)
        if severity not in (None,'ERROR','WARNING','INFO'): fail('invalid_import_input')
        params=dict(batch=batch['id'],job=str(result['id']),sheet=sheet,offset=(page-1)*20,
            parent=sample_id,unassigned=unassigned,severity=severity)
        where="""r.batch_id=:batch AND r.sheet=:sheet AND r.parsed_values->>'_validation_job_id'=:job
            AND (CAST(:parent AS uuid) IS NULL OR r.sample_row_id=:parent)
            AND (NOT :unassigned OR r.sample_row_id IS NULL)
            AND (CAST(:severity AS text) IS NULL OR EXISTS(SELECT 1 FROM jsonb_array_elements(r.issues) i
                WHERE i->>'severity'=:severity) OR
                (:severity='INFO' AND COALESCE((r.parsed_values->>'related_info_count')::int,0)>0) OR
                (:severity='ERROR' AND COALESCE((r.parsed_values->>'related_error_count')::int,0)>0) OR
                (:severity='WARNING' AND COALESCE((r.parsed_values->>'related_warning_count')::int,0)>0))"""
        select = 'SELECT r.* FROM lab_import_rows r WHERE '+where
        if sheet=='油样信息':
            params.update(disposition=disposition,current=current)
            select="""SELECT * FROM (
                SELECT r.*, s.testing_status, s.barcode_value AS barcode,
                    CASE WHEN NOT :current THEN 'BLOCKED'
                        WHEN NOT coalesce((r.parsed_values->>'ready_for_review')::boolean,false)
                        OR (p.row_id IS NOT NULL AND p.oil_sample_id IS DISTINCT FROM m.oil_sample_id)
                        OR (m.oil_sample_id IS NOT NULL AND m.content_digest IS DISTINCT FROM r.parsed_values->>'review_digest')
                        THEN 'BLOCKED'
                        WHEN m.oil_sample_id IS NOT NULL THEN 'DUPLICATE' ELSE 'READY' END AS disposition
                FROM lab_import_rows r LEFT JOIN laboratory_import_sample_sources m
                    ON r.source_lab_id=m.source_lab_id AND r.external_sample_id=m.external_sample_id
                LEFT JOIN oil_samples s ON s.id=m.oil_sample_id
                LEFT JOIN laboratory_import_publications p ON p.batch_id=r.batch_id AND p.row_id=r.id
                WHERE """+where+"""
                ) classified WHERE CAST(:disposition AS text) IS NULL OR disposition=:disposition"""
        value=c.execute(text("""WITH matching AS ("""+select+""")
            SELECT (SELECT count(*) FROM matching) total,
                (SELECT jsonb_agg(to_jsonb(p)) FROM(SELECT * FROM matching ORDER BY row_number,id
                 LIMIT 20 OFFSET :offset)p) items"""),params).mappings().one()
        return dict(items=value['items'] or [],total=value['total'],page=page,page_size=20)

    def samples(self,actor,batch_id,*,page=1,severity=None,disposition=None):
        if disposition not in (None,'BLOCKED','DUPLICATE','READY'): fail('invalid_import_input')
        page=self.page(page)
        with self.o.engine.begin() as c:
            batch,state,result=self.context(c,actor,batch_id)
            value=self.rows(c,batch,result,sheet='油样信息',page=page,severity=severity,disposition=disposition,current=state['validation_current'])
            value['items']=[self.row(x,state['stale']) for x in value['items']]
            missing=self.rows(c,batch,result,sheet='检测结果',unassigned=True)
            issues=result['file_issues'] if result else []
            return dict(**value,unassigned_test_total=missing['total'],
                file_issues_summary={key:sum(x['severity']==key for x in issues) for key in ('ERROR','WARNING','INFO')},
                validation_current=state['validation_current'],stale=state['stale'],
                result_job_id=str(result['id']) if result else None)

    def sample(self,actor,batch_id,row_id,*,test_page=1):
        test_page=self.page(test_page)
        with self.o.engine.begin() as c:
            batch,state,result=self.context(c,actor,batch_id)
            row=c.execute(text("""SELECT * FROM lab_import_rows WHERE id=:id AND batch_id=:batch
                AND sheet='油样信息' AND parsed_values->>'_validation_job_id'=:job"""),
                dict(id=self.o._uuid(row_id),batch=batch['id'],job=str(result['id']) if result else '')).mappings().first()
            if row is None: fail('import_row_not_found',404)
            tests=self.rows(c,batch,result,sheet='检测结果',page=test_page,sample_id=self.o._uuid(row_id))
            tests['items']=[self.row(x,state['stale']) for x in tests['items']]
            return dict(sample=self.row(row,state['stale']),tests=tests,
                validation_current=state['validation_current'],stale=state['stale'])

    def unassigned(self,actor,batch_id,*,page=1):
        page=self.page(page)
        with self.o.engine.begin() as c:
            batch,state,result=self.context(c,actor,batch_id)
            value=self.rows(c,batch,result,sheet='检测结果',page=page,unassigned=True)
            value['items']=[self.row(x,state['stale']) for x in value['items']]
            return dict(**value,validation_current=state['validation_current'],stale=state['stale'])

    @staticmethod
    def describe(item, raw, overrides):
        field = item.get('field')
        code = item['code']
        original = raw.get(field)
        reviewed = overrides.get(field,original)
        if code=='historical_context_unverified':
            tip = '请确认物理变压器。若缺少完整安装历史，发布前须填写核对原因。'
        elif field in ('sampled_at','received_at','measured_at') or 'timezone' in code:
            tip = '核实原件完整时刻和来源时区。夏令时重复小时须带明确偏移，不能用午夜补日期。'
        elif field in ('formal_asset_id','system_asset_number','sampling_context'):
            tip = '按采样时的序列号搜索，核对位置、型号和资产编号后选择物理变压器。'
        elif code=='method_pdf_required' or field=='report_filenames':
            tip = '核对声明清单，在原批次补传同名 PDF 后重新校验。'
        elif field=='method_version_id':
            tip = '勾选需要核对的检测行，选择同类型已启用的方法，核实单位和精度。'
        elif field=='report_selected' or code.startswith('report_selection'):
            tip = '逐行核对 report_selected，同类检测仅一条设为 TRUE，其余设为 FALSE。'
        elif field and field.endswith('_unit'):
            tip = '对照原件核对单位和方法配置，不自动换算。'
        elif field and field.endswith(('_qualifier','_value')):
            tip = '核对原始数值、限定符及方法精度，缺少气体不能填零。'
        elif field=='source_lab_key':
            tip = '在批次来源中明确关联实验室，核对两张表的来源键。'
        else:
            tip = '打开对应行，按原件核对 '+(field or '完整油样和关联检测')+'，填写原因后保存并重新校验。'
        return dict(item,original_value=original,reviewed_value=reviewed,
                    source_note=overrides.get('source_note',raw.get('source_note')),suggestion=tip)

    def issues(self,actor,batch_id,*,page=1,severity=None,code=None,sheet=None,row_id=None):
        page=self.page(page)
        if severity not in (None,'ERROR','WARNING','INFO') or sheet not in (None,'油样信息','检测结果'):
            fail('invalid_import_input')
        if code is not None and (not isinstance(code,str) or not 1<=len(code)<=80): fail('invalid_import_input')
        with self.o.engine.begin() as c:
            batch,state,result=self.context(c,actor,batch_id)
            if not result: return dict(items=[],total=0,page=page,page_size=50,severity_counts=dict(ERROR=0,WARNING=0,INFO=0),stale=False)
            params=dict(batch=batch['id'],job=str(result['id']),severity=severity,code=code,sheet=sheet,
                        row=str(self.o._uuid(row_id)) if row_id else None,offset=(page-1)*50,file_issues=dumped(result['file_issues']))
            data=c.execute(text("""WITH all_issues AS (
                SELECT i FROM jsonb_array_elements(CAST(:file_issues AS jsonb)) i
                UNION ALL SELECT i FROM lab_import_rows r,jsonb_array_elements(r.issues) i
                    WHERE r.batch_id=:batch AND r.parsed_values->>'_validation_job_id'=:job),
                matching AS(SELECT i FROM all_issues WHERE (CAST(:severity AS text) IS NULL OR i->>'severity'=:severity)
                    AND (CAST(:code AS text) IS NULL OR i->>'code'=:code)
                    AND (CAST(:sheet AS text) IS NULL OR i->>'sheet'=:sheet)
                    AND (CAST(:row AS text) IS NULL OR i->>'row_id'=:row))
                SELECT count(*) total,count(*) FILTER(WHERE i->>'severity'='ERROR') errors,
                    count(*) FILTER(WHERE i->>'severity'='WARNING') warnings,count(*) FILTER(WHERE i->>'severity'='INFO') infos,
                    (SELECT jsonb_agg(p.i) FROM(SELECT i FROM matching ORDER BY i->>'file_id',
                        i->>'sheet',(i->>'row_number')::int NULLS FIRST,i->>'field',i->>'id' LIMIT 50 OFFSET :offset)p) items
                FROM matching"""),params).mappings().one()
            items=data['items'] or []
            ids=[self.o._uuid(i['row_id']) for i in items if i.get('row_id')]
            if ids:
                rows=c.execute(text('''SELECT id,raw_values,overrides FROM lab_import_rows
                    WHERE batch_id=:batch AND id=ANY(:ids)'''),dict(batch=batch['id'],ids=ids)).mappings()
                source={str(r['id']):r for r in rows}
                for i in items:
                    r=source.get(i.get('row_id'))
                    if r: i.update(self.describe(i,r['raw_values'],r['overrides']))
            return dict(items=items,total=data['total'],page=page,page_size=50,
                severity_counts=dict(ERROR=data['errors'],WARNING=data['warnings'],INFO=data['infos']),stale=state['stale'])

