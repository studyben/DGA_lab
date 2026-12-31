import {test,expect,type Page} from '@playwright/test';
import {randomUUID} from 'node:crypto';
const root='/api/laboratory/imports';
const sampleColumns='source_lab_key,source_lab_name,external_sample_id,source_site_name,source_whole_unit_serial,source_transformer_serial,formal_asset_id,system_asset_number,sampled_at,sampled_timezone,sampling_context,physical_received,received_at,received_timezone,container_count,report_filenames,notes,source_note'.split(',');
const testColumns='source_lab_key,external_sample_id,external_test_id,test_type,measured_at,measured_timezone,source_method,source_method_version,method_version_id,report_selected,source_instrument,source_analyst,source_qa,h2_value,h2_qualifier,h2_unit,ch4_value,ch4_qualifier,ch4_unit,c2h2_value,c2h2_qualifier,c2h2_unit,c2h4_value,c2h4_qualifier,c2h4_unit,c2h6_value,c2h6_qualifier,c2h6_unit,co_value,co_qualifier,co_unit,co2_value,co2_qualifier,co2_unit,result_value,result_qualifier,result_unit,notes,source_note'.split(',');
const csv=(columns:string[],rows:Record<string,string>[])=>Buffer.from([columns,...rows.map(r=>columns.map(k=>r[k]??''))].map(row=>row.map(v=>'"'+v.replaceAll('"','""')+'"').join(',')).join('\r\n'));
async function fixture(page:Page,baseURL:string|undefined,withReport=false,repair=false,dates=false){
  const login=await page.request.post('/api/auth/login',{headers:{Origin:new URL(baseURL!).origin},data:{username:'browser-admin',password:'Browser changed passphrase 84!'}});
  expect(login.ok()).toBeTruthy();const session=await login.json();
  const headers={Origin:new URL(baseURL!).origin,'X-CSRF-Token':session.csrf_token};
  const method=await page.request.post('/api/laboratory/configuration/methods',{headers,data:{test_type:'MOISTURE',display_name:'Synthetic import browser method',version_label:'browser-'+randomUUID(),fields:[{code:'MOISTURE',display_name:'Synthetic moisture',unit_code:'TEST-UNIT',display_decimal_places:3}]}});
  expect(method.status()).toBe(201);const mid=(await method.json()).id;
  const name='Synthetic external laboratory '+randomUUID();
  const candidates=await (await page.request.get(root+'/sources?exact_name='+encodeURIComponent(name))).json();
  // The production proxy must forward this POST directly, including its body.
  const created=await page.request.post(root,{maxRedirects:0,headers:{...headers,'Idempotency-Key':randomUUID()},data:{input_format:'CSV_PAIR',purpose:'HISTORICAL',source_labs:[{key:'LAB_A',decision:'NEW',proposed_name:name,source_kind:'THIRD_PARTY',reason:'Isolated browser fixture',confirm_distinct:true,candidate_digest:candidates.candidate_digest}]}});
  expect(created.status()).toBe(201);const batch=(await created.json()).batch;
  const rows=Array.from({length:21},(_,i)=>({source_lab_key:'LAB_A',report_filenames:withReport&&i<2?'["shared.pdf"]':'',external_sample_id:'S'+String(i+1).padStart(3,'0'),sampled_at:'2025-06-01T12:00:00Z',sampling_context:'SITE',formal_asset_id:'40000000-0000-0000-0000-000000000002',physical_received:'FALSE',container_count:'0',source_note:'Historical external original'}));
  const tests=rows.map(s=>({source_lab_key:'LAB_A',external_sample_id:s.external_sample_id,external_test_id:'T1',test_type:'MOISTURE',measured_at:'2025-06-02T12:00:00Z',method_version_id:mid,result_value:'1.23',result_qualifier:'EQ',result_unit:'TEST-UNIT'}));
  if(dates){
    rows[0].sampled_at='1901-01-01';
    rows[0].source_note='证'.repeat(2000);
    tests[0].measured_at='1901-01-02';
  }
  if(repair){
    rows[0].formal_asset_id='';
    tests[0].method_version_id='';
    tests[1].method_version_id='';
  }
  for(const [role,columns,data] of [['SAMPLES',sampleColumns,rows],['TESTS',testColumns,tests]] as const){
    const response=await page.request.post(root+'/'+batch.id+'/files?role='+role+'&filename='+role+'.csv',{headers:{...headers,'Idempotency-Key':randomUUID(),'Content-Type':'text/csv'},data:csv(columns,data)});expect(response.status()).toBe(201);
  }
  const current=await (await page.request.get(root+'/'+batch.id)).json();
  expect((await page.request.post(root+'/'+batch.id+'/validations',{headers:{...headers,'Idempotency-Key':randomUUID()},data:{expected_revision:current.revision}})).status()).toBe(202);
  await expect.poll(async()=> (await (await page.request.get(root+'/'+batch.id)).json()).validation_current,{timeout:45000}).toBe(true);
  return {...batch,mid};
}
for(const target of ['OPEN','FINALIZE'] as const){
  test('跨页选择完整油样并'+target+'；发布回执与来源可追溯',async({page,baseURL})=>{
    test.setTimeout(90000);const batch=await fixture(page,baseURL);
    let writes=0;
    if(target==='FINALIZE')await page.route('**/api/laboratory/imports/*/publications',async route=>{
      writes++;const response=await route.fetch();expect(response.status()).toBe(200);await route.abort('failed');
    });
    await page.goto('/lab/imports?batch='+batch.id);
    await page.getByRole('checkbox',{name:'选择完整油样 S001',exact:true}).check();
    await page.getByRole('button',{name:'下一页油样',exact:true}).click();
    await page.getByRole('checkbox',{name:'选择完整油样 S021',exact:true}).check();
    const panel=page.getByRole('region',{name:'发布完整油样'});
    await expect(panel).toContainText('已选择 2 个完整油样');
    await panel.getByLabel('发布后状态').selectOption(target);
    await panel.getByRole('button',{name:'预览发布结果',exact:true}).click();
    await expect(panel.getByRole('button',{name:'确认发布所选油样',exact:true})).toBeDisabled();
    for(const checkbox of await panel.getByRole('checkbox').all())await checkbox.check();
    if(target==='OPEN'){
      await panel.getByLabel('发布后状态').selectOption('FINALIZE');
      await expect(panel.getByRole('button',{name:'确认发布所选油样',exact:true})).toHaveCount(0);
      await panel.getByLabel('发布后状态').selectOption('OPEN');
      await panel.getByRole('button',{name:'预览发布结果',exact:true}).click();
      await expect(panel.getByRole('button',{name:'确认发布所选油样',exact:true})).toBeDisabled();
      await page.getByRole('checkbox',{name:'选择完整油样 S021',exact:true}).uncheck();
      await expect(panel.getByRole('button',{name:'确认发布所选油样',exact:true})).toHaveCount(0);
      await page.getByRole('checkbox',{name:'选择完整油样 S021',exact:true}).check();
      await panel.getByRole('button',{name:'预览发布结果',exact:true}).click();
      await expect(panel.getByRole('button',{name:'确认发布所选油样',exact:true})).toBeDisabled();
      for(const checkbox of await panel.getByRole('checkbox').all())await checkbox.check();
    }
    await panel.getByRole('button',{name:'确认发布所选油样',exact:true}).click();
    if(target==='FINALIZE'){
      await expect(page.getByRole('alert')).toContainText('尚未确认');await page.reload();expect(writes).toBe(1);
    }
    const receipt=page.getByRole('region',{name:'正式导入结果'});await expect(receipt.getByRole('link')).toHaveCount(2);
    const link=receipt.getByRole('link').first();const barcode=await link.textContent();await link.click();await page.getByRole('button',{name:'加载油样',exact:true}).click();
    await expect(page.getByRole('region',{name:'导入来源'})).toContainText('未接收实物');
    await expect(page.getByRole('region',{name:'导入来源'}).getByRole('link',{name:'下载来源原件 SAMPLES.csv'})).toBeVisible();
    expect((await (await page.request.get('/api/laboratory/workbench/'+barcode)).json()).testing_status).toBe(target==='FINALIZE'?'FINALIZED':'OPEN');
    await expect(page.getByText('来源分析人员：未提供',{exact:true})).toBeVisible();
    await page.screenshot({path:'test-results/import-publication-'+target+'.png',fullPage:true});
    if(target==='FINALIZE'){
      await page.goto('/lab/reports?barcode='+encodeURIComponent(barcode!));
      await expect(page.getByRole('status').filter({hasText:'检测已整体定稿，尚未请求系统报告'})).toBeVisible();
    }
  });
}


