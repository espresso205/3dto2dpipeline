# 中文制图与工作台交付报告

## 12 月 12 日交付验收

从工作台的“零件库”打开已审图版，点击“打开完整 PDF”可取合订图。下表的仓库附件可以直接离线查看。管夹的两个同图号 STEP 对应不同截形，分别保留了各自的图纸和复原文件。[打开本机工作台](http://127.0.0.1:8767/#parts)

| 样件 | 最终图纸 | 验收时可对照 |
| --- | --- | --- |
| 本机上传的管夹，图版 05 | [2 页合订 PDF](evidence/drawing-workbench/verified/uploaded-clamp/drawing.pdf) · [原生 DXF](evidence/drawing-workbench/verified/uploaded-clamp/drawing.dxf) | 第 1 页纵剖可数出十个管位，上下两片均有定位。第 2 页给出局部剖面、端隙和实测坐标。两页共 26/26 项通过。精确复原实物样条时使用 DXF。[逐页回执](evidence/drawing-workbench/verified/uploaded-clamp/verification.json) |
| 本机基准案例的省煤器管排管夹 | [3 页合订 PDF](evidence/drawing-workbench/verified/reference-clamp/drawing.pdf) · [原生 DXF](evidence/drawing-workbench/verified/reference-clamp/drawing.dxf) | 宽片、窄片各一件，十个管位。管座剖面标出内 R22、外 R26 和片厚 4 mm，第三页给出成形面与侧缘的构造尺寸。30/30 项通过。[逐页回执](evidence/drawing-workbench/verified/reference-clamp/verification.json) |
| KP08 带座轴承，图版 04 | [17 页合订 PDF](evidence/drawing-workbench/verified/kp08/drawing.pdf) | 原 32 页。装配从 8 页合为 2 页，八类零件各占 1 页。轴承座的三个方向定位、两处剖面及斜面裁边共 7 页。223/223 项通过，另用详图重建了三个回转件并抽测九组截面。[逐页回执](evidence/drawing-workbench/verified/kp08/verification.json) · [截面对照](evidence/drawing-workbench/verified/kp08/sections.json) |
| GitLab 样件 E055 | [6 页合订 PDF](evidence/drawing-workbench/verified/gitlab-e055/drawing.pdf) | 空库存从项目目录抓到 1 份 STEP、转换 1 件，6 页首审通过，30/30 项尺寸回读通过。正式库中同一源件的已审图版为 03。空库存批次和正式图版分别保留回执。[网页批次](evidence/drawing-workbench/verified/gitlab-e055/web-run.json) · [正式图版逐页回执](evidence/drawing-workbench/verified/gitlab-e055/verification.json) |

两份管夹均用本机 Codex 请求 `gpt-6.2-astra`，读图输入为已审 PNG 与 DXF。会话交付的程序生成候选 STEP，Fusion 导入候选、保存并重开 F3D、再导出 STEP，两次均保留两个闭合实体。把重开件与原 STEP 按图面基准对齐后，本机上传件的 3,838 条采样射线最大外表面偏差为 2.65 × 10⁻¹⁰ mm，基准件的 4,088 条为 0.000192 mm。采样范围、原始交点数差异和体积数据写在测量记录内。两次会话均未回报服务端实际模型名。[上传件 F3D 和 STEP](evidence/drawing-workbench/verified/uploaded-clamp/fusion-reconstruction.zip) · [上传件测量](evidence/drawing-workbench/verified/uploaded-clamp/strip-comparison.json) · [基准件 F3D 和 STEP](evidence/drawing-workbench/verified/reference-clamp/fusion-reconstruction.zip) · [基准件测量](evidence/drawing-workbench/verified/reference-clamp/strip-comparison.json)

- **审图与修图**　在处理区点击“开始 AI 审图”可查看当前阶段和图页进度。上传管夹经历原图审查、自动修图、子图复核，最后进入已审库。人工抽检可登记规范问题，退回意见会触发 Agent 修图。[运行进度](evidence/drawing-workbench/verified/workbench/review-progress.png) · [完成页面](evidence/drawing-workbench/verified/workbench/review-finished.png) · [阶段记录](evidence/drawing-workbench/verified/workbench/review-progress.json)
- **依网址采集**　工作台按本次来源统计下载、转换和审图结果。历史 GitLab 空抓取批次已显示为零转换、零审图。已跑过 GitLab、GitHub 上的 BenchCAD 和 FreeCAD 样例。采集需要网页提供可访问、可读取的 STEP。复杂几何会保留具体退回项。[本机采集页面](http://127.0.0.1:8767/#sources)
- **记录管理**　批次、评测记录和已冻结题包支持删除到回收站、从原页恢复。记录列表使用中文状态，详细编号和运行参数收在详情中。[题包回收站](evidence/drawing-workbench/verified/workbench/pack-recycle.png) · [评测回收站](evidence/drawing-workbench/verified/workbench/evaluation-recycle.png) · [操作回执](evidence/drawing-workbench/verified/workbench/record-management.json)
- **Fusion 和模型选择**　连接检查默认请求本机 Codex 和 `gpt-6.1-sol`，建模弹窗默认请求 `gpt-6.2-astra`。两处均可选择运行端和模型。连接回执记录了模型通过 MCP 读取 Fusion 当前命令。两份已归档的复原结果可以在工作台下载。[连接回执](evidence/drawing-workbench/verified/workbench/fusion-model-probe.json) · [上传件复原记录](http://127.0.0.1:8767/#runs/eval-drawing-fc0418aa9c9f074d3005) · [基准件复原记录](http://127.0.0.1:8767/#runs/eval-drawing-e00ce3ca503e21f95559)

此前完成的全量回归为 106 项通过。正式库 6 份与验收库 10 份冻结记录的完整性检查均无问题。上述图纸用于几何复原，核验对象为最终 PDF、送审 PNG 与原始 STEP。

## 12 月 11 日交接基线

本机上传、批量转换、装配详图与退回修订共用中文 A4 图框。NEMA‑17 支架 Q01 图版 03 是版式母版。以下保留当时的图版、题包及现场记录。[交接范围](handoff-drawing-workbench.md)　[母版](../cases/nema17-r03/evidence/drawing.pdf)

## 图纸与原始 STEP

| 样件 | 图页与可复核内容 | 图纸及逐项核验 |
| --- | --- | --- |
| 通孔板 | 1 页，5/5 项。40 × 24 × 8 mm，两个 Ø4 通孔分别定位在 (8, 9) 和 (31, 18) mm。 | [PDF](evidence/drawing-workbench/drawings/plate/drawing.pdf)　[送审 PNG](evidence/drawing-workbench/drawings/plate/sheet-1.png)　[DXF](evidence/drawing-workbench/drawings/plate/drawing.dxf)　[回读](evidence/drawing-workbench/drawings/plate/numeric-review.json) |
| 盲孔板 | 1 页，6/6 项。俯视图标出 A—A 的位置和方向，同页剖面标出 3 mm 孔深。 | [PDF](evidence/drawing-workbench/drawings/blind/drawing.pdf)　[送审 PNG](evidence/drawing-workbench/drawings/blind/sheet-1.png)　[回读](evidence/drawing-workbench/drawings/blind/numeric-review.json) |
| 八齿链轮 | 5 页缩至 3 页，21/21 项。总览给出节距、齿数、轴孔与轮毂。第 2 页列出九条基本齿边，第 3 页给出 180° 处的齿廓修正及两段冠弧。 | [原版 PDF](../data/benchmark-v1/e259780baefb/drawing/drawing.pdf)　[新版 PDF](evidence/drawing-workbench/drawings/sprocket/drawing.pdf)　[新旧标注与附件数对照](evidence/drawing-workbench/drawings/comparison.json)　[回读](evidence/drawing-workbench/drawings/sprocket/numeric-review.json) |
| 双销定位装配，图版 05 | 4 页缩至 3 页，12/12 项。A001 给出明细与三件实例的相对位姿，P001 是底座，P002 详图由两根销共用。 | [三页合订 PDF](evidence/drawing-workbench/drawings/assembly-r05.pdf)　[原始 STEP 回读及轮廓](evidence/drawing-workbench/repair/assembly-r05-geometry.json)　[逐页视觉回执](evidence/drawing-workbench/repair/assembly-r05-visual.json) |

四件共 44 项标注、8 页轮廓通过核验。链轮的 8 组相邻齿根圆弧中心距均为 44.45 mm，节圆直径为 116.153 mm。回读记录标出源面或实例、图号、页、视图、DXF 实体和容差。最终 PDF 按 160 dpi 渲染，与送审 PNG 逐页对照，并用 Poppler 检查版面。样件均为 A4 横向 297 × 210 mm，本次可读性检查在屏幕上进行，未物理打印。

Q01 母版的 29 项尺寸全部通过，7 个既有反例全部检出。新增反例分别检出孔距正确但整组平移 3 mm、删除深度与剖面尺寸、少画一根销并同步篡改 BOM。另回读了 27 个旧英文图版的 385 项标注。[母版核验](evidence/drawing-workbench/drawings/nema/drawing-review.json)　[七个反例](evidence/drawing-workbench/drawings/nema/negative-checks.json)　[孔组错位](evidence/drawing-workbench/drawings/negative/translated-hole-group/numeric-review.json)　[孔深丢失](evidence/drawing-workbench/drawings/negative/lost-depth/numeric-review.json)　[装配漏件](evidence/drawing-workbench/drawings/negative/omitted-instance/numeric-review.json)　[旧图回读](evidence/drawing-workbench/drawings/legacy-readback.json)

## 浏览器验收

| 操作 | 实际结果 | 桌面 1440 px / 窄屏 390 px |
| --- | --- | --- |
| 导入 STEP 到首审 | 批次 `upload-55d740fc9d7f4a9d9b13872eccf5d1b4` 导入通孔板。从批次进入图版 `P-e1ce00080be3-bdc97ee1c1e7`，5/5 项通过，本机 Codex 逐页回执为通过。[导入图版 PDF](evidence/drawing-workbench/import/drawing.pdf)　[首审回执](evidence/drawing-workbench/import/review.json) | [桌面](evidence/drawing-workbench/batch-desktop.png)　[窄屏](evidence/drawing-workbench/batch-390.png) |
| 退回到修图结果 | 双销装配总图的位姿说明重叠，经修订后又查出标题栏误用目录名。最终任务 `repair-f251d1dbd216450f` 恢复名称“双销定位装配”，生成图版 05 `P-b6bcab46c8e0-f260b8233b74`。[父子图版与 Agent 指令](evidence/drawing-workbench/repair/assembly-r05-task.json) | [修图入口](evidence/drawing-workbench/repair-desktop.png)　[窄屏入口](evidence/drawing-workbench/repair-390.png)　[最终图版](evidence/drawing-workbench/verified-drawing-desktop.png)　[窄屏结果](evidence/drawing-workbench/verified-drawing-390.png) |
| 勾选图版到下载 | 页面对双销件显示复原难度 23 和准入线 45 的排除理由。仅在独立验收库将准入线设为 23 后，勾选图版 05，冻结并实际下载下表四份 ZIP。 | [排除理由](evidence/drawing-workbench/pack-excluded.png)　[冻结前预览](evidence/drawing-workbench/pack-preview-desktop.png)　[窄屏预览](evidence/drawing-workbench/pack-preview-390.png) |
| 提交候选 STEP 到评分 | 将一根销移位 2 mm 后提交至 PDF 题包 Q001。运行 `eval-6025b7b7c9de4577bf55` 得 **92.1602/100**。实体几何与数量均为 100%，位姿 IoU 为 0.80400445。[候选 STEP](evidence/drawing-workbench/score/twin-pin-x31.step)　[评分明细](evidence/drawing-workbench/score/score.json) | [桌面](evidence/drawing-workbench/score-desktop.png)　[窄屏](evidence/drawing-workbench/score-390.png) |
| 检查本机 Fusion 连接 | 浏览器显示探针 `probe-b2fa8b2477814fe1` 的检测时间、最后完成阶段和租约错误。该探针没有派发建模任务。[探针回执](evidence/drawing-workbench/fusion/browser-probe.json) | [桌面](evidence/drawing-workbench/fusion-desktop.png)　[窄屏](evidence/drawing-workbench/fusion-390.png) |

浏览器验收使用 Chrome。成功、待处理、失败三种状态文字与底色的对比度分别为 6.19∶1、5.19∶1、5.35∶1。辅助文字在浅色页面背景上的对比度为 4.82∶1。

修图还验证了一次可修的排版退回和一次应保留的几何退回。NEMA 任务 `repair-65b35e4e40214128` 将父图改排为两页 A4，核对 29/29 项并通过逐页复核。法兰任务 `repair-e40cd220d8e14423` 在原 STEP 上查出锥面、环面仍缺独立定形尺寸，保留尝试文件，建包预览列出排除理由。人工审批及冻结前都会复测原 STEP，错误孔深会拦截图版，即使同一模型已有高复原分。[修图与建包记录](evidence/drawing-workbench/repair/acceptance.json)

## 图版 05 冻结包

| 输入媒介 | 图纸附件 | 仅题面，发给建模 Agent | 题面与标准 STEP，供评分 |
| --- | --- | --- | --- |
| PDF | 1 份，依次合订 A001、P001、P002，共 3 页 | [公开 ZIP](evidence/drawing-workbench/exports/handoff-assembly-pdf-r05-public.zip) | [配对 ZIP](evidence/drawing-workbench/exports/handoff-assembly-pdf-r05-paired.zip) |
| PNG | 3 张，按同一图号顺序直接取已送审的 PNG | [公开 ZIP](evidence/drawing-workbench/exports/handoff-assembly-png-r05-public.zip) | [配对 ZIP](evidence/drawing-workbench/exports/handoff-assembly-png-r05-paired.zip) |

两种配对包的 `gt/Q001/gt.step` 均与原始 STEP 的 SHA-256 一致。命令行也分别导出了 PDF、PNG。网页和命令行合订 PDF 的文件标识不同，各自产物符合各自的清单，三页的渲染逐字节一致。PNG 文件、任务书、图号页序和 GT 均一致。[四个 ZIP 的逐文件摘要](evidence/drawing-workbench/exports/browser-delivery.json)　[网页与 CLI 交叉核对](evidence/drawing-workbench/exports/cli-web-comparison.json)

## 12 月 11 日的 Fusion 连接记录

北京时间 20:26 的现场检查读到已注册插件配置 `pipeline-v4-rollback-20261125.json`，CLI 适配器为 `claude`，请求模型为 `glm-5.1[1m]`，后端为 `unified_gateway`。当时未观察到 Fusion 桌面进程或本机 27182 端口监听。20:41 的浏览器探针读完配置后，在申请桌面租约时收到 `FileExistsError`，MCP 握手和 CAD 连接均未执行，`model_called=false`。[工作机观测](evidence/drawing-workbench/fusion/machine.json)　[静态诊断](evidence/drawing-workbench/fusion/doctor.json)　[20:26 探针](evidence/drawing-workbench/fusion/connect/probe.json)　[20:41 探针](evidence/drawing-workbench/fusion/browser-probe.json)

租约属于同账号试运行 `eval-9689c02b895442cd`。11 题仍排队，公开附件已在候选工作区核对，旧 `initialize` 请求尚无确认。现场探针前后的租约、事件和进度摘要一致。本轮没有 Fusion 候选 F3D、重开 STEP 或建模得分。继续这次试运行前，需在原交互桌面核对该请求回执与桥接状态。正式盲测另需独立账号或虚拟机，当前适配器报告 `strict_gt_isolation=false`。新版配对包可提交候选 STEP 评分，Fusion 建模入口支持带私有探针标注的冻结快照。[历史运行逐题回执](evidence/drawing-workbench/fusion/trial.json)

## 管夹首次导入及图版 01 的退回记录

12 月 11 日 23:47，工作台从本机上传的 `910506_1_2_3_0_tube_clamp.step` 生成图版 `P-851e647fc4f8-4bf4909bcf3c`。原体积积分对裁剪样条面的误差超限，改用坐标平面的 Gauss–Kronrod 积分复测，同一原件在原精度门槛下通过。两个闭合实体共 12 个面，总体积 877662.283 mm³。A001 总装和两件共用的 P001 详图各 1 页，每页均有 PDF 和 PNG。[导入结果](evidence/drawing-workbench/pipe-clamp/clamp-import-result.json)　[STEP 测量](evidence/drawing-workbench/pipe-clamp/step-measurements.json)

12 月 12 日 00:08，浏览器发起的本机 Codex 任务 `review-f95434ec904145c2` 完成两页联合复核。A001 的两件实例与 P001 对应。P001 的总长 1720 mm 可读，端面宽 60 mm 和高度 26.039 mm 的尺寸文字与尺寸线相交。已有标注回读 6/6 项，原 STEP 的 B 样条曲面仍缺独立定形尺寸，结论为待修。逐页回执中的图号、PDF 和 PNG 摘要已与实际图纸核对。[逐页回执](evidence/drawing-workbench/pipe-clamp/clamp-visual-review.json)　[桌面](evidence/drawing-workbench/pipe-clamp/clamp-review-result.png)　[390 px 窄屏](evidence/drawing-workbench/pipe-clamp/clamp-review-390.png)

在零件库选择“待 AI 审查”可以看到各个待审图版。点击 L 形五孔连接板图版 01 的“开始 AI 审图”后，浏览器进入该图版并显示审图进度。任务 `review-b2f08c3339894538` 完成后，页面自动显示两页视觉意见与通过结论。旧图版从最终 PDF 渲染送审页，导出这类已审 PNG 时会逐页比对回执摘要。[待审按钮](evidence/drawing-workbench/pipe-clamp/pending-library-button.png)　[首审结果](evidence/drawing-workbench/pipe-clamp/legacy-review-result.png)　[逐页回执](evidence/drawing-workbench/pipe-clamp/legacy-visual-review.json)

在 Fusion 已打开的桌面，Codex 配置的 `autodeskfusion` 服务完成 MCP 握手、工具枚举和只读文档查询，返回 0 个打开的文档。独立评测探针 `probe-afd507fd6d1445f2` 在申请旧桌面租约时停止，最后完成的阶段为配置读取。[Fusion 直连回执](evidence/drawing-workbench/pipe-clamp/direct-mcp.json)　[评测探针](evidence/drawing-workbench/pipe-clamp/benchmark-probe.json)

## 首轮交接复核命令

在仓库根目录使用以下命令。管夹补验后全套运行 61 项，耗时 125.664 秒，全部通过。正式库存 6 份与验收库存 10 份冻结记录的 `verify-workbench` 均返回 `issues: []`。

```powershell
$env:CAD_DRAFTING_UPSTREAM = (Resolve-Path .pipeline/review-upstream.git).Path
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s case_tools
.\.venv\Scripts\python.exe -X utf8 pipeline.py verify-workbench --work-dir .pipeline/platform-demo
.\.venv\Scripts\python.exe -X utf8 pipeline.py verify-workbench --work-dir .pipeline/handoff-browser
```
