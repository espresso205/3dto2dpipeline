# NX 7.5 出图管线交接

## 下一位 agent 从这里开始

目标是补全可由模型证明的三转二标注，先由用户验收 KP08，再扩大替代范围。工作分支为 `codex/nx75-drawing-workflow`，仓库为 [espresso205/3dto2dpipeline](https://github.com/espresso205/3dto2dpipeline)。原工作区已有的 interX 固定版本和首个对照案例分别来自 `7a7a250`、`2f21068`。本轮在此基础上接入 NX 7.5，保留历史图版。使用指定的 gpt-6.2-sol 会话开发、实测 NXOpen 工程代码，复跑时本地脚本直接驱动 NX。

**当前可验收**　[KP08 两页图集](../cases/kp08-nx75-r2/drawing/drawing.pdf) · [原生 PRT 包](../cases/kp08-nx75-r2/drawing/drawing-prt.zip) · [首版差异和待确认项](../cases/kp08-nx75-r2/README.md) · [单件样例](../cases/nx75-plate-demo/README.md)。出图完成记为 `converted`，两个样例的审图均为 `needs_input`，制造放行均为 false。

**尚未完成的产品决策**　主分支和历史库存没有切换默认引擎。用户确认 KP08 后，在目标工作台进程设置 `CAD_DRAWING_ENGINE=nx75` 或传入 `--engine nx75`。这会把该进程的转图、审核、库存统计、归档及新建计划任务切换到 NX 配方。只在测试过的范围内扩量，记录被拒绝的模型。未经选择的进程仍用 interX。不要将 `.pipeline/nx-r2/workbench` 中的试排版本作为交付。

## 本机复核

工作区是 `E:\3dto2dpipeline`。本机的 `.pipeline/nx75` 已完成预检与拆件，直接复用。最终验证库存是 `.pipeline/nx-proof`，另含一份重生成的板件 02 图版。审图页的“上游审查”可下载 PRT、DXF 整包、特征对照和回读，按页切换 SVG、DXF、PNG。主要图集已另存到仓库 cases 目录，即使没有 NX 也能查阅。

~~~powershell
$py = ".\.venv\Scripts\python.exe"
$env:CAD_DRAWING_ENGINE = "nx75"
$stock = ".pipeline/nx-proof"
& $py pipeline.py status --work-dir $stock --details
& $py pipeline.py verify --work-dir $stock
& $py pipeline.py review --work-dir $stock
& $py pipeline.py serve --work-dir $stock --port 8765
~~~

如需实际重画，用新的工作目录。相同库存重复导入同一个 SHA 不会重新出图。以同一库存重画已发布图时通过工作台生成子版。旧案查询可指定 `--engine interx`。

~~~powershell
$py = ".\.venv\Scripts\python.exe"
$stock = ".pipeline/trial-" + [guid]::NewGuid().ToString("N").Substring(0,8)
& $py pipeline.py run --engine nx75 --work-dir $stock --local-file cases/kp08-interx-demo/KP08.step --convert-count 1
& $py pipeline.py run --engine nx75 --work-dir $stock --local-file cases/nx75-plate-demo/plate-nx.step --convert-count 1
& $py pipeline.py verify --engine nx75 --work-dir $stock
& $py pipeline.py review --engine nx75 --work-dir $stock
~~~

全库存迁移时先备份。对已入库且当前配方下待转的模型执行 `pipeline.py convert --engine nx75 --work-dir <库存> --convert-count 5`。NX 作业串行，默认单件超时 900 秒，识别进程可并行。相同 STEP 在不同配方下各有独立清单。失败或拒绝后可以加 `--retry-failed`。未支持的装配不会回落到旧引擎，也不会生成空图。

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
| [双孔板](../cases/nx75-plate-demo/drawing/feature-graph.json) | 2 页 A3、4 个视图、10 项尺寸 | 两孔使用不同基准，盲孔剖视额外给深度。 |

KP08 增加内圈宽 12、外圈宽 7、轴肩 Ø12、座孔 Ø22、座脚宽 13、4 处 2 × 45° 倒角、中部间隙 1.5、两侧槽 10.4 × 2.4 深 0.4、距脚端 2.9 和距底面 1.3。原先局部 C 的凹腔中心偏置 1.3 保留。数字相同的两个 1.3 各有独立几何锚点。圆柱段 Ø5 深 2.7 下接 10 × 8.3、深 2.3 的矩形腔，不能单写钻穿 5 mm。

[原始 STEP](../cases/kp08-interx-demo/KP08.step) 的 SHA-256 为 `36db30999125844222fce7c15c9e49a91fec92cd5776f96207fa4c2c48527e26`。7 个一级组、22 个叶件、30 个 PRT、35 个实体。原包预检的 35 对拆件都能重开，单件规划通过数为 **0/35**。32 个提示 unsupported_curve_or_surface，3 个提示 unproven_closed_manifold_incidence。总装使用单独验证过的 KP08 规则。额外的 Rivets.prt 引用仅服务于铆钉布置，物理件数不应累加。31 个交付 PRT 中另有一份独立的壳体制图副本 KP08-02.prt。

## 从代码追到证据

| 环节 | 入口与证据 | 实际能力 |
| --- | --- | --- |
| 选择引擎 | [pipeline.py](../pipeline.py)、[batch.py](../cad_pipeline/batch.py)、[nx75.py](../cad_pipeline/nx75.py) | 配方 `nx75-gb-20261214-r2`。任务目录放完整候选和原始回执，入库前校验并原子发布。 |
| 并行识别 | [recognize.py](../case_tools/nx75_demo/recognize.py)、[measure.py](../case_tools/nx75_demo/measure.py) | Quiddity 按实体找孔与倒角。OCCT 直接解析 STEP，另算平面、轴线、孔壁、侧槽与体积。两条路径底层均用 Open CASCADE，额外用 NX 原生结果交叉验证。 |
| 候选与规则 | [draftwright.json](../cases/kp08-nx75-r2/drawing/draftwright.json)、[nx_audit.py](../cad_pipeline/nx_audit.py) | Draftwright 自动规划投影、尺寸及冲突，三个外形尺寸有独立核对。KP08 自动方案申明 214/332 个面、10 项未规划，包含引线和重叠告警。两个 THRU 提案在图谱中被分解为圆柱段和凹腔义务。候选缺项数不能直接等同于最终图的漏标数。 |
| 孔型和标准 | [feature-graph.json](../cases/kp08-nx75-r2/drawing/feature-graph.json) | 用孔中心、轴向、孔径、深度、剩余厚度和关联视图校核孔型，借鉴用户图中 TechDraw Studio 的思路，未调用其软件。读取附件的 gb-policy.json 和 clause-matrix.json。0.001 mm 是数值核对阈值，不能当作加工公差。 |
| 装配绘图 | [deliver.py](../case_tools/nx75_demo/deliver.py)、[assembly](../case_tools/nx75_demo/assembly)、[mount](../case_tools/nx75_demo/mount)、[Reopen.cs](../case_tools/nx75_demo/Reopen.cs) | 按 SHA 分派 KP08，使用原生视图、剖切、明细表、件号和尺寸。轴测图按边界避让 A–A 标注区域。异地解压后另启 NX 重开检查依赖、剖面、比例与尺寸。专用尺寸锚点依赖该模型方向。 |
| 单实体绘图 | [generic.py](../case_tools/nx75_demo/generic.py) | AP214 导入后运行附件 scan-and-plan、audit、standalone run、最终 audit，核对原生重开与文件摘要。工作副本修正盲孔剖视纵坐标镜像，短尺寸从界线上移开。原包源文件保持原状。 |
| 交付与工作台 | [plot.py](../case_tools/nx75_demo/exchange/plot.py)、[storage.py](../cad_pipeline/storage.py)、[library.py](../cad_pipeline/workbench/library.py) | NX PDF 作为图面基准。原生直译 DXF 曾丢 B–B 线，当前从 PDF 矢量轮廓生成 LINE/SPLINE，回读比较端点、控制点及线宽。SVG 也由 PDF 输出。兼容文件 drawing.dxf 仅第一页，全图取 drawing-dxf.zip。可编辑关联尺寸在 PRT。 |

每次诊断先读 `runs/*.json`，再看库存内 `upstream-jobs/<作业>/` 的 proposal.json、日志和 native 子目录。KP08 另有 `.pipeline/nx75/qa-*`、`.pipeline/n75/asm/qa-*`，单件有 `.pipeline/nx75/gentest-*`。已发布副本位于 `drawings/<配方>/<SHA>/`。完整任务日志依赖本机路径，Git 只收可移植文件。首页图签 B 是图纸修订标识，新库存内版本 01 是首个入库版本。

## 复验与回归

~~~powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m unittest case_tools.test_nx75_pipeline
& $py -m unittest case_tools.test_interx_workbench case_tools.test_batch_pipeline case_tools.test_workbench case_tools.test_repair case_tools.test_admission case_tools.test_web_sources
& .\.pipeline\nx75\active\Scripts\python.exe -m pytest case_tools/nx75_demo/test_generic_part.py -q
~~~

- 上述 7 组 unittest 合计通过 68 项。NX 专项含缺标、错误尺寸、脱离关联、孔型冲突、视图干涉、篡改、工作台下载和备份恢复。工作台能重新生成板件子版，重启后保留父子关系。
- 本机有附件回归留下的 `.pipeline/nx75/nt` 夹具，设置 `$env:NX75_TEST_GENERIC_PART="1"` 后单件适配器 4 项全部通过。没有夹具时用仓库的 plate-nx.step 做端到端测试，默认跳过两个依赖夹具的用例。附件原始实机回归为 [124 通过、27 跳过](../cases/kp08-nx75-demo/verification/native-test.log)，跳过项缺可选外部样本。
- 两次 KP08 独立库存出图，两页 PNG 分别字节一致。两张图均无栅格图像，图框最小净距约 6.50 mm。已检验 25 对同页视图边界。图面复核仍需检查文字与引线，未实现任意字符和几何线的通用自动避让。
- 同库存重复导入不重复出图。独立 archive 与 verify --dataset、backup 与 restore 后 verify 均核验 2 个模型无错误。另用非 KP08 双实体与 OCCT 双孔板验证拒绝，均未发布图版。
- NX 单件样例 SHA-256 为 `7e17944058b06a9c1ca143fb432204f42610fe67ba92205889e73efa1aa63e9c`。用 [plate.py](../case_tools/nx75_demo/plate.py) 创建同尺寸 OCCT 板是已知反例。NX 导入后两条圆柱接缝的面关联计数各为一次，再导出回读仍被原包拒绝。请保留该反例，避免通过跳过封闭性检查扩大覆盖。

## 下一阶段优先级

1. **向设计方确认**　两颗紧定螺钉和内圈各有约 13.803 mm³ 的交叠。只查了内圈与这两件，未做全装配碰撞证明。核实简化螺纹、内圈孔形、配合、材料和表面要求。用户确认前维持待确认。固定明细表与装配属性尚未动态同步。
2. **增加独立样本**　优先验证带圆柱接缝的板件，区分合法周期面接缝和真实开壳。补充反向盲孔、沉孔、旋转板件、轴类、多体和损坏 STEP 的正反例。现有单件 OCCT 数值核对覆盖轴对齐板的外形与普通直孔，独立证据不足的标注记 native_only。
3. **扩展装配与排版**　从轴线和安装面识别朝向，从组件层级提取 BOM 和件号挂点。用不同尺寸与方位的第二个装配体验证后再扩大模板适用范围。引入全页字框、尺寸界线、引线和剖面线冲突反馈，保留重排前后证据。新增标注须同时进入 STEP 测量、NX 创建、重开、图谱和缺标反例。
4. **切换范围**　验收后在新库存上做小批量，记录 converted、rejected、failed 和人工审图通过率。通过率按几何类型和源 CAD 分层。确认支持范围后再决定是否更改仓库默认引擎。
