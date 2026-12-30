import {ReportSources, SummaryFile, type SummaryTrace} from './OriginalReports';
import { useEffect, useRef, useState } from 'react';
import { useAuth } from '../../Auth';

type ReportState = 'UNAVAILABLE' | 'QUEUED' | 'GENERATING' | 'READY' | 'FAILED';
type ReportStatus = {
  barcode: string;
  state: ReportState;
  summary_key?: string;
  trace?: SummaryTrace;
  unavailable_reason: string | null;
  error_code: string | null;
  requested_at: string | null;
  generated_at: string | null;
};

const unavailableMessages: Record<string, string> = {
  sample_not_finalized: '检测尚未整体定稿，无法生成报告。',
  refinalization_required: '这份历史数据需撤回并重新定稿后才能生成报告。',
  report_not_requested: '检测已整体定稿，尚未请求系统报告；有效检测结果不依赖 PDF 生成。',
  finalization_facts_unavailable: '当前定稿资料无法核实，请联系实验室核对。',
  report_not_current: '当前报告已失效，请撤回并重新定稿。',
};

function isGenerating(state:ReportState) {
  return state === 'QUEUED' || state === 'GENERATING';
}

function stateLabel(report:ReportStatus) {
  if (report.state === 'READY') return '已生成';
  if (report.state === 'FAILED') return '生成失败';
  if (isGenerating(report.state)) return '生成中';
  return report.unavailable_reason === 'report_not_requested' ? '未请求' : '不可生成';
}

function stateMessage(report: ReportStatus) {
  if (report.state === 'UNAVAILABLE') {
    return unavailableMessages[report.unavailable_reason ?? ''] ?? '当前没有可用报告。';
  }
  if (report.state === 'QUEUED') return '报告排队中，请稍候…';
  if (report.state === 'GENERATING') return '报告正在生成，请稍候…';
  if (report.state === 'FAILED') return report.error_code === 'object_storage_unavailable'
    ? '文件存储暂不可用，请稍后重试。定稿结果仍然有效。'
    : '报告生成失败，请联系有定稿权限的人员重试。定稿结果仍然有效。';
  return '报告已生成，可在线预览或下载。';
}

