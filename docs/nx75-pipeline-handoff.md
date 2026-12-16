# NX 7.5 出图管线交接

## 单页优先的 NX 7.5 管线

工作区 `E:\3dto2dpipeline`，分支 `codex/nx75-drawing-workflow`。默认引擎已切换为 `nx75`，当前配方 `nx75-gb-20261214-r5`。CLI、平台导入、重新出图、审核、库存统计、归档和新计划任务都沿用此选择。显式指定 `--engine interx` 或设置 `CAD_DRAWING_ENGINE=interx` 可运行旧引擎。已创建的计划任务保留各自参数，既有 interX、NX r2、r3、r4 和历史手工图版保留。

[复合孔槽板与制图依据](../cases/nx75-direct/README.md) · [复合孔槽板图纸](../cases/nx75-direct/flange/drawing.pdf) · [KP08 装配图](../cases/kp08-nx75-r2/drawing/drawing.pdf)

- R4 对支持的孔槽板从 Quiddity 与 OCCT 读取孔轴、外形和孔段，核对沉孔肩面、切除体积和槽端。用 NX 创建直接尺寸及必要剖视。按重开数值和显示精度还原尺寸链，独立布尔比对通过后发布。详见 [block.py](../case_tools/nx75_demo/block.py) 和 [block_proof.py](../case_tools/nx75_demo/block_proof.py)。
- 普通双孔板、反向盲孔板和空间旋转板均已实机生成一张 A3。原规划器另起一页放剖视。现在先在同页给剖视及尺寸预留空间，再通过原有检查。每件有主视、俯视和 A–A 剖视，10 项 NX 关联尺寸全部独立匹配。复杂件仍允许分图。KP08 继续使用两页专用总装和接口图。
- 等宽双片管夹 910506.1.2.3.0 使用一张 A2，有 3 个投影、3 个放大图、17 项原生关联尺寸。首端定位和九段实测峰距直接标在主视图。四条三次样条依赖原大 DXF。工作台的“打开完整 PDF”提供含附件的 with-profile.pdf，另保留原生 drawing.pdf。DXF 提取、复建和模型比对通过后才启用该布局。源文件摘要用于绑定证据和指定图号，其他候选需满足镜像、等宽、等截面、管位及版面限制。只在上述原件上完成全流程验证。
- 其他模型按证据分级。完整认证失败的部分闭合实体、装配中的单个实体和多实体可以生成一页 A3 外形审阅图。满足视向与间距要求的圆柱孔可直接标孔径和侧面定位尺寸。槽、螺纹、未证实的底形等不能据此复建。外形图明确标出范围并保留 `envelope_only`。几何不完整、缺少可用原生锚点或校验失败的输入可能被拒绝。
- `converted` 表示图纸已生成。每份 NX 结果保留 `needs_input` 与 `manufacturing_release=false`。独立数值检查通过不能替代材料、公差、工艺和签审。

## R5 特征图谱与复核

