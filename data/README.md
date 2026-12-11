# 三维与二维配对数据

## 当前评测题包

当前挑战包的三题分别为 83 分链轮、71 分支架和 60 分直线轴承。冻结准入线为 45/100。五页链轮图经读图生成的候选 STEP 取得 99.9224/100。[挑战包](benchmark-v1/challenge-v2.zip) · [逐题难度](benchmark-v1/challenge-snapshot.json) · [评分文件](benchmark-v1/evidence/sprocket-z08/score.json)

## 校准与库存历史快照

12 道基准样例包含十个解析件、NEMA‑17 和双销装配。另有 16 道从 FreeCAD-library 固定提交回填的机械件。两包各自保存题面、对应 GT 和逐件署名。直接下载 ZIP 可用于评测，仓库中的图版清单和逐页审查回执可在工作台中打开。[解析件与装配题包](benchmark-v1/reconstruction-v1.zip) · [采集库存题包](benchmark-v1/inventory-v1.zip) · [逐件清单](benchmark-v1/collection.json) · [回填验收](benchmark-v1/evidence/acceptance.json)

## 历史配对样例

三件模型均从 FreeCAD-library 的提交 `abe9eaf5243196137c68b25dda740b30dae6a423` 下载。每个目录含原始 STEP、可编辑 DXF、两页 A4 PDF、两张 PNG、几何测量及文件摘要。[数据集清单](examples-v1/dataset.json)

| 模型 | 图纸内容 | 下载 |
| --- | --- | --- |
| L 形五孔连接板 | 外形 60 × 4 × 60 mm，五个 Ø5.5 mm 孔的中心位置及直壁范围 | [STEP](examples-v1/c38dd6fc5132cee0d660daad78eda3a7928cc4ea2c5b04bbd97443312de6a90b/source.step) · [PDF](examples-v1/c38dd6fc5132cee0d660daad78eda3a7928cc4ea2c5b04bbd97443312de6a90b/drawing/drawing.pdf) · [DXF](examples-v1/c38dd6fc5132cee0d660daad78eda3a7928cc4ea2c5b04bbd97443312de6a90b/drawing/drawing.dxf) |
| T 形五孔连接板 | 外形 55 × 4 × 60 mm，五个 Ø5.5 mm 孔的中心位置及直壁范围 | [STEP](examples-v1/2af625067f0dfa31d1b251fdf9546af8e92db33947dd4a911f231ff0bcc7fae1/source.step) · [PDF](examples-v1/2af625067f0dfa31d1b251fdf9546af8e92db33947dd4a911f231ff0bcc7fae1/drawing/drawing.pdf) · [DXF](examples-v1/2af625067f0dfa31d1b251fdf9546af8e92db33947dd4a911f231ff0bcc7fae1/drawing/drawing.dxf) |
| NEMA‑17 电机支架 | 安装面、底板、长圆槽、加强筋、A—A 断面，沿用图版 03 | [STEP](examples-v1/ee28ab7d424d166a28d2e92eabe38c1a5dab59d0ca169cd2e3516e0e8015af41/source.step) · [PDF](examples-v1/ee28ab7d424d166a28d2e92eabe38c1a5dab59d0ca169cd2e3516e0e8015af41/drawing/drawing.pdf) · [DXF](examples-v1/ee28ab7d424d166a28d2e92eabe38c1a5dab59d0ca169cd2e3516e0e8015af41/drawing/drawing.dxf) |

## 作者、派生图和许可

两块连接板的作者是 **@hasecilu**。各自的 FCStd 属性载明 Creative Commons Attribution 4.0。这两套二维图由本项目重新投影、测量、排版和渲染，按 CC BY 4.0 提供。[L 形原件](https://github.com/FreeCAD/FreeCAD-library/blob/abe9eaf5243196137c68b25dda740b30dae6a423/Mechanical%20Parts/Mountings/Joining_plate/L_shaped_5_holes.FCStd) · [T 形原件](https://github.com/FreeCAD/FreeCAD-library/blob/abe9eaf5243196137c68b25dda740b30dae6a423/Mechanical%20Parts/Mountings/Joining_plate/T_shaped_5_holes.FCStd) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

NEMA‑17 支架的作者是 **Juan Jose Luna Espinosa**。Charles Fox 将该件加入 FreeCAD-library。FCStd 属性载明 CC BY-SA 4.0，本项目重新投影、标注和渲染的支架图按相同许可提供。[原生模型](https://github.com/FreeCAD/FreeCAD-library/blob/abe9eaf5243196137c68b25dda740b30dae6a423/Electrical%20Parts/Motors/Stepper/NEMA/Nema-17_Mount_Bracket/Nema-17_Mount_Bracket.fcstd) · [原有采集回执](../cases/nema17-r02/evidence/source-receipt.json) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)

FreeCAD-library 的仓库级说明标明 CC BY 3.0 并要求按模型署名。本批记录同时保留逐件原生模型中的署名和许可依据。[上游仓库许可](https://github.com/FreeCAD/FreeCAD-library/blob/abe9eaf5243196137c68b25dda740b30dae6a423/README.md#license) · [机器可读署名表](attribution.json)
