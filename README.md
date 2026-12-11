# STEP 批量制图与审图工作台

从 GitHub 仓库或本地目录自动发现 STEP/STP，分批入库，再从库存生成可编辑 DXF、A4 PDF 和 200 dpi 逐页 PNG。仓库附有 L 形连接板、T 形连接板和 NEMA‑17 电机支架的完整三维与二维配对数据。[浏览样例和署名](data/README.md)

## 打开工作台

在仓库根目录用 Windows PowerShell 安装 64 位 Python 3.12 环境和制图依赖。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r case_tools/requirements.txt
.\.venv\Scripts\python.exe pipeline.py serve --work-dir .pipeline/platform-demo
```

在浏览器打开工作台。首页展示 NEMA‑17 图版 03，左侧切换零件库、采集与转换、数据集和评测记录。前端的 Three.js 随仓库提供。首次启动会导入 11 题的冻结快照，包含十个解析样件及其三维与二维配对数据。[本机工作台](http://127.0.0.1:8765) · [冻结的公开题包](data/acceptance-2026-12-11/mechanical-v1-public.zip) · [本轮验收记录](docs/workbench-acceptance.md)

![审图工作台中同时选中的中心孔、DXF 尺寸与 STEP 圆柱面](docs/workbench-current.png)

- **采集与转换** 可选择 GitHub 仓库、目录与提交，分别填写抓取数、转换数、并行进程数，查看进度和逐批结果。抽取盲审图页后，解压下载的 ZIP，审图人用浏览器打开 `review.html` 填写，导出的 JSON 可在同页登记。
- **审图工作台** 支持旋转、缩放、剖切、点选面、切换图页和 STEP 参考投影。审图决定绑定图纸、页图和报告摘要，可记录问题的页和特征。新建修订可替换 DXF、重新渲染并回读。来源与许可页可登记逐件署名、依据和分发用途。
- **数据集** 支持按族、复杂度、许可、页数和输入媒介筛选，查看逐题附件顺序、重复组、实际划分和排除原因。不同快照可追溯到当时的图版。公开 ZIP 供读题者使用，协调器的标准件、探针和审核证据保存在工作目录。
- **评测记录** 可查看 r02 的 F3D、重开导出的 STEP 及原始评分报告。r03 预检回执记录了 `CadCallUnknown` 和零次模型调用。正式派题会读取插件报告的隔离能力。本机管理接口与周统计见 [API 文档](http://127.0.0.1:8765/docs)。

Q01 新修订依赖固定提交的上游审图规则。在首次生成此类修订前，可执行以下命令，或将 `CAD_DRAFTING_UPSTREAM` 指向已有的本地检出。

```powershell
git clone --bare https://git.hitices.com/interx1/cad-drafting-3d-2-2d.git .pipeline/review-upstream.git
```

## 从命令行采集

```powershell
.\.venv\Scripts\python.exe pipeline.py run --fetch-count 20 --convert-count 8 --workers 2
```

这条命令最多处理 20 个新来源文件，再从整个库存选最多 8 个待转换模型。默认源是 FreeCAD-library 的 `Mechanical Parts`，优先安装件。每次扫描固定到一个提交，后续运行跳过该提交下已经处理的路径。命令省略数量时默认抓取 10、转换 5。

| 需求 | 参数或命令 |
| --- | --- |
| 严格控制本次工作量 | `--fetch-count N --convert-count M` 分别限制两个阶段的尝试数。重复内容、跳过和退回都记入对应阶段的尝试数。 |
| 希望得到指定数量的结果 | 加 `--fill` 后按新增的唯一 STEP 和成功出图的套数计数。重复内容、退回件会向后补选，候选耗尽时报告 `remaining`。一次转换按一个模型计，多页仍算一套。 |
| 只抓取或只出图 | 使用 `fetch` 或 `convert`。在 `run` 中把相应数量设为 0 也可跳过该阶段。 |
| 选择来源 | `--repo OWNER/REPO --ref 分支、标签或提交 --prefix 仓库内目录`。目录前缀也可指定单个文件，`--prefix /` 扫描全库。 |
| 离线处理 | `--local-dir 目录` 递归发现本地文件。不同来源的相同字节共享一个模型和一套图纸。 |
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

通用图按第三角法排主视、俯视和右视，附等轴测图。模型空间和原生外形尺寸使用实物毫米，A4 打印布局自动选比例。程序回读已保存的 DXF，核对三个外形尺寸，再渲染 PDF 和 PNG。

对于沿主轴、具有完整圆柱面和两端整圆边界的内孔，附表给出面号、轴向、中心位置、直径和直壁起止位置。通用图标为 `needs_feature_review`，复杂孔槽、倒角、自由曲面及制造要求仍需审图。NEMA‑17 的固定 STEP 摘要会选用原有两页专用图版，包括剖面、原生尺寸和中文标题栏，重新出图时执行版面回读。[原有专用图版](cases/nema17-r03/README.md)

入图前校验单位、完整转入的根、有效 BRep、单一封闭实体与正体积。遇到多实体、孤立曲面、缺失或混合单位，记录 `rejected` 和原因。单件几何进程超时或运行出错记为 `failed`，同批其余模型可继续。

`orthographic-v2` 将一次单位换算后的实体写成规范 STEP，再重读核对实体数、包围盒和体积。轴对齐平面、外圆柱轴段及共享两条平侧壁的长圆槽有独立特征表。每个解析样件另存构造尺寸，可对照生成的坐标、孔深、直径及材料体积。[解析样件与独立名义值](data/calibration-v1/dataset.json)

## 库存、续跑与数据集

同一 `--work-dir` 共享一份 SQLite 库存。默认目录为 `.pipeline/`，其中 `models/` 保存原件，`drawings/<规则版本>/<SHA-256>/` 保存图纸，`catalog.json` 关联来源与产物，`runs/` 保存每次的数量、逐件结果及错误。已发布的图纸通过完整文件校验后可在中断恢复时复用。状态查询和数据导出可以与正在运行的批次并行。

GitHub 下载会核对 Git blob 摘要和字节数，并对临时网络错误重试。遇到长时间限流时保存进度，下次运行会重试该项。可通过环境变量 `GITHUB_TOKEN` 使用已授权的私有仓库或提高 API 配额。

```powershell
python pipeline.py verify
python pipeline.py export --out data/run-001
python pipeline.py verify --dataset data/run-001
```

导出到新目录，默认包含已转换的所有模型。可重复传入 `--sha` 选择模型。每个数据集成员绑定源 STEP、来源路径及提交、图纸清单和文件摘要。用干净检出的制图代码运行时还记录代码提交。已核实的逐件作者和许可随导出清单保存，自己的署名表可通过 `--credits` 传入。[署名表示例](data/attribution.json)

命令的标准输出为 JSON，进度写入标准错误。退出码 0 表示处理完成，候选耗尽和预期的几何退回见报告。1 表示批次中有运行错误、限流或摘要核验失败，2 表示参数或操作错误。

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

[设计文档与版本记录](docs/pipeline-design.md)
