# 实验室检测资料导入（格式 v1）

入口为 /lab/imports，公开应用门面为 laboratory.public.LaboratoryImports。可下载模板/虚构示例，显式确认来源身份与用途，保存 XLSX 或两份 UTF-8 CSV 原件，并显式排队后台校验。分页预览保留完整检测行、未关联检测和稳定问题定位；逐行核对保留原值、覆盖值、解析值及历史。重开批次可继续同一请求并下载原始字节。“原件已确认保存”只说明文件收件已经提交，不说明科学资料已核实。

暂存不会创建正式油样、检测、样品容器、临时/正式资产、有效定稿或报告任务。PDF 原件按下方规则单独上传。当前 analyst 可发布未定稿油样，整体定稿要求 laboratory.finalize（管理员具备）；0035 迁移移除 analyst 的旧定稿授权。

## 模板与文件

下载 GET /api/laboratory/imports/template?format=XLSX&version=1；example=true 下载明确标注虚构的示例。XLSX 包含 Format、Instructions 及两张中文业务表。Format 为 version=1、format=LABORATORY。format=CSV_PAIR 下载 ZIP，内含 samples.csv、tests.csv、instructions.json；ZIP 是下载包装，不可上传。上传时分别选择两份 CSV 的角色。

“油样信息”/samples.csv 的完整 18 列：

~~~text
source_lab_key,source_lab_name,external_sample_id,source_site_name,source_whole_unit_serial,source_transformer_serial,formal_asset_id,system_asset_number,sampled_at,sampled_timezone,sampling_context,physical_received,received_at,received_timezone,container_count,report_filenames,notes,source_note
~~~

“检测结果”/tests.csv 的完整 39 列：

~~~text
source_lab_key,external_sample_id,external_test_id,test_type,measured_at,measured_timezone,source_method,source_method_version,method_version_id,report_selected,source_instrument,source_analyst,source_qa,h2_value,h2_qualifier,h2_unit,ch4_value,ch4_qualifier,ch4_unit,c2h2_value,c2h2_qualifier,c2h2_unit,c2h4_value,c2h4_qualifier,c2h4_unit,c2h6_value,c2h6_qualifier,c2h6_unit,co_value,co_qualifier,co_unit,co2_value,co2_qualifier,co2_unit,result_value,result_qualifier,result_unit,notes,source_note
~~~

每个检测行表示一次完整来源检测；DGA 同行保留全部七项，复测使用另一个 external_test_id。外部油样/检测标识是最多160字符的文本，保留大小写和前导零。notes 与 source_note 分别保留，均最多2000字符。原检测者/QA/仪器陈述与上传核对人员分开。

空白、数值0、ND、LT、GT 含义不同。ND 无数值，LT/GT 使用真实边界值；不自动平均、换算单位或猜测 ASTM/方法兼容性。DATE 不补午夜；缺失时区/精度及 DST 折叠/间隙不能靠浏览器时区推断。模板字段说明列出精确长度和未来验证约束；校验按实验室当前公开方法配置逐项报告问题；缺配置或未知单位仅生成问题，不猜兼容性或修正值。

单 XLSX≤10MiB；每份 CSV≤10MiB，两份≤20MiB。上传 MIME 分别严格为 application/vnd.openxmlformats-officedocument.spreadsheetml.sheet 或 text/csv。文件名1–255字符，拒绝路径、控制字符和不匹配扩展名。校验执行500油样/2000完整检测、XLSX展开50MiB/200成员/150000单元格和32767字符单元格上限。拒绝公式、宏、外部关系、加密、不安全/重复ZIP路径、稀疏超界XML、无效UTF-8/引号/表头。超限和语法错误形成阻塞文件问题且不保存部分当前预览行。

## 第三方原始报告

在油样表的 report_filenames 列填写 JSON 数组，例如 `["2026-01 A.pdf","补充.pdf"]`。没有原始报告时留空或填 `[]`。使用大小写完全一致的文件名，不要填路径。多个油样可声明同一份文件。文件摘要用于核对字节，不能代替来源油样编号。

在暂存批次中选择一份或多份原始 PDF 并上传。每份最多 20 MB，每批最多 100 份，合计 200 MB（1 MB = 1,000,000 字节）。每份使用独立的原件请求和恢复键。收件时核对 MIME、文件名、PDF 文件标记及客户端提交的 SHA-256，保留字节数和摘要。此类检查不验证报告内容或科学结论。未确认的预留占用名额，恢复时使用原请求。相同文件名与内容重复提交复用已确认原件，同名不同内容须更名并核对表中声明。

