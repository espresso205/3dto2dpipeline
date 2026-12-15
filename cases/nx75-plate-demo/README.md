# NX 7.5 单件验证 · 双孔板

[原始 AP214 STEP](plate-nx.step) · [两页 PDF](drawing/drawing.pdf) · [可编辑 PRT](drawing/drawing.prt) · [DXF 包](drawing/drawing-dxf.zip) · [特征与尺寸对照](drawing/feature-graph.json) · [原生回读](drawing/nx-check.json)

由 [NXOpen 脚本](../../case_tools/nx75_demo/make_plate_nx.py)从零建模，验证普通单实体入口。原点取方板下角，Z 轴沿厚度，单位为毫米。外形 44 × 26 × 8。Ø5 通孔中心为 XY (10, 8)，Ø4 平底盲孔中心为 XY (32, 18)，深 5。

第一张 A3 主视图横向为 +Y，纵向为 −X。两孔距图面基准分别为 (8, 34)、(18, 12)。第二张 A3 的 A–A 剖视给出盲孔深度。原生文件重开后共 4 个视图、10 项关联尺寸，均有 OCCT 对照。短尺寸在求解布局前按实际剖视方向换算坐标，避免数字压线。标题栏采用原包的 GB1 模板版本和日期。

[第一页](drawing/sheet-1.png) · [第二页](drawing/sheet-2.png) · [交接与已知限制](../../docs/nx75-pipeline-handoff.md)

此件证明本机 NX 导出的带孔板可通过整条管线。用 OCCT 创建相同名义几何的 STEP 时，原包仍会因圆柱接缝的闭合性证据不足而拒绝。两者的原生拓扑有差异。该用例仍需设计方确认材料、公差、表面和工艺要求。