test('分析员明确看到只能导入未定稿油样',async({page,baseURL})=>{
  const batch=await fixture(page,baseURL);
  const fixturePath=process.env.LAB_IMPORT_TWO_WRITER_FIXTURE??(await import('node:path')).resolve(process.cwd(),'../.cache/issue52-tests/s3-browser-actors.json');
  const actors=JSON.parse(await (await import('node:fs/promises')).readFile(fixturePath,'utf-8'));
  const login=await page.request.post('/api/auth/login',{headers:{Origin:new URL(baseURL!).origin},data:actors.analyst});
  expect(login.ok()).toBeTruthy();await page.goto('/lab/imports?batch='+batch.id);
  const panel=page.getByRole('region',{name:'发布完整油样'});
  await expect(panel).toContainText('当前账号可导入未定稿油样；整体定稿需具备定稿权限。');
  const target=panel.getByLabel('发布后状态');await target.focus();await target.press('ArrowDown');await target.press('Enter');
  await expect(target).toHaveValue('OPEN');
  await page.getByRole('checkbox',{name:'选择完整油样 S001',exact:true}).check();
  await panel.getByRole('button',{name:'预览发布结果',exact:true}).click();
  await expect(panel.getByRole('checkbox',{name:'确认导入为未定稿：暂不进入趋势和健康分析，不生成报告。'})).toBeEnabled();
});

