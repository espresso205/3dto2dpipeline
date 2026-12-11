# 三转二制图与工作台交接

接手基线为 `main` 的 `3b0fed6`。项目用公开二维图纸考察 agent 能否重建三维模型，协调端持有原始 STEP 并评分。用户已将 **NEMA‑17 电机安装支架 Q01 图版 03** 指定为统一制图样板。CADGenBench 和企业题可以用来比较尺寸如何落在视图上，版式验收以 Q01-r03 为准。[母版 PDF](../cases/nema17-r03/evidence/drawing.pdf)　[母版第一页](../cases/nema17-r03/public/Q01/sheet-1.png)　[母版第二页](../cases/nema17-r03/public/Q01/sheet-2.png)　[可编辑 DXF](../cases/nema17-r03/public/Q01/drawing.dxf)

## 中文图纸与分页

当前 `benchmark_drawing.build` 按源 STEP 摘要为 NEMA 复制已核准母版，普通零件和装配详图走 `engineering` 与 `sheets.Drawing` 的英文横栏。改动要覆盖本机上传、批量抓取、装配总图、逐件详图和修图再生成的共用入口。用新模板版本生成子图版，保留旧冻结包及其附件摘要。[出图分流](../cad_pipeline/benchmark_drawing.py)　[通用布局](../cad_pipeline/sheets.py)　[母版图框](../case_tools/sheet_format.py)

| 设计决定 | 实施和验收 |
| --- | --- |
| 统一视觉规范 | 复用 A4 横向图框和右下角 180 × 56 mm 的 `A4_TITLE_GRID` 可编辑中文标题栏。从待转换的 STEP 生成该题的视图和尺寸。将样板写死的零件名、图号、比例、日期和总页数参数化。视图名称、剖视、局部详图、孔深和技术说明采用中文工程表达，保留 Ø、R、mm 等符号。投影字段、视向箭头和实际投影一致。没有来源的材料填“未指定” |
| 优先一页讲清一件 | 先从 STEP 列出必标特征，再选能解释它们的最少视图。尺寸就近落在可见轮廓、剖面或放大详图上。把标题栏、尺寸链、引线和文字边界一同纳入排版。能在 A4 实际打印尺寸下清楚排入一页的内容放在一页。确实放不下时记录分页原因，并在同一 PDF 中续页 |
| 复杂件与装配 | 用当前五页的八齿链轮实测页数、覆盖和可读性。节距、齿数、轴孔、轮毂和冠部先按特征组织，非标准齿廓用带基准的局部详图补足。总装保留 BOM、件号、数量、相对位姿和详图引用，相同定义复用详图。图号不同但可合订的题面导出为一份 PDF，保留图号、页序和件号引用。评测端记录每题实际收到的文件数与总页数 |

用能在一页说明的通孔板做正例，目视检查 PDF 和 PNG 是否同样清楚。母版自身有两页，第一页的 A—A 剖切位置与第二页断面相互对应。链轮改版交付原版与新版的页数、附件数和逐项覆盖对照。[NEMA 版面说明](../cases/nema17-r03/README.md)　[现行零件与装配出图](../cad_pipeline/engineering.py)　[现行齿形详图](../cad_pipeline/radial.py)

## 默认产物与导出

每次转换和修订都应同时得到可打印的 PDF 和每页一张的 PNG。现有管线已从最终 PDF 渲染送审 PNG，保留这个入口。网页建包已有 PDF、PNG、JPEG 选择和附加 DXF 选项。命令行 `export_approved` 固定为 PDF。将格式选择放在导出动作上，网页与 CLI 都能选择 PDF 或 PNG。发给 agent 的包只装入所选媒介，用户可另取含对应 GT 的配对包。[产物渲染](../cad_pipeline/visual_review.py)　[冻结与导出](../cad_pipeline/workbench/packs.py)　[题包页面](../cad_pipeline/workbench/static/catalogue.js)

验收时，用同一新图版分别导出两种格式，对照图号、页序、图页内容、页数与 GT 摘要。当前审图 PNG 为 160 dpi，冻结 PNG 按 200 dpi 重渲染；建议直接导出已审 PNG，或核验新渲染件并记录其真实摘要。核对公开 ZIP 只有所选题面及公开资料，配对 ZIP 的 GT 逐题对应。新题包继续按图版勾选。

## 图纸准确性与首审修复

