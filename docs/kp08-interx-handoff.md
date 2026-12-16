# KP08 三转二流程交接

本次在 `3dto2dpipeline` 中接入 interX 仓库原版 STEP 转图工具。KP08 已生成三页 A3 图集。仓库的出图回执为 `geometry_exports_verified`，独立审图返回 `needs_revision`。当前图集可用于查看装配外形和核对 STEP 零件数量。凭图重建所有零件所需的尺寸仍有缺口。[图集 PDF](../cases/kp08-interx-demo/drawing/drawing_set.pdf) · [审图回执](../cases/kp08-interx-demo/upstream-review.json)

## 版本与输入

| 项目 | 交接记录 |
| --- | --- |
| 上游 | `https://git.hitices.com/interx1/cad-drafting-3d-2-2d.git`，完整 Git 子模块位于 `cad-drafting-3d-2-2d/`。本机有远端全部三个分支和完整提交历史。 |
| 转图版本 | `codex/iso-drafting-agent`，`915595c066fd4f9577935c52396adb8a498f2dfa`。所选分支带有 STEP 桥、知识规则包和独立审图器。父仓库以 Git 子模块指针固定提交。本次运行的父项目接入代码为 `7a7a2509b2ffd8ac7b65af0e4b260fe06bd55a07`。 |
| 测试件 | `cases/kp08-interx-demo/KP08.step`，1,229,331 字节，SHA-256 为 `36db30999125844222fce7c15c9e49a91fec92cd5776f96207fa4c2c48527e26`。取自 FreeCAD-library 提交 `abe9eaf5243196137c68b25dda740b30dae6a423` 的 `Mechanical Parts/Mountings/KP08/KP08.step`。 |
| 实测环境 | Windows、CPython 3.12.15、cadquery-ocp 7.9.3.1.1、ezdxf 1.4.5、PyMuPDF 1.26.7。本次步骤在本机 CPU 上运行，未派发 AutoCAD 或 SOLIDWORKS 作业。 |

[子模块配置](../.gitmodules) · [仓库插件使用说明](../cad-drafting-3d-2-2d/plugin/autocad_step/README.md) · [本次 STEP](../cases/kp08-interx-demo/KP08.step)

## 从项目入口复跑

在父仓库根目录打开 PowerShell。新机器需要能访问上述 GitLab 仓库。第一次安装时执行以下命令。当前机器的专用环境已经装好，可直接从设置 `$py` 的一行开始。

```powershell
git submodule update --init --recursive
git -C cad-drafting-3d-2-2d rev-parse HEAD
uv venv --python 3.12 .pipeline/interx-python
uv pip install --python .pipeline/interx-python/Scripts/python.exe -r case_tools/requirements.txt 'cadquery-ocp==7.9.3.1.1' 'PyMuPDF==1.26.7'
```

```powershell
$py = (Resolve-Path '.pipeline/interx-python/Scripts/python.exe').Path
$work = Join-Path (Resolve-Path '.pipeline').Path ('kp08-run-' + [guid]::NewGuid().ToString('N'))
& $py pipeline.py run --local-file cases/kp08-interx-demo/KP08.step --work-dir $work --fetch-count 1 --convert-count 1
& $py pipeline.py verify --work-dir $work
& $py pipeline.py review --work-dir $work --sha 36db30999125844222fce7c15c9e49a91fec92cd5776f96207fa4c2c48527e26
```

`run` 将 STEP 入库并执行转图，`verify` 校验已登记的文件摘要。`review` 读取对应源件及产物的上游审图结论，KP08 应返回 `needs_revision`，退出码 1。分两阶段运行时，先用 `pipeline.py fetch --local-file ...`，再用 `pipeline.py convert --convert-count 1`，两条命令指定同一 `--work-dir`。复用同一个工作目录会命中已产出的图版。可用 `& $py pipeline.py serve --work-dir $work` 打开该库存的工作台。

父项目的 `cad_pipeline/worker.py` 负责调用上游命令、收集回执和登记工作台文件。每次运行的原件保存在 `<work-dir>/upstream-jobs/<作业号>/`，其中 `inspect/` 保存检查结果与计划，`draw/` 保存原版出图回执、放行记录和逐页产物。工作台图版位于 `<work-dir>/drawings/interx-step-915595c/<STEP摘要>/`，图版根目录的 `drawing.pdf` 是上游合订的 `draw/drawing_set.pdf` 的逐字节副本。[父项目调用处](../cad_pipeline/worker.py) · [批处理入库处](../cad_pipeline/batch.py)

本机验收库存位于 `.pipeline/kp08-interx-handoff`。项目入口成功转换 1 件，库存校验报告 0 个问题。原版出图回执绑定的 21 个产物均通过 SHA-256 核对。另起目录直接调用仓库命令，两份合订 PDF 在同一分辨率下逐页渲染，三页像素均一致。工作台处理区可查看三页，下载原始逐页 DXF、PDF 和独立审图回执。[项目批次记录](../cases/kp08-interx-demo/pipeline-run.json) · [含上游提交和文件摘要的项目清单](../cases/kp08-interx-demo/pipeline-manifest.json)

## 直接用上游命令复核

