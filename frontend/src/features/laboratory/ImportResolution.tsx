import {useEffect,useState} from 'react';
import {readImport} from './importApi';
import type {Batch,RevisionInput,StagedRow} from './importTypes';

export function Progress({batch}:{batch:Batch}){
  const counts=batch.progress;
  if(!counts)return null;
  return <small>
    新增 {counts.created} · 引用 {counts.referenced} · 跳过 {counts.skipped}
    {' · '}未定稿 {counts.open} · 已定稿 {counts.finalized} · 待处理 {counts.pending}
  </small>;
}

export function ReviewState({row}:{row:StagedRow}){
  if(row.stale)return <small>需重新校验</small>;
  if(row.disposition==='READY')return <small>合格</small>;
  if(row.disposition==='DUPLICATE')return <small>重复 · {row.barcode} · {row.testing_status==='OPEN'?'未定稿，可继续定稿':'已定稿'}</small>;
  return <small>待处理{row.barcode?' · 请核对与已有记录的差异':row.parsed_values.ready_for_review===undefined?' · 请重新校验':''}</small>;
}

type Method={id:string;test_type:string;display_name:string;version_label:string;
  fields:{code:string;unit_code:string;display_decimal_places:number|null}[]};
type Selection={id:string;kind:string;label:string;previous:string;source:string;line:number;lab:string};

export function MethodReview({batch,rows,disabled,save}:{
  batch:Batch;rows:StagedRow[];disabled:boolean;save:(input:RevisionInput)=>void
}){
  const [catalog,setCatalog]=useState<Method[]>([]);
  const [error,setError]=useState('');
  const [selected,setSelected]=useState<Selection[]>([]);
  const [method,setMethod]=useState('');
  const [reason,setReason]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    readImport<Method[]>('/'+batch.id+'/review-methods',controller.signal).then(setCatalog)
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[batch.id]);
  const kind=selected[0]?.kind;
  const available=catalog.filter(m=>m.test_type===kind);
  const chosen=available.find(m=>m.id===method);
  function toggle(item:Selection,checked:boolean){
    const next=checked?[...selected,item]:selected.filter(x=>x.id!==item.id);
    setSelected(next);
    if(!next.length)setMethod('');
  }
  const changed=selected.filter(x=>x.previous!==method);
  return <section className="lab-import-review" aria-label="批量关联检测方法">
    <h4>批量关联检测方法</h4>
    <p className="lab-help-text">逐行勾选同类型检测，可跨油样、跨页选择。仅修改方法版本，原始数值和单位保持不变。保存后请重新校验。</p>
    {error&&<p role="alert">读取可用方法失败。{error}</p>}
    <fieldset disabled={disabled}><legend>当前页检测</legend>
      {!rows.length&&<p>请先点击清单中的“查看油样”，再勾选要关联的检测。</p>}
      {rows.map(row=>{
        const values=row.reviewed_values;
        const item={id:row.id,line:row.row_number,lab:String(values.source_lab_key??''),kind:String(values.test_type??''),previous:String(values.method_version_id??''),
          source:String(values.source_method??'')||'未提供来源方法',
          label:(row.external_sample_id??'未知油样')+' · '+(row.external_test_id??'未知检测')};
        return <label key={row.id} className="lab-import-choice">
          <input type="checkbox" aria-label={'关联方法 '+item.label} checked={selected.some(x=>x.id===row.id)}
            disabled={!item.kind||!!kind&&kind!==item.kind} onChange={e=>toggle(item,e.target.checked)}/>
          第 {row.row_number} 行 · {item.lab} · {item.label} · {item.kind} · {item.source}
        </label>;
      })}
      {!!selected.length&&<>
        <p>已选 {selected.length} 行 · {kind}</p>
        <ul>{selected.map(x=><li key={x.id}>第 {x.line} 行 · {x.lab} · {x.label} · {x.source} · 原关联 {x.previous||'无'}
          <button type="button" onClick={()=>toggle(x,false)}>移除</button></li>)}</ul>
        <label>采用方法版本<select value={method} onChange={e=>setMethod(e.target.value)}>
          <option value="">请选择已启用方法</option>
          {available.map(m=><option key={m.id} value={m.id}>{m.display_name} · {m.version_label}</option>)}
        </select></label>
        {!available.length&&<p>没有可用方法，请联系管理员在实验室配置中核对检测类型、方法和单位。</p>}
        {chosen&&<p>{chosen.fields.map(f=>f.code+' · '+f.unit_code+' · '+(f.display_decimal_places??'未设置')+' 位小数').join(' / ')}</p>}
        <label>关联原因<input value={reason} maxLength={1000} onChange={e=>setReason(e.target.value)}/></label>
        <button type="button" disabled={!chosen||!reason.trim()||!changed.length}
          onClick={()=>save({expected_revision:batch.revision,reason,changes:changed.map(x=>({row_id:x.id,values:{method_version_id:method}}))})}>
          保存 {chosen?changed.length:selected.length} 行方法关联</button>
      </>}
    </fieldset>
  </section>;
}
