# BenchCAD 2.0 切断机构 · NX 7.5 R9

[工作台](http://127.0.0.1:8781/#parts) · [图册](all.pdf) · [NX 原图、DXF 及关联记录](nx75-r9.zip) · [逐件核验结果](verification.json)

## 直接核对标注

打开 [切断支架的 8 个沉孔](http://127.0.0.1:8781/#review/P-980d57f77c1a-2e6365938fad/DIA_1)，选择“第 5 处”，两侧分别放大孔壁和图上的孔口。选择“全部 8 处”可复查重复孔数量。[气缸固定板的长圆槽](http://127.0.0.1:8781/#review/P-fa50c8a18fc7-e4b3a62aafdf/R02_TIP_2)展示槽端与两侧直壁。

![逐个核对沉孔](selection.png)

- 选中尺寸后，蓝色和橙色分别表示线性尺寸的两个测量端。点模型表面可反查相关标注。点“显示标注位置”查看可选区域，点“取消选择”回到整页。
- 高亮在工作台中显示，PDF、DXF 和 NX 母图保留原制图线型和文字。交付包中的每份 `feature-graph.json` 保存 `annotation_links`。同一特征可以包括多个面，重复特征可逐处核对。源件改变后必须重新计算面号。
- 在 [Task 5 / case1](https://github.com/BenchCAD-org/benchcad-2-main/tree/5d36424fafe41959d086728b5a1ae410de468e42/examples/task5/cases/case1) 的 22 张图中，367 项 NX 尺寸和 53 项几何说明建立了对应关系，其中 47 项带引线。标题、图例和视图名不计入。仅有部分视图支持在图上另画孔口圈与端点，三维选面仍可独立使用。
- [15 件通过几何检查](verified.pdf)，[4 件体积差超限](pending.pdf)，[弹簧与下刀架仅局部审阅](partial.pdf)，[总装仅核对外形](assembly.pdf)。几何关联用来追溯现有标注的依据，无法证明所有几何都已充分标注。复建仍使用源件拓扑。
