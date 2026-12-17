# STEP 批量制图与审图工作台

**默认使用 NX 7.5 R5**　[双面孔槽板单页图](cases/nx75-direct/advanced/drawing.pdf) · [空间异形板](cases/nx75-direct/prism/drawing.pdf) · [阶梯空心轴](cases/nx75-direct/shaft/drawing.pdf) · [自建 STEP](cases/nx75-direct/advanced.step) · [复建证据和制图依据](cases/nx75-direct/README.md) · [部署和排查](docs/nx75-pipeline-handoff.md)

工作台上传 STEP/STP、批处理、重新出图与新计划任务默认使用 `nx75-gb-20261214-r5`。尺寸标在相应视图、剖视或放大图上。优先单页，保留必要分图。复杂模型可能只生成注明范围的审阅图，证据不足时拒绝出图。所有 NX 图纸保留设计确认状态。

在已按[交接文档](docs/nx75-pipeline-handoff.md#新机器准备)配置 NX 的 Windows 工作区执行。打开[本机工作台](http://127.0.0.1:8777/#parts)，在“采集与转换”上传模型，在审图页下载 PDF、原生 PRT 和全部 DXF。管夹精确复建需同时使用 PDF 附件里的原大曲线和图示宽度。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py pipeline.py run --work-dir .pipeline/nx-r5/platform --local-file cases/nx75-direct/advanced.step --convert-count 1
& $py pipeline.py verify --work-dir .pipeline/nx-r5/platform
& $py pipeline.py serve --work-dir .pipeline/nx-r5/platform --port 8777
```

历史图版均保留。子命令后可传 `--engine interx` 或将进程变量 `CAD_DRAWING_ENGINE` 设为 `interx` 以使用旧版。[interX 对照](docs/kp08-interx-handoff.md) · [KP08 两页装配图](cases/kp08-nx75-r2/drawing/drawing.pdf) · [KP08 设计待确认项](cases/kp08-nx75-r2/README.md)

历史工作台另存有管夹图纸、KP08 的 17 页合订图和 GitLab 下载样件。[历史图版与验收记录](docs/drawing-workbench-delivery.md)

从 GitHub、指定网站或本机 STEP 生成带标注的零件图和装配图，以二维题面评测 agent 的三维重建。当前难例包包含 8 齿链轮、NEMA‑17 安装支架和 LM10uu 直线轴承。链轮用五页公开图像完成同账号读图重建，体积 IoU 为 0.999224，得分 99.9224/100。[难例配对题包](data/benchmark-v1/challenge-v2.zip) · [模型读图记录](data/benchmark-v1/evidence/sprocket-z08/drawing-only.json) · [复原评分](data/benchmark-v1/evidence/sprocket-z08/score.json)

## 打开工作台

在仓库根目录用 Windows PowerShell 安装 64 位 Python 3.12 环境和制图依赖。首次出图还需完成 [NX 7.5 工具包配置](docs/nx75-pipeline-handoff.md#新机器准备)。

```powershell
git submodule update --init --recursive
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r case_tools/requirements.txt
.\.venv\Scripts\python.exe pipeline.py serve --work-dir .pipeline/platform-demo
```

打开零件库可并排预览模型和工程图，按零件族、装配、特征、审图状态、处理时间及复原难度 0–100 筛选或排序。首页优先展示已准入的高难度题，每类先展示一个代表件。审图页显示分项得分。点卡片进入对应图版，查看尺寸、逐页 AI 审图记录、历史修订和评测。[本机工作台](http://127.0.0.1:8765/#parts) · [接口文档](http://127.0.0.1:8765/docs)

![零件库中的模型和工程图双预览](docs/benchmark-library.png)

- **采集与转换** 独立设置抓取数、转换数和工作进程数。浏览器模式在指定站点搜索，智能体从真实页面链接中选择下载和翻页路径。每个源保留游标、内容摘要和提交或 ETag。可以在表单填写适用于该来源的作者、分发许可及依据。
- **定时采集** 在 Windows 任务计划程序中登记每日或按分钟间隔执行的作业。任务以登记用户身份从 Python 入口启动，工作台网页和服务均可关闭。每日时间使用北京时间。定时作业和手动批次的结果在同一页面查询。
- **审图** 新出图作业保存上游对 PDF、DXF、尺寸显示及字高的独立复核结果。历史工作台图版可按各自的审图记录查看 AI 审查及修订。
- **勾选打包** 在零件库勾选图版，进入「评测题包」预览图号、页数及准入结果，再确认冻结。默认每题一份 PDF，多图号按清单合订。也可选择逐页 PNG、JPEG 或附加 DXF。将「仅题面，发给建模 Agent」用于发题，将「题面与标准 STEP，供评分」留给评分端。
- **提交评测** 在「评测记录」选择「提交 STEP 评分」，上传对应冻结题目的候选件。评分记录列出几何、数量、位姿和两份 STEP 的摘要。「检查本机连接」可单独查看本次 Fusion 握手进度。「用 Fusion 建模评测」适用于带私有探针标注的冻结快照，选择执行环境并提交后开始派发。

自动视觉审核与浏览器智能发现默认使用本机已登录的 Codex CLI。在「采集与转换」展开「采集与审图凭据、题包准入设置」，可切换到自定义 OpenAI API Key 和视觉模型。密钥保存在当前用户的 Windows 凭据管理器，以工作目录区分，切回本机模式会清除覆盖值。可通过 `CAD_CODEX_BIN` 指定可执行文件。浏览器优先使用 Playwright Chromium，其次使用已安装的 Chrome。缺少浏览器时执行 `.\.venv\Scripts\python.exe -m playwright install chromium`。如模型服务中断，成功出图仍可查看，恢复后运行 `pipeline.py review --work-dir .pipeline/platform-demo` 续审。

Q01 新修订依赖固定提交的上游审图规则。在首次生成此类修订前，可执行以下命令，或将 `CAD_DRAFTING_UPSTREAM` 指向已有的本地检出。

```powershell
git clone --bare https://git.hitices.com/interx1/cad-drafting-3d-2-2d.git .pipeline/review-upstream.git
```

## 题目准入

服务端采用自定义的 `brep-cost-1.1`，在源 STEP 上逐个实体测量拓扑（27 分）、面和边的几何类型（22 分）、定形参数（22 分）、面内环（17 分）及装配（12 分）。定形参数统计曲面半径、平面与圆柱轴方向，以及空间样条的累计转角。每个空间样条采样 65 点，通过奇异值区分平面与空间曲线。重复特征按对数增长并封顶，装配使用最难实体及实例数量、不同体积/面积签名。该指标估计结构复杂度，尚未按多个 agent 的实测通过率校准。

默认准入线为 45。方块、普通圆柱等基础件固定排除。图版须同时满足准入、审图、尺寸和授权条件方可冻结。低分件仍可在零件库抽查。管理员可在「采集与审图凭据、题包准入设置」调整准入线，计划记录算法版本、阈值和每题的测量结果。历史冻结快照保留原有内容。[算法实现](cad_pipeline/difficulty.py) · [当前难例清单](data/benchmark-v1/challenge-snapshot.json)

## 从命令行采集

```powershell
.\.venv\Scripts\python.exe pipeline.py run --fetch-count 20 --convert-count 8 --workers 2
```

这条命令最多处理 20 个来源文件，从本批获得的 STEP 中选最多 8 个待转换模型。默认源是 FreeCAD-library 的 `Mechanical Parts`，优先安装件。每次扫描固定到一个提交，后续运行可以继续转换此前已从同一来源抓取的待处理模型。命令省略数量时默认抓取 10、转换 5。

| 需求 | 参数或命令 |
| --- | --- |
| 严格控制本次工作量 | `--fetch-count N --convert-count M` 分别限制两个阶段的尝试数。重复内容、跳过和退回都记入对应阶段的尝试数。 |
| 希望得到指定数量的结果 | 加 `--fill` 后按新增的唯一 STEP 和成功出图的套数计数。重复内容、退回件会向后补选，候选耗尽时报告 `remaining`。一次转换按一个模型计，多页仍算一套。 |
| 只抓取或只出图 | 使用 `fetch` 或 `convert`。在 `run` 中把相应数量设为 0 也可跳过该阶段。 |
| 选择来源 | `--repo OWNER/REPO --ref 分支、标签或提交 --prefix 仓库内目录`。目录前缀也可指定单个文件，`--prefix /` 扫描全库。 |
| 离线处理 | `--local-dir 目录` 递归发现本地文件。用 `--local-file 文件.step` 仅处理指定模型，也可在网页「本机 STEP」上传单个文件。 |
| 按类采集 | `--keywords "弹簧,法兰,齿轮"` 对固定仓库内的路径做中英文类目匹配并轮换候选。浏览器按关键词分开搜索、记录进度。 |
| 管理资源与重试 | `--workers` 控制并行几何进程数，`--part-timeout` 控制单件秒数，`--max-mib` 控制单文件上限。`--retry-failed` 重试失败、跳过或退回的项。 |

例如，在启用上述环境后，可用以下命令拉取指定目录、分批消化库存、或重建仓库中的支架。

```powershell
.\.venv\Scripts\Activate.ps1
python pipeline.py fetch --prefix "Mechanical Parts/Mountings" --fetch-count 12
python pipeline.py convert --convert-count 5 --workers 2 --fill
python pipeline.py run --local-dir docs/sample --work-dir .pipeline/local-demo --fetch-count 1 --convert-count 1
python pipeline.py status --details
```

## 图纸和质量记录

interX 模式的 `run` 和 `convert` 使用上游 `plugin.autocad_step.bridge`、原仓库规则包、自动生成的出图计划和 `cad_drafting.drawing_review.review_job`。KP08 包含一张投影和两张 STEP 实例明细。图纸上六个尺寸的显示值通过回读。[原版回执](cases/kp08-interx-demo/upstream-review.json)

### 历史图版

通用图按第三角法排版，外形尺寸使用原生 DXF 尺寸实体，孔径、中心位置、深度、台阶和圆角通过与特征相连的引线标在对应视图。深孔附纵剖，周期齿形按实测节距和局部轮廓出详图。图号、纸幅、单位、投影和页次随图保存。出图机从同一份 DXF 生成矢量 PDF，从最终 PDF 渲染逐页 AI 输入。NEMA‑17 使用已完成 29 项尺寸核验的两页专用图版。[NEMA‑17 专用图版](cases/nema17-r03/README.md)

装配按 STEPCAF/XCAF 的叶组件路径和实体展开，通过几何交集核对重复件。总装图给出 BOM、数量、序号、组件坐标基准、安装方向和相对位置，各个不同实体配独立详图。缺图、位姿与清单冲突、孔深缺失、游离壳或缺少定形尺寸的曲面都能留下具体退回原因。

制图复用 SimpleCADAPI 的精确隐藏线、剖切、可编辑投影视图和 XCAF 组件读取。逐页摘要、独立清单和最终审核参考固定版本的 cad-drafting-3d-2-2d。单件按 CADGenBench 的带尺寸工程图组织，装配采用 BenchCAD 总装与详图的读图方式。[SimpleCADAPI](https://github.com/PhySpace/SimpleCADAPI/tree/v2.3.0.post1) · [上游审图](https://git.hitices.com/interx1/cad-drafting-3d-2-2d/-/blob/ecefef624e5a334ba2a4296f49c05bb906a7c4d4/agent/final_review.py) · [CADGenBench](https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-data) · [BenchCAD](https://github.com/BenchCAD-org/benchcad-2-main)

使用 `python pipeline.py score-step gt.step candidate.step --output score.json` 可在命令行评分。装配分为零件几何 45%、数量 15%、同一整体配准下的实体 IoU 40%。实例配对允许同型件互换。几何与位姿按实体占据的空间计算，自身对称的等价朝向取得相同结果。评分器使用惯性轴与边界特征生成刚体候选，记录得分最高的实测对齐。

## 库存、续跑与数据集

同一 `--work-dir` 共享一份 SQLite 库存。默认目录为 `.pipeline/`，其中 `models/` 保存原件，`drawings/<规则版本>/<SHA-256>/` 保存图纸，`catalog.json` 关联来源与产物，`runs/` 保存每次的数量、逐件结果及错误。已发布的图纸通过完整文件校验后可在中断恢复时复用。状态查询和数据导出可以与正在运行的批次并行。

入库核对字节摘要，再用封闭实体数量、体积和面积筛选几何重复候选。同一刚体配准下的实体及整体相交比均达到 0.9999999 时引用已有模型，记录来源和匹配证据。

GitHub 下载会核对 Git blob 摘要和字节数，并对临时网络错误重试。遇到长时间限流时保存进度，下次运行会重试该项。可通过环境变量 `GITHUB_TOKEN` 使用已授权的私有仓库或提高 API 配额。

```powershell
python pipeline.py verify
python pipeline.py export --out data/run-001
python pipeline.py verify --dataset data/run-001
```

`export` 默认导出当前可准入的已审核图版，用 `--work-dir` 选择库存，用 `--sha` 限定模型。省略 `--format` 或指定 `--format pdf` 时，每题得到一份可打印的 PDF。指定 `--format png` 时，每个图页得到一张已送审的 PNG。两种格式均在 `public/` 写入题面，在 `gt/` 写入对应的标准 STEP。用于审计或修图的原始库存可单独执行 `archive --out 目录`，可用 `--credits` 传入署名表。[署名表示例](data/attribution.json)

命令的标准输出为 JSON，进度写入标准错误。退出码 0 表示处理完成，候选耗尽和预期的几何退回见报告。1 表示批次中有运行错误、限流或摘要核验失败，2 表示参数或操作错误。

工作台的评测题包以 `public/Qnnn/` 与 `gt/Qnnn/gt.step` 配对。`POST /v1/dataset-builds/preview` 接受 `revisions`、`format`（pdf/png/jpeg）和 `include_dxf`。将返回的 `plan_id`、`plan_digest` 连同版本名交给 `POST /v1/datasets/{name}/releases` 即可冻结。下载地址为 `/v1/releases/{id}/public.zip` 和 `/v1/releases/{id}/paired.zip`。

## 验证

```powershell
python pipeline.py verify --dataset data/examples-v1
python -m unittest case_tools.test_batch_pipeline case_tools.test_drawing case_tools.test_sheet_format case_tools.test_compare_step
```

全套回归包含 HTTP 工作流、反例和固定提交的上游审图规则。用以下命令执行。备份和恢复均使用新的目标目录。

```powershell
uv pip install --python .venv/Scripts/python.exe -r case_tools/requirements-test.txt
$env:CAD_DRAFTING_UPSTREAM = (Resolve-Path .pipeline/review-upstream.git).Path
.\.venv\Scripts\python.exe -m unittest discover -s case_tools
.\.venv\Scripts\python.exe pipeline.py verify --dataset data/calibration-v1
.\.venv\Scripts\python.exe pipeline.py verify-workbench --work-dir .pipeline/platform-demo
.\.venv\Scripts\python.exe pipeline.py backup --work-dir .pipeline/platform-demo --out .pipeline/backup-01
.\.venv\Scripts\python.exe pipeline.py restore --work-dir .pipeline/backup-01 --out .pipeline/restored-01
```

[中文制图与工作台交付报告、样图和题包](docs/drawing-workbench-delivery.md)　[设计文档与版本记录](docs/pipeline-design.md)