以下命令从父仓库根目录开始。`inspect` 根据原仓库规则和 STEP 装配树生成计划并选定 `assembly_review`。`draw` 原样执行该计划。KP08 的视图、尺寸、表格和布局均来自上游。[规则包](../cad-drafting-3d-2-2d/plugin/autocad_step/knowledge/rules.json) · [本次自动计划](../cases/kp08-interx-demo/inspect/proposed_plan.json)

```powershell
$py = (Resolve-Path '.pipeline/interx-python/Scripts/python.exe').Path
$step = (Resolve-Path 'cases/kp08-interx-demo/KP08.step').Path
$run = Join-Path (Resolve-Path '.pipeline').Path ('interx-direct-' + [guid]::NewGuid().ToString('N'))
Push-Location cad-drafting-3d-2-2d
try {
    & $py -X utf8 -m plugin.autocad_step.bridge inspect --source $step --rulepack plugin/autocad_step/knowledge/rules.json --output "$run/inspect"
    if ($LASTEXITCODE) { throw '上游模型检查中止，查看 inspect/receipt.json' }
    & $py -X utf8 -m plugin.autocad_step.bridge draw --plan "$run/inspect/proposed_plan.json" --output "$run/drawing"
    if ($LASTEXITCODE) { throw '上游出图中止，查看 drawing/receipt.json' }
    & $py -X utf8 -c "from cad_drafting.drawing_review import review_job; import json,sys; from pathlib import Path; r=review_job(sys.argv[1],source_path=sys.argv[2],expected_source_sha256=sys.argv[3]); Path(sys.argv[4]).write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8'); print(r['status'])" "$run/drawing" $step (Get-FileHash -LiteralPath $step).Hash.ToLowerInvariant() "$run/upstream-review.json"
} finally {
    Pop-Location
}
```

`review_job()` 是上游公开的 Python API。最后一条命令只调用该函数并保存返回内容。几何、图面和审图阈值都由子模块提供。[转图入口](../cad-drafting-3d-2-2d/plugin/autocad_step/bridge.py) · [独立审图源码](../cad-drafting-3d-2-2d/cad_drafting/drawing_review.py)

## 本次图纸与验收

| 图页 | 可核对的信息 | 可编辑文件 |
| --- | --- | --- |
| 1　装配投影 | 第一角法，四个视图。外形 15、28.5、55 mm；三个投影直径 Ø18.4、Ø18、Ø12 mm。图签采用原版默认值 `UNASSIGNED / DRAFT`。 | [装配投影 DXF](../cases/kp08-interx-demo/drawing/drawing.dxf) |
| 2　装配明细 | STEP 定义项 1–20，包含逐个命名的滚珠、保持架、铆钉、密封件和套圈。 | [明细 1 DXF](../cases/kp08-interx-demo/drawing/assembly_bom_1.dxf) |
| 3　装配明细续页 | STEP 定义项 21–22，名称为 `Body` 和 `Metal case`。 | [明细 2 DXF](../cases/kp08-interx-demo/drawing/assembly_bom_2.dxf) |

上游读入毫米模型，1 个根传递成功，B-Rep 有效，共 35 个实体。BOM 按源文件定义与实例统计为 22 行。三张 DXF 重开时审计错误及修复均为 0。PDF 经 Poppler 逐页重开，图集共三页。实例路径和装配变换可在 CSV 中逐行核查。[几何与导出回执](../cases/kp08-interx-demo/drawing/receipt.json) · [实例表 CSV](../cases/kp08-interx-demo/drawing/assembly_instances.csv)

| 检查 | 上游结果 |
| --- | --- |
| 尺寸回读 | 6 个 DXF 尺寸对象的几何测值与显示值一致。独立源特征与逐尺寸映射为 `not_checked`。 |
| 纸面字高 | 检查 139 个文字对象，136 个低于审图器 3.5 mm 的字高要求。投影页 18 个，明细两页分别 95、23 个。 |
| 图纸用途 | 本次装配路线给出投影和数量表，没有逐零件尺寸页、安装孔距、滚道截形或零件气泡。完整特征覆盖、功能基准、制造意图和原生模型关联仍待核验，无法依据这份图集唯一重建 KP08。 |
| 制造放行 | `release_gate.json` 记录 `blocked`、`manufacturing_release=false`。附件企业图例中所见的签审图框、标注和接口表达没有得到逐项符合性验证。 |

[独立审图明细](../cases/kp08-interx-demo/upstream-review.json) · [制造放行记录](../cases/kp08-interx-demo/drawing/release_gate.json)

原版规则回执逐项记录了此次适用的检查。`A-001` 核验定义、实例与数量，`G-001` 核验外形尺寸，`G-002` 核验可见线、隐藏线和几何轴线，`G-003` 核验矢量 PDF 和部分图面边界。`A-002` 的气泡与接口、`U-001` 的材料、表面和一般公差均为 `needs_design_input`。[本次规则执行明细](../cases/kp08-interx-demo/drawing/rule_plan.json)

变更出图规则时从子模块提交、规则包和原始计划追溯。上游回执中的绝对路径记录本机运行位置，移机后重新执行上述命令即可取得与新路径对应的回执。若需追踪标题、投影、基准、公差及企业标准采用等设计确认，可从上游运行 `python -m cad_drafting agent start --source <STEP> --output <新目录> --confirm-first`。本次实测该入口停在 `needs_input`，有 11 项待确认。
