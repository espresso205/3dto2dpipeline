# 工作台验收记录

本轮使用 Windows 64 位 Python 3.12、SimpleCADAPI/OCCT、ezdxf 和 Fusion Benchmark v4。工作台只监听本机回环地址，面向持有源件和评测真值的审查人员。对外发题使用逐题公开目录或公开 ZIP。[启动方法](../README.md) · [验收数据](../data/acceptance-2026-12-11/summary.json)

## 从候选到题包

| 口径 | 实测结果 |
| --- | --- |
| 固定提交下扫描并尝试的候选 | 100 个，FreeCAD-library 的 `abe9eaf5243196137c68b25dda740b30dae6a423` |
| 下载 | 99/100 个，余下 1 个上游文件长度为零 |
| 单一有效封闭实体与规范化 | 91/99 个。退回 7 个多实体件及 1 个带独立壳的模型 |
| DXF、PDF 和逐页 PNG | 91/91 个有效模型完成，图纸清单记录产物摘要 |
| 该批可出题 | 0/91。89 件缺逐件署名或许可依据，2 件已有许可、等待审图人确认标注完整性 |
| 专家盲审 | 从该批出图件固定抽取 20 张，已回收 0/20 张 |

本机演示库存为 `.pipeline/platform-demo`。采集、转换各阶段可按入库摘要续跑。逐个候选的来源路径、Git 对象、规范 STEP 和出图清单摘要可用于复核。盲审包可在“采集与转换”下载，关键漏标会把对应图版退回并保留审查记录。[100 个候选](../data/acceptance-2026-12-11/candidates.json) · [20 张抽样绑定](../data/acceptance-2026-12-11/blind-sample.json)

## 解析校准与冻结

十件解析样件包括通孔板、盲孔板、长圆槽板、台阶轴、非对称支架各两件。校准程序从独立的构造名义值计算外形、材料体积、孔位与深度、槽端位置、轴段和支架平面位置，再核对保存后的 DXF。几何规则覆盖主轴对齐的这些特征。自由曲面、斜孔、其他剖切需求以及基准歧义可由审图人退回或通过替换 DXF 修订。[样件输入和实测清单](../data/calibration-v1/dataset.json) · [可重跑的构造程序](../case_tools/calibration.py)

原支架七种带错图均有历史实测。新增回归对英寸/毫米错换、非对称孔镜像、孔深单元格缺失、视口裁切与标题栏文字越格分别断言。可发布图版还从 STEP 独立重投影，与保存的可见轮廓比对，记录图纸毫米下的局部最大偏差。尺寸公差使用管线名义几何校验参数。[支架带错图回执](../cases/nema17-r03/evidence/negative-checks.json) · [工作台回归](../case_tools/test_workbench.py)

`mechanical-v1` 包含十件解析样件和 NEMA‑17 r03。按族及来源模板分组，固定种子 42，训练 8 题、验证 2 题、测试 1 题，跨集合冲突为 0。平台筛查近似体积、曲面类型及配准包围盒，以质心、惯性主轴、镜像候选和双向 BRep 表面采样复核近重复。首批没有图版仅凭近重复距离自动获准出题。后续冻结会保留已有分组的切分。

11/11 题的公开清单和真值探针通过本机插件校验。替换 PNG、互换图版报告、撤回图版和损坏私有报告已做回归。实际库存完成数据库和文件备份、异目录恢复和摘要核验。快照内路径采用相对路径，评测派发时写入当前机器的绝对路径。[成员、摘要与划分](../data/acceptance-2026-12-11/mechanical-v1.json) · [公开题包](../data/acceptance-2026-12-11/mechanical-v1-public.zip) · [协调器校验凭据](../data/acceptance-2026-12-11/coordinator-evidence.zip)

## 页面、评测与工作机

桌面 Chrome 已验证实际的 WebGL 点选、剖切和复位、参考投影、翻页、图版切换和 F3D 下载。选中 r03 的 Ø22.5 通孔可定位到尺寸 `#1D1`、轮廓 `#FA` 和面 F41，r02 对应 `#17A`、`#AB` 和 F41。浏览器回归也覆盖本地配对件抓取与转换额度、派生图版、退回、抽样、题面预览、发布下载及正式评测的阻塞状态。五页均在 390 px 视口检查过。[工作台截图](workbench-current.png)

图版 02 的 Fusion 存档重开导出件实测 **99.791/100**。图版 03 在 MCP `initialize` 阶段返回 `CadCallUnknown`，未调用模型。当前工作机的插件报告 `strict_gt_isolation=false`，也没有独立评测账号或虚拟机。r03 的正式任务 ID、候选 F3D、重开回执及实测分仍待真实运行。预检、候选和成功评分分别保留在评测记录中。[r03 本次回执](../cases/nema17-r03/evidence/fusion-connect/probe.json) · [r02 评分](../cases/nema17-r02/evidence/fusion-roundtrip/evaluation/report.md)

协调器可从已安装插件的注册信息发现目录和配置，也支持 `FUSION_BENCHMARK_HOME`、`FUSION_BENCHMARK_CONFIG`。发起运行调用只读能力查询和预检，成功派发后按插件返回的 ID 查询状态、结果或取消。未知请求保留待核状态。正式评测要求执行端报告真实的真值隔离。

NX 的工作机合同可在 `/docs` 查看。`POST /v1/nx/jobs` 将图版、模型摘要、视图计划、规则版本和参数绑定成幂等任务。工作机通过 `/v1/nx/claim` 声明模型、视图和格式能力，取得租约、幂等键及 STEP 地址。使用固定版本的 `CadClient` 首次调用 `start_workflow`，将返回的 ID 登记到 `/progress`，后续查询或推进同一工作流。`/complete` 接收原生图、DXF 和含两份文件摘要的重开回执。已用测试工作机验证领取、续办及结果校验，原生 NX 出图待接入真实工作机。[协议与客户端适配](../cad_pipeline/workbench/nx.py)