**图纸通过的主依据是与原始 STEP 的特征对应。** 从原 STEP 独立量取轮廓、孔径、孔深、中心位置、台阶、槽、圆角、齿形、剖面和装配关系。按适用项记录源件或实例标识、测值、图号、页、视图、标注实体、实读值和允许误差。重新打开最终 DXF 核对定义点、显示值和所在特征；在最终 PDF/PNG 上核对可见性、裁切和引线落点。对照原始 STEP 的特征清单逐项核验，列出图面遗漏或仍无法核实的特征。中文化时同步修改依赖 `BORE`、`Centre`、`THRU`、`DEPTH` 字符串的回读逻辑，优先使用结构化特征与数值做对应。[回读与覆盖检查](../cad_pipeline/drawing_checks.py)　[轮廓重投影](../cad_pipeline/workbench/contours.py)

工作台独立显示“图纸核验”和“复原评测”。高复原分遇到错误孔深仍应退图。完整图纸遇到低复原分可以发起抽查，图纸结论仍由 STEP 核验决定。以 NEMA 的 29 项尺寸和 7 份带错图为回归基线，补测孔距正确但整组错位、装配件漏放和深度丢失。[尺寸回读基线](../cases/nema17-r03/evidence/drawing-review.json)　[反例](../cases/nema17-r03/evidence/negative-checks.json)

**首审退回时，在待修图版上显示“本机 Agent 修图并复核”按钮。** 零件库的待修项应能直达该操作，审图页同时展示退回原因。现有“重新审核”调用 `POST /v1/drawings/{key}/auto-review`，复查原图版。“新建修订”可接收编辑后的 DXF。后台 `audit_one` 对部分排版问题已有自动重试，几何缺项常停在首次退回。[审图动作](../cad_pipeline/workbench/api.py)　[已有修图循环](../cad_pipeline/auto_review.py)　[图版派生](../cad_pipeline/workbench/edited.py)

点击后交给本机 agent 当前退回图版、原始 STEP 和逐项问题。记录父图版与任务 ID，展示修图中、核验中及最终结果。已有自动修复在运行时转入该任务，重复点击复用同一任务。成功生成子图版后重新生成两种产物，执行几何回读与逐页视觉复核，再更新打包资格。失败时保留原图、尝试记录和未解决的特征。验收覆盖一次可修的排版退回，以及一次确实缺少定形尺寸的退回。[弹簧、直齿轮、法兰的退回证据](../data/benchmark-v1/evidence/diversity.json)

## 评测记录中的 Fusion 与 GLM

| 路径 | 当前事实 | 接手后页面应回答的问题 |
| --- | --- | --- |
| 提交候选 STEP | `POST /v1/step-submissions` 读取冻结的 `pack` 与该题 GT，启动本地 `score-step` 做几何比较，运行不依赖语言模型或 Fusion | 我提交的是哪道题、哪份候选、哪份真值，几何与装配各得多少分？ |
| 用 Fusion 读图建模 | `POST /v1/evaluations` 当前读取旧 `release`。网页会过滤新版 `step-benchmark/1`。服务端读协调器配置，覆写题目、路径与坐标模式，继承 provider 与 model，经管理 MCP 执行能力检查、预检和派发 | 当前题包是否兼容？本次请求用哪套 CLI 和模型？Fusion 到了哪一步，有无候选 F3D、重开导出的 STEP 和结果？ |

[候选 STEP 评分](../cad_pipeline/workbench/submissions.py)　[Fusion 适配器](../cad_pipeline/workbench/fusion.py)　[运行列表和发起对话框](../cad_pipeline/workbench/static/pages.js)

**已查明 GLM 的来源。** 本机解析到的协调器配置文件名为 `pipeline-v4-rollback-20261125.json`，其中 `provider=claude`、`model=glm-5.1[1m]`、`execution_backend=unified_gateway`。同账号试运行 `eval-9689c02b895442cd` 的配置副本和插件历史结果也记录了该模型名。`claude` 在这里是 CLI 适配器名，`glm-5.1[1m]` 是该适配器配置的请求模型。采集与审图使用另一套本机 Codex 或自定义视觉模型设置。页面分别标出“配置来源”“请求模型”“实际调用证据”。缺少调用回执时显示“尚无调用回执”。[配置解析与启动](../cad_pipeline/workbench/fusion.py)　[采集与审图配置](../cad_pipeline/agent_settings.py)

