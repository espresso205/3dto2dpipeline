# NX 7.5 单页直接标注

## R5 复建回归件

| 自建 STEP | 直接标注 | 纸面 | 复建证据 |
|---|---|---|---|
| [双面孔槽板](advanced.step) | 双面沉孔、盲孔、通孔、两横两纵贯通槽，30 项 | [一张 A2](advanced/drawing.pdf) | [复建 STEP](advanced/rebuilt.step) · [图谱](advanced/feature-graph.json) |
| [空间异形板](prism.step) | 九边轮廓、台阶、斜边、四个通孔，14 项 | [一张 A3](prism/drawing.pdf) | [复建 STEP](prism/rebuilt.step) · [图谱](prism/feature-graph.json) |
| [五段空心轴](shaft.step) | 五个轴向长度、五个外径与贯穿内孔，11 项 | [一张 A3](shaft/drawing.pdf) | [复建 STEP](shaft/rebuilt.step) · [图谱](shaft/feature-graph.json) |

三件均在 NX 7.5 保存、关闭并重开，按显示精度还原名义尺寸，OCCT 双向布尔差均为 0 mm³。复建使用经核对的轮廓连接次序、孔的方向、同轴关系及坐标系。没有验证只凭 PDF 图像自动推断全部拓扑。异形板的 Draftwright 原候选仍保留一项未规划提示，最终图通过了尺寸和复建核对。

双面板与异形板的第一次排版分别发现 5 处和 4 处冲突。移动标注并重开后，本次筛查剩余 0 处。检查限于 NX 文字框、长矢量线段、直引线和视图范围，短线、曲线、剖面线及标注语义仍需人工核对。图面不含尺寸数据表。

每个子目录保留原生 drawing.prt、图面 DXF、SVG、PDF、移交清单和 JSON 证据。[出图前的特征清单](advanced/intent.json) 可对照 [NX 重开结果](advanced/nx-check.json) 查看。运行以下命令离线重算关键证据，包含错面、漏标、同心孔、冲突误报和旋转复建测试。

~~~powershell
& .\.venv\Scripts\python.exe -X utf8 -m unittest case_tools.test_nx_r5 case_tools.test_advanced_plate case_tools.test_nx_turning case_tools.test_nx_prism case_tools.test_nx_reflow case_tools.test_nx_topology
~~~

## R4 单页直接标注

[源 STEP](flange.step) · [A2 PDF](flange/drawing.pdf) · [原生 PRT](flange/drawing.prt) · [复建 STEP](flange/rebuilt.step) · [NX 回读记录](flange/nx-check.json) · [几何比对](flange/feature-graph.json)

## 复合孔槽安装板

本例为自建回归件。外形 160 × 100 × 16 mm，四组 Ø8 通孔带 Ø15 深 6 的圆柱沉孔，中央 Ø30 通孔，另有 Ø10 深 9 的平底盲孔和宽 12 的贯穿长圆槽。图上用共线中心线表示对齐关系，直接标注 X、Y 定位链、成组孔径、槽宽和板厚。A–A 剖视给出沉孔深度，B–B 剖视给出盲孔深度和槽的贯穿关系。

自动验证读取 NX 保存并重开后的 19 项关联尺寸，按显示精度取值。特征类型和轴线对应关系来自已核对的特征拓扑，复建不读取原实体的长度作为建模参数。用外包盒最小点对齐原坐标系，比较两个方向的布尔差和交集体积。本例对称差为 0 mm³，绝对验收阈值为 0.0001 mm³。此项检验针对名义几何，未验证材料、公差和可制造性，也未做纯 PDF 视觉识别盲测。

## 采用的制图条款

2026 年 12 月 16 日核对国家标准全文公开系统目录，以下三项均列为现行。下述规则用于此次排版和审核，未作整套图纸符合性认证。

- [GB/T 4458.4—2003 机械制图 尺寸注法](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=08588A5F3FE19F16B9EE8D5D87E064D5) 第 3.4、4.1.1、4.2.1 至 4.2.3、4.3.4、5.2 条。尺寸放在结构表达清楚的视图中，界线从轮廓或中心引出，线性尺寸线平行于测量方向，径向箭头指向圆弧，检查数字与图线干涉。[正文](https://qn1-next.xuetangonline.com/16763712342492.pdf)
- [GB/T 4458.6—2002 机械制图 图样画法 剖视图和断面图](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=98FC4489987C8309C89CC2816AFFCE9C) 第 6.1 条。剖切位置、箭头和字母应能与剖视名称对应。
- [GB/T 16675.2—2012 技术制图 简化表示法 第 2 部分 尺寸注法](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=B417261FEA72D7DFA7511F436BCC5344) 第 4.1、4.2.2 条。相同要素可集中注数量和尺寸。NX 7.5 当前字库用大写 X 表示重复数量，避免乘号缺字。[正文节选](https://img.antpedia.com/standard/files/pdfs_ora/CN-GB/cf0/GB_T%2016675.2-2012_8125.pdf)

R4 按项目要求移除管位和孔段尺寸表，保留图签及必要的装配明细。特殊零件中的坐标标注需要结合适用标准和用途另行判断。

## 范围与复测

当前复合孔槽板路径识别与世界轴对齐的矩形等厚毛坯、从顶面开口的直孔和平底盲孔、带圆柱沉孔的通孔及一条水平贯穿长圆槽。最多选两处剖切位置，按尺寸间距、可用比例和验证结果决定是否出图。常规旋转直孔板仍走通用规划器。其他形状可能只生成明确标明范围的审阅图，几何证据不足时会拒绝。

在仓库根目录运行 `python -m unittest case_tools.test_nx75_direct case_tools.test_block_proof` 可脱离 NX 复验回读文件和布尔比对。实机重新出图请参阅[交接文档](../../docs/nx75-pipeline-handoff.md)。
