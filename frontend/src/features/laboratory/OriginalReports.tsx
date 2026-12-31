/// <reference types="vite/client" />
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?worker&url';
import {useEffect,useRef,useState} from 'react';
import {useAuth} from '../../Auth';
import type {Evidence} from './ImportedSourcePanel';
import {importRoot,readImport,parseImportError} from './importApi';

type Original=Evidence['publications'][number]['source_evidence']['files'][number];

type Locator = {file_id?:string;row_number?:number};
export type SummaryTrace = {
  asset_id:string;serial:string;sample:Locator;
  adopted:(Locator & {test_id:string;test_type:string;external_test_id?:string;origin:string;imported:boolean})[];
};

export function ReportSources({barcode,trace}:{barcode:string;trace:SummaryTrace|null}){
  const {can}=useAuth();
  const [source,setSource]=useState<Evidence>();
  const [error,setError]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    readImport<Evidence>('/published/'+encodeURIComponent(barcode)+'/sources',controller.signal)
      .then(setSource).catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[barcode]);
  if(error)return <p role="alert">读取原始报告失败。{error}</p>;
  if(!source?.provenance)return null;
  const files=source.publications.flatMap(p=>p.source_evidence.files);
  function location(row:Locator) {
    const file=files.find(f=>f.id===row.file_id);
    if (!file) return '原件位置未提供';
    return file.filename+(row.row_number ? ' · 第 '+row.row_number+' 行':'');
  }
  const kind=source.provenance.source_kind==='THIRD_PARTY'?'第三方':'本实验室';
  return <section className="report-result-panel report-source">
    <OriginalReports barcode={barcode} files={files} title={kind+'原始报告'}/>
    <p>{source.provenance.source_lab_name||'来源实验室未提供'} · 外部油样号 {source.provenance.external_sample_id}</p>
    {trace&&<>
      <p>采样设备 {can('assets.read')?<a href={'/assets/equipment/'+encodeURIComponent(trace.asset_id)}>{trace.serial}</a>:trace.serial}
        {' · '}{can('laboratory.write')?<a href={'/lab/workbench?barcode='+encodeURIComponent(barcode)}>油样 {barcode}</a>:'油样 '+barcode} · {location(trace.sample)}</p>
      {source.provenance.verification==='PHYSICAL_IDENTITY_ONLY'&&<p>历史归属未核实 · 来源现场 {source.provenance.source_values?.source_site_name||'未提供'}</p>}
      <p className="report-meta">油样来源备注 · {source.provenance.source_note||'未提供'}</p>
      <h4>采用检测与来源</h4>
      <ul>{trace.adopted.map(test=><li key={test.test_id}>
        {({MOISTURE:'微水',DGA:'DGA',BREAKDOWN_VOLTAGE:'击穿电压'} as Record<string,string>)[test.test_type]}
        {' · '}{test.imported ? (test.origin==='EXTERNAL_LAB'?'第三方':'本实验室')+' · '+(test.external_test_id||'外部检测号未提供')+' · '+location(test):'本实验室复测'}
        <small> · 检测 ID {test.test_id}</small>
      </li>)}</ul>
    </>}
  </section>;
}

export function OriginalReports({barcode,files,title='原始报告'}:{barcode:string;files:Original[];title?:string}){
  const pdfs=[...new Map(files.filter(f=>f.role==='PDF').map(f=>[f.id,f])).values()];
  const {open,loading,viewer}=usePdf('原始');
  return <div className="original-reports">
    <h3>{title}</h3>
    {!pdfs.length&&<p>原始 PDF 未提供</p>}
    {pdfs.map(f=><div key={f.id} className="report-actions">
      <button type="button" disabled={!!loading} onClick={()=>void open(importRoot+'/published/'+encodeURIComponent(barcode)+'/files/'+f.id,f.filename,'inline')}>预览 {f.filename}</button>
      <button type="button" disabled={!!loading} onClick={()=>void open(importRoot+'/published/'+encodeURIComponent(barcode)+'/files/'+f.id,f.filename,'attachment')}>下载 {f.filename}</button>
    </div>)}
    {viewer}
  </div>;
}

export function SummaryFile({barcode,summaryKey,onStale}:{barcode:string;summaryKey:string;onStale:()=>void}){
  const {open,loading,viewer}=usePdf('系统汇总',summaryKey,onStale);
  const url='/api/laboratory/reports/by-barcode/'+encodeURIComponent(barcode)+'/file';
  return <div className="original-reports">
    <div className="report-actions">
      <button className="primary-action" disabled={!!loading} onClick={()=>void open(url,barcode+'.pdf','inline')}>预览系统汇总</button>
      <button disabled={!!loading} onClick={()=>void open(url,barcode+'.pdf','attachment')}>下载系统汇总</button>
    </div>
    {viewer}
  </div>;
}