test('补传共享 PDF，重新校验后按条码预览、下载并提示会话失效', async ({page,baseURL})=>{
  test.setTimeout(90000);
  const batch=await fixture(page,baseURL,true);
  await page.goto('/lab/imports?batch='+batch.id);
  await expect(page.getByText('待补传 1 份',{exact:false})).toBeVisible();
  const doc=await page.context().newPage();
  await doc.setContent('<h1>Original report for S001 and S002</h1>');
  const buffer=await doc.pdf();
  await doc.close();
  await page.getByLabel('选择原始 PDF').setInputFiles(['shared.pdf','extra.pdf'].map(name=>({name,buffer,mimeType:'application/pdf'})));
  await page.getByRole('button',{name:'上传原始 PDF'}).click();
  await expect(page.getByText('已保存 2 份 PDF，请重新校验暂存资料。')).toBeVisible();
  await page.getByRole('button',{name:'校验暂存资料',exact:true}).click();
  await expect(page.getByText('未被引用的 PDF：extra.pdf')).toBeVisible({timeout:45000});
  for(const name of ['S001','S002'])await page.getByRole('checkbox',{name:'选择完整油样 '+name,exact:true}).check();
  const panel=page.getByRole('region',{name:'发布完整油样'});
  await panel.getByLabel('发布后状态').selectOption('FINALIZE');
  await panel.getByRole('button',{name:'预览发布结果'}).click();
  await expect(panel.getByRole('button',{name:'确认发布所选油样'})).toBeVisible();
  for(const box of await panel.getByRole('checkbox').all())await box.check();
  await panel.getByRole('button',{name:'确认发布所选油样'}).click();
  const receipt=page.getByRole('region',{name:'正式导入结果'});
  await expect(receipt.getByRole('link')).toHaveCount(2);
  // Publication receipts have no ordering contract. Check both shared reports by source identity.
  const barcodes=await receipt.getByRole('link').allTextContents();
  const bySource=new Map<string,string>();
  for(const code of barcodes){
    const response=await page.request.get(root+'/published/'+encodeURIComponent(code)+'/sources');
    expect(response.ok()).toBeTruthy();
    bySource.set((await response.json()).provenance.external_sample_id,code);
  }
  expect([...bySource.keys()].sort()).toEqual(['S001','S002']);
  await page.goto('/lab/reports?barcode='+bySource.get('S002'));
  await expect(page.getByText(/T1 · TESTS.csv · 第 3 行/)).toBeVisible();
  const barcode=bySource.get('S001')!;
  await page.goto('/lab/reports?barcode='+barcode);
  await expect(page.getByText('extra.pdf')).toHaveCount(0);
  await page.getByRole('button',{name:'预览 shared.pdf'}).click();
  await expect(page.getByLabel('原始 PDF 第 1 页')).toBeVisible();
  const pending=page.waitForEvent('download');
  await page.getByRole('button',{name:'下载 shared.pdf'}).click();
  const file=await pending;
  expect(file.suggestedFilename()).toBe('shared.pdf');
  expect((await import('node:fs')).readFileSync(await file.path())).toEqual(buffer);
  await expect(page.getByRole('heading',{name:'第三方原始报告'})).toBeVisible();
  await expect(page.getByText('未请求',{exact:true})).toBeVisible();
  await expect(page.getByText(/T1 · TESTS.csv · 第 2 行/)).toBeVisible();
  await page.getByRole('button',{name:'生成系统汇总报告'}).click();
  await expect(page.getByRole('button',{name:'预览系统汇总'})).toBeVisible({timeout:30000});
  await page.getByRole('button',{name:'预览系统汇总'}).click();
  await expect(page.getByLabel('系统汇总 PDF 第 1 页')).toBeVisible();
  await page.getByRole('button',{name:'关闭预览'}).first().click();
  await page.screenshot({path:'test-results/import-system-summary.png',fullPage:true});
  const summaryDownload=page.waitForEvent('download');
  await page.getByRole('button',{name:'下载系统汇总'}).click();
  const summary=await summaryDownload;
  expect(summary.suggestedFilename()).toBe(barcode+'.pdf');
  const content=(await import('node:fs')).readFileSync(await summary.path());
  expect(content.subarray(0,5).toString()).toBe('%PDF-');
  expect(content.equals(buffer)).toBe(false);
  const session=await (await page.request.get('/api/auth/session')).json();
  const withdrawn=await page.request.post('/api/laboratory/samples/'+barcode+'/finalization-withdrawals',{
    headers:{Origin:new URL(baseURL!).origin,'X-CSRF-Token':session.csrf_token},data:{reason:'资料复核'}});
  expect(withdrawn.ok()).toBeTruthy();
  await page.getByRole('button',{name:'下载系统汇总'}).click();
  await expect(page.getByText('报告已生成，可在线预览或下载。')).toHaveCount(0);
  await expect(page.getByLabel('系统汇总 PDF 第 1 页')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'下载系统汇总'})).toHaveCount(0);
  await expect(page.getByText('检测尚未整体定稿，无法生成报告。')).toBeVisible();
  await expect(page.getByRole('button',{name:'生成系统汇总报告'})).toHaveCount(0);
  await page.getByRole('button',{name:'预览 shared.pdf'}).click();
  await expect(page.getByLabel('原始 PDF 第 1 页')).toBeVisible();
  await page.context().clearCookies();
  await page.getByRole('button',{name:'下载 shared.pdf'}).click();
  await expect(page.getByRole('alert')).toContainText('登录已失效');
});