export function ReportPage() {
  const { session, can } = useAuth();
  const [barcode, setBarcode] = useState(() => (new URLSearchParams(location.search).get('barcode') ?? '').trim().toUpperCase());
  const [report, setReport] = useState<ReportStatus | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const timer = useRef<number | null>(null);
  const request = useRef<AbortController | null>(null);
  const pollCount = useRef(0);
  const mounted = useRef(true);

  function stopPending() {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    request.current?.abort();
    request.current = null;
  }

  useEffect(() => {
    mounted.current = true;
    const sourceBarcode = (new URLSearchParams(location.search).get('barcode') ?? '').trim().toUpperCase();
    if (sourceBarcode && sourceBarcode.length <= 40) void load(sourceBarcode);
    return () => { mounted.current = false; stopPending(); };
  }, []);

  function schedule(value: string) {
    if (pollCount.current >= 20) {
      setError('报告生成时间较长，请稍后重新查询。');
      return;
    }
    pollCount.current += 1;
    timer.current = window.setTimeout(() => void load(value, true), 1000);
  }

  async function load(value: string, polling = false) {
    const normalized = value.trim().toUpperCase();
    if (!normalized) return;
    if (!polling) { stopPending(); pollCount.current = 0; setBusy(true); setReport(null); }
    else request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setError('');
    try {
      const response = await fetch(`/api/laboratory/reports/by-barcode/${encodeURIComponent(normalized)}`, {
        cache: 'no-store', signal: controller.signal,
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        if (response.status === 401) throw new Error('登录已失效，请重新登录。');
        throw new Error(body.code === 'sample_not_found' ? '没有找到这个油样条码。' : '报告服务暂不可用，请重试。');
      }
      const current: ReportStatus = await response.json();
      if (!mounted.current || controller.signal.aborted) return;
      setBarcode(current.barcode);
      setReport(current);
      if (isGenerating(current.state)) schedule(current.barcode);
    } catch (failure) {
      if (!controller.signal.aborted && mounted.current) {
        setReport(null);
        setError(failure instanceof Error ? failure.message : '报告服务暂不可用，请重试。');
      }
    } finally {
      if (!polling && mounted.current && !controller.signal.aborted) setBusy(false);
    }
  }

  async function submit(action: 'summary' | 'retry') {
    if (!report || !session) return;
    const suffix = action === 'retry' && report.summary_key ? '?summary_key='+encodeURIComponent(report.summary_key) : '';
    stopPending(); setBusy(true); setError('');
    const controller = new AbortController();
    request.current = controller;
    try {
      const response = await fetch(
        `/api/laboratory/reports/by-barcode/${encodeURIComponent(report.barcode)}/${action}${suffix}`,
        {
          method: 'POST', cache: 'no-store',
          signal: controller.signal,
          headers: { 'X-CSRF-Token': session.csrf_token, 'Content-Type': 'application/json' },
          body: JSON.stringify(action === 'summary' ? {summary_key: report.summary_key} : {}),
        },
      );
      if (response.status === 401) throw new Error('登录已失效，请重新登录。');
      if (response.status === 403) throw new Error('无法授权，请刷新后核对定稿权限。');
      if (response.status === 409) throw new Error('定稿或报告状态已变化，请重新查询条码。');
      if (!response.ok) throw new Error('报告请求未确认，请重新查询。');
      const current: ReportStatus = await response.json();
      if (controller.signal.aborted) return;
      setReport(current); pollCount.current = 0;
      if (isGenerating(current.state)) schedule(current.barcode);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setReport(null);
        setError(failure instanceof TypeError ? '报告请求未确认，请重新查询。' :
          failure instanceof Error ? failure.message : '报告请求未确认。');
      }
    } finally { if (!controller.signal.aborted) setBusy(false); }
  }

  const encoded = report ? encodeURIComponent(report.barcode) : '';
  const inlineUrl = encoded ? `/api/laboratory/reports/by-barcode/${encoded}/file?disposition=inline` : '';
  const downloadUrl = encoded ? `/api/laboratory/reports/by-barcode/${encoded}/file?disposition=attachment` : '';

  return <div className="report-workspace">
    <section className="report-search-panel" aria-labelledby="report-search-title">
      <div><span className="step">01 / 条码查询</span><h2 id="report-search-title">查询检测报告</h2><p>输入或扫描油样条码，查看整体定稿后的当前报告。</p></div>
      <form onSubmit={event => { event.preventDefault(); void load(barcode); }}>
        <label>油样条码<input value={barcode} onChange={event => {
          stopPending();
          setBusy(false);
          setReport(null);
          setError('');
          setBarcode(event.target.value);
        }} autoFocus required /></label>
        <button className="primary-action" type="submit" disabled={busy}>{busy ? '查询中…' : '查询报告'}</button>
      </form>
    </section>
    {report&&<ReportSources key={report.barcode} barcode={report.barcode} trace={report.trace ?? null}/>}
    {(report || error) && <section className="report-result-panel" aria-live="polite">
      {error && <p role="alert" className="report-error">{error}</p>}
      {report && <>
        <div className="report-result-heading"><div><span className="step">02 / {report.trace ? '系统汇总报告' : '报告状态'}</span><h2>{report.barcode}</h2></div><span className={`report-state ${report.unavailable_reason === 'report_not_requested' ? 'unrequested' : report.state.toLowerCase()}`}>{stateLabel(report)}</span></div>
        <p role="status">{stateMessage(report)}</p>
        {report.summary_key && report.unavailable_reason === 'report_not_requested' && can('laboratory.finalize') &&
          <button type="button" className="primary-action" disabled={busy} onClick={() => void submit('summary')}>生成系统汇总报告</button>}
        {report.generated_at && <p className="report-meta">生成时间：{new Date(report.generated_at).toLocaleString('zh-CN')}</p>}
        {report.state === 'FAILED' && can('laboratory.finalize') && <button type="button" className="primary-action" disabled={busy} onClick={() => void submit('retry')}>重新生成报告</button>}
        {report.state === 'READY' && report.summary_key && <SummaryFile key={report.summary_key} barcode={report.barcode} summaryKey={report.summary_key} onStale={() => void load(report.barcode)}/>}
        {report.state === 'READY' && !report.summary_key && <>
          <div className="report-actions"><a className="button" href={downloadUrl}>下载 PDF</a><a href={inlineUrl} target="_blank" rel="noreferrer">在新窗口打开</a></div>
          <iframe className="report-preview" src={inlineUrl} title="中文检测报告预览" />
        </>}
      </>}
    </section>}
  </div>;
}