function usePdf(label:string,summaryKey?:string,onStale?:()=>void){
  const [preview,setPreview]=useState<Uint8Array>();
  const [error,setError]=useState('');
  const [loading,setLoading]=useState('');
  const current=useRef<AbortController|null>(null);
  useEffect(()=>()=>current.current?.abort(),[]);
  async function open(url:string,filename:string,mode:'inline'|'attachment'){
    current.current?.abort();
    const controller=new AbortController();
    current.current=controller;
    setError('');setLoading(filename);if(mode==='inline')setPreview(undefined);
    try{
      const params=new URLSearchParams({disposition:mode});
      if(summaryKey)params.set('summary_key',summaryKey);
      const response=await fetch(url+'?'+params,{
        cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(45000)])});
      if(!response.ok){
        if(response.status===409 && onStale && !controller.signal.aborted) return onStale();
        if(response.status===409)throw new Error('报告已失效，请重新查询条码。');
        if(response.status===403)throw new Error('当前账号无权读取此报告。');
        throw parseImportError(await response.json().catch(()=>null),response.status);
      }
      if(response.headers.get('content-type')!=='application/pdf')throw new Error('未能读取 PDF，请检查登录状态。');
      const blob=await response.blob();
      if(controller.signal.aborted)return;
      if(mode==='inline'){
        const bytes=new Uint8Array(await blob.arrayBuffer());
        if(!controller.signal.aborted)setPreview(bytes);
      }else{
        const link=document.createElement('a');
        link.href=URL.createObjectURL(blob);link.download=filename;link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      }
    }catch(e){if(!controller.signal.aborted){setPreview(undefined);setError(e instanceof Error?e.message:'读取报告失败。');}}
    finally{if(!controller.signal.aborted)setLoading('');}
  }
  const viewer=<>
    {loading&&<p role="status">正在读取 {loading}</p>}
    {error&&<p role="alert">{error}</p>}
    {preview&&<PdfViewer data={preview} label={label} close={()=>setPreview(undefined)}/>}
  </>;
  return {open,loading,viewer};
}

function PdfViewer({data,close,label}:{data:Uint8Array;close:()=>void;label:string}){
  const canvas=useRef<HTMLCanvasElement>(null);
  const [page,setPage]=useState(1);
  const [total,setTotal]=useState(0);
  const [error,setError]=useState('');
  const [ready,setReady]=useState(false);
  useEffect(()=>{
    let stopped=false;
    let task:import('pdfjs-dist').PDFDocumentLoadingTask|undefined;
    async function render(){
      const pdf=await import('pdfjs-dist');
      if(stopped)return;
      pdf.GlobalWorkerOptions.workerSrc=workerUrl;
      const root=new URL(import.meta.env.DEV?'/node_modules/pdfjs-dist/':'/static/pdfjs/',location.origin).href;
      task=pdf.getDocument({data:data.slice(),cMapUrl:root+'cmaps/',standardFontDataUrl:root+'standard_fonts/',
        wasmUrl:root+'wasm/',iccUrl:root+'iccs/',stopAtErrors:true});
      task.onPassword=()=>{if(!stopped)setError('文件受密码保护，请下载后打开。');};
      const doc=await task.promise;
      if(stopped)return;
      setTotal(doc.numPages);
      const sheet=await doc.getPage(page);
      if(stopped||!canvas.current)return;
      const initial=sheet.getViewport({scale:1});
      const viewport=sheet.getViewport({scale:Math.min(2,1800/initial.width,2400/initial.height)});
      canvas.current.width=viewport.width;canvas.current.height=viewport.height;
      await sheet.render({canvas:canvas.current,viewport}).promise;
      if(!stopped)setReady(true);
    }
    render().catch(()=>{if(!stopped)setError('无法预览此 PDF，请下载文件查看。');});
    return ()=>{stopped=true;void task?.destroy();};
  },[data,page]);
  function go(next:number){setReady(false);setPage(next);}
  return <div>
    <div className="report-actions">
      <button disabled={!ready||page<=1} onClick={()=>go(page-1)}>上一页</button>
      {total>0&&<span>第 {page} / {total} 页</span>}
      <button disabled={!ready||page>=total} onClick={()=>go(page+1)}>下一页</button>
      <button onClick={close}>关闭预览</button>
    </div>
    {error?<p role="alert">{error}</p>:!ready&&<p role="status">正在渲染报告…</p>}
    <canvas key={page} ref={canvas} hidden={!ready} aria-label={label+' PDF 第 '+page+' 页'} style={{maxWidth:'100%',height:'auto'}}/>
  </div>;
}