test('保存恢复请求失败时不上传 PDF，也不宣称已保存',async({page,baseURL})=>{
  const batch=await fixture(page,baseURL,true);
  await page.addInitScript(()=>{
    Storage.prototype.setItem=function(){throw new DOMException('write failure','QuotaExceededError');};
  });
  let uploads=0;
  page.on('request',r=>{if(r.method()==='POST'&&r.url().includes('/files?'))uploads++;});
  await page.goto('/lab/imports?batch='+batch.id);
  await page.getByLabel('选择原始 PDF').setInputFiles({name:'shared.pdf',mimeType:'application/pdf',buffer:Buffer.from('not sent')});
  await page.getByRole('button',{name:'上传原始 PDF'}).click();
  await expect(page.getByRole('alert')).toContainText('尚未发送');
  await expect(page.getByText(/已保存 1 份 PDF/)).toHaveCount(0);
  await expect(page.getByText(/待上传 1 份/)).toBeVisible();
  expect(uploads).toBe(0);
});

test('原批次续办，选择正式设备和多行方法，补传后重验', async ({page,baseURL})=>{
  test.setTimeout(90000);
  const batch=await fixture(page,baseURL,true,true);
  await page.goto('/lab/imports?batch='+batch.id);
  const filter=page.getByLabel('油样处理状态');
  const [download]=await Promise.all([page.waitForEvent('download'),page.getByText('下载全部问题清单（JSON）').click()]);
  expect(download.suggestedFilename()).toBe('issues-'+batch.id+'-r2.json');
  await filter.selectOption('READY');
  await page.getByRole('checkbox',{name:'选择完整油样 S003'}).check();
  const panel=page.getByRole('region',{name:'发布完整油样'});
  await panel.getByRole('button',{name:'预览发布结果'}).click();
  await expect(panel.getByRole('button',{name:'确认发布所选油样'})).toBeVisible();
  for(const box of await panel.getByRole('checkbox').all())await box.check();
  await panel.getByRole('button',{name:'确认发布所选油样'}).click();
  await expect(page.getByRole('region',{name:'正式导入结果'})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('region',{name:'批次续办'})).toContainText('待处理 20');
  await filter.selectOption('BLOCKED');
  await page.getByRole('button',{name:'查看油样 S001'}).click();
  await page.getByRole('button',{name:'核对油样 S001'}).click();
  await page.getByLabel('整机或变压器序列号').fill('TX-CURRENT-2002');
  await page.getByRole('button',{name:'搜索正式资产'}).click();
  const asset=page.getByLabel('核对 formal_asset_id',{exact:true});
  await expect(asset).toHaveValue('');
  await page.getByRole('button',{name:'选择变压器 TX-CURRENT-2002'}).click();
  await expect(asset).toHaveValue('40000000-0000-0000-0000-000000000002');
  await page.getByLabel('本行核对原因').fill('Checked transformer');
  await page.getByRole('button',{name:'保存本行核对'}).click();
  const validate=page.getByRole('button',{name:'校验暂存资料',exact:true});
  await validate.click();
  const bulk=page.getByRole('region',{name:'批量关联检测方法'});
  await expect(bulk).toBeVisible({timeout:45000});
  for(const id of ['S001','S002']){
    await page.getByRole('button',{name:'查看油样 '+id}).click();
    await bulk.getByLabel('关联方法 '+id+' · T1').check();
  }
  await bulk.getByLabel('采用方法版本').selectOption(batch.mid);
  await bulk.getByLabel('关联原因').fill('Explicitly verified both methods');
  await bulk.getByRole('button',{name:'保存 2 行方法关联'}).click();
  await expect(validate).toBeEnabled();
  const doc=await page.context().newPage();
  await doc.setContent('<h1>Shared report</h1>');
  const buffer=await doc.pdf();
  await doc.close();
  await page.getByLabel('选择原始 PDF').setInputFiles({name:'shared.pdf',buffer,mimeType:'application/pdf'});
  await page.getByRole('button',{name:'上传原始 PDF'}).click();
  await expect(page.getByText('已保存 1 份 PDF，请重新校验暂存资料。')).toBeVisible();
  await validate.click();
  await expect(page.getByText('当前筛选暂无可显示油样',{exact:false})).toBeVisible({timeout:45000});
  await filter.selectOption('READY');
  await expect(page.getByRole('checkbox',{name:'选择完整油样 S001'})).toBeEnabled();
  await filter.selectOption('DUPLICATE');
  await page.getByRole('checkbox',{name:'选择完整油样 S003'}).check();
  await panel.getByLabel('发布后状态').selectOption('FINALIZE');
  await panel.getByRole('button',{name:'预览发布结果'}).click();
  await panel.getByText('核对正式记录',{exact:false}).click();
  await expect(panel).toContainText('MOISTURE EQ 1.230000 TEST-UNIT');
  await expect(panel).toContainText('将已有未定稿油样整体定稿');
});

