# createpicture

一套本地的 **ComfyUI 二次元出图工作台**（Windows / NVIDIA，推荐 8GB+ 显存）：
在 ComfyUI 便携版外面封了一层 PySide6 图形界面，把“项目 → 角色 → 批量抽卡 → 断点续跑 → 队列 → 超分 → 图库 / 反查 → 看图”串成一套顺手的本地工作流。

> 个人自用 / 折腾向项目，不是商业产品。仓库**不含模型、图片、ComfyUI 本体，也不含任何人的私有提示词**；预览截图已打码，示例配置使用 SFW 提示词。
>
> 工具本身不限制生成内容，请自行遵守所在地法律、模型许可和发布平台规则；请勿用其生成或传播违法、侵权或涉及未成年人的内容。

**快速链接：** [预览图](#预览) · [项目文档](项目文档.md) · [使用说明](使用说明.txt) · [更新记录](CHANGELOG.md) · [问题反馈](https://github.com/chang-nagato-meng/createpicture/issues) · [GitHub 仓库](https://github.com/chang-nagato-meng/createpicture)

![主界面：生成 / 队列 / 角色栏（敏感内容已打码）](preview/01-main-masked.png)

<p align="center"><sub>演示截图：NSFW 提示词、项目名和本地路径已打码；实际界面不显示这些遮挡。</sub></p>

## 预览

| 生成 / 队列 / 角色栏 | 查图 / 图库 | 超分 / 分类 |
|---|---|---|
| ![生成与队列](preview/01-main-masked.png) | ![图库搜索](preview/02-library-masked.png) | ![超分](preview/03-upscale-masked.png) |

更多预览图在 [`preview/`](preview/)，均为打码演示版；真实截图请使用 SFW 内容自行替换。

## 这个工具适合谁

- 已经装好 **ComfyUI** 和一个可用的 SDXL 检查点，能出单张图，但每次跑多个角色 / 多个项目都要手动切提示词、改数量、盯进度；
- 想用“项目 → 角色”的方式管理图，不希望每个角色都维护一份 ComfyUI 工作流；
- 需要断点续跑、失败重试、按项目记住 LoRA、批量超分、出图后能反查 Prompt / Seed / LoRA；
- 能接受本地部署和少量配置（需要自己准备 ComfyUI、模型和 LoRA）。

**不适合：** 完全没装过 ComfyUI 的纯新手（仓库不提供一键安装/模型下载）；想直接支持 Anima 等 UNet/CLIP/VAE 分离加载工作流的用户（当前只支持 `CheckpointLoaderSimple` 风格的 SDXL 检查点，见“已知限制”）。

## 功能

### 生成

- **项目 → 角色卡片**：每个角色维护 正/负提示词、张数、`跑/不跑` 开关；支持添加/删除、改名、拖动排序、一键清空。
- **双人项目（Phase 1，支持多组人物）**：`＋双人` 新建；一个项目可放多组“双人人物”（`＋人物` 新建、`删除人物`、`跑/不跑`、下拉切换）；每组独立保存场景/负面/左+右 prompt/张数/布局/构图/左区占比/场景权重，共享项目 LoRA。默认布局“合并提示词”（场景+左+右合成全局 prompt）；“构图：自动/左右并排/上下叠放”（合并模式追加提示词；分区实验切换左右/上下轴；上下叠放不保证，建议偏竖画布+明确姿势）。原生“左右分区”是实验项，实测易裁成特写，默认不推荐。双人项目 `kind:"multi"`，可加入队列混跑；队列行显示 `双人N组/M张`；角色栏自动隐藏；no 每角色独立 LoRA/三人以上（Phase 2）。输出名 `项目序号_左名×右名_序号.png`；sidecar 记录组信息/左右 prompt/participants；重启后项目字段和角色 `enabled` 会保留（已修复此前降级/丢启用状态问题）。
- **防覆盖/备份**：新版启动时加**单实例锁**（已有新版窗口时第二开会被拒绝）；每次保存配置前/启动时自动备份当前 `配置.json` 到 `配置备份/`（保留最近 60 份，已 gitignore），误覆盖时可将某份备份复制回 `配置.json`。**旧版 exe 不认锁**，仍可能覆盖配置；请只开新版并关闭所有旧窗口。
- **项目删除**：项目下拉框/项目队列条目**右键 → 删除项目**；`－项目` 同入口；均两步确认（默认 No）；只删项目配置/队列项/LoRA 记忆，不删已生成图片；运行/队列中禁止删除。
- **队列行编辑**：点项目队列行，右侧出现编辑面板；单人项目是“项目角色”（每个角色 `跑/不跑` + 张数），双人项目是“项目人物（双人）”（每个人物组 `跑/不跑` + 张数）；都支持全跑/全不跑、摘要和即时保存同步队列。
- **可选手部/肢体 LoRA**：E 盘 loras 已放 `Better-Hands-IL`（触发 `hand`，0.55–0.7，SFW 实测可用）、`fingers_adjuster_illustrious2.0stable_v1.0`（Fingers adjusters 2.0；WAI v17 基座是 Illustrious 0.1，兼容性需实测）与 `highresbodyfix_v1`（Better Anatomy at High resolutions，Noob 系高分辨率人体修正，48 张训练；可能影响画风）。在 LoRA 选择里手动勾，程序不会自动挂；**一次只加一个**；手部/肢体 LoRA 只辅助，不保证；肢体优先调分辨率/CFG。
- **出图目录**：一行里可直接“打开文件夹”（不存在会自动创建）、“选择...”改目录、“恢复默认”回 profile 默认；只读路径框显示最终落盘位置。
- **项目队列**：右侧队列勾选要连跑的项目，按住条目上下拖动排序；`开始队列` 后自动切项目、加载该项目在当前环境记住的 LoRA，逐个跑完。空的/全禁用的项目自动跳过。**队列运行中仍可切换项目查看/编辑其他项目**（提示词、张数、角色开关、LoRA）；队列列表顺序、增删项目和开始队列会锁定，避免跑一半改乱队列。双人项目也可勾选进队列、与单项目混跑（队列行显示 `双人/N张`；双人项目无角色栏，用编辑器）。队列底部有**全队列进度条**：累计已完成项目 + 当前项目 + 后续项目张数，显示全队列 done/total 和当前是第几个项目；完成/停止会保留结果。
- **项目角色栏**：点队列里的项目行，右侧展开该项目的角色列表；直接勾选谁跑谁不跑、改张数，`全跑/全不跑`；改动立即写回项目并同步队列计数。主界面卡片和角色栏双向同步；队列运行中切换项目下拉时角色栏会跟随。
- **断点续跑**：每完成一张记录进度，重开自动跳过已完成；`断点续跑` 可开关。
- **停止 / 彻底停止**：`停止` 中断当前任务并清空 ComfyUI 队列、保留断点；`彻底停止` 额外清除当前项目在当前环境的断点。两者都会让项目队列停下。
- **模型环境切换**：一个下拉切换多套 ComfyUI / 检查点 / 服务器 / 启动脚本；支持自动拉起 ComfyUI（配置了 `start_bat` 时）。
- **LoRA**：按「环境 + 项目」分别记住选择；支持多个叠加、强度、备注、预览缩略图；生成时自动串到 CheckpointLoader 后面。LoRA 目录按该 profile 的 `start_bat` / `comfy_output` 推导到对应 ComfyUI 的 `ComfyUI\models\loras`（C/E 两套便携版各自独立）。
- **自定义出图目录**：新图从 ComfyUI 输出目录移动到你指定的目录；文件名规则为 `项目序号_角色名_序号.png`。
- **统计**：累计张数 / 今日张数 / 平均耗时 / 约每小时张数。

### 查图 / 图库

- 每张新图生成时同时写同名 `.json` sidecar（Prompt、Negative、Seed、模型、LoRA、参数、项目/角色、启用状态来源）。
- `图库索引.sqlite` 是**可丢弃的派生缓存**：可随时刷新/重建；旧图从 PNG 内嵌的 `prompt` 元数据回填。
- **两个索引按钮**：`增量刷新`（日常用：未变文件直接复用，不读盘、不重新哈希，只处理新增/修改/删除、sidecar 变化、项目/角色/别名变化）与 `全量重建`（首次建库、索引损坏、去重修复；会重新哈希全部图片，较慢）。打开图库/搜索时也会自动清掉已删图片的失效行。
- 支持按 Prompt 关键词、LoRA 组合、Seed、项目、角色、模型搜索；**不填条件时列出全部可见图片**，按条件可缩小范围；结果按文件时间排序（最新在前 / 最早在前 / 文件名 A→Z）；表格含“序号”（1..N）与“时间”列。注意：有可用超分版的原图会按“优先超分”规则折叠，所以“可见张数”可能小于索引总数，结果上方会注明。
- **筛选选项自动跟随配置**：搜索里的“项目 / 人物 / 模型”下拉会合并当前 `配置.json` 与图库索引；新建的项目、角色即使还没出过图也会出现（切换回图库页或点“查图/图库”时刷新）。
- 结果表选中一行后“查看详情 / 跳到人物 / 打开图片”才会启用；单图反查、匹配当前项目、跳到对应角色、复制 Prompt / Seed。
- **优先超分版**：有可用超分图时，搜索/查看器默认优先显示超分图，原图折叠隐藏；没有超分图时回退原图。
- **旧项目名别名**：本地 `项目别名.json` 把历史项目名映射到当前项目名（该文件不入库）。
- **内置看图器**：按结果顺序上一张/下一张，窗口可缩放/最大化，支持 适应窗口 / 1:1 / 放大 / 缩小 / Ctrl+滚轮 / 滚动；方向键 `←` `→` 翻页、`Esc` 关闭（按钮或滚动区有焦点也生效）；`Delete` 键或“删除”按钮**直接**把当前图片+同名 JSON 移到回收站（不弹确认、忽略按键连发，只删当前一张，不删关联原图/超分图；误删可从回收站恢复）；另有“用系统看图器打开”。

### 超分 / 分类

- **waifu2x 批量超分**：2×/4×/8×、降噪、跳过已有输出、可选将原图移到回收站；输出默认在 `<源文件夹>/超分/原名_2x.png`。
- **超分图元数据继承**：超分成功会复制原图元数据到新图 sidecar，记录 `derived_from`、`derived_from_name` 和 `upscale` 参数（工具/倍数/降噪），并增量写入图库。
- **AI 分类**：复用 `人体初筛/pose_screen.py`（DWPose 133 关键点），按 `通过/疑似/无法判断/未分类` 标记、筛选；仅标记/筛选，不改原图。
- 所有功能都在**同一个主窗口**的三个标签页里：`生成 / 队列`、`查图 / 图库`、`超分 / 分类`。

### 人体初筛

- 独立的小工具：DWPose 检测疑似多手多脚/缺肢/多人/重叠的图，输出 CSV + 疑似文件夹；见 [`人体初筛/使用说明.txt`](人体初筛/使用说明.txt)。

### 交互细节

- 项目队列复选框：**绿=参与队列，白=不参与**；角色栏复选框：**绿=跑，白=不跑**。两层勾选含义不同，界面文案会注明。
- 列表拖拽采用鼠标事件驱动重排，不依赖 Qt 原生拖放：拖到列表外不会删除项目。
- 日志与队列之间有可拖动分隔条；角色栏可“收起”。

## 快速开始

### 1. 准备

1. 下载 [ComfyUI Windows 便携版](https://github.com/comfyanonymous/ComfyUI/releases)（NVIDIA 版），解压到本目录的 `ComfyUI/`；
2. 准备一个 SDXL 检查点，放到 `ComfyUI/ComfyUI/models/checkpoints/`（示例用 Animagine XL 4.0 或 WAI-illustrious v17；模型不随仓库提供）；
3. 把 `配置.example.json` 复制为 `配置.json`，按本机路径改 `profiles` 里的 `comfy_output` / `output_dir` / `start_bat` / `checkpoint`；
4. 在 ComfyUI 的便携 Python 里安装 GUI 依赖：`ComfyUI\python_embeded\python.exe -m pip install PySide6`；AI 分类另需 `rtmlib onnxruntime opencv-python-headless`；超分需要 `waifu2x/waifu2x-ncnn-vulkan.exe`（见[相关链接](#相关链接与致谢)）；
5. 运行 `python gui.py`（或双击打包好的 exe / `双击-批量生图.bat` 使用命令行版）。

### 2. 第一次跑

1. 顶部选项目 / 环境，填好角色卡片的提示词和张数；
2. 右上角 `超分` 切到“超分 / 分类”页可先进行超分/分类，`查图 / 图库` 切到图库页；
3. 需要连续跑多个项目：在右侧队列里勾选项目、拖好顺序，点 `开始队列`；
4. 想只跑某个项目的部分角色：点队列里的项目行，在右侧角色栏勾选/改张数。

### 3. 构建单文件 exe（可选）

```powershell
python -m PyInstaller --noconfirm --clean --onefile --noconsole --name "批量生图" `
  --exclude-module playwright --exclude-module greenlet gui.py
```

> 打包后的 exe 需要放在仓库目录（或把 ComfyUI / 配置一起放过去）；仓库不提交 exe 和模型。

## 目录结构

```
createpicture/
├─ gui.py                  PySide6 主界面（生成 / 队列 / 图库 / 超分 三页）
├─ auto_gen.py             配置读取 / ComfyUI HTTP API / 断点状态 / 命令行版
├─ postprocess.py          超分 / AI 分类（嵌入主窗口）
├─ image_meta.py           PNG prompt 解析 / sidecar 读写
├─ image_library.py        SQLite 图库索引、检索、去重、旧项目别名
├─ library_ui.py           查图 / 图库 + 内置看图器
├─ 配置.example.json       配置模板（复制为 配置.json；示例为 SFW）
├─ 项目文档.md             公开版项目文档 / 架构说明
├─ 使用说明.txt            面向使用者的分步说明
├─ CHANGELOG.md            更新记录
├─ preview/                打码预览图
├─ 工作流/                 手动用的 01-文生图 / 02-图生图 / 03-2K放大
├─ 人体初筛/               pose_screen.py + 使用说明 + bat
├─ 双击-批量生图.bat       命令行版启动脚本（auto_gen.py）
└─ .gitignore
```

运行时会生成（**不入库**）：`ComfyUI/`（便携版+模型）、`waifu2x/`、`出图/`、`待上传/`、`配置.json`、`批量进度.json`、`生图统计.json`、`图库索引.sqlite`、每张新图旁边的 `.json` sidecar、`项目别名.json`、`LoRA备注.json`、`LoRA预览/`、`*.exe`。

## 数据与元数据

- **sidecar**：新图旁边的同名 `.json`，可在缺 PNG 元数据时恢复 Prompt/Seed/LoRA 等信息；超分图的 sidecar 额外带 `derived_from` 与 `upscale`。
- **图库索引**：`图库索引.sqlite`，派生缓存，可删除重建；路径/项目/角色来自配置、sidecar 和文件名。
- **删除图片 / JSON 的规则**：索引只扫描图片文件，**单独的 JSON 永远不会被当成一张图索引**。图片被删除或移走后，打开图库/执行搜索会自动清掉失效索引行，“增量刷新/全量重建”也会；对应 sidecar JSON 会留在磁盘但不会出现在搜索结果里。图库页有 `清理孤立JSON`，会先确认再把“图片已不存在”的 sidecar 移到回收站（只移 JSON，不动图片；不自动删，方便误删图片后从回收站恢复再重建）。超分勾选“删除原图”时，会把原图 sidecar 一起移到回收站。只删 JSON 保留图片时，图库/重建可从 PNG `prompt` 回填；但**超分图的 JSON 很关键**（waifu2x 输出本身没有 prompt/派生信息），不要手动删。
- **断点**：`批量进度.json` 的 `done` 记录以 `环境|项目|角色序号|第k张` 为键；支持人物排序后的进度重映射。
- **统计**：`生图统计.json` 保存累计/今日与生成记录。
- **项目别名**：`项目别名.json` 是本地隐私文件（不入库），用于把历史项目名映射到当前项目名；新项目改名后可在 `项目别名.json` 追加映射并重建索引。

## 已知限制

- **只支持 Windows + NVIDIA**；显存建议 8GB+。4GB 卡可尝试 `--lowvram` 和更低分辨率，但速度/稳定性不保证。
- **需要先装好 ComfyUI 和模型**；仓库不包含模型、ComfyUI 本体、LoRA 和工作流所需的第三方节点。
- **模型结构限制**：生成图由 `CheckpointLoaderSimple` + `LoraLoader` + `KSampler` 构建，只支持单检查点 SDXL 风格；**Anima 等 UNet/CLIP/VAE 分离加载的工作流尚未支持**。需要 Anima 的话要加“通用工作流 JSON 导入”或单独适配。
- **双人项目限制（Phase 1）**：默认“合并提示词”本质仍是单条全局 prompt，能把两个角色都写清楚、减少漏写/单角色偏置；但 SDXL 的角色特征互串不能根治。`左右分区（实验）` 用原生 `ConditioningSetAreaPercentage`，SFW 实测容易裁成特写，默认不推荐；每角色独立 LoRA、三人以上、强互动/复杂姿势仍需 Phase 2（区域采样器/attention couple/工作流导入）或人工挑图。
- **没有一键安装器**；首次配置需要手动改 `配置.json`。
- **不包含 iCloud 自动上传**（旧版功能已移除，图片请手动上传）。
- 图库/队列/角色栏为单机单用户设计；没有多用户、权限与云同步。
- 预览图为打码演示图；真实截图请使用 SFW 内容，不要把你自己的私有提示词、项目名或账号路径发到公开仓库。

## 相关链接与致谢

- [ComfyUI](https://github.com/comfyanonymous/ComfyUI) · [ComfyUI Releases](https://github.com/comfyanonymous/ComfyUI/releases)
- [waifu2x-ncnn-vulkan](https://github.com/nihui/waifu2x-ncnn-vulkan)（超分）
- [rtmlib](https://github.com/Tau-J/rtmlib)（DWPose / RTMPose，AI 分类与人体初筛）
- [PySide6](https://pypi.org/project/PySide6/)（Qt for Python）
- [Animagine XL 4.0](https://huggingface.co/cagliostrolab/animagine-xl-4.0)（示例检查点；模型许可以模型页为准）
- [GitHub 仓库](https://github.com/chang-nagato-meng/createpicture) · [Issues](https://github.com/chang-nagato-meng/createpicture/issues) · [预览图](preview/) · [项目文档](项目文档.md) · [使用说明](使用说明.txt)

## 隐私与内容

- 仓库不包含任何人的 `配置.json`、提示词、生成图片、图库、统计、`项目别名.json`、LoRA 备注/预览或测试截图原图。
- `preview/` 里的截图已对 NSFW 提示词、项目名、LoRA 名称和本地路径做遮挡处理；不要用未打码截图替换。
- 如果你基于本项目生成和分享内容，请自行确认模型许可、平台规则和年龄限制；不要生成或传播违法、侵权或涉及未成年人的内容。

## License

仓库当前未附带开源许可证。如需复用/分发，请先联系仓库作者确认授权；如果希望开放使用，建议补充 MIT / Apache-2.0 等许可证（尚未添加）。