[回归件及复建结果](../cases/nx75-direct/README.md) · [工作台](http://127.0.0.1:8777/#parts) · [双面板](http://127.0.0.1:8777/#review/P-6959fa4957ab-164599574d09) · [空间异形板](http://127.0.0.1:8777/#review/P-01e5ad2341fc-d42baec072c4) · [阶梯轴](http://127.0.0.1:8777/#review/P-75d5f66229ff-6b0100c6d679) · [管夹](http://127.0.0.1:8777/#review/P-851e647fc4f8-f65ca73a4d8f) · [NEMA‑17](http://127.0.0.1:8777/#review/P-ee28ab7d424d-cc0fd3942ccf)

1. [OCCT 拓扑](../case_tools/nx75_demo/topology.py) 记录实体、面类型、解析参数与共享边邻接。面编号在同一输入和导入条件下可复核。修改 STEP 后需重建编号。
2. [出图前特征清单](../cad_pipeline/nx_features.py) 绑定源文件、Quiddity 和 Draftwright，先写 intent.json，再分派 NX。逐组列出直接尺寸、由尺寸链推导的要素、需附件和未覆盖的要素。分组数量不能解释为全部制造特征的覆盖百分比。
3. [双面板](../case_tools/nx75_demo/block.py) 处理轴对齐矩形板与横纵长圆槽，按孔口方向、孔径和深度分组，共用剖切位置。[异形板](../case_tools/nx75_demo/prism.py) 对等厚多边形拉伸体使用局部正交坐标，要求轮廓直边、整圆贯通孔和可读间距。[阶梯轴](../case_tools/nx75_demo/turning.py) 支持端面可见的同轴轴段和可选直通内孔。三条路径均需复建双向布尔差和交集核验。管夹仍需原大轮廓。
4. [GB/T 条款筛查](../cad_pipeline/nx_rules.py) 对基本图幅、实际显示值、关联投影、重复标注、孔径、文字干涉及剖视等逐项记录结果。尺寸核对限差 0.001 mm、复建体积差 0.0001 mm³、字间净距 1.5 mm 是本项目参数。筛查不代表整套标准认证。
5. [排版](../case_tools/nx75_demo/reflow.py) 对自建单页方案用 NX UF 取得文字框，并筛查 PDF 中长于 12 mm 的直线及近似引线。每次只移动尺寸原点，最多生成三版。采用已重开且冲突分数最低的结果，有冲突则提示复核。通用 GB 规划器沿用自身同页剖视和校验，KP08 使用专用装配布局。
6. [离线审核](../cad_pipeline/nx_audit.py) 重算特征与已标尺寸的映射、GB/T 检查和重排结果。NEMA‑17 目前能直接标 18 项，斜面、弧形过渡与加强筋轮廓仍缺充分定义。任意自由曲面、螺纹等级、配合、公差及生产要求无法仅凭名义 STEP 保证。保留 needs_input，未放行制造。

## 本机复核

本机 R5 使用独立库存 `.pipeline/nx-r5/platform`，由 R4 的备份恢复。R4 在端口 8776 保留。若服务已启动，无需再次执行 serve。

~~~powershell
$py = ".\.venv\Scripts\python.exe"
$stock = ".pipeline/nx-r5/platform"
& $py pipeline.py status --work-dir $stock --details
& $py pipeline.py verify --work-dir $stock
& $py pipeline.py review --work-dir $stock
& $py pipeline.py serve --work-dir $stock --port 8777
~~~

在“采集与转换”上传 STEP 或 STP。相同来源重复导入会复用已有图版，旋转平移的等形模型可能去重。要单独测试旋转姿态，用独立库存。NX 审图页可从 STEP 重新出图，新版记录父图版和源文件摘要。PRT 保留关联标注，图面 DXF 和 SVG 保留矢量轮廓。

~~~powershell
$py = ".\.venv\Scripts\python.exe"
$stock = ".pipeline/trial-" + [guid]::NewGuid().ToString("N").Substring(0,8)
& $py pipeline.py run --work-dir $stock --local-file "E:\Interx\数据集\CADVGDrawing\files\910506_1_2_3_0_tube_clamp.step" --convert-count 1
& $py pipeline.py run --work-dir $stock --local-file cases/nx75-occt-plate/rotated/rotated.step --convert-count 1
& $py pipeline.py verify --work-dir $stock
~~~

自建测试件可使用 `cases/nx75-direct/flange.step`，管夹源模型和交付文件仅在本机保存。全库存迁移时先备份。对已入库且当前配方下待转的模型执行 `pipeline.py convert --engine nx75 --work-dir <库存> --convert-count 5`。NX 作业串行，默认单件超时 900 秒，识别进程可并行。相同 STEP 在不同配方下各有独立清单。失败或拒绝后可以加 `--retry-failed`。无法确认的装配保留失败记录，不自动调用旧引擎。

## 新机器准备

1. Windows、PowerShell 7、uv、Python 3.12 x64、tar.exe、.NET Framework 3.5 与 4.x、已授权的 NX 7.5.0.32 x86、NXOpen、STEP214UG、SignLibrary 和 chinesef 字体。实测安装目录为 `D:\Program Files (x86)\UGS\NX 7.5`。若同时存在多个 NX 版本，用进程变量 `UG75_BASE_DIR` 指向 7.5。脚本读取本机已配置的许可变量，未改安装与系统许可。
2. 将用户提供的 `nx75_generic_gb_release_20261214.rar` 放到当前用户的 Downloads 或通过 `--archive` 指定。预期 SHA-256 为 `98d8a2d613dad5f419645b904ba5ace515616873597263e056e5a0d8f57bb46b`。仓库不分发附件、NX DLL、签名工具和许可。先核对原包再运行代码。
3. 在仓库根目录执行下列命令。目录应短且为 ASCII，首次初始化要求新目录。已有库存只缺特征工具时使用 `prepare.py --work .pipeline/nx75 --tools-only`。如另选目录，令 `CAD_NX75_HOME` 等于绝对路径，改变路径后需重新预检，因为原包凭据绑定绝对路径。

~~~powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r case_tools/requirements.txt
& .\.venv\Scripts\python.exe case_tools/nx75_demo/prepare.py --work .pipeline/nx75 --split
& .\.pipeline\nx75\active\Scripts\python.exe -X utf8 -B -m cad_pipeline.nx75 --check
~~~

`prepare.py` 检查 RAR 和包内说明摘要，在私有副本中把 5 处 x64 编译设置适配到 x86，使用 Siemens 官方 SignLibrary 签名、验签。运行库放在 `active`，Quiddity 0.3.12、Draftwright 0.6.0a2 放在 `tools`，原 STEP 独立解析使用主项目的 `.venv`。Quiddity 0.4 的接口有变化，升级需重写解析器。仅几何提取的进程在导入 build123d 时跳过系统字体枚举，随后恢复。

## 漏标诊断和处理

| 版本 | 事实 | 关注点 |
| --- | --- | --- |
| [interX 对照](../cases/kp08-interx-demo/upstream-review.json) | 3 页、6 个回读尺寸，审查为 needs_revision | 字高和完整特征覆盖仍有问题。 |
| [NX 首版](../cases/kp08-nx75-demo/verification/summary.json) | 2 页、8 个视图、15 项尺寸 | 明细缺件号关联，套圈、壳体、座脚和浅槽标注不足。 |
| [NX 第二版](../cases/kp08-nx75-r2/drawing/feature-graph.json) | 2 页 A3、11 个视图、27 项尺寸、7 组明细件号 | 总装 10 项，接口 17 项。全部回读有几何关联。 |
| [双孔板旧版](../cases/nx75-plate-demo/drawing/feature-graph.json) | 2 页 A3、4 个视图、10 项尺寸 | 两孔使用不同基准，盲孔剖视额外给深度。 |

KP08 增加内圈宽 12、外圈宽 7、轴肩 Ø12、座孔 Ø22、座脚宽 13、4 处 2 × 45° 倒角、中部间隙 1.5、两侧槽 10.4 × 2.4 深 0.4、距脚端 2.9 和距底面 1.3。原先局部 C 的凹腔中心偏置 1.3 保留。数字相同的两个 1.3 各有独立几何锚点。圆柱段 Ø5 深 2.7 下接 10 × 8.3、深 2.3 的矩形腔，不能单写钻穿 5 mm。

[原始 STEP](../cases/kp08-interx-demo/KP08.step) 的 SHA-256 为 `36db30999125844222fce7c15c9e49a91fec92cd5776f96207fa4c2c48527e26`。7 个一级组、22 个叶件、30 个 PRT、35 个实体。原包预检的 35 对拆件都能重开，单件规划通过数为 **0/35**。32 个提示 unsupported_curve_or_surface，3 个提示 unproven_closed_manifold_incidence。总装使用单独验证过的 KP08 规则。额外的 Rivets.prt 引用仅服务于铆钉布置，物理件数不应累加。31 个交付 PRT 中另有一份独立的壳体制图副本 KP08-02.prt。

## 从代码追到证据

| 环节 | 入口与证据 | 实际能力 |
| --- | --- | --- |
| 选择引擎 | [pipeline.py](../pipeline.py)、[batch.py](../cad_pipeline/batch.py)、[nx75.py](../cad_pipeline/nx75.py) | 默认配方 `nx75-gb-20261214-r4`，保留 r2 和 r3 校验。任务目录放完整候选和原始回执，入库前校验并原子发布。 |
| 并行识别 | [recognize.py](../case_tools/nx75_demo/recognize.py)、[measure.py](../case_tools/nx75_demo/measure.py) | Quiddity 按实体找孔与倒角。OCCT 直接解析 STEP，另算平面、轴线、孔壁、侧槽与体积。两条路径底层均用 Open CASCADE，额外用 NX 原生结果交叉验证。 |
| 候选与规则 | [draftwright.json](../cases/kp08-nx75-r2/drawing/draftwright.json)、[nx_audit.py](../cad_pipeline/nx_audit.py) | Draftwright 自动规划投影、尺寸及冲突，三个外形尺寸有独立核对。KP08 自动方案申明 214/332 个面、10 项未规划，包含引线和重叠告警。两个 THRU 提案在图谱中被分解为圆柱段和凹腔义务。候选缺项数不能直接等同于最终图的漏标数。 |
| 孔型和标准 | [feature-graph.json](../cases/kp08-nx75-r2/drawing/feature-graph.json) | 用孔中心、轴向、孔径、深度、剩余厚度和关联视图校核孔型，借鉴用户图中 TechDraw Studio 的思路，未调用其软件。读取附件的 gb-policy.json 和 clause-matrix.json。0.001 mm 是数值核对阈值，不能当作加工公差。 |
| 装配绘图 | [deliver.py](../case_tools/nx75_demo/deliver.py)、[assembly](../case_tools/nx75_demo/assembly)、[mount](../case_tools/nx75_demo/mount)、[Reopen.cs](../case_tools/nx75_demo/Reopen.cs) | 按 SHA 分派 KP08，使用原生视图、剖切、明细表、件号和尺寸。轴测图按边界避让 A–A 标注区域。异地解压后另启 NX 重开检查依赖、剖面、比例与尺寸。专用尺寸锚点依赖该模型方向。 |
| 单实体绘图 | [generic.py](../case_tools/nx75_demo/generic.py) | AP214 导入后运行附件 scan-and-plan、audit、standalone run、最终 audit，核对原生重开与文件摘要。工作副本修正盲孔剖视纵坐标镜像，短尺寸从界线上移开。原包源文件保持原状。 |
| 交付与工作台 | [plot.py](../case_tools/nx75_demo/exchange/plot.py)、[storage.py](../cad_pipeline/storage.py)、[library.py](../cad_pipeline/workbench/library.py) | NX PDF 作为图面基准。原生直译 DXF 曾丢 B–B 线，当前从 PDF 矢量轮廓生成 LINE/SPLINE，回读比较端点、控制点及线宽。SVG 也由 PDF 输出。兼容文件 drawing.dxf 仅第一页，全图取 drawing-dxf.zip。可编辑关联尺寸在 PRT。 |

[接缝检查](../case_tools/nx75_demo/seams.py) 在原始 NX 扫描仅报告周期边关联问题时，核对 OCCT 有效闭合实体、圆柱周期面、反向共边、两个完整圆周、端点及体积。只修正规划副本，并重新运行原有认证与审查。开壳、缺面和假接缝仍拒绝。[单页布局](../case_tools/nx75_demo/compact.py) 优先尝试一处盲孔且无倒角的同页剖面，预留 NX 视图边界和箭头位置。[管夹](../case_tools/nx75_demo/clamp_sheet.py) 与[外形图](../case_tools/nx75_demo/envelope.py) 使用 [NX 原生执行器](../case_tools/nx75_demo/native_sheet.py) 复核重开、原生几何、关联、视图和矢量图面。

每次诊断先读 `runs/*.json`，再看库存内 `upstream-jobs/<作业>/` 的 proposal.json、日志和 native 子目录。KP08 另有 `.pipeline/nx75/qa-*`、`.pipeline/n75/asm/qa-*`，单件有 `.pipeline/nx75/gentest-*`。已发布副本位于 `drawings/<配方>/<SHA>/`。完整任务日志依赖本机路径，Git 只收可移植文件。首页图签 B 是图纸修订标识，新库存内版本 01 是首个入库版本。

## 复验与回归

~~~powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 -m unittest case_tools.test_nx75_pipeline case_tools.test_nx75_geometry case_tools.test_block_proof case_tools.test_nx75_direct case_tools.test_interx_workbench case_tools.test_batch_pipeline case_tools.test_workbench case_tools.test_repair case_tools.test_admission case_tools.test_web_sources
& $py -m case_tools.nx75_demo.verify_plates
$env:NX75_TEST_GENERIC_PART = "1"
& .\.pipeline\nx75\active\Scripts\python.exe -m pytest case_tools/nx75_demo/test_generic_part.py -q
~~~

- 实机适配器用例依赖本机 `.pipeline/nx75/nt` 夹具。无夹具时可省略环境变量并单独用仓库板件复跑。原工具包的[实机回归记录](../cases/kp08-nx75-demo/verification/native-test.log)另存。
- 板件用回读的显示精度重建，再与源实体做布尔交集。管夹从 DXF 和宽度重建两个实体，回读 STEP 后比较八条样条边及体积。体积按节点区间进行 Gauss–Kronrod 积分。详见[板件结果](../cases/nx75-single-sheet/plate-comparison.json)和本机库存内管夹图版的 step.json。
- KP08 的 35 个实体已在独立测量用例中检查 595 对组合。两颗紧定螺钉和内圈各有约 13.803 mm³ 的交叠，需核实简化螺纹和内圈孔形。历史 r2 图版沿用当时的检查范围。

## 持续改进

1. 用更多独立样件扩展斜孔、锥形沉头孔、任意方向槽、倒角及轴类的完整特征认证。每项尺寸同时保留源模型测量、原生回读和缺标反例。
2. 从装配层级提取 BOM、件号挂点和基准，验证不同尺寸与方位的装配。当前 KP08 专用规则仍绑定原件。
3. 补充全页文字、尺寸界线、引线和剖面线的碰撞检查。现有视图边界、矢量及图框检查不能代替人工审图。