test('历史归属未核实的日期资料可定稿，重登后取消剩余项保留已发布油样',async({page,baseURL})=>{
  test.setTimeout(90000);
  const batch=await fixture(page,baseURL,false,false,true);
  const url='/lab/imports?batch='+batch.id;
  await page.goto(url);
  await page.getByRole('checkbox',{name:'选择完整油样 S001',exact:true}).check();
  const panel=page.getByRole('region',{name:'发布完整油样'});
  await panel.getByLabel('发布后状态').selectOption('FINALIZE');
  const preview=panel.getByRole('button',{name:'预览发布结果',exact:true});
  await preview.click();
  await expect(panel).toContainText('请核实物理变压器');
  await panel.getByLabel(/历史归属未核实的核对原因/).fill('已核对实物铭牌，缺少旧现场安装记录');
  await preview.click();
  const confirm=panel.getByRole('button',{name:'确认发布所选油样'});
  await expect(panel.getByRole('checkbox').first()).toBeVisible();
  for(const checkbox of await panel.getByRole('checkbox').all())await checkbox.check();
  await confirm.click();
  const result=page.getByRole('region',{name:'正式导入结果'});
  const barcode=await result.getByRole('link').first().textContent();
  expect(barcode).toContain('DGA-');
  await page.context().clearCookies();
  const login=await page.request.post('/api/auth/login',{headers:{Origin:new URL(baseURL!).origin},data:{username:'browser-admin',password:'Browser changed passphrase 84!'}});
  expect(login.ok()).toBeTruthy();
  await page.goto(url);
  await page.getByText('取消剩余导入',{exact:true}).click();
  await page.getByLabel('取消原因').fill('仅验收首份');
  await page.getByRole('button',{name:'确认取消剩余导入'}).click();
  await expect(page.getByText(/已取消剩余导入 · 仅验收首份/)).toBeVisible();
  await page.goto('/lab/reports?barcode='+barcode);
  await expect(page.getByText(/T1 · TESTS.csv · 第 2 行/)).toBeVisible();
  await page.getByRole('button',{name:'生成系统汇总报告'}).click();
  await page.getByRole('button',{name:'预览系统汇总'}).click({timeout:30000});
  await expect(page.getByLabel('系统汇总 PDF 第 1 页')).toBeVisible();
});