上传完成后点击校验。已匹配的报告可供多个油样共享。尚未上传的声明只阻断关联油样，可先发布其他合格油样。未被引用的 PDF 留在批次内。补传后批次版本递增，需要重新校验。方法版本可设置“批量导入时必须提供原始 PDF”，旧配置默认不要求。未提供时不生成替代报告。

正式发布将相应文件引用和油样一并保存。工作台及报告页可预览、下载原始报告，撤回定稿不删除原件。读取需要当前 laboratory.read 和该条码上的文件关联。原始报告与系统汇总独立，不做 OCR 或数值解析。迁移 0037 保留历史文件和原有表格上限，保留 PDF 后仅支持向前恢复。

## 来源身份与核对

批次用途必须为 HISTORICAL 或 DAILY。可显式提供 IANA 来源时区及确认状态；上传时间不能充当采样、测量或实物接收时间。

source_lab_key 是批次内别名（字母开头，字母/数字/下划线/短横线，≤80），不等于全局身份。来源确认必须选择：

- NEW：明确名称、IN_HOUSE/THIRD_PARTY、确认理由及“独立来源”确认；先获取全部同名候选的 candidate_digest，再显式提交。目录非唯一名称，同名不会合并。
- REFERENCE：显式选择已有稳定 UUID 与理由；引用不修改名称或来源种类。

来源身份只在成功创建批次/核对修订事务中建立。候选变化返回 source_candidates_changed；原请求作为 REJECTED 保留，用户重新核对后才能明确创建新请求。不存在独立来源 CRUD。元数据、绑定或所采用原件的核对需 expected_revision、理由及新的 intent；过期修订返回 import_stale_revision，不能覆盖他人的核对。

## 收件、恢复与私有原件

创建/收件/核对使用 actor 私有 UUID Idempotency-Key，绑定确切操作及原参数摘要。同一 key 的相同请求返回原冻结结果；更改内容、文件名、角色或操作返回409。操作查询 /operations/{key} 只有原 actor 且当前拥有 laboratory.write 时可用。批次及原件历史可由其他当前实验室写入者访问，但不会暴露对象地址、存储 key、租约 token 或他人的 intent key。

收件先将 PENDING 操作与不可变文件身份提交到数据库，再在事务外写 FileStore，最后在当前授权、租约 token 和批次锁保护下确认 RECEIVED、冻结完成结果并递增 revision。第一次确认的该角色文件成为所采用原件；角色已占用时晚到收件只加入未采用历史，不自动替换。每次成功收件/核对均留历史并使旧验证结果失效；重新显式校验后才产生新的当前解析结果。

PENDING/RETRYABLE 历史保留原上传者及恢复元数据和可能已写入的字节；没有取消、删除或代用他人 key 的动作。另一个当前 lab writer 可用自己的 intent 在同批上传替代原件，并明确选择已 RECEIVED 的文件。显式选择尚未 RECEIVED 的文件才返回 scoped files_pending，不会因无关历史阻塞整个批次。

浏览器发送前在 actor 专属 sessionStorage 保存并读回精确请求；不可保存时零 POST、保留输入。上传只保存文件名/MIME/长度/SHA等恢复元数据，不在网页存储中保存文件字节。重开先查询原操作；未确认收件时须重新选择同一原件，校验其元数据与 SHA 后使用同一 key。404/503、超时、401/403 或丢失 COMMIT 回执不等于已失败，不静默生成新 key。明确 REJECTED 后才能显式放弃旧请求并提交新意图。

上传进度百分比是已发送字节，100%后仍等待服务器确认；只有 FILE_RECEIVED 表示已提交。FileStore失败返回安全503且不得声称已收件。COMMIT结果未知时保留原 key 和文件，查询/重试恢复，不做自动清理。私有原件下载每次重新检查当前权限及字节长度/SHA，响应 private,no-store/nosniff，审计成功下载；损坏或不可读返回503。

## 权限与接口

所有暂存读写（含模板、来源目录、历史、操作查询、原件）均要求当前 laboratory.write；仅 laboratory.read/assets.read/analysis.read 不够。HTTP 变更还要求同源 Origin 和会话 CSRF。角色撤销后旧 actor 及会话不能访问；原对象不会因此删除。

