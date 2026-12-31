import {useEffect,useRef,useState} from 'react';
import {useAuth} from '../../Auth';
import {previewPublication} from './importApi';
import type {Batch,PublicationCommand,PublicationReview,PublicationTarget} from './importTypes';
const blockers:Record<string,string>={withdraw_required:'请先在工作台填写原因并撤回定稿，然后重新预览。',target_not_found:'未找到关联条码',target_identity_mismatch:'目标的物理身份、采样信息或用途不一致，不能关联。',test_identity_mismatch:'检测类型或身份发生变化，请检查原始检测编号。',multiple_changes_to_target:'请分次处理同一油样的多个来源。',history_confirmation_required:'历史归属未核实。请核实物理变压器，填写原因后重新预览。',date_midnight_placeholder:'原件只有日期，不能用午夜补时刻',unresolved_related_test:'请核对未关联检测中的油样号和检测号',complete_timestamp_required:'需要明确的采样与检测时刻',verified_context_required:'尚未确认采样时资产上下文',sampling_context_mismatch:'采样位置与资产历史不一致',report_file_not_provided:'请补传已声明的原始 PDF 并重新校验',method_pdf_required:'所选方法必须附原始 PDF',published_pdf_conflict:'无法替换已发布油样的原始 PDF',report_filename_invalid:'请核对原始 PDF 文件名',source_record_conflict:'请核对差异，填写更正或关联原因并重新预览。',published_row_identity_conflict:'此行已发布，不可改换来源身份',report_selection_required:'同类型多次检测须选择一项结果',report_selection_conflict:'同类型仅可采用一项结果'};
const outcomes:Record<string,string>={CORRECT:'核对更正或复测',LINK:'关联已有油样',NEW:'新增正式油样',SKIP:'已有相同资料，跳过',FINALIZE_EXISTING:'将已有未定稿油样整体定稿'};
export function ImportPublication({batch,selected,locked,onClear,onPublish}:{batch:Batch;selected:string[];locked:boolean;onClear:()=>void;onPublish:(value:PublicationCommand)=>void}){
  const {session,can}=useAuth();const [target,setTarget]=useState<PublicationTarget>('OPEN');
  const [review,setReview]=useState<PublicationReview|null>(null),[ack,setAck]=useState<string[]>([]),[confirm,setConfirm]=useState(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');const revision=useRef(0);
  const [historyReason,setHistoryReason]=useState('');
  const [changeReason,setChangeReason]=useState(''),[barcode,setBarcode]=useState('');
  const selection=JSON.stringify([batch.id,batch.revision,selected]);
  useEffect(()=>{setHistoryReason('');setChangeReason('');setBarcode('');},[selection]);
  const decisions={history_reason:historyReason,change_reason:changeReason,link_barcode:barcode.trim()};
  const signature=JSON.stringify([batch.id,batch.revision,batch.updated_at,batch.current_job?.id,batch.validation_current,selected,target,decisions]);
  useEffect(()=>{revision.current++;setReview(null);setAck([]);setConfirm(false);setError('');setBusy(false);},[signature]);
  useEffect(()=>()=>{revision.current++;},[]);
  async function preview(){
    const request=++revision.current;setBusy(true);setError('');setReview(null);setAck([]);setConfirm(false);
    try{const value=await previewPublication(batch.id,{expected_revision:batch.revision,sample_row_ids:selected,target,...decisions},session?.csrf_token??'');if(revision.current===request)setReview(value);}
    catch(e){if(revision.current===request)setError(e instanceof Error?e.message:'无法预览发布结果。');}
    finally{if(revision.current===request)setBusy(false);}
  }
  const blocked=locked||busy;
  return <section aria-label="发布完整油样" className="lab-import-publication"><h3>发布完整油样</h3>
    <p>已选择 {selected.length} 个完整油样。跨页保留选择，每个油样的全部检测一起发布；未选择的资料继续保留在暂存区。</p>
    <p className="lab-help-text">历史资料计入总创建数量，不计入今日创建与今日检测；日常资料按实际创建的 Chicago 日期统计。未接收实物的资料不会生成收样时间或样品瓶。</p>
    <label>历史归属未核实的核对原因（按需填写）<input disabled={blocked} maxLength={1000} value={historyReason} onChange={e=>setHistoryReason(e.target.value)} placeholder="确认所选油样的物理变压器，说明历史安装关系缺失的原因"/></label>
    <p className="lab-help-text">填写原因并逐项确认警告后，仅按物理变压器分析，不计入已核实现场历史。仅日期资料保留原始精度。</p>
    <details><summary>关联已有油样或更正检测</summary>
      <p>来源编号相同时自动核对。跨来源确认同一瓶时，单选油样并输入已有条码。新检测号保留为复测，同号修改保留旧值。提交后按本次表格重新选择涉及类型的采用结果。</p>
      <label>关联已有油样条码<input disabled={blocked} value={barcode} maxLength={100} onChange={e=>setBarcode(e.target.value)}/></label>
      <label>更正或关联原因<input disabled={blocked} value={changeReason} maxLength={1000} onChange={e=>setChangeReason(e.target.value)}/></label>
    </details>
    <label>发布后状态<select value={target} disabled={blocked} onChange={e=>setTarget(e.target.value as PublicationTarget)}><option value="OPEN">未定稿，继续检测与核对</option><option value="FINALIZE" disabled={!can('laboratory.finalize')}>整体定稿，纳入趋势与健康分析</option></select></label>
    {!can('laboratory.finalize')&&<p className="lab-help-text">当前账号可导入未定稿油样；整体定稿需具备定稿权限。</p>}
    <button type="button" disabled={blocked||!selected.length||batch.validation_current!==true} onClick={()=>void preview()}>预览发布结果</button>
    <button type="button" disabled={blocked||!selected.length} onClick={onClear}>清除油样选择</button>
    {busy&&<p role="status">正在重新核对来源、方法、资产与正式记录…</p>}
    {error&&<p role="alert">{error}</p>}
    {review&&<div><p>本次选择 {review.counts.selected_samples} 个；新增 {review.counts.new_samples} 个；相同资料跳过 {review.counts.skipped} 个。</p>
      <table aria-label="正式发布预览"><thead><tr><th>来源油样号</th><th>全部检测</th><th>预计动作</th><th>阻断原因</th></tr></thead><tbody>{review.items.map(item=><tr key={item.row_id}><td>{item.external_sample_id}</td><td>{item.test_count}</td><td>{outcomes[item.outcome]??item.outcome}{item.barcode&&<a href={'/lab/workbench?barcode='+encodeURIComponent(item.barcode)} target="_blank" rel="noreferrer">{item.barcode}</a>}
        {!!item.incoming?.length&&<details><summary>比较本次与正式数据</summary><div style={{display:'grid',gridTemplateColumns:'1fr 1fr',gap:12,overflowWrap:'anywhere'}}>
          <section><strong>正式记录</strong>{item.current_tests?.map(t=><p key={t.id}>{t.test_type} · {t.measured_at} · {t.method.display_name} {t.method.version_label} · {t.selected_for_report?'已采用':'未采用'}
            {Object.entries(t.result).map(([name,reading])=>{
              const field=t.method.fields.find(f=>f.code.toLowerCase()===name)??t.method.fields[0];
              return <span key={name}><br/>{field?.code} {reading.qualifier} {reading.value??''} {field?.unit_code}</span>;
            })}</p>)}</section>
          <section><strong>本次来源</strong>{item.incoming.map((t,i)=><p key={i}>{Object.entries(t).filter(([,v])=>v!=null&&v!=='').map(([k,v])=><span key={k}>{k} · {String(v)}<br/></span>)}</p>)}</section>
        </div></details>}
        {!!item.current_tests?.length&&<details><summary>核对正式记录（{item.current_tests.length} 条）</summary>
          {item.current_tests.map(test=><div key={test.id}>
            <strong>{test.test_type} · {test.selected_for_report?'已采用':'未采用'}</strong>
            <p>{test.measured_at} · {test.method.display_name} · {test.method.version_label}</p>
            {Object.entries(test.result).map(([name,reading])=>{
              const field=test.method.fields.find(f=>f.code.toLowerCase()===name)??test.method.fields[0];
              return <p key={name}>{field?.code} {reading.qualifier} {reading.value??''} {field?.unit_code}</p>;
            })}
          </div>)}
        </details>}</td><td>{item.errors.map(code=><p key={code}>{blockers[code]??code}</p>)}</td></tr>)}</tbody></table>
      {review.warnings.length>0&&<fieldset disabled={blocked}><legend>逐项确认来源警告</legend>{review.warnings.map(w=><label className="lab-import-choice" key={w.id}><input type="checkbox" checked={ack.includes(w.id)} onChange={e=>setAck(old=>e.target.checked?[...old,w.id]:old.filter(id=>id!==w.id))}/>{w.message}</label>)}</fieldset>}
      <label className="lab-import-choice"><input type="checkbox" disabled={blocked||!review.can_publish} checked={confirm} onChange={e=>setConfirm(e.target.checked)}/>{target==='FINALIZE'?'确认整体定稿：导入后锁定检测数据，进入分析；本操作不生成系统 PDF。':'确认导入为未定稿：暂不进入趋势和健康分析，不生成报告。'}</label>
      <button type="button" disabled={blocked||!review.can_publish||!confirm||review.warning_ids.some(id=>!ack.includes(id))} onClick={()=>onPublish({...decisions,expected_revision:review.revision,sample_row_ids:review.sample_row_ids,target:review.target,preview_digest:review.preview_digest,acknowledged_warning_ids:ack})}>确认发布所选油样</button>
    </div>}
  </section>;
}
