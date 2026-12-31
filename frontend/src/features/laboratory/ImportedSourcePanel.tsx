import {useEffect,useState} from 'react';
import {OriginalReports} from './OriginalReports';
import {readImport,importRoot} from './importApi';
type Source={verification?:string;history_reason?:string;source_values?:{source_site_name?:string};source_lab_name?:string;source_kind?:string;external_sample_id?:string;source_note?:string|null;purpose?:string};
export type Evidence={provenance:Source;publications:{batch_id:string;published_at:string;source_evidence:{files:{id:string;filename:string;sha256:string;role:string}[]}}[]};
export function ImportedSourcePanel({barcode,physical,purpose}:{barcode:string;physical:boolean;purpose:string}){
  const [value,setValue]=useState<Evidence|null>(null),[error,setError]=useState(''),[retry,setRetry]=useState(0);
  useEffect(()=>{let active=true;const controller=new AbortController();setValue(null);setError('');
    void readImport<Evidence>('/published/'+encodeURIComponent(barcode)+'/sources',controller.signal).then(v=>{if(active)setValue(v);}).catch(e=>{if(active)setError(e instanceof Error?e.message:'无法读取来源。');});
    return()=>{active=false;controller.abort();};
  },[barcode,retry]);
  const files=[...new Map(value?.publications.flatMap(p=>p.source_evidence.files).map(f=>[f.id,f])??[]).values()];
  return <section className="reception-panel" aria-label="导入来源"><h2>导入来源</h2>
    <p>{purpose==='HISTORICAL'?'历史资料':'日常资料'} · {physical?'已接收实物':'未接收实物，无收样时间和样品瓶'}</p>
    {error&&<p role="alert">{error}<button onClick={()=>setRetry(n=>n+1)}>重新读取来源</button></p>}
    {value&&<><p>{value.provenance.source_lab_name??'未提供'} · {value.provenance.source_kind==='THIRD_PARTY'?'第三方实验室':'内部实验室'} · 外部油样号 {value.provenance.external_sample_id}</p>
      {value.provenance.verification==='PHYSICAL_IDENTITY_ONLY'&&<p>历史归属未核实 · 来源现场 {value.provenance.source_values?.source_site_name||'未提供'} · {value.provenance.history_reason}</p>}
      <p>来源备注：{value.provenance.source_note||'未提供'}</p>
      <OriginalReports key={barcode} barcode={barcode} files={files}/>
      <ul>{files.filter(f=>f.role!=='PDF').map(f=><li key={f.id}><a href={importRoot+'/published/'+encodeURIComponent(barcode)+'/files/'+f.id}>下载来源原件 {f.filename}</a></li>)}</ul></>}
    <p className="lab-help-text">来源基础信息和原检测证据保留原貌；可新增本地复测并选择采用结果。当前不提供来源更正，也不自动生成系统 PDF。</p>
  </section>;
}
