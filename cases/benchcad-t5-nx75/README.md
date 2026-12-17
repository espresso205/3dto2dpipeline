# BenchCAD 2.0 切断机构总装

[打开单页图纸](drawing.pdf) · [NX 装配包](drawing-prt.zip) · [图面 DXF](drawing.dxf) · [矢量预览](sheet-1.svg) · [NX 重开记录](nx-check.json)

使用 [BenchCAD 2.0 的公开开发样例 Task 5 / case1](https://github.com/BenchCAD-org/benchcad-2-main/tree/5d36424fafe41959d086728b5a1ae410de468e42/examples/task5/cases/case1) 中的 `gt/gt.step` 作为三维输入。[官方清单](https://github.com/BenchCAD-org/benchcad-2-main/blob/5d36424fafe41959d086728b5a1ae410de468e42/examples/task5/cases/case1/case.json) 的 SHA-256 与输入一致。本次只试验由总装 STEP 出图，未运行反向建模评测。

![切断机构总装审阅图](sheet-1.png)

NX 7.5.0.32 导入 25 个实体并重开绘图副本。A2 横幅比例 1∶2，主视图、俯视图、左视图和轴测图均由 NX 生成。关联尺寸分别为 78、158 和 383 mm，重开后每项保留两个关联，均与独立测得的外形尺寸一致。自动排版检查未报告冲突。解压后保持目录结构，在 NX 中打开 `DrawingModel.prt`，25 个组件在 `assembly` 下。

**仅供外形审阅。** 原件有 995 个面，336 组特征未充分标注或尚无独立证据。零件明细、装配接口、孔位、材料、公差和工艺仍需复核。图纸未获制造放行。

## 在已准备的 NX 7.5 工作区复跑

```powershell
$work = ".pipeline/t5-" + [guid]::NewGuid().ToString("N").Substring(0,8)
New-Item -ItemType Directory -Path $work | Out-Null
$path = Join-Path $work "BenchCAD 2.0 T5 切断机构总装.step"
$url = "https://raw.githubusercontent.com/BenchCAD-org/benchcad-2-main/5d36424fafe41959d086728b5a1ae410de468e42/examples/task5/cases/case1/gt/gt.step"
Invoke-WebRequest -Uri $url -OutFile $path
if ((Get-FileHash $path).Hash -ne "f3bd8f4d63f1f4b6d6d210708908d4377fa4494a71510a4896c7375042d0b019") { throw "STEP 摘要不符" }
& .\.venv\Scripts\python.exe -X utf8 pipeline.py run --engine nx75 --work-dir $work --local-file $path --fetch-count 1 --convert-count 1
& .\.venv\Scripts\python.exe -X utf8 pipeline.py verify --work-dir $work
```

第 23 个实体的曲面积分误差超出查重精度要求。多实体模型通过全部实体有效性和闭合检查后，遇到这种积分误差时仅按文件摘要复用，跳过几何查重。评分和布尔复建仍拒绝不可靠体积。

多实体外形图使用 Draftwright 的 `--no-features` 生成候选，保留独立的 OCCT 拓扑与 Quiddity 识别。NX 用克隆组件的实体引用集排除导入坐标系。单件、KP08 和双片管夹沿用各自流程。