路由统一位于 /api/laboratory/imports：

- GET /template、/sources、空路径列表、/operations/{key}、/{batch_id}。
- POST 空路径创建；POST /{batch_id}/files 接收指定 role 的原始字节。
- GET /{batch_id}/files 分页原件历史；GET /{batch_id}/files/{file_id}/original 下载。
- POST /{batch_id}/revisions 核对元数据/绑定/所采用原件或行 changes；GET 同路径分页核对历史。
- POST /{batch_id}/validations 使用 expected_revision 排队；GET /{batch_id} 查看真实阶段/计数。
- GET /{batch_id}/samples、/samples/{row_id}?test_page=1、/unassigned-tests 与 /issues 分页读取；问题包含原件/表/逻辑行/字段及可导航页码。

列表、原件、油样、关联/未关联检测与历史固定20项/页，问题50项/页；批次列表支持 q（批次号/文件名）、state、purpose、来源 UUID、参与 actor UUID、UTC创建日 created_from/to。JSON请求最大32MiB。格式/字段/角色错误为422或415，大小413，私有资源不存在404，冲突409，数据库变更结果未知503 import_write_unknown、读取暂不可用503 import_read_unavailable、对象存储503 object_storage_unavailable；均不暴露 SQL、凭据或原件内容。

## 验证边界

验证通过公开门面与真实 PostgreSQL，HTTP/生产构建浏览器，以及配置化 MinIO/Azurite 的真实校验任务进行。独立迁移用历史命名空间；HTTP/browser使用独立整库，避免 create_app 的 options 覆盖 search_path。历史收件证据见 work-units/issue-52-s1.md，剩余实现的最终命令与结果见 work-units/issue-52-remaining-implementation.md。#53 负责正式发布，本入口没有发布按钮。



## S1 收件恢复修复契约（独立审查后有限修复）

同一次待确认提交只占用一个保存意图；文件摘要读取或请求完成前重复点击保存不会产生第二个 key。成功后可发起下一次明确上传；失败或响应未知仍保留原 key、参数与输入，按原操作查询/重试。

服务端严格 CREATE/REVISE 模型拒绝时，实验室门面先核实该输入确实无效，再在当前授权和 actor/key 锁下提交 REJECTED 操作与安全审计，之后 HTTP 才可返回422：

~~~json
{"code":"invalid_import_input","disposition":"DURABLE_REJECTED","operation":{"state":"REJECTED","action":"CREATE","batch_id":null,"result":{"code":"invalid_import_input","status":422,"details":null},"error_code":null}}
~~~

前端只在这个严格证明或原 actor 的 operation 查询明确 REJECTED 时显示显式“准备新的核对”动作。用户点击后可更正原输入，下一次提交才使用新 key；不会自动丢弃或更换。服务器大小写敏感的 IANA 名称拒绝也能按此流程恢复，不依赖客户端某一个时区的特判。

该证明表示拒绝记录已提交、业务写入未执行。普通命令采用规范化严格模型摘要；预绑定拒绝采用独立 rejection_contract=1 命名空间，只保存原解析 JSON 的规范摘要及修订路由批次上下文，避免把非法 NUL 等文本写入 JSONB。已有不同 action/参数或已完成操作不会被覆盖。审计失败、COMMIT未知、未确认读回都不返回该证明；401/403/404/503、无证明的422、格式损坏或丢失响应继续保留原意图。这不是取消、删除或代用他人 key 的接口。

批次历史 q 的文件名/批次号比较统一使用 PostgreSQL lower 对查询及被查文本两侧执行同一规则；不修改保留原名，不使用 Python casefold，也不把 ß 与 SS 合并为同一文件名。总数和20项分页来自同一个完整查询快照。来源实验室候选目录原有的 casefold 候选语义及显式稳定身份规则保持不变。


## 后台校验与行核对

worker 使用与 API 相同的 Settings/FileStore：`python -m dga.laboratory.import_worker`（`--once` 处理至多一项）。Compose 启动 laboratory-import-worker，无额外 broker。任务冻结已确认的所采用原件清单、批次版本、来源绑定及覆盖值；无关历史 PENDING/RETRYABLE 不阻塞。当前请求者在领取及完成时重新鉴权。租约/token/当前任务/版本/清单共同防止旧任务回写；基础设施或哈希失败为 FAILED，可显式重检。语法/容量错误为 COMPLETE 加阻塞文件问题；COMPLETE 不表示可正式使用。

