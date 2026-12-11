# Q01 · NEMA-17 电机安装支架

最新工程图为图版 03，采用 A4 图框和右下角中文标题栏。[图版 03](../nema17-r03/README.md)

图版 02，2026-12-11。图纸分两页，第一页给安装面孔系和底板长槽，第二页给侧板轮廓、加强筋及中间剖面。DXF 中两页并排，单位为 mm。[两页 PDF](evidence/drawing.pdf) · [可量取的 DXF](public/Q01/drawing.dxf) · [第一页](public/Q01/sheet-1.png) · [第二页](public/Q01/sheet-2.png)

| 文件 | 用途 |
| --- | --- |
| [原始 STEP](../../docs/sample/nema17.step) · [下载凭据](evidence/source-receipt.json) | 固定到 FreeCAD-library 提交 `abe9eaf5`，164,716 字节。重读得到一个有效封闭实体，43 个面，外形 50 × 50 × 50 mm。 |
| [任务说明](public/Q01/TASK.md) · [公开附件清单](public/Q01/inputs.json) | 可直接用于发题的 Q01 输入。每份附件都有字节数和 SHA-256。 |
| [私有评测清单](evidence/fusion-case/private/cases.json) · [尺寸探针](evidence/fusion-case/private/annotations.json) | 协调器持有的标准件和评测标注。11 项尺寸探针已在真值上逐项验证。 |
| [复原程序](reconstruction/generate.py) · [候选 STEP](reconstruction/candidate.step) · [Fusion F3D](evidence/fusion-roundtrip/candidate.f3d) | CadQuery 2.6.1 保留建模步骤。F3D 保存的是该候选件导入 Fusion 后的实体。 |
| [Fusion 重开后导出的 STEP](evidence/fusion-roundtrip/reopened.step) · [本机评分报告](evidence/fusion-roundtrip/evaluation/report.md) | 本次最终比对与评分使用的文件。交互式三维报告可从 [本地启动器](evidence/fusion-roundtrip/evaluation/html-report/打开三维报告.cmd) 打开。 |

## 缺了哪些标注

旧图只给出了长、宽、高。对同一份 STEP 拆开检查圆柱面，立板上有 4 个 Ø4 通孔，底板两条长槽共有 4 个 R2 半圆端。中心通孔 Ø22.5，孔心距底面 28.75 mm，四个安装孔的阵列中心高 28.85 mm。新版分别给了两套定位尺寸，保留了实物模型里的 0.10 mm 偏置。[旧图](../../docs/sample/nema17-review.dxf) · [三维测量记录](evidence/model.json)

第 1 页给出孔径、数量、贯穿条件、孔距、孔心相对基准的位置，以及两条槽的宽度、端圆心距和定位。第 2 页补齐两侧加强筋的厚度和斜边两端圆角的位置，用中间剖面区分根部内 R0.5、外 R3，并给出四处自由角的倒角和过渡圆角。[尺寸与 DXF 实体对应表](evidence/dimension-map.json)

