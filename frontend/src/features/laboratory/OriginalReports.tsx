/// <reference types="vite/client" />
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?worker&url';
import {useEffect,useRef,useState} from 'react';
import type {Evidence} from './ImportedSourcePanel';
import {importRoot,readImport,parseImportError} from './importApi';

type Original=Evidence['publications'][number]['source_evidence']['files'][number];

export function ReportSources({barcode}:{barcode:string}){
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
  return <section className="report-result-panel">
    <OriginalReports barcode={barcode} files={files}/>
    <h3>系统汇总报告</h3>
  </section>;
}

export function OriginalReports({barcode,files}:{barcode:string;files:Original[]}){
  const pdfs=[...new Map(files.filter(f=>f.role==='PDF').map(f=>[f.id,f])).values()];
  const [preview,setPreview]=useState<Uint8Array>();
  const [error,setError]=useState('');
  const [loading,setLoading]=useState('');
  const current=useRef<AbortController|null>(null);
  useEffect(()=>()=>current.current?.abort(),[]);
  async function open(file:Original,mode:'inline'|'attachment'){
    current.current?.abort();
    const controller=new AbortController();
    current.current=controller;
    setError('');setLoading(file.filename);setPreview(undefined);
    try{
      const path='/published/'+encodeURIComponent(barcode)+'/files/'+file.id;
      const response=await fetch(importRoot+path+'?disposition='+mode,{
        cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(45000)])});
      if(!response.ok)throw parseImportError(await response.json().catch(()=>null),response.status);
      if(response.headers.get('content-type')!=='application/pdf')throw new Error('未能读取 PDF，请检查登录状态。');
      const blob=await response.blob();
      if(controller.signal.aborted)return;
      if(mode==='inline'){
        const bytes=new Uint8Array(await blob.arrayBuffer());
        if(!controller.signal.aborted)setPreview(bytes);
      }else{
        const link=document.createElement('a');
        link.href=URL.createObjectURL(blob);link.download=file.filename;link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      }
    }catch(e){if(!controller.signal.aborted)setError(e instanceof Error?e.message:'读取原始报告失败。');}
    finally{if(!controller.signal.aborted)setLoading('');}
  }
  return <div className="original-reports">
    <h3>原始报告</h3>
    {!pdfs.length&&<p>原始 PDF 未提供</p>}
    {pdfs.map(f=><div key={f.id} className="report-actions">
      <button type="button" disabled={!!loading} onClick={()=>void open(f,'inline')}>预览 {f.filename}</button>
      <button type="button" disabled={!!loading} onClick={()=>void open(f,'attachment')}>下载 {f.filename}</button>
    </div>)}
    {loading&&<p role="status">正在读取 {loading}</p>}
    {error&&<p role="alert">{error}</p>}
    {preview&&<PdfViewer data={preview} close={()=>setPreview(undefined)}/>}
  </div>;
}

function PdfViewer({data,close}:{data:Uint8Array;close:()=>void}){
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
    render().catch(()=>{if(!stopped)setError('无法预览此 PDF，请下载原件查看。');});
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
    {error?<p role="alert">{error}</p>:!ready&&<p role="status">正在渲染原始报告…</p>}
    <canvas key={page} ref={canvas} hidden={!ready} aria-label={'原始 PDF 第 '+page+' 页'} style={{maxWidth:'100%',height:'auto'}}/>
  </div>;
}