同一版本重新校验进入 QUEUED/RUNNING/FAILED 时旧解析结果明确过期，只有新的 COMPLETE 任务结果可标当前。目录指纹及校验时点可见；进度是实际处理字节或行数，不能将上传100%当作服务端提交或科学校验完成。

行核对请求 changes 为 row_id 与严格允许的业务列标量映射，测量值必须保留词法十进制文本；禁止嵌套对象、浮点、未知字段、重复行、超长备注与行更正/原件切换同一请求。每次需 expected_revision、原因和私有 intent；审计、覆盖值、修订与冻结操作结果原子提交。原件不变，核对不会创造复测。历史分页展开每个受改行的前后值，批次条目不复制全部行。来源别名更正仍需明确 NEW/REFERENCE，缺身份只产生问题。

核对后显示过期原解析值，用户显式重检；原检测者/QA 始终作为来源陈述，上传核对者由本地审计另记。source_note 与 notes 各2000 Unicode码点，界面显示计数并拒绝超长，不静默截断。未知响应、普通404/401/403/503、无证明422继续保存原 key/完整参数/旧版本；只有已提交 REJECTED 证明和用户明确准备新请求后才重新基于最新版本核对。


## 完整时刻正式发布（#53）

1. 下载模板，确认来源、用途，保存原件并完成当前版本校验。
2. 在完整油样清单跨页勾选（最多500个）。所有关联检测同进同退，不单独删除坏行后导入；未选油样继续暂存。
3. 选择“未定稿”或“整体定稿”，点击“预览发布结果”。逐项核对阻断原因、来源警告和新增/跳过数量，再明确确认发布。
4. 成功结果给出正式条码。可进入工作台加载油样，查看来源实验室、外部编号、来源备注及原件下载；台账展示历史/日常、实物状态和来源。

仅支持已确认的物理变压器、可验证采样时历史位置、适用方法版本及明确采样/测量时刻。DATE、不明上下文仍保留暂存等待后续能力。无实物：received_at为空、容器0；有实物：真实接收时刻、1–20只瓶。不会把导入时间冒充采样或接收时间。

同一稳定来源UUID+外部油样/检测号是身份；规范业务内容相同跳过（例如相同时点的不同偏移写法、等价小数文本），仅来源备注不同不造复测。不同内容阻断，不覆盖。已发布行不能改换来源身份再次建样。来源原文、原件及批次修订始终保留；普通工作台不修改/删除来源检测或改写来源基础信息，可新增本地复测、切换采用项和授权定稿。来源更正属于#59。

未定稿不进入分析；整体定稿生成不可变schema3事实，进入既有趋势/健康/报警，不自动请求PDF。撤回后不再提供当前有效结果，但历史报警按原生命周期保留。正式阈值、方法兼容性均不猜测。来源分析人员、仪器、QA缺失显示“未提供”；本地导入操作者仅是审计责任人，不冒充原检测人或校准/QA执行者。

HISTORICAL只计总创建数量，不计今日创建/今日检测；DAILY以实际创建的America/Chicago日期统计，不回填历史日期。历史用途不会重分类既存手工油样。

公开接口：POST /{batch}/publication-preview、POST /{batch}/publications。命令含expected_revision、完整sample_row_ids、OPEN/FINALIZE；发布另含preview_digest及明确确认的警告ID。发布前在同一事务重新核对当前权限、文件清单/哈希、资产、配置及已存在正式记录；目标变化返回import_preview_changed。全部所选油样、检测、采用项、源映射、定稿事实、审计及成功回执原子提交。未知响应保留原key，查询原操作；已完成回执即使原件暂不可读仍可恢复，不能另造意图重复导入。

正式来源读取：GET /published/{barcode}/sources、GET /published/{barcode}/files/{file_id}，要求当前laboratory.read且文件确实绑定该正式样品。私有下载重新校验权限和字节哈希；不授予只读者暂存编辑权或暴露存储key。既有普通收样、旧v1/v2事实与PDF读取保持兼容。

数据库追加0035/0036，保留来源记录后只能向前恢复，不用破坏性降级清理验收数据。

## 定稿后请求系统汇总（#55）

