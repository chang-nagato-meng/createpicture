# createpicture

一套本地的 **ComfyUI 二次元出图工具链**（Windows / NVIDIA，推荐 8G+ 显存；4G 可加 `--lowvram` 低显存尝试）。  
在 ComfyUI 便携版外面封了一层 PySide6 图形界面，把「项目 → 人物」批量抽卡、断点续跑、模型环境切换、自定义出图目录、统计计数器都做成了点几下就能用的东西；另外附带 21:9 / 2K / 图生图工作流、waifu2x 超分和 DWPose 人体姿态初筛。

> 个人自用/折腾向项目，不是商业产品。**仓库里不含模型、图片、ComfyUI 本体，也不含任何人的私有提示词。**

## 特性

- **GUI 批量抽卡**：项目 → 人物卡片（每条含 正/负提示词、数目），支持添加/删除/一键清空、项目/人物改名
- **人物拖动排序**：卡片左侧 `≡` 手柄按住拖动即可调整人物顺序（类似播放列表）；顺序会保存并同步断点键，生成中禁止拖动
- **停止 / 彻底停止**：`停止` 中断当前任务并清空 ComfyUI 队列、保留断点进度；`彻底停止` 额外清除当前项目的断点进度，下次按当前最新的提示词和 LoRA 从头跑（已生成图片保留）
- **断点续跑**：每完成一张记录进度，重开自动跳过已完成
- **环境切换**：一个下拉切两套 ComfyUI / checkpoint（示例里的 Animagine XL 4.0 与 WAI-illustrious v17）
- **LoRA 支持**：GUI 里为每个环境单独选择 LoRA 并设强度，生成时自动在 CheckpointLoader 后串 `LoraLoader`；支持多个叠加；每个 LoRA 可写备注（触发词/底模/版本）并上传预览缩略图（`LoRA备注.json` / `LoRA预览\` / `LoRA预览.json`），双击缩略图可看大图
- **后处理窗口**：右上角「超分」开关打开独立窗口——列文件夹图片（绿色勾选、双击打开原图）、DWPose AI 分类（通过/疑似/无法判断）+ 筛选、分类后自动把疑似/无法判断移到指定文件夹、waifu2x 批量超分（2×/4×/8×、可跳过已有、可把原图移到回收站）
- **自动启动 ComfyUI**：点开始时连不上会自动拉起对应端的启动脚本并等待就绪
- **自定义出图目录**：新图从 ComfyUI 输出目录移动到你选的目录，上传成功后还可移动「已同步」
- **统计计数器**：累计张数 / 今日张数 / 约多少张每小时（按实际生成耗时）
- **查图 / 图库（C1）**：每张新图生成后写同名 `.json` sidecar（Prompt、Negative、Seed、模型、LoRA、参数、项目/人物），并增量写入 `图库索引.sqlite`；点「查图 / 图库」或把图片拖到按钮上，可单图反查参数、匹配当前配置并跳到人物；图库支持按 Prompt、LoRA 组合、Seed、项目、人物、模型搜索；旧图从 PNG 内嵌 `prompt` 元数据回填；旧项目名按 `项目别名.json` 映射成主界面同款 `[01] …` 显示；索引可随时「刷新/重建索引」；旧图当前用 PNG 内嵌元数据，不强制补 sidecar
- **内置看图器**：图库/单图里点「打开图片」进入程序内看图窗口，按当前搜索结果顺序 `← 上一张` / `下一张 →` / `关闭`，键盘方向键和 Esc 也可用；窗口可缩放/最大化，支持 `适应窗口`、`1:1`、`放大 +`、`缩小 -`、Ctrl+滚轮缩放和滚动查看原始分辨率；另有「用系统看图器打开」
- **优先超分版**：搜索/打开时默认优先显示超分图；有可用超分版的低分辨率原图会从搜索结果中折叠隐藏，拖动原图进查看器也会自动换成超分版；没有超分版时回退显示原图。原图仍保留在磁盘和索引里，可随时重建/查询
- **超分图元数据继承**：waifu2x 超分成功后会复制原图元数据到新图 sidecar，记录 `derived_from` 与超分参数（×2/×4/×8、denoise），并写入图库；图库/反查仍能识别来自哪张原图、哪个 Prompt/Seed/LoRA
- **按项目记住 LoRA**：LoRA 选择按「环境 + 项目」分别保存；切项目/切环境时自动加载各自上次的 LoRA 组合（当前项目原有的选择保留；其他项目首次切过去为空，各自选择一次即可）
- **项目角色栏（点队列项目行展开）**：队列里的项目行点一下，主窗口最右侧展开「项目角色」栏：每个角色可勾选 `跑/不跑`、直接改张数，`全跑/全不跑`；修改立即保存并写回项目本身，队列行的人数/张数实时同步；主界面角色卡片也加了 `跑` 勾选，两边保持一致；主生成和队列都会跳过不跑的角色；右侧栏可用「收起」关闭
- **单窗口 + 项目队列**：主窗口顶部三个标签页——`生成 / 队列`、`查图 / 图库`、`超分 / 分类`；查图和超分不再是独立窗口。生成页右侧是项目队列：勾选多个项目并拖动排序，`开始队列` 后按顺序自动切换项目、自动加载该项目在当前环境的 LoRA、连续跑完；支持 `停止队列`；空项目自动跳过；当前环境沿用主界面选择；`停止`/`彻底停止` 也会停队列；队列宽度可用中间分隔条左右拖动调整。复选框选中为绿底、未选中白底；拖拽排序不会删除项目（拖到列表外也不会丢）。点项目行可在右侧展开「项目角色」栏
- **出图文件名**：`项目序号_人物名_序号.png`（例：`02_长门_001.png`）；项目序号为当前项目列表顺序（从 1 开始），同一项目下每个具体人物各自递增；旧图不改名
- **21:9 预设**：1568×672；`03-2K放大.json` 一次出 2K（实测约 96 秒）
- **waifu2x 批量超分**：拖放即可
- **DWPose 人体初筛**：133 关键点自动筛疑似多手多脚/缺肢/多人/重叠的图，输出 CSV + 疑似文件夹

## 目录

```
createpicture\
├─ gui.py                 PySide6 图形界面（需打包或直接 python 运行）
├─ auto_gen.py            配置 / ComfyUI HTTP API / 断点状态
├─ upload_icloud.py       iCloud 网页上传（Playwright，默认停用）
├─ postprocess.py         超分 / AI 分类 后处理窗口
├─ image_meta.py          图片元数据解析 / sidecar 读写（PNG prompt 元数据）
├─ image_library.py       SQLite 图库索引、去重、检索、回填
├─ library_ui.py          查图 / 图库窗口与拖拽按钮
├─ 配置.example.json       配置模板（复制为 配置.json 后改）
├─ 项目文档.md             完整项目文档（人 + Agent 交接版）
├─ 使用说明.txt
├─ 工作流\                 01-文生图 / 02-图生图 / 03-2K放大
├─ 人体初筛\               pose_screen.py + 说明 + bat
├─ 双击-批量生图.bat / 双击-批量抽卡.bat
└─ .gitignore
```

运行时会生成（**未入库**）：`ComfyUI\`（便携版+模型）、`waifu2x\`、`出图\`、`待上传\`、`配置.json`、`批量进度.json`、`生图统计.json`、`图库索引.sqlite`、每张新图旁边的同名 `.json` sidecar、`.chrome_icloud\`、`*.exe`。

## 快速开始

1. 下载 [ComfyUI Windows 便携版](https://github.com/comfyanonymous/ComfyUI/releases)（NVIDIA 版），解压到本目录的 `ComfyUI\`；
2. 把模型放到 `ComfyUI\ComfyUI\models\checkpoints\`（示例用 Animagine XL 4.0 或 WAI-illustrious v17，SDXL 架构均可）；
3. `复制 配置.example.json 配置.json`，按自己的路径改 `profiles` 里的 `comfy_output` / `start_bat`；
4. 装 GUI 依赖到便携版 Python：`pip install PySide6`（初筛另需 `rtmlib onnxruntime opencv-python-headless`；上传另需 `playwright`）；
5. 运行 `python gui.py`（或按 `项目文档.md` §7 用 PyInstaller 打包成单文件 exe）。

### 硬件要求 / 低显存参考

- **推荐**：NVIDIA 8GB 显存（本项目在 RTX 4060 Laptop 8G 上，SDXL 1568×672 / 28 步约 22–26 秒一张）。
- **4GB 显存（例如 GTX 1650 Ti）可以尝试**，但要降低预期：
  - 在 `ComfyUI\run_nvidia_gpu.bat` 的 `main.py` 后加 `--lowvram` 再启动（建议系统内存 ≥16GB，ComfyUI 会把部分层放到内存）；
  - 建议分辨率 1024×576 或 768×768，步数 20–24；先关掉浏览器/游戏等占显存的程序；
  - 速度会明显变慢（每张可能几十秒到几分钟），**不要直接跑默认 1568×672 的 21:9，也不要跑 `03-2K放大.json`**；
  - 想更轻松可以先换 SD1.5 模型 + 对应工作流（本仓库自带的 01/02/03 工作流按 SDXL 写）。
- **磁盘**：ComfyUI + 一个 SDXL 模型约 7–8GB；模型不随仓库提供，需要自己下载。
- **GPU 同时使用**：生图和游戏同时跑会抢 8G 显存/CPU/散热，容易掉帧或驱动重置；建议打完游戏再跑图。

### 用后处理窗口（超分 / AI 分类）

主界面右上角「超分」开关打开后：选文件夹 → 自动列出图片（默认全选）→ 可点「AI 分类本文件夹」按 `通过 / 疑似 / 无法判断` 标记并筛选 → 勾选要处理的图 → 设超分次数（每次 2×）、降噪、输出目录 → 开始超分。
- AI 分类复用 `人体初筛\pose_screen.py` 与 `人体初筛\结果\已检查.json` 缓存（默认优先 E 盘结果目录）；仅标记/筛选，不改原图。
- 超分使用 `waifu2x\waifu2x-ncnn-vulkan.exe`；输出默认在 `<源文件夹>\超分`，文件名 `原名_2x.png` 等。
- “删除原图”默认关闭，开启后也只会移到 Windows 回收站。

### 用 LoRA

把 LoRA 放到 `ComfyUI\ComfyUI\models\loras\`，在 GUI 的「LoRA → 选择...」里勾选并设强度；触发词要自己写进人物提示词。LoRA 按「环境 + 项目」分别记住（`配置.json` 的 `profiles[i].project_loras`，当前项仍在 `profiles[i].loras`）。切项目/切环境会自动恢复该项目上次的 LoRA 组合。ComfyUI 官方节点 `LoraLoader` 会被自动串在模型与 CLIP 之间。

### 查图 / 图库

- 主界面第二行右侧的 **`查图 / 图库`** 按钮：点击打开图库；把图片拖到按钮上直接单图反查。
- 单图反查：优先读同名 `.json` sidecar；没有则读 PNG 内嵌 `prompt` 元数据；显示 Prompt、Negative、Seed、模型、LoRA、参数、项目/人物，并尝试匹配当前配置，可 `跳到匹配人物`、`复制 Prompt/Seed`、`打开图片`（程序内置看图器）。
- 图库搜索：Prompt 包含/完全一致、LoRA（可多个、可只写一部分、精确组合）、Seed、项目、人物、模型；项目筛选显示主界面同款 `[序号] 项目名`；SQLite 索引默认在 `图库索引.sqlite`。
- 内置看图器：按当前搜索结果顺序上一张/下一张，关闭即退出当前看图；不会去控制 Windows 自带看图软件窗口。窗口可自由缩放/最大化，默认适应窗口；要看清原始分辨率点 `1:1` 或 `放大 +`，放大后可拖动滚动条，支持 Ctrl+滚轮。
- 超分输出（`<源文件夹>\超分\原名_2x.png` 等）会带原图 Prompt/Seed/模型/LoRA 的 sidecar，并记录 `derived_from` 与超分参数；重新打开图库或在超分后刷新/重建索引即可搜到。
- `刷新/重建索引`：扫描当前配置相关的出图目录、E 盘出图、ComfyUI output 和待上传目录，按内容 hash 去重后重建；索引是派生缓存，可随时重建。
- 旧图无需提前补 sidecar：直接解析 PNG 内嵌 `prompt` 元数据入库/反查；新图会在生成后写 sidecar 并增量入库。

## 模型与许可

- [ComfyUI](https://github.com/comfyanonymous/ComfyUI)（GPL-3.0）
- [Animagine XL 4.0](https://huggingface.co/cagliostrolab/animagine-xl-4.0)
- [WAI-illustrious v17](https://huggingface.co/LyliaEngine/waiIllustriousSDXL_v170)
- [waifu2x-ncnn-vulkan](https://github.com/nihui/waifu2x-ncnn-vulkan)
- [rtmlib](https://github.com/Tau-J/rtmlib) / DWPose / RTMW（人体初筛）
- [PySide6](https://www.qt.io/qt-for-python)

各模型与组件许可以各自仓库为准；本项目代码未附带 LICENSE 声明。

## 免责声明

- 生成图像的内容合规性、版权与使用后果由使用者自行负责。
- 请在自己的网络环境/local 法律允许范围内使用；生成的内容仅限个人本地使用，不要公开传播。
- 本项目与 ComfyUI、各模型作者无隶属关系。
