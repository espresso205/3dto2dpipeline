# KP08 的 NX 7.5 实机复跑

[第二版验收件](../../cases/kp08-nx75-r2/README.md)使用本机 NX 7.5.0.32 x86。制图代码由指定的 gpt-6.2-sol 会话开发和试跑，复跑使用本地脚本，无需再次调用模型。专用装配流程绑定 KP08 源文件，其他单实体走附件自带的几何认证与出图。完整流程见[管线交接](../../docs/nx75-pipeline-handoff.md)。

## 环境与入口

在仓库根目录的 PowerShell 7 中运行。依赖 Windows 的 tar.exe、uv、64 位 Python 3.12、仓库已有的 .venv 及 OCCT、.NET Framework 3.5 和 4.x、已授权的 32 位 NX 7.5 及 STEP214UG、NXOpen、SignLibrary、chinesef。本机已准备好 .pipeline\nx75，可直接复用。

~~~powershell
$work = '.pipeline\nx75'
$out = '.pipeline\kp08-' + [guid]::NewGuid().ToString('N').Substring(0,8)
& "$work\active\Scripts\python.exe" case_tools\nx75_demo\deliver.py --work $work --out $out
~~~

在新工作区从原始附件开始时，先准备独立目录。附件默认取自当前用户的 Downloads，可用 --archive 指定路径。

~~~powershell
$work = '.pipeline\kp-' + [guid]::NewGuid().ToString('N').Substring(0,6)
& .\.venv\Scripts\python.exe case_tools\nx75_demo\prepare.py --work $work --split
if ($LASTEXITCODE) { throw 'NX setup failed' }
& "$work\active\Scripts\python.exe" case_tools\nx75_demo\deliver.py --work $work --out "$work\result"
~~~

prepare.py 核对本次 RAR 的 SHA-256 和包内三份 Markdown 的校验值。原清单所列的 ZIP 已在 RAR 内展开，不能用 ZIP 摘要验证展开后的目录。程序在私有副本中调整编译器和目标平台，并用 32 位宿主调用 Siemens 官方签名与验签入口。环境变量只在作业进程中设置。

原生清单及拒绝原因见工作目录下的 gb\jobs\kp1\preflight.json、instance-index.csv 与 split 子目录。原版零件预检返回 needs_input 时，程序仅在完整装配清单、无装载错误、所有零件均明确拒绝的情况下保留该结果并允许进入独立的 KP08 制图步骤。其余失败会停止作业。

## 复用范围

| 环节 | 本次验证 | 后续迁移要点 |
| --- | --- | --- |
| 输入和校验 | NX AP214 导入、组件加载、实例遍历、35 个拆件成对重开 | 保留 STEP 哈希、装配层次、尺寸单位与相对位置。 |
| 自动零件制图 | 附件回归中的 3 个代表件和 1 个独立样件真实出图 | 按几何认证结果选择模板，对未覆盖的曲面记录具体原因。 |
| 装配制图 | KP08 的视向、剖切、特征选取、表格和布局有专用规则 | 扩展前需抽象轴线、安装面、孔组和尺寸锚点，验证其他朝向与比例，避免在其他模型上沿用 KP08 坐标。 |
| 交付 | NX 原生件、纸面矢量、独立重开与 OCCT 复核 | 工作台需分别登记几何尺寸和纸面图元，单独处理旧版 DXF 尺寸对象检查。 |

上面的 deliver.py 仅复核原生出图。要同时启用 Quiddity、Draftwright、特征对照、审图与库存发布，请使用仓库根目录的 pipeline.py run --engine nx75。新工作区需要 --split，如使用自定义目录请将 CAD_NX75_HOME 指向该目录的绝对路径。