在报告中心查询导入油样条码。第三方原始 PDF 可独立预览、下载，未提供时明确标示。来源区展示来源实验室、外部油样号、采样设备、来源备注及当前采用检测的原文件和行号。缺失行号的历史来源保持未知。本地复测被采用时单独标明。分析页的条码报告链接沿用实验室读取鉴权，工作台和设备链接各自检查权限。

导入油样定稿后默认显示“未请求”。有 laboratory.finalize 权限的用户点击“生成系统汇总报告”后，系统根据该次定稿的冻结资料生成中文 PDF。生成失败可重试，定稿的有效性与分析不受影响。撤回后当前汇总失效，原件仍可查。重新定稿后需重新请求。普通工作台收样仍自动排队。

接口沿用 /api/laboratory/reports/by-barcode/{barcode}。GET 状态对已定稿的导入油样返回 summary_key 和 trace。POST /summary 提交 JSON 字段 summary_key 和 CSRF 请求头；同一定稿重复请求只返回当前状态。导入报告 POST /retry 和页面 GET /file 带查询参数 summary_key，防止旧页面误操作新定稿。文件仍需 laboratory.read 和当前有效定稿，校验摘要并记录下载审计。标识仅用于一致性检查，不能代替登录授权。

复用现有报告 worker、私有文件存储和迁移链。正式品牌设计另行确认。仅有日期的历史写入见下文。

## #57–58 业务时间与归属

0038 对采样、检测和定稿采样索引分别保留精确 UTC 时刻或来源业务日期，二者互斥。原时刻不改写。日期以 YYYY-MM-DD 传递，来源时区、偏移和原值随来源证据冻结。台账和趋势按来源业务日筛选 DATE，精确时刻仍按芝加哥业务日。已知时区按当地整日核实，未知按 UTC±14 覆盖可能区间。安装历史允许同日多次按时刻变更，任一途经节点在期间内切换均不能认定整日归属。

仅物理身份已核实时须填写原因并确认警告，保留来源陈述，空历史路径不归属任何现场。日期并列不推断先后，经过时间未知不算年化和回归。健康和报警只使用确定已发生的采样，明确更晚且适用的正常结果才能解除。系统创建、收样、审计仍需精确时刻。

## #56、#59、#60 核对与恢复

批次在实验室导入页按权限重开。保留原件，核对修改另存修订和原因。选择完整油样，按该油样全部关联检测预览。问题清单保留行号和核对值。新增和引用分开计，跳过按曾跳过的不同油样计，可与其他计数重叠。当前未定稿和已定稿数按正式状态刷新。

相同来源实验室、外部油样号、检测号组成来源键。仅来源备注不同不会新增检测。不同检测号可追加复测，同键变化需对照旧值并写明原因。单选时可明确关联已有兼容的批量油样条码，核对物理身份、用途、采样、实物和来源。不能借关联操作改换实物、改写原始安装快照或静默撤回定稿。已定稿先由有权人员在工作台撤回，重新预览后提交，再定稿并按需请求汇总。新汇总按当前采用结果的来源文件和行号追溯，旧原始 PDF 保留。

v2 资产和实验室批次在详情内取消。取消与发布互斥，保留已发布资料、已接收原件和审计。超时先查询原操作，查不到不代表失败。原样重试沿用同一键，明确拒绝后重读批次。失效任务不能写回。资产整体提交，实验室按已选完整油样原子提交。

## #61 集成复测

使用隔离的 PostgreSQL 测试库和项目标准测试命令。先升级到 0040_import_stop，再同步更新 API、前端和后台进程。启用日期写入后不能切回只读精确时刻的旧程序。故障时暂停写入，保留数据库与对象文件，优先前向修复或成套恢复到兼容版本。禁止为回退删除已经产生的业务资料。

- backend/tests/test_bulk_delivery.py 覆盖组合上限、跨批更正再定稿和报警先后。配合 test_device_material_import、test_laboratory_import_codec、test_import_stop 和各迁移用例验证文件边界、取消竞争与旧资料。
- 浏览器按现场导出和零设备现场、设备物料、历史油样双表和共享 PDF、补项重验、未定稿和定稿、汇总、跨会话取消的顺序核对。重载后先查原操作，检查未知结果未被当成失败。
- 模拟规则仅适用于隔离测试。云端认证、真实云存储、正式阈值和生产部署不在本次范围。