投影使用 SimpleCADAPI，剖切用 OCCT，尺寸用 ezdxf 写为原生 `DIMENSION`。审图时从保存的 DXF 重读尺寸定义点、显示文字和投影轮廓，再将结果交给第二个仓库的 `drafting_review.py::audit_coverage`。调用时从 Git 读取固定提交 `ecefef624e5a334ba2a4296f49c05bb906a7c4d4` 的脚本并核验文件摘要。[出图代码](../../case_tools/draw.py) · [审图适配](../../case_tools/upstream_review.py) · [上游函数](https://git.hitices.com/interx1/cad-drafting-3d-2-2d/-/blob/ecefef624e5a334ba2a4296f49c05bb906a7c4d4/skills/nx-enterprise-drafting/scripts/drafting_review.py)

同一张 29 项必标清单，旧图通过 **3/29**，新版通过 **29/29**。另对七份 DXF 副本逐一制造错误，包括改错孔数、删除贯穿说明、让 31 mm 尺寸的两端整体错位 1 mm。七份都被审图拦下。清单和部分选面规则绑定这一个 STEP 修订，结论用于这道名义几何复原题。制造公差、材料与加工工艺另需来源。[旧版审图](evidence/legacy-review.json) · [新版逐项审图](evidence/drawing-review.json) · [七项反例](evidence/negative-checks.json)

## 按图复原和 Fusion 验证

独立 agent 在新会话收到任务说明和两张 PNG，按图建立参数模型并导出 STEP。三个输入和两份提交均已与归档字节逐一核对。此次盲测依靠单独目录和会话指令，执行账户与协调器相同。[实际输入与提交摘要](evidence/drawing-only-run.json)

本机 Fusion 2705.1.11 导入候选 STEP，保存本地 F3D，关闭文档，再打开 F3D 并导出 STEP。重开前后均为 **1 个实体、43 个面、13,104.392481 mm³**。比较时按题面的基准将候选沿 X 平移 −47 mm 对回源坐标，双向布尔差均为 **0 mm³**，实体交并比 **1.0**。两个方向各取 560 个边界点，最大采样偏差约为 1 × 10⁻¹¹ mm。[Fusion 回执](evidence/fusion-roundtrip/receipt.json) · [归档前比对](evidence/reconstruction-comparison.json) · [归档后比对](evidence/fusion-roundtrip/comparison.json)

本机 Fusion Benchmark v4 对重开导出的 STEP 离线评分 **99.791/100**，形状 99.548、尺寸 100.000、质量属性 100.000，三项全部实测。单列的剖面诊断为 77.650。以底板 Z = 1.499 mm 为例，对评分器自身配准后的同一个文件，诊断报告给出面积 2077.192 mm²，直接对实体与平面的交集求积得到 2198.597 mm²。另按图纸基准比较源件与复原件，六个平面的双向材料面积差都为 0 mm²。归档前的候选 STEP 得分为 99.866/100，两次评分各自保留了输入摘要。[归档后评分](evidence/fusion-roundtrip/evaluation/report.md) · [截面积复核](evidence/fusion-roundtrip/section-check.json) · [归档前评分](evidence/offline-v4/report.md)

正式插件派题停在 Fusion MCP 的 `initialize` 握手，状态为 `CadCallUnknown`，模型调用次数为零。插件要求先核对未确认请求，再处理该次尝试。本案的桌面归档和离线评分分别有独立回执。[连接记录](evidence/fusion-connect/probe.json)

## 在本机复验

在工程根目录打开 PowerShell，使用 64 位 Python 3.12。下面将所有复跑结果写到新目录。已有上游 Git 库时，可直接将 `$upstream` 指向它，审图脚本会按固定提交读取。

```powershell
$trial = Join-Path $env:TEMP ('q01-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $trial | Out-Null
$upstream = Join-Path $trial 'cad-drafting'
git clone --no-checkout https://git.hitices.com/interx1/cad-drafting-3d-2-2d.git $upstream
python -m pip install -r case_tools/requirements.txt
python -B case_tools/fetch_source.py --out "$trial/source.step" --receipt "$trial/source.json"
python -B case_tools/draw.py --revision 02 --source "$trial/source.step" --out "$trial/r02"
python -B -m case_tools.case_catalog --revision 02 --upstream $upstream --source "$trial/source.step" --drawing "$trial/r02/public/Q01/drawing.dxf" --output-dir "$trial/audit"

$case = (Resolve-Path cases/nema17-r02).Path
$native = Join-Path $case 'evidence/fusion-roundtrip'
python -B case_tools/compare_step.py "$trial/source.step" "$native/reopened.step" --translate-candidate -47 0 0 --output "$trial/comparison.json"
python -B case_tools/recheck_sections.py $native --output "$trial/sections.json"

$cfg = Get-Content -Raw -Encoding utf8 "$case/evidence/fusion-case/private/pipeline.json" | ConvertFrom-Json
& $cfg.python -B (Join-Path $cfg.evaluator_directory 'evaluate.py') --cases "$native/evaluation-cases.json" --output "$trial/evaluation" --coordinate-mode geometry --workers 1 --timeout 600
```

Fusion 桌面脚本为 `FusionCaseRoundtrip`，可在「实用程序 → 脚本和附加模块」中运行。复做归档时，准备新的案例目录并保留 `reconstruction/candidate.step` 和 `evidence/offline-cases.json` 的相对位置，在脚本旁的 `case-folder.txt` 填入新案例目录的绝对路径。评测清单内的绝对路径对应本机工作区，迁移时在清单副本里更新路径并复核文件摘要。[桌面脚本](../../case_tools/FusionCaseRoundtrip/FusionCaseRoundtrip.py) · [插件制题与校验](../../case_tools/fusion_case.py)

原模型作者为 Juan Jose Luna Espinosa。本案例从其模型重新投影、标注并复原，模型和派生图按 CC BY-SA 4.0 提供。作者与许可取自同目录 FCStd 的属性。[原始文件](https://github.com/FreeCAD/FreeCAD-library/tree/abe9eaf5243196137c68b25dda740b30dae6a423/Electrical%20Parts/Motors/Stepper/NEMA/Nema-17_Mount_Bracket) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) · [管线设计](../../docs/pipeline-design.md)