**连接阻塞已有两类证据。** 本机既有正式尝试在 `strict_gt_isolation=false` 处停止，用户目前没有独立账号或虚拟机。上述同账号试运行已派发，但插件记录为 `blocked`，失败阶段为 `cad_connection`，底层 `MCP initialize` 未收到确认，各题仍在排队。仓库中图版 03 的独立探针也记录了 `CadCallUnknown` 和 `model_called=false`。本次只读 `doctor` 返回 `model_and_fusion_connectivity=not_tested`。当前桌面桥接能否完成握手，以及此前握手未获确认的原因，仍需现场验证。[图版 03 握手回执](../cases/nema17-r03/evidence/fusion-connect/probe.json)

“检查本机连接”只运行连接探针，显示检测时间和最后完成的阶段。“开始建模评测”由用户选定题包和执行方式后显式发起。当前名为“启动预检”的提交在通过后会继续派发，运行列表还混有历史探针。接手时先核对本机插件注册、交互桌面、Fusion MCP 桥和已有请求回执，再用独立新探针验证握手，记录时间与结果。标明历史记录、当前检测、正式盲测和同账号试运行。为新题包接入正确的冻结输入与私有评分合同，或在选择前明确当前支持范围及原因。空列表、预检失败和等待 CAD 时各自给出可执行的下一步。

## 三个页面的操作路径

| 页面 | 打开页面后应能完成的事 |
| --- | --- |
| 采集与转换 | 选择仓库、浏览器或本机文件，设置抓取数、转换数及立即或定时运行，提交后看本批次的抓取、查重、转换和审图进度。结果可直达零件或待修图版。凭据、准入阈值、定时任务管理放入标明用途的次级区域 |
| 评测题包 | 从零件库勾选图版后确认清单。预览每题图号、总页数、准入状态及排除理由，选择文件格式，再冻结、下载。两个下载入口写清“仅题面，发给建模 Agent”和“题面与标准 STEP，供评分”。历史版本可回看 |
| 评测记录 | 把“提交 STEP 评分”“用 Fusion 建模评测”作为不同入口。运行详情先列运行类型、题目、执行环境、模型来源、当前阶段和失败原因，再列候选文件、得分与证据。技术 JSON 保留在展开区域 |

页面采用清楚的中文动词和文字状态，移除标题、元信息、列表和徽标中的装饰点号与圆点分隔符。用留白、对齐、字段标签和换行组织信息。保留模型版本、小数尺寸和扩展名的必要字符。字号建议从正文和按钮 16 px、辅助文字 14 px 起，在桌面和窄屏实测。成功、待处理、失败用明确的状态名称区分，普通文字与背景的对比度建议达到 4.5∶1。重点检查当前 `.badge.dot:before`、小号灰字和模板里的连接符。[公共样式](../cad_pipeline/workbench/static/style.css)　[公共组件](../cad_pipeline/workbench/static/app.js)　[采集及评测页面](../cad_pipeline/workbench/static/pages.js)　[题包页面](../cad_pipeline/workbench/static/catalogue.js)

## Fusion 接手定位

复现时使用工作台相同的 `--work-dir`。配置解析先看 `FUSION_BENCHMARK_HOME` 和 `FUSION_BENCHMARK_CONFIG`，缺项时读取已注册插件的 `mcp.json`。运行副本在 `workbench/evaluations/<运行 ID>/config.json`，用它核对该次配置，页面只展示模型、适配器和连接阶段等必要字段。在运行详情中列出题包计划提供的附件与执行端实际收到的附件。按插件支持的格式派发，选用 PNG 时记录每张图的文件摘要和页序。当前机器可按同账号试运行路线诊断桌面连接，正式盲测的隔离条件单独显示。

## 接手顺序与交付证据

先固定母版、源 STEP 和已有反例。用通孔板检查单页排版，用八齿链轮和一套装配验证复杂件的标注覆盖，再接通双格式导出与首审修图。Fusion 连接诊断可独立进行。最终用浏览器走完“导入到审图”“退回到修复结果”“勾选到两类下载”“提交候选到评分”“查看 Fusion 连接结果”五条路径，留存桌面与窄屏截图、图版与任务 ID、逐项核验和两个导出包的清单。

在仓库根目录使用下列 PowerShell 命令复核。全量测试依赖已检出的上游审图规则。本机工作台库存位于 `.pipeline/platform-demo`。

```powershell
$env:CAD_DRAFTING_UPSTREAM = (Resolve-Path .pipeline/review-upstream.git).Path
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s case_tools
.\.venv\Scripts\python.exe -X utf8 pipeline.py verify-workbench --work-dir .pipeline/platform-demo
```
