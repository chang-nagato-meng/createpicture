# 更新记录

## 局部重绘：窗口可缩放/全屏、默认源图修正、手部试验（2026-12-26 18:30）

- 用户反馈：① 局部重绘窗口固定小、不能全屏/放大；② 默认源图抓到了 `_预览_2000.jpg`（2000px 预览），导致提示词/LoRA 为空；③ 002 的手仍不自然。
- 窗口：`LocalRedrawDialog` 可拖拽缩放、最大化/最小化（`Qt.WindowMinimizeButtonHint|WindowMaximizeButtonHint`）、`setSizeGripEnabled`；新增 `全屏/还原` 按钮；双击图片切换全屏；`ImageBoxSelector` 取消 `setFixedHeight`，随窗口 Expanding 缩放；默认 1320×900，最小 900×650；`步数` 1–30（默认 8，可试 10–12）。
- 源图：`_img2img_defaults` 选最新图时跳过 `预览 / preview / _thumb`；`LocalRedrawDialog` 选到预览图时红字警告；默认源图恢复为全分辨率 PNG（当前 001；用户保留版）。
- 手部试验（原图 54_长门META_001，框 (1740,950) 200×210）：
  - 001（官方 8步，框 420×360/0.65）→ 手有指但纸包被改；002（官方 8步，框 250×240/0.60）→ 握姿一般；003/004（1280/0.55/8步，两 seed）→ 四指拳；**005（Cat Tower 12步/1024/0.55）→ 握姿较自然**，但仍非稳定五指；框外均 0 像素变化。**用户最终选择 001 为最好**，002–005 已按用户意思删除（含残留 sidecar/preview）。
  - 结论：Krea2 手部仍是弱项；纯局部重绘能改善但无法保证五指。E 盘有 `Better-Hands-IL` / `fingers_adjuster_illustrious2.0stable_v1.0`，但 E:8189 当前未启动；下一步可扩展局部重绘支持 SDXL/Illustrious + 手部 LoRA。
- 重建 exe：SHA256 `D7F9E21E4BAAA328D2F62785963B0D65125AD52C083619C1D64074E1111AF880`（根目录与 `dist` 一致；旧 exe 备份 `配置备份\替换APP前_20261226_1830`）；`--smoke` 退出 0。
- 产物：只保留 `55_局部重绘_54_长门META_001_001.png` + sidecar + 2000 预览；002–005 已由用户删除，残留 JSON/preview 已清。

## 新增：框选局部重绘（2026-12-26 傍晚）

- 需求：图生图只能整张重绘；出图后想“框住手部/局部就能重绘”，其他像素保持原样。
- 新增主工具栏 **`局部重绘`** 按钮（`make_local_redraw_icon` 图标）→ `LocalRedrawDialog`：选原图 / 拖入，`ImageBoxSelector` 在预览上拖动矩形（显示坐标、暗化框外、四角手柄、清除选区）；提示词只写框内内容；denoise 默认 **0.60**（0.55–0.75）；框内长边可选 768/1024/1280/1536；张数/种子可选。
- 流程（`LocalRedrawWorker`）：框内裁剪 → 放大到指定长边（8 的倍数）→ 上传 ComfyUI → Krea 2 `build_graph(..., init_image=...)` img2img → 结果缩小回框尺寸 → 框内羽化 mask（约 8% 边距、GaussianBlur）贴回原图；**框外像素不参与重绘/不修改**；另存为新图，不覆盖原图。
- 来源继承：`LocalRedrawDialog` 读取原图同名 `.json`（sidecar），自动带出 prompt/negative/LoRA/profile；避免用当前项目（可能是别的项目）的提示词/LoRA 去修旧图。用户可改提示词（有“清空提示词”按钮）。
- 输出与元数据：`NN_局部重绘_原图名_序号.png`；sidecar `source:"local_redraw"` + `local_redraw{source_image, source_name, box, working, denoise, profile, prompt/negative, loras, prompt_id}`；`params.width/height` 记原图尺寸；写图库/统计；不新建项目、不进项目队列、不写 `批量进度.json`、不碰断点；`_run_mode="local_redraw"` 按图生图方式处理彻底停止。
- 按钮状态：开始/队列/双采样/图生图/局部重绘/停止/`on_generated` 与 `_finish_queue` 同步禁用/恢复。
- 验证：合成图 960×540、框 (330,160) 240×220、无 LoRA、denoise 0.6 → 41.2s 出图，框外 **0 像素变化**、框内 mean diff 18；真实 `54_长门META_001.png` 3840×2160、3 LoRA，框 (1700,860) 420×360 / denoise 0.65 → 71.8s 出 `55_局部重绘_54_长门META_001_001.png`；再框 (1720,940) 250×240 / denoise 0.60 → 75.2s 出 `_002.png`；两版框外均 **0 像素变化**，sidecar `source=local_redraw`、`box/working` 正确、3 LoRA 继承。
- 限制：矩形框（无画笔/多边形）；框内是整块重绘，不是像素级修补——框大或 denoise 高会把纸包/衣袖/丝带一起改；提示词需描述框内内容，照抄整张场景提示词容易在框里重画整个人；仅 Krea 2 环境；不能撤销（结果另存，原图保留）；`local_redraw` 不参与 resume/队列/图库派生关系（图库按普通新图索引）。
- 构建部署：PyInstaller 重新打包 `批量生图.spec`，新 exe SHA256 `EFA27F4E10E6FA8110F80B661E1697D5EA694B5FA0FF7936241948DDF03B6734`（根目录与 `dist` 一致；旧 exe 已备份到 `配置备份\替换APP前_20261226_1819`）；`--smoke` 退出 0。

## 新增：Agent 操控教程 + `agent_run.py` 桥接脚本（2026-12-26 上午）

- 新增 [`AGENT操控教程.md`](AGENT操控教程.md)：给 AI Agent 的无人值守操作手册，覆盖配置模型、项目 0/1 起始编号、LoRA 的 `profile_loras` 真实生效路径、`--dry-run`、结果 JSON、退出码、批量循环、验收与已知坑。
- 新增 `agent/agent_run.py`：离屏调用 app 自己的 `MainWindow.start_run()`；自动备份配置、按项目/新建临时项目跑图、替换 `QMessageBox` 避免离屏阻塞、等待并扫描新 PNG、读 sidecar、回查 ComfyUI `/history` 的执行图 LoRA；返回机器可读 JSON（`actual_loras` / `sidecar_loras` / `lora_match` / `warnings` / `exit_code`）。
- 背景：`50_八千代×彩叶_004` 的 sidecar 记录 4 个 LoRA，但 `/history/90ac…` 执行图里 `KSampler` 直接接 `UNETLoader`、没有任何 LoRA 节点；`profiles[3].project_loras["八千代×彩叶·雨夜水族馆"]` 为空。教程把“只看 sidecar 会被骗、必须核对执行图”列为铁律，脚本会把不一致写进 `warnings` / `lora_match`。
- 验证：`--dry-run --project 53` 通过（12 节点、3 LoRA、`lora_match=true`）；真实自检 1024×1024 / 4 步 / krea3 / 1 张，49.8s 出图，`actual_loras` 与请求一致；测试项目与测试图已清理。另记录了 5K 三连耗时 27:45 / 16:10 / 26:05 与重启 ComfyUI 的差异。

## 观测与排障：5K + 4 LoRA 功耗曲线、3 合 1 角色 LoRA 多人问题（2026-12-25 深夜）

- 5K 4 LoRA（`COSMIC_PRINCES_KAGUYA...` 角色 0.90 + 极光 0.50 + 写实 0.35 + Z3Z4 0.25）实测：采样 **27:32**、VAE 约 3 分、总 **30:59**；`50_八千代×彩叶_002.png`（5160×2160，11.75MB）仍是 **3 人**（左八千代、中/右两彩叶）；第一张是左八千代 + 中/右两八千代；负向 `3girls` 在 CFG 1 下压不住 3 合 1 LoRA 的多人倾向。
- 功耗遥测（23:22–23:39，采样 373 点 + VAE 92 点，`preview/gpu_telemetry_5k_20261225.csv` / `preview/gpu_power_curve_5k_20261225.png`）：
  - 采样段：功耗均值 **49.5W**、中位 44.1W，**39.1% <40W、19.6% ≥70W**，64 个 ≥70W 峰 / 61 个 <40W 谷，峰距中位 **10 秒**；利用率几乎全程 100%；专用显存 **7.70–7.86GB/8GB**；可用内存 3.1–7.0GB；温度 66–82°C。
  - VAE 段：功耗 9–22W、显存 <1GB、可用内存 0–10GB（CPU VAE 解码）；**`RAM=0` 发生在 VAE 段，不是采样段**。
  - 结论：40↔80W 反复跳是 **lowvram 分块“算一块→搬一块”**；不是供电/温度/显存故障；`RAM=0` 不是采样慢的主因。采样慢主要来自 **4 LoRA**（较 3 LoRA 的 5K 23:42 慢约 16%）+ VAE 3 分钟；`417s/it` 只是 3/8 的瞬时值，整张均速 206.6s/it。
  - 早前把 RAM 吃干当主因的说法不准确，本记录更正。
- 3 合 1 LoRA 使用建议：先 4K 验 2 人；角色 LoRA 0.7–0.8；正向写死 `2girls, exactly two girls, one Yachiyo left, one Iroha right`；负向加 `3girls, two Irohas, twin Iroha, duplicate Iroha, extra Iroha, second Yachiyo, two Yachiyos, trio`。
- **4K 同图同 4 LoRA 对照（23:47:36–23:58:20）**：采样 **8:39**、VAE 2:02，输出 `50_八千代×彩叶_003.png`（3840×2160，8.69MB）；采样段功耗 **73.9–86.8W（均值 81.5W，100% ≥70W，0% <40W）**，无 <40W 谷；显存 **6.63–7.13GB**；可用内存 8.5–17.8GB；SM 2550–2580MHz、显存 8001MHz；温度 62–81°C。
  - 结论：**4 个 LoRA 在 4K 下完全稳**，所以 40↔80W 蹦不是 4 LoRA、驱动、供电、RAM 单独造成；**5K 把显存顶到 7.7–7.86GB/8GB，触发 lowvram 分块搬运**，4K 留在 6.6–7.1GB 内所以稳。**4K 是这台 8GB 卡的稳定档；5K 只在接受 30 分钟+、且显存压力无法避免时用。**
  - 对照图 `preview/gpu_power_curve_4k_vs_5k.png`；原始数据 `preview/gpu_telemetry_4k_20261225.csv`。5K 曲线覆盖采样中的 13m55s（完整采样 27:32，日志在采样前段开始）。

## 修复：单图等待上限 30 分钟 → 60 分钟，可配置（2026-12-25 深夜）

- 症状：5K + 4 LoRA 的 Krea 2 单图采样 27:32、VAE 约 3 分，总 30:59；旧 worker 固定等 1800s，在 30:00 误判“已停止”，ComfyUI 继续在 31 分钟把图跑完（图从 `ComfyUI\ComfyUI\output` 救回）。
- 修复：新增 `image_wait_timeout(cfg)`；`GenerateWorker` / `DualWorker._run_graph`（图生图也走它）默认等待 **3600s**，可用 `配置.json` 的 `image_timeout_sec` 覆盖（600–14400）；未完成且非用户停止时日志改为 `[超时]`，不再误报 `[停止]`。
- **部署（2026-12-26 00:01 已上线）**：确认无任务（C 8188 `0/0`、E 8189 未启动）后，关闭旧 app；旧 exe 与配置备份到 `06_备份与归档\替换APP前_20261226_0000\`（`批量生图_旧_28ffe4.exe`、`配置_替换前.json`）；把 `dist\批量生图.exe`（SHA256 `432ad7e9fbebe10cc328372eb471541af739061112debbba551bc3f822abb273`）覆盖到程序根目录，`配置.json` 显式写入 `image_timeout_sec: 3600`，随后重启 app（窗口“批量生图”，C 8188 保持空闲）。`createpicture` junction 指向的 exe 哈希已核对为同一 `432ad…`；旧版为 `28ffe4…`，之后单图等待上限按 60 分钟生效。
- 说明：`createpicture` 是指向 `01_生图\批量生图工具` 的 junction，桌面快捷方式与 `01_生图` 是同一份 exe/配置，不是两套版本。

## 新增：独立“图生图 / 二采”（Krea 2 img2img）（2026-12-25 晚）

- 需求：把双采样里的“②二采（用首采图做 img2img）”拆成独立功能，方便拿任意已有图做 Krea 2 重绘/精修。
- 入口：顶部新增 **图生图** 按钮，图标为程序化绘制的“紫粉双画框 + 金色星芒”（`make_img2img_icon`；预览 `preview/img2img_icon.png`）；对话框同步使用该图标。
- 对话框 `Img2ImgDialog`：原图默认取“出图”最新一张（可拖入/选择）、预览+尺寸；正面/负向提示词默认当前项目可改；Krea 2 环境（官方 13G / Cat Tower）、denoise（默认 0.30）、张数、种子；输出尺寸默认跟随原图，取消后自定宽高；LoRA 沿用当前项目在 Krea 2 环境下的设置。
- Worker `Img2ImgWorker`（继承 `DualWorker`）：上传原图 → `build_graph(..., init_image=...)` Krea 2 img2img → 取回/落盘；输出 `NN_二采_原图名_序号.png`；sidecar 顶层 `source:"img2img"`，`img2img` 记录原图、denoise、模型、提示词、LoRA、宽高/步数/CFG、prompt_id；写图库/统计。不建项目、不进项目队列、不写项目断点；`_run_mode="img2img"` 时彻底停止不清项目断点；运行前先 `/free` 另一端 ComfyUI（如 E 盘 8189）模型；按钮在生成/队列期间禁用、结束自动恢复。
- 验证：`py_compile` 通过；`--smoke` 退出 0；离屏 UI/图标/对话框/`accept()` 通过；**真实 Krea 2 img2img 小测**：1024×1024 / 8 步 / denoise 0.30 / 无 LoRA，68.5s 出图 1.19MB，sidecar `source:"img2img"`、`denoise 0.3`、原图名正确；测试用的是当前私有项目素材，**不收入公开 preview**。
- 限制：固定 Krea 2；一次一张原图；不做 mask/inpaint/ControlNet；不新建项目/不进项目队列；批量需重复打开。
- 备份：`06_备份与归档\Krea2图生图_开发前备份_20261225_220915`（gui.py / auto_gen.py / exe / spec / 配置 / 文档）。
- 部署：新 exe SHA256 `28ffe4cf0380d62688977c2bd34d5ea6ab51850bcc7ea1b11c8181711164f8a2`，55.4MB，`--smoke` 0；已重新打开 app。

## 修复：切换项目时提示词被旧卡片覆盖（2026-12-25 00:14）

- 症状：在项目下拉/跳转切换项目时，目标项目的提示词突然变空或变成上一个项目的卡片（用户反馈“没点进项目还有，点进去就没了”）。
- 根因：`on_char_changed` / `jump_to_character` 在 `pidx` 切到新项目后调用 `_apply_project_run_settings`，其中模型/预设变化触发 `on_model_changed` → `save_config` → `collect_config` → `save_ui()`；此时 `self.cards` 还是旧项目的卡片、`self.pidx` 已是新项目，`save_ui()` 把旧卡片写进了新项目。
- 修复：给已加载卡片加归属标记 `_ui_pidx`；`save_ui()` 发现 `_ui_pidx != pidx` 时直接 return，禁止跨项目写卡片；`load_char()` 在 normal / multi / dual 三个出口都写入 `_ui_pidx`。实测 `on_char_changed` 与 `jump_to_character` 跨模型切换均不再覆盖目标提示词。
- 附带：配置迁移原本会给所有非 multi 的空项目补“人物1”，导致双采样项目每次启动多一个空人物；现在 dual 也跳过补人物。
- 数据恢复：从 `配置备份` 逐项目取最后一次完好快照恢复，已恢复 `流萤` 5 条、`sfw` 8 条、`kkk` 6 条、`WAFWAFWA` 2 条，`WAI→Krea2` 清掉误写入空人物；全库空 prompt 11 → 正常基线 6。损坏现场保存于 `06_备份与归档\提示词丢失现场_20261225_001340`；修复前备份 `提示词切换bug修复前备份_20261225_001403`。
- 部署：新 exe SHA256 `3409cf94675ffd27dfe14db87b58890e0e215d7abc9481409efb80538f5da83e`，`--smoke` 0；已重开 app；当前项目 `[37] 流萤`（5 人、各 4 张）；C 队列 0/0。

## 首次双采样 21:9 实测（2026-12-24 23:57）

- `[42] WAI→Krea2` 跑完 1 张：`42_双采样_001.png`，**3440×1440**，5.41MB，seed `1945521107`；① WAI 1720×720 / 28步 / CFG6.0 / 5 个 LoRA，② Krea2 3440×1440 / 8步 / CFG1.0 / denoise 0.45 / 4 个 LoRA（Krea2 三件套 + 角色 LoRA）；sidecar 的 `dual.stage1` / `dual.stage2`、`source:"dual"` 正常。
- 跨服务器链路复验：E盘 8189 首采 → C盘 8188 二采；23:57:37 出图，约 12 分钟量级；①图自动缩放 2× 到 3440×1440 后细化，构图/角色延续。
- 该张为**成人向私图（NSFW）**，**不放入公开 preview、不写进公开示例**；公开仓库继续只放 SFW 预览。需要公开双采样样张时另跑 SFW 版本。
- 已知体验问题（待改）：双采样总进度条按“整张图”算，两张阶段都显示 0%、整张完成才 100%；阶段 ETA 文本正常（截图可见 ①22/28、②4/8）。计划改为：① 首采 0–50%，② 二采 50–100%，文字带阶段/步数，阶段切换时跳到 50%。

## 通用双采样项目（WAI→Krea2 等，2026-12-24 深夜）

- 新增项目类型 `kind:"dual"`：顶部“＋双采样”新建，编辑器内“双采样设置…”；①首采文生图 → ②二采 img2img，任意两个模型/环境、任意顺序；两阶段各自独立正/负 prompt、LoRA、预设/自定义宽高、步数/CFG、denoise。
- 默认 WAI-illustrious（E盘 8189）→ Krea 2 官方 13G（C盘 8188）；② denoise 0.45；① 1536×640、② 3440×1440（② 可不同分辨率，自动 ImageScale 后再细化）。① prompt 必填，② 留空回退①；数量/种子共用。
- 跨服务器：首采 `/view` 取回 → 上传二采 `/upload/image` → `LoadImage`；`/free` 在阶段间释放另一端模型（C/E 共用 8GB 显卡）；两个 ComfyUI 自动检查/启动。
- Worker：新增 `DualWorker`（独立于单模型 worker），支持项目/队列/“结束后进行”、断点续跑、每步 ETA、sidecar `dual` 两阶段记录、统计/图库入库；输出 `NN_双采样_XXX.png`。
- 图构建：`build_graph` 新增 `init_image`/`denoise`，SDXL/Anima/Krea2 都能 img2img（`LoadImage → ImageScale → VAEEncode → KSampler` 接 `denoise`）；新增 `upload_image` / `fetch_image_bytes` / `free_server`。
- 验证：四图构建器（SDXL/Anima/Krea2 的 t2i 与 img2img）通过；UI offscreen 双采样项目/对话框/队列 job count 通过；**真实小测**：WAI 512×512（E:8189）→ Krea2 640×640 denoise 0.35（C:8188），48.5s 出图，sidecar `source:"dual"`、两阶段 prompt_id 正确。
- 限制：固定两阶段，不做 mask/inpaint/ControlNet、不支持任意工作流 JSON；C/E 共用显卡 + 8GB lowvram 会慢；② 必须基于①图。

## Grok 宫殿示例 + 项目级预设文档（2026-12-24 凌晨）

- Krea2 三件套（极光旧梦 1.3 0.90 + 写实增强 3.1 0.90 + Z3Z4 0.40）首个成图：`39_Grok_001.png`，3440×1440（21:9）、8步、CFG1.0、seed `1286639885`，项目 `[39] kkk` / 角色 `Grok`；Grok 娘金发双马尾 + 黑金哥特裙 + 巴洛克宫殿/吊灯/王座/蕾丝扇；无额外人物。
- 公开示例成图：`preview/04-grok-palace.jpg`；新增 [`Krea2三件套_Grok宫殿示例.md`](Krea2三件套_Grok宫殿示例.md)（参数、三件套来源、完整正/负提示词、复现步骤、队列用法）；README/使用说明/项目文档/preview README 同步。
- 文档补齐：项目级模型/预设分辨率/宽高/步数/CFG 按项目保存；`结束后进行` 切项目按各自预设；当前 39 个项目已迁移；三张 LoRA 预览从目标图裁切。
- 说明：LoRA 权重不随仓库分发；Grok 为二创/拟人设定，与 xAI 官方无关；`04-grok-palace.jpg` 为 SFW 示例成图。

## 项目级模型/分辨率 + “结束后进行”按项目切换（2026-12-24 深夜）

- 项目对象新增运行预设字段：`profile`（模型/环境索引）、`preset_resolution`、`width`、`height`、`steps`、`cfg`；旧配置启动时用当前全局值补一次，之后每个项目独立保存。
- 切项目（下拉、跳转、删除后回落）会应用该项目的模型/预设/宽高/步数/CFG；改这些顶部控件只写当前项目；手动换模型时保留该项目的预设分辨率，宽高/步数/CFG 取新环境默认。
- “结束后进行”/“开始队列”切到每个项目时按该项目自己的预设跑，并在日志打印“项目预设：模型=... / 预设分辨率=... / 宽高=... / 步数=... / CFG=...”；队列不再用当前全局设置串跑。
- 预设选“无”时，项目自定义宽高生效（例如 1344×768、2048×1152）；预设分辨率为项目级，不全局共用。新建项目继承当前设置。
- 修复/说明：启动早期子控件保存会用全局值覆盖项目预设，已加初始化保护；offscreen 测试验证两项目不同模型/预设/宽高/步数/CFG 的队列切换、切回、重启保持与手动换模型。相关说明补进 README/使用说明/项目文档。

## Krea2 三件套 LoRA 安装 + 默认强度（2026-12-23 深夜）

- 按 Easy Image 实测三件套安装到 Krea2 LoRA 目录（均校验 SHA256、safetensors 头、识别为 Krea2）：
  - **极光旧梦 v1.3**（AURORAL-Nostalgia）：`krea2_auroraNostalgia-AURORAL-1.3.safetensors`，871.8MiB，SHA256 `DC87705D...`，来源 [AURORAL793/AURORAL-Nostalgia-v1.3](https://github.com/AURORAL793/AURORAL-Nostalgia-v1.3)；官方建议 1.0，按 Easy Image 实测默认 **0.90**。
  - **写实增强**（Realism Engine v3.1，Krea2 LoKr）：`realism_engine_krea2_v3.1.safetensors`，1490MiB，SHA256 `A6712629...`，来源 [RunningHubAI/rh-3.0-lora](https://huggingface.co/RunningHubAI/rh-3.0-lora)；默认 **0.90**。
  - **Z3Z4风格**（Krea2 版 z3zz4-k2-4 st5000）：`z3zz4-k2-4_c1-st5000.safetensors`，447.6MiB，SHA256 `5BD9A77E...`，来源 [storyaura/z3zz4-k2-4](https://www.modelscope.cn/models/storyaura/z3zz4-k2-4)；默认 **0.40**。
- 新增 `lora_default_weights`：选中这三个 LoRA 时自动填入 `0.90 / 0.90 / 0.40`，不再统一 0.8；已有项目/角色保存的强度不受影响。`配置.example.json`、README、使用说明已补说明。
- `LoRA备注.json` 增加中文名、来源、Easy Image 组合与默认强度；当前配置是 WAI（E盘 8189）/ profile 1、显存卸载未勾；切回 Krea2 使用三件套时记得勾显存卸载（8GB 卡三件套总权重约 2.8GB）。
- 新 exe SHA256 `ed71b341559ea98b20d7f81e78b51335ff5359734f38888eba7d5c10be862518`；`--smoke` 退出 0；已重启。备份：`06_备份与归档\LoRA安装前备份_20261223_235734`（旧配置/备注/exe）。

## 图库额外扫描目录 + 收藏路径迁移（2026-12-23 深夜）

- 问题：桌面整理后旧图/收藏仍在 `02_图片` 与旧 junction `dwadadwadadawd`，但图库只扫配置输出目录，导致 `仅收藏` 0 张、时间断层、2013 张索引少于历史记录。
- 根因：`default_roots()` 没包含整理后的 `02_图片`；`图片收藏.json` 79 条仍是旧 junction 路径。
- 修复：`image_library.default_roots()` 支持 `library_extra_dirs`；配置加入 `C:\Users\17797\Desktop\02_图片`；用内容 SHA256 把 79 条收藏迁到 `02_图片\当前出图` 新路径；全量重建索引。
- 验证：扫描 5037、去重后 **4328** 张、错误 0；收藏 **79/79** 命中；`WAI + 3440×1440` 从 153 回到 **1089**；12/21 82 张、12/22 178 张、12/23 183 张补齐。
- 配置：`library_extra_dirs` 已加进 `配置.example.json`；README/使用说明补充说明；当前配置保留额外扫描目录。
- 备份：`06_备份与归档\图库修复前备份_20261223_234003`（旧 DB/收藏/配置/代码/旧 exe）；另有 `配置_修复后.json`、`图片收藏_修复后.json`。
- 部署：新 exe SHA256 `40cf8c2683ca8e257ed9e64bb13a06becbb86f0b6371bca6159555637fb313c6`；`--smoke` 退出 0；程序已重启，旧窗口已关闭。

## 每步 ETA + 预设分辨率下拉（2026-12-23 晚）

- 需求：① 在进度条红框处增加“本图还要多久”，按当前图片每步耗时推算；② 在模型栏右侧增加预设分辨率下拉，包含“无”；预设与上方宽高同时存在时预设优先，选“无”时使用上方宽高。
- 每步 ETA：新增纯标准库 WebSocket 客户端 `auto_gen.ComfyProgressWS` 读取 ComfyUI `/ws` 的 `progress` 事件（不新增第三方依赖）；`GenerateWorker` 新增 `sig_step_eta`，按相邻步进间隔估算当前图片剩余采样时间。进度条内显示 `%p% · 本图还要多久：MM:SS（x/y 步）`；首步显示“计算中…”，采样结束显示“收尾中…”，保存完成后显示“已完成”。已实测 4 步任务：step2 约 1.44 秒、step3 约 1.18 秒、step4“收尾中”，最终完成；整批 ETA 仍保留在进度条上方。
- 预设分辨率：顶部新增 `预设分辨率` 下拉，选项 无/1024×1024/1280×720/1536×1024/1920×1080/2048×1024/2048×1152/2560×1080/2560×1440/3440×1440/1080×1920/1440×2560/2048×2048；选中后 `start_run()` 用预设覆盖 `cfg.width/height`，不影响上方宽高输入；选“无”按上方宽高。选择即保存到 `preset_resolution`；离屏验证 13 个选项、首项“无”、进度条格式、配置回读。
- 其他：`low_vram_launch` 仍为 True；当前 ComfyUI 正按低显存参数运行；Krea2 LoRA 家族隔离保持不变。
- 备份：`06_备份与归档\步进ETA与预设分辨率前备份_20261223_211242`。
- 部署：新 exe SHA256 `8d991a3b84d0bf06244a11e59721a67f4d2c4637b40e4e740739c0a8f521cb3c`；`--smoke` 退出 0；验证时 `preset_resolution=无`，用户随后实际切到 `3440×1440`。
- 文档同步（2026-12-23 21:30）：`使用说明.txt`、`README.md`、`项目文档.md`、`createpicture_功能大全介绍.md/.docx`、`createpicture_功能大全与使用方法.md`、`createpicture_融合交接日志.md` 已补 Krea2 双模型、LoRA 三族隔离、显存卸载、每步 ETA、预设分辨率，并修正旧“不支持 Anima/Krea2”说法；移交目录为 `05_备份与归档\交接资料`。当前用户配置已为 Krea2 官方 + 预设 3440×1440 + 显存卸载勾选。
- 预览图更新（2026-12-23 晚）：`preview/01-main-masked.png`、`02-library-masked.png`、`03-upscale-masked.png` 换成新版界面（Krea2、显存卸载、每步 ETA、预设分辨率）；不再整图打码，只模糊队列敏感项目名和本机路径，SFW 提示词与界面保留；`preview/README.md`、README 同步。

## 显存卸载复选框 + Krea2 LoRA 完整接入（2026-12-23 晚）

- 需求：在程序里增加“显存卸载”勾选；勾选后按低显存参数启动 ComfyUI，不勾选正常启动；同时把 BArtstyle、Himitsu 和 Krea2FilterBypass 接入 Krea2 环境。
- UI：LoRA 行、“释放显存”左边新增 `显存卸载` 复选框；勾选状态存入 `配置.json` 的 `low_vram_launch`；切换立即保存，并提示“重启 ComfyUI 后生效”。界面加载时恢复上次勾选状态。
- 启动：`ensure_comfyui()` 在勾选时优先用同目录的 `启动ComfyUI_显存卸载.bat`；不勾选走 profile 的正常 `run_nvidia_gpu.bat`。Krea2 两个 profile 的默认启动脚本改回正常，由该复选框决定是否低显存。
- 低显存脚本：C 盘与 E 盘各建一个，实际参数为 `--lowvram --disable-smart-memory --reserve-vram 2 --cpu-vae --cache-none`。本机 ComfyUI 0.48 不支持截图里的 `--auto-offload` 与 `--model-cache-size`（`--help` 已确认），所以采用受支持的等效项。
- 实测：用低显存脚本启动 C 盘 ComfyUI 成功（命令参数已核对）；低显存模式下 Cat Tower + BArtstyle + FilterBypass、1024×1024、8 步，38.3 秒生成成功。当前“显存卸载”为勾选状态，ComfyUI 正按低显存参数运行。
- Krea2 LoRA：已下载 `BArtstyle-KREA2-V2-1024.safetensors`（蔚蓝档案画风，HF 公开，895.1MiB）、`himitsu_c1-st4000.safetensors`（Himitsu 画师风格，ModelScope，223.8MiB，SHA256 与候选一致）、`krea2filterbypass3.safetensors`（Civitai/HF 过滤绕过 160 字节 diff，SHA256 与 Civitai 一致）。
- LoRA 误识别修正：收紧 Krea2 键名规则，只认 `transformer.` 开头或 `text_fusion`，不会再被 SDXL 的 `transformer_blocks` 误判。最终过滤核对：Krea2 3 个（BArtstyle / Himitsu / FilterBypass），Anima 9 个，C 盘 SDXL 2 个、E 盘 SDXL 26 个，互不串用。
- 备份：`06_备份与归档\Krea2升级前备份_20261223_205130`；旧 exe 已备份在其中的 `批量生图.exe`。
- 部署：新 exe SHA256 `89a204793801611459e10cdefaf7f445759424f218a32c6eb547942b2e546e82`；`--smoke` 退出 0；C 盘更新，E 盘镜像未动。

## Krea 2 双模型支持 + Krea2 LoRA 家族隔离（2026-12-23 晚）

- 需求：把本机两个 Krea 2 模型接入批量生图；不同底模的 LoRA 不串用（SDXL / Anima / Krea2 分开）。
- `auto_gen.py`：新增 `build_krea2_graph()`：`UNETLoader + CLIPLoader(type=krea2) + VAELoader + CLIPTextEncode + KSampler + LoraLoaderModelOnly`；`build_graph()` 按 `engine=krea2` 分流；双人项目走合并提示词，RS 采样明确拒绝；Krea2 LoRA 只接模型侧。
- `gui.py`：新增两个 Krea2 Profile：官方 Turbo 13G（8 步、CFG1.0、euler/simple）与 Cat Tower INT4（12 步、CFG1.0、er_sde/simple）；Krea2 使用 `启动ComfyUI_Krea2_8GB.bat`。LoRA 家族新增 `krea2`；按 metadata 的 `krea2` / 文件名 / `transformer.*` / `text_fusion` 键识别，Krea2 环境不显示 Anima/SDXL LoRA，未知文件不混入；RS 角色 LoRA 按钮在 Krea2 下禁用。
- 配置：当前 `配置.json` 已加入 5 个 Profile；Krea2 官方 13G 与 Cat Tower 小模型各自参数独立。
- 测试：`py_compile` 通过；`--smoke` 退出 0；Krea2 Cat Tower、1024×1024、8 步真实生成成功（21.3 秒，`krea2_app_test_00001_.png`）；Krea2 LoRA 列表当前为空，Anima/SDXL LoRA 均未串入。
- 备份：`06_备份与归档\Krea2升级前备份_20261223_205130`（源码、配置、旧 exe、文档）；旧版 ComfyUI 模型未动。
- 部署：新 exe SHA256 `908bd11f3db7586aae1aadbfc9ad415286c23a032239cdf7152c35b88c4d7f17`，C 盘更新；E 盘镜像未动。

## LoRA 行新增“释放显存”按钮（2026-12-23 晚）

- 需求：在 LoRA 选择区左侧（截图红框位置）加“释放显存”，方便出图后快速卸载模型、腾出显存。
- 界面：`LoRA：` 行、`选择...` 左边新增 `释放显存` 按钮，tooltip 说明“向已配置 ComfyUI 发送 /free；生成/队列运行中请先停止”。
- 逻辑：`free_vram()` 收集所有 profile 的服务器地址（去重），向每个 `/free` POST `{"unload_models": true, "free_memory": true}`；任一个成功就记录“已请求释放显存”并把状态设为“显存已释放”，不刷未连接环境的失败提示；全部失败才弹窗。正在生成或队列运行中直接拦截，避免打断任务。`auto_gen.post_no_content()` 用于 `/free` 返回空响应体的情况。
- 测试：`py_compile` 通过；C 盘 `/free` 实际返回 200；离屏验证按钮文本和向 8188/8189 两个地址发送参数；真实 exe `--smoke` 退出 0。
- 部署：旧 exe `批量生图_old_freevram_20261223_195112.exe`；新 exe `6489D3B08048F0A0DA88BBBA97D35EA7CB2B221B2A6568FA995BF1A60E975889`；C 盘更新，E 盘镜像未动。

## Anima Base v1.0 支持 + LoRA 按模型分类（2026-12-23 晚）

- 需求：现有程序支持 Anima；选中 Anima 环境时，LoRA 弹窗绝不显示 SDXL / Illustrious 的 LoRA；原有项目、队列、LoRA 记忆和 SDXL 逻辑不动。
- `auto_gen.py`：新增 `build_anima_graph()`，节点为 `UNETLoader + CLIPLoader(type=stable_diffusion) + VAELoader + LoraLoaderModelOnly + KSampler(er_sde/simple)`；`build_graph()` 按 `cfg["engine"]=="anima"` 分流；Anima 双人合并提示词可用，RS 节点路径在 `build_rs_multi_graph()` 明确拒绝；双人 `regional` 在 Anima 下退化为合并提示词。
- `gui.py`：profile 增加 `engine`、`anima_unet/anima_clip/anima_vae`、`ui_width/ui_height/ui_steps/ui_cfg`；C 盘新增「Anima Base v1.0（C盘 · 8188）」环境，默认 1024×1024 / 30 步 / CFG 4，切环境恢复各自参数；Anima profile 的 `single_default_loras` 和 `project_loras` 独立。
- LoRA 分类：读取 safetensors 头部（有缓存）自动识别 `anima` / `sdxl` / 其他；`available_loras()`、项目/默认/结果和 `start_run` 均按引擎过滤；`LoraDialog` 增加当前模型提示和 `blocked_names` 强制隐藏其他模型 LoRA；Anima 环境禁用了 RS 左右角色 LoRA 按钮并拦截；`image_meta.py` 的 PNG 解析能识别 `UNETLoader`，sidecar 对 Anima 固定记录 `er_sde/simple`。
- 测试：`py_compile` 三文件通过；C/E 两套环境分类（C：2 SDXL + 1 Anima；E：26 SDXL + 1 Anima）正确；离屏验证 Anima 环境 1024×1024/30/CFG4、切回 WAI 1728×720/28/CFG6，弹窗强制传 Himitsu 时 Anima 仍只显示 Grok Girl；C 盘真实生成 `anima_integration_test_00001_.png`，sidecar 元数据确认 `anima-base-v1.0` + LoRA + 1024×1024/30/CFG4/er_sde/simple。
- 限制：Anima 暂只支持单人项目、双人合并提示词；RS/左右角色 LoRA 尚未验证，会在启动前明确拦截；不支持任意工作流 JSON 导入。
- 部署：备份源码/配置/旧 exe（`createpicture_备份_anima_20261223_191430`、`批量生图_old_anima_20261223_192338.exe`、配置备份多份）；PyInstaller 重打包，C 盘更新，旧版逻辑保留；新 exe SHA256 `2C4F7D69974DD19A78A7D2F28C211981DA4F5ED7AE0E1F08F548880643BAAC15`；`--smoke` 退出 0。

## 本次生成倒计时 + 看图器自动播放 + 图库随机排序（2026-12-22 晚）

- 需求：① 生成进度区显示类似游戏下载的“已进行多久 / 还剩多久”，按**本次跑图**日志里的单张耗时平均值计算，不用累计/今日的全部平均；<60 分钟用分/秒，≥60 分钟用天/小时/分/秒；② 内置看图器加自动播放和播放间隔（秒），小键盘 7 朝左/上一张方向、9 朝右/下一张方向，播放中按一次 7 或 9 停止；③ 图库搜索加与“仅收藏”同款勾选的随机排序，勾选随机、取消恢复默认排序，筛选后也生效。
- 主界面：`GenerateWorker` 新增 `sig_job_seconds = Signal(float)`，每张生成完成在日志前发出本次耗时（与蓝框单张 `xx.xs` 同一个值，跳过不发）；`MainWindow` 新增 `lbl_eta` + 1 秒 `_eta_timer` + `_run_*` 统计，`_reset_run_eta()` 在每次 `start_run`（含队列切项目）重置，`_finish_run_eta()` 在 `on_generated` 冻结；`_update_eta_label()` 用剩余张数 × 本次已完成图片平均耗时估算剩余，首张未完成显示“计算中…”；`_fmt_eta_duration()` 输出 `MM:SS` 或 `X天 X小时 X分钟 X秒`。不读取 `生图统计.json` 的历史平均。
- 看图器：顶部第二行新增 `btn_autoplay`（▶ 自动播放 / ■ 停止播放）、`lbl_autoplay`、`spin_autoplay`（0.2–3600 秒、默认 3.0、可小数、QDoubleSpinBox）；QTimer 按间隔切换，方向 +1 下一张 / -1 上一张，首/末张自动停止；`eventFilter` 装在对话框及全部子控件上，数字小键盘 7/9（NumLock 关为 Home/PageUp+KeypadModifier，开为 Key_7/Key_9+KeypadModifier）未播放时 7 向左、9 向右启动，播放中任意 7/9 停止，焦点在间隔框也生效且不改间隔数字；`_chrome` 包含播放控件，全屏隐藏但播放继续。
- 图库：筛选栏最右侧新增 `chk_random`（与 `chk_fav` 同款 QCheckBox）；勾选后 `run_search()` 在 Prompt/LoRA/Seed/项目/人物/模型/分辨率/仅收藏等全部过滤完成之后 `random.shuffle(results)`；取消后按 `cmb_sort` 当前选择排序；`_on_random_sort_toggled()` 禁用/恢复排序下拉并重跑；结果标签追加“已随机排序”。
- 测试：`py_compile` 通过；离屏验证 ETA 格式（59s/60s/1h/1天）、本次平均估算 `01:40 / 还剩 02:40` 与完成后 `还剩 00:00`；看图器按钮/间隔/方向/7 与 9 启停、焦点在间隔框时停止且数字不变、NumLock 关的 Home/PageUp 路径、首末张自动停止；随机排序在假数据筛选后打乱、取消恢复、排序下拉禁用/恢复。
- 部署：旧 exe `批量生图_old_20261222_41.exe`；新 exe `5F4FDB65AFE91A530B9C3956D4E96E34200670C321296B30E619B69DA6035F4B`；`--smoke` 退出 0；C/E 同步；README/使用说明/项目文档/CHANGELOG/功能大全同步。

## 单人项目 LoRA 默认勾选（2026-12-22）

- 需求：给 LoRA 加“默认勾选”，只用于单人项目的项目级 LoRA，不碰双人；默认勾选放在普通勾选框旁边，绿色=默认选中、白色=未选中；默认与普通每行只能选一个。
- `LoraDialog` 新增 `allow_defaults` + `defaults`：只在单人项目打开项目级 LoRA 时显示「默认」框；勾选新的会取消对应普通框，勾普通会取消对应默认框；普通与默认互斥；双人项目和角色 LoRA 弹窗不显示、不修改默认。
- 单人默认 LoRA 存在 `profiles[i].single_default_loras`；初始为 `fingers_adjuster_illustrious2.0stable_v1.0` ×0.55 + `highresbodyfix_v1` ×0.55（当前环境存在时，可改）。单人项目 `project_loras` 只存普通项，加载时 `ensure_single_default_loras()` + `merge_single_loras()` 合并生效；旧单人项目里混在普通列表的默认项会迁移出去。双人项目 `project_loras` 存全部、不合并单人默认，行为保持原样。
- `choose_loras()` 按单人/双人分流；`_load_project_lora` / `_store_project_lora` / `_ensure_project_lora_state` / `_queue_lora_text` 同步；单人默认项出现在去重后的生效列表和队列摘要里。
- 测试：离屏验证默认/普通互斥与结果拆分、旧单人项目迁移、单人新建项目默认生效、双人弹窗不显示默认且单/双数据互不影响；`py_compile` 通过。
- 部署：PyInstaller 重打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_40.exe`；`--smoke` 退出 0；哈希 `D13FCAF8341ABCD5BA772CAA985D4CBAD229ACA61E19BF62DC9B3ADACAAA0540`。

## 角色 LoRA 预览弹窗 + 新建项目默认手部 LoRA（2026-12-20 晚）

- 需求：角色 LoRA 下拉只看文件名认不出，改成项目 LoRA 那种带预览图/备注/强度的弹窗；以后新建项目默认开启 `fingers_adjuster_illustrious2.0stable_v1.0` ×0.55 + `highresbodyfix_v1` ×0.55。
- `LoraDialog` 新增 `single=True` 角色单选模式：标题“选择角色 LoRA（单选）”，勾选新的自动取消旧的，结果最多一个；原项目多选弹窗不变。
- 双人编辑器左右角色栏：LoRA 下拉框改为按钮（显示当前 LoRA 名称，`（无）` 为空），点击 `choose_multi_side_lora()` 打开预览/备注/强度弹窗；OK 后写回 `left/right.lora`、`lora_strength`、按钮文字，并把备注并入全局备注；仍只在 RS 模式启用、每侧 1 个。移除 `_refresh_multi_lora_choices()` 和左右下拉。
- 默认 LoRA：`DEFAULT_PROJECT_LORA_SPECS` 定义上述两个 ×0.55；`default_project_loras(prof)` 按当前环境 `available_loras()` 过滤；`_seed_default_project_loras()` 在 `add_char()` / `add_multi_project()` 新项目创建时写入当前 profile 的 `project_loras`；**已有项目保存的 LoRA 记忆不覆盖**。
- 测试：离屏验证 LoraDialog 单选互斥、新建单人/双人项目默认带两个 ×0.55、侧边按钮经弹窗写入 RS 组并保存；`py_compile` 通过。
- 部署：PyInstaller 重打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_39.exe`；`--smoke` 退出 0；哈希 `9FEF94B3265EC47B26F2EED9C76E63192582D94BC1CCDF2F6CAFB7A7EEBBEADB`。

## 修复 RS 宽高不是 16 的倍数时静默失败（2026-12-20 晚）

- 现象：双人 RS 模式用 `1720×720`、3 张任务每张约 1 秒结束，日志只有“（未返回文件名）”，新生成 0 张。
- 根因：`RSMultiCharacterSampler` 要求宽高均为 16 的倍数；`1720` 不是（720 是），节点在采样前抛 `ValueError: This sampler needs dimensions divisible by 16, from 64 to 4096.`。`GenerateWorker` 之前只看 `outputs`，没把 ComfyUI `status=error` 的异常打出来。
- 修复：`auto_gen.rs_dimensions()` 将宽高就近取整到 16 的倍数（如 1720×720 → 1728×720；限制 64–4096）；`build_rs_multi_graph()` 使用取整后的尺寸；`start_run` 日志提示取整（`[RS] 宽高需为 16 的倍数…`）；`image_meta.build_run_meta` 的 params 记录实际取整尺寸；`GenerateWorker` 检测 `execution_error` 并在日志打印节点+异常信息，不再静默显示“未返回文件名”。
- 验证：按项目 [27] 哥伦比亚X木偶实际设置（左 iColumbina、右 Odette、全局 fingers_adjuster + highresbodyfix、25 步、CFG 6.0）用 1728×720 提交，84.51 秒成功出图 `RS_dimfix_1728_00001_.png`；1720/2100 等尺寸取整单测通过。
- 备注：你窗口里若还是旧 exe，点开始仍会按 1720 报错；需关掉旧窗口后打开新版。另：日志里右角色 LoRA 是 Odette，不是 sandrone_il_v1；如要木偶本人请把右角色 LoRA 改回 `sandrone_il_v1.safetensors`。
- 部署：PyInstaller 重打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_38.exe`；用户窗口仍运行旧版，按惯例跳过 `--smoke`；哈希 `9EB0F4ED130007A72F4592F6A18E3D99CEED5175814E7E47207ACC52DA1B8E27`。

## 双人项目 RS 区域采样 + 左右角色 LoRA（Phase 2，2026-12-20 晚上）

- 需求：双人项目左右角色各自挂 LoRA；姿势随机即可，本轮不接 ControlNet。
- 环境：E 盘 ComfyUI 0.48.0 / Python 3.13.14 安装 `ComfyUI_RS_MultiCharacter_Sampler` 1.2.7 到 `custom_nodes`；核心依赖已有，重启 8189 后节点注册成功；C 盘未安装（使用 RS 模式会被预检拦截并提示）。
- 原型：WAI v17 + RS；1024×768、24 步、CFG 5.5、euler_ancestral；左 Sandrone `sandrone_il_v1.safetensors ×0.85`、右 Columbina `iColumbina.safetensors ×0.80`、项目全局 Better-Hands ×0.5；`layout_mode=boxes`，左右区域。两次实测分别 50.4s / 48.2s，两个角色特征分离，无合并。
- 界面：双人编辑器布局新增 `RS 区域采样（各自角色 LoRA）`；每个角色栏新增 `角色 LoRA` 下拉 + 强度（仅 RS 启用，每侧 1 个）；原合并/左右分区保留。`_update_multi_mode_ui` 在 RS 启用左区占比、关闭场景权重；提示条说明需安装 RS 节点以及项目 LoRA 仍共享。
- 数据：`multi.groups[].left/right` 增加 `lora`、`lora_strength`（旧组默认空/0.8）；`mode` 允许 `rs`；`_new_multi_group`/`_normalize_multi_group`/`_load_multi_group`/`_collect_multi_editor` 读写；`_refresh_multi_lora_choices` 用 `available_loras()` 填充左右下拉，模型环境切换时刷新。
- 图构建：`auto_gen.build_multi_graph()` 新增 `mode=rs` 分支 `build_rs_multi_graph()`：`RSMultiCharacterPrompts`（10 槽、boxes、左右 prompt/角色 LoRA、clip 0）+ `RSMultiCharacterSampler`（共享 scene/negative/seed/params）+ `SaveImage`；`compose=side/stack` 与 `split` 决定左右/上下方框；项目 LoRA 仍用 `LoraLoader` 链接到 sampler。
- 预检/元数据：`start_run` 校验 RS 节点和左右角色 LoRA 是否存在，缺失则弹窗；`image_meta.build_run_meta` 在顶层 `loras` 追加左右角色 LoRA（带 `role`），写入 sidecar / 图库可按其搜索。
- 测试：单测 RS 图节点/左右 LoRA/栈式方框/全局 LoRA 链/sidecar；离屏 UI 读写；ComfyUI 提交实际图；`批量生图` 全管线临时配置端到端（输出 PNG + sidecar：mode=rs、seed=123456、两侧 LoRA 都在）；`py_compile` 通过。
- 边界：每侧先支持 1 个角色 LoRA；不支持三人以上、ControlNet/ADetailer、通用工作流导入；两个不同 LoRA 更慢/更占显存；C 盘需自行安装 RS。
- 部署：PyInstaller 重打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_37.exe`；`--smoke` 退出 0；哈希 `A22C8D732B444093249FA637686333C33ED05CF08CA44824D5C9FEF477D1FAA9`。

## 看图器“查看详情”跳转 + 删除搜索页旧按钮（2026-12-20 晚上）

- 需求：筛图时在看图器顶栏一键跳到详细信息，方便看 Seed / Prompt 复刻。
- `library_ui.py`：`ImageViewerDialog` 顶栏在“用系统看图器打开”和“删除”之间新增 `查看详情` 按钮（全屏隐藏）；`detail_path` + `request_details()`（记录当前图路径后 `accept()`）；`open_current_image()` / `_open_selected()` 关闭后检测 `detail_path`，调用 `inspect_path()` 并切到单图详情 tab（Seed/Prompt/LoRA 可复制）。
- 删除搜索页底部旧的 `查看详情` 按钮及启用逻辑；双击表格行仍进入单图详情。
- 测试：离屏验证按钮文案/启用/在 `_chrome` 中、点击后 `detail_path` 与 Accepted；`py_compile` 通过。
- 部署：PyInstaller 重打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_36.exe`；`--smoke` 退出 0；哈希 `8D267F7CB0E3FAAE2D02CDD5DC94DC216CA25FF3092FE8397EA61426B77D5A06`。

## 批量生图：种子改为角色级（2026-12-20 晚上）

- 用户反馈：顶部全局 seed 不好用，要求每个角色卡能填自己的 seed，输入框至少能看全 8 位。
- 界面：去掉顶部全局种子；`PromptCard` 头部「数目」后新增 `种子`（`QLineEdit`，120px，`QIntValidator 0–2147483647`，placeholder `留空=随机`，可清空）；双人项目每组人物行新增组级 `种子`（同样 120px/校验）。
- 数据：单角色 `characters[].seed`、双人组 `multi.groups[].seed`；旧配置默认空；`load_base_config` 保留/迁移 seed；`PromptCard.data()` / `collect_config` / `_collect_multi_editor` 保存；`load_char`/`_load_multi_group` 恢复。
- 任务：`start_run` 按角色/组读取 seed；留空随机，填写后第 k 张为 `base + (k-1)`；实际 seed 写入 job 与 sidecar；固定 seed 的 job key 追加 `|seed=N`（每个角色/组分别），换 seed 不会被旧断点跳过；`GenerateWorker` 直接使用 job 里的 seed。
- 测试：离屏测试卡 seed/双人组 seed/配置读写；模拟队列 A(100, 2 张)→100/101、B(200)→200、C(留空)→随机；`py_compile` 通过。
- 部署：PyInstaller 重打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_35.exe`；`--smoke` 退出 0；哈希 `BFCC35A981F5B86B9E585BE3F404DACCA618D157F7CC23BA1D50FABC8D8765FC`。

## 批量生图：固定种子输入框（2026-12-20 晚上）

- 需求：给 `批量生图` 加 SEED 输入，方便复刻满意图片 / 同 seed 对比。
- 界面（`gui.py`）：顶部 CFG 后新增 `种子` 输入框（`QLineEdit` + `QIntValidator 0–2147483647`，留空=随机，可一键清空），保存到 `配置.json` 的 `seed`；`collect_config` 写入，旧配置默认 `seed=""`。
- 生成：`parse_seed_input` / `pick_job_seed`；留空时每张随机；填 seed 时按队列序号递增（首张为填的值，第二张 +1……），实际 seed 仍写入 sidecar；`start_run` 校验并日志记录固定基准。
- 断点续跑：固定 seed 追加到 job key（`|seed=N`），换 seed 后不会被旧完成记录跳过；留空 seed 保持旧 key 逻辑。
- 测试：离屏测试覆盖空/非法/边界/回绕、GUI 输入读写、配置读取；`py_compile` 通过。
- 部署：PyInstaller 重打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_34.exe`；`--smoke` 退出 0；哈希 `3F4FB5A7BE47EA58D965D3654E02729D6E69128CE8E23E819DF5CA279B487A90`。

## 修复 Esc 把嵌入式超分/图库页整页隐藏（2026-12-20 凌晨）

- 现象：超分运行中按 **Esc**（104 键盘左上角），窗口只剩顶部三个标签、内容整块空白，但超分 worker 仍在后台继续跑、文件仍在写。
- 根因：`PostProcessWindow` 是嵌入式页面，但继承 `QDialog`；Esc 触发 `QDialog.reject()` 把自身隐藏（不调用 `closeEvent`，所以 worker 不停）。切回超分页时 `_ensure_post_page` 也没重新 `show()`，所以一直白着。
- 修复：
  - `PostProcessWindow` 增加 `keyPressEvent`：`embedded=True` 时吞掉 Esc；增加 `reject()`：`embedded=True` 时直接 return，不隐藏；独立弹窗仍可 Esc 关闭；
  - `MainWindow._ensure_post_page()` / `_ensure_lookup_page()` 在确保页面存在后调用 `show()` + `raise_()`，切到超分/图库页、点“超分”按钮都会恢复；
  - 图库 `ImageLookupDialog` 原有 `reject()`→`on_close` 逻辑保留，另加 `show()` 保护。
- 测试：临时配置 + offscreen：嵌入式超分页按 Esc 后 `isVisible()` 仍为 True、当前 tab 仍是超分；`reject()` 不隐藏；强制 `hide()` 后切走再切回能恢复；`toggle_post` 恢复；C/E smoke 通过。
- 发布：exe **2026-12-20 02:04:03**；未重跑/未删除用户超分输出；结果仍在 `新建文件夹 (4)\超分\超分`（用户确认少 1 张无所谓，不核对）。
- 说明：新 exe 要关旧窗口重开；已跑完的超分结果直接重开即可看到；以后 Esc 不会再隐藏超分/图库页。

## 看图器收藏 + 图库“仅收藏”筛选（2026-12-20 凌晨）

- 用户需求：给看图器加收藏功能；快捷键用数字小键盘 5，且和别的键一样受 NumLock 影响（关 = 触发，开 = 无动作）。
- 数据（`image_library.py`）：本地 `图片收藏.json`（`.gitignore`；`FAVORITES_PATH`、`load_favorites/save_favorites`，原子写）。收藏按“图”算：`toggle_favorite` 存原图根（沿 sidecar `derived_from` 链）；`favorite_match_paths` 把原图+各代超分算同一张（`_favorite_upscale_map` 链）；`is_favorite`、`remove_favorite`（组内还有文件则保留收藏）；不写 DB（索引可丢弃）。
- 看图器（`library_ui.py`）：顶栏 `☆ 收藏` / `★ 已收藏` 按钮；小键盘 5（NumLock 关 → Qt `Key_Clear`；开 → `Key_5` 不触发）；1.2s 浮层提示；`←/→` 同步状态；删除图片时 `remove_favorite`；关闭后调用方 `run_search` 刷新。
- 图库（`ImageLookupDialog`）：筛选栏 `仅收藏` 勾选（`run_search` 用 `favorite_match_paths` 过滤）；图片列前 `★` 标记；`clear_search` 复位；结果标签带“（仅收藏）”。
- 测试（临时图片/临时 DB/临时收藏文件）：收藏存根、原图↔超分同组、`favorite_match_paths`；看图器小键盘 5 NumLock 关触发/开不触发、按钮文字；图库“仅收藏”只出 `orig_2x.png` 且带 ★；删除组内一张保留收藏、组全无才移除；`py_compile` 通过。
- 部署：exe 重新打包，C/E 同步；旧 exe 备份 `批量生图_old_20261219_33.exe`；`--smoke` 退出 0。
- 文档：README/使用说明/项目文档/功能大全 §1.10/§1.11/§3/交接日志 §33 同步。

## LoRA 选择框：拖动排序 + 现有 LoRA 预排（2026-12-19 晚上）

- 用户需求：LoRA 选择框加拖动排序；先把现有 LoRA 按“画风 → 防崩坏 → 角色 → NSFW”排好（分类/自定义集合以后再做）。
- 实现（`gui.py`）：
  - `LoraDialog` 每行改为行控件（`row_widgets`/`_row_info`），左侧新增 `LoraDragHandle`（≡）：鼠标按下 `grabMouse`、移动按行中心换位、释放保存；边缘自动滚动（`_maybe_autoscroll/_autoscroll_tick`）。
  - 顺序存本地 `LoRA整理.json`（`load_lora_order/save_lora_order`，保留其他键；后续分类共用该文件）；`.gitignore` 加 `LoRA整理.json`。
  - 打开时按保存顺序排列（新 LoRA 追加在后、保持原相对顺序）；`result_loras()` 按当前顺序输出 → 生成配置的 LoRA 链顺序跟随拖动。
  - 初始顺序：画风（azurlane_illus → blue_archive-ixl-style → BlueArchive-000008）→ 防崩坏（Better-Hands-IL → fingers_adjuster → highresbodyfix）→ 角色（femme-illustrious3 → Femme_Soule → iColumbina → Mavuika → Odette → sandrone → Skirk → vodyanitsa）→ NSFW（boundFrame → device-bondage → Frame_Bondage → Fucking_Machine → LegSplitBondage → metalBondageFrame → spreadLegBondage）；共 21 个。
- 测试：离屏 `LoraDialog`（临时顺序文件）：按保存顺序打开、拖到底/拖到顶换位、保存 JSON、`result_loras()` 顺序、新 LoRA 追加；QTest 真实鼠标拖手柄 start/move/finish；`py_compile` 通过；真实 E 盘 21 个文件按 `LoRA整理.json` 顺序显示。
- 部署：重新打包 exe，C/E 同步；旧 exe 备份 `批量生图_old_20261219_32.exe`；`--smoke` 退出 0。
- 文档：README/使用说明/项目文档/功能大全 §1.5/交接日志 §32 同步。

## 超分页与图库联动：分辨率筛选 / 全图库 / 打开文件夹（2026-12-19 晚上）

- 用户需求：超分页加图库那种分辨率筛选；加“打开文件夹”“全图库”按钮；点全图库自动索引全图库符合要求的图进行超分；要能取到已超分图做重复超分（例如 3440×1440 → 6880×2880）。
- 实现（`postprocess.py`）：
  - `PostProcessWindow`：状态行加 `分辨率：` 按钮（`_resolution_items`：库模式用 `image_library.distinct_resolutions`，文件夹模式用 `QImageReader` 统计当前文件夹）；文件夹行加 `打开文件夹`（`open_folder()`）与 `全图库`。
  - `load_from_library()`：先 `refresh_index` 增量刷新，再 `search_images(width,height,limit=0,prefer_upscaled=False)` 取全部匹配图（不做优先超分折叠，含已超分图和有超分版的原图），填表并全选；`_set_rows()` 统一建表；`_populate_folder_rows()` 在文件夹模式按分辨率重建列表；分辨率变化时按来源重跑。
  - `start_upscale()`：全图库模式且输出目录留空 → `per_image_out_dir=True`；否则统一输出目录。`UpscaleWorker` 增加 `per_image_out_dir`：每图写到 `<原图目录>/超分/`；源图已在 `超分` 目录则写回该目录（避免 `超分/超分` 嵌套）；支持重复超分（`原名_2x_2x.png`/`_2x_4x.png`）。
  - 全图库模式不支持 AI 分类（按钮会提示先选文件夹）；`全图库` 可反复点以按当前分辨率重取；回文件夹用“选择文件夹...”/“加载图片”。
- 测试（临时图片/临时索引，未碰真实数据）：全图库 800×400 能取到已超分图 `sandrone_2x`（重复超分）；400×200 同时含原图 `sandrone` 与 `vodyanitsa`（不做折叠）；文件夹模式分辨率筛选 2→1；`start_upscale` 在库+空输出时 `per_image_out_dir=True`、库/文件夹+指定输出时 False；`UpscaleWorker` 实际跑出 `columbina_2x.png` 与 `sandrone_2x_2x.png`（同 `超分` 目录、无嵌套）；`py_compile` 通过。
- 部署：重新打包 exe，C/E 同步（旧 exe 备份 `批量生图_old_20261219_30.exe`）；因用户旧窗口仍在运行，未跑 `--smoke`（单实例锁会阻塞）；旧窗口需关闭后打开新版。
- 文档：README/使用说明/项目文档/功能大全 §1.12/交接日志 §31 同步。

## 看图器：数字小键盘 8/4/6/2 平移 + 6 个原神 LoRA 预览（2026-12-19 晚上）

- 用户要求：
  1. 给新装的 6 个原神 LoRA 补预览图（网上扒对应角色图）。
  2. 看图器支持数字小键盘 8/4/6/2 当方向键移动图片，且要**受 NumLock 影响、与多数软件一致**：NumLock 关 → 小键盘当导航键平移；NumLock 开 → 这些数字键无动作。
- 实现（`library_ui.ImageViewerDialog`）：
  - 新增 `PAN_STEP=80`、`pan_image(dx,dy)`（滚动 `QScrollArea` 水平/垂直滚动条）、`_is_numpad()`（`QApplication.keyboardModifiers() & Qt.KeypadModifier`）。
  - `←/→/↑/↓` 快捷键与 `keyPressEvent` 改为走 `_key_left/_key_right/_key_up/_key_down`：带 `KeypadModifier`（NumLock 关的小键盘方向键）→ 平移；不带（物理方向键）→ 原来的翻页/缩放；NumLock 开的小键盘 `8/4/6/2` 是数字键、未绑定 → 无动作。
  - 按住小键盘键自动重复 → 连续平移。
- 测试：`py_compile` 通过；离屏 `QTest`（2000×1500 图，滚动条 midpoint）：numpad8/2/4/6 平移 ±80、物理 ↑ 缩放 1.0→1.25、物理 → 翻页、NumLock 开时 numpad8（`Key_8+KeypadModifier`）完全不变；`批量生图.exe --smoke` 通过。
- 预览：6 个 LoRA 各从 Civitai 对应模型版本取 `nsfwLevel=1` 图，转 450px 宽 webp 放 `LoRA预览/`，`LoRA预览.json` 加 6 条（现 21 条）。
- 部署：重新打包 exe，C/E 同步；文档更新 README/使用说明/项目文档/功能大全/交接日志 §30。

## 修复：看图器全屏后模态卡死/透明空壳（2026-12-19 18:40）

- 现象（用户反馈）：点“全屏”后像叠了一层透明窗口，主窗口点哪都“叮”一声（被模态挡住），批量生图关不掉，只能任务管理器结束进程。
- 根因：`ImageViewerDialog.enter_fullscreen()` 在**正在显示、处于 `exec()` 模态循环**的对话框上调用 `setWindowFlags(... | Qt.FramelessWindowHint)`（退出又 `setWindowFlags(saved)`）。Qt 会因此隐藏/重建窗口，但模态循环还卡着；窗口成了不可见的空壳，主窗口被模态阻塞 → 点按钮出系统提示音、无法正常关闭。
- 修复：全屏切换不再改 `windowFlags`。`enter_fullscreen()` 直接 `showFullScreen()`（Windows 的全屏本身就是无边框，不需要额外 `FramelessWindowHint`）；`exit_fullscreen()` 用 `showNormal()` 并恢复 `normalGeometry()`/最大化状态。隐藏按钮·信息栏与 0 边距保留。
- 测试：`py_compile` 通过；**模态 `exec()` 离屏测试**：进入全屏后 `isVisible=True / isFullScreen=True / activeModalWidget()==dialog`、按钮与信息栏隐藏；`Esc` 后 `isFullScreen=False`、仍可见、仍为活动模态、`exec()` 正常返回；`批量生图.exe --smoke` 通过；C/E 同步。
- 文档：README/使用说明/项目文档/功能大全/交接日志 §29 同步。

## 内置看图器：无边框全屏 + ↑/↓ 缩放（2026-12-19 傍晚）

- 用户要求：内置看图器加“类似 Windows 看图器”的无边框、仅图片全屏模式；按 Esc 退出；放大/缩小分别绑定键盘上箭头/下箭头。
- 实现（`library_ui.ImageViewerDialog`）：
  - 新增 `enter_fullscreen()/exit_fullscreen()/toggle_fullscreen()`：进入时保存 geometry/margins，隐藏顶部按钮与底部信息栏（`_chrome`）、边距归零，`showFullScreen()`；退出 `showNormal()` 并恢复窗口与最大化状态。（注：初版误加 `Qt.FramelessWindowHint` 导致模态卡死，已由上方修复条目改正。）
  - 进入方式：顶部新增“全屏”按钮、双击图片、`F11`；`Esc` 在全屏时只退出全屏，窗口模式下仍关闭看图器（`_esc()` 分派）。
  - 键盘缩放：窗口级 `QShortcut` + `keyPressEvent` 绑定 `↑`=放大、`↓`=缩小（与原有 `+/-`、`Ctrl+滚轮` 并存）；`←/→` 翻页、`Delete` 直删、`0/1` 保留。
  - 双击由 `image_label.installEventFilter(self)` + `eventFilter` 处理。
- 测试：`py_compile` 通过；离屏 smoke（临时 PNG）：fit×zoom 正常、快捷键对象存在、进全屏后 `_fullscreen=True`、按钮/信息栏隐藏；`Esc` 退出后恢复且不关闭；窗口模式 `Esc` 正常关闭；`批量生图.exe --smoke` 通过。
- 文档：README / 使用说明 / 项目文档 / 功能大全 / 交接日志 §27 同步；已重新打包部署（旧 exe 备份为 `批量生图_old_20261219_27.exe`）。

## 分辨率筛选修正：超分图按实际尺寸归类（2026-12-19 傍晚）

- 用户反馈菜单只有 1568×672 / 1720×720 / 1568×720，没有超分后的分辨率。原因：`params_json` 仍存**生成尺寸**，超分图的实际尺寸在 `upscale_json.scale`（`2**rounds`）；第一版筛选直接读 `params_json`，所以把超分图误归到原图尺寸。
- 修复：新增 `image_library._actual_size_sql()`：实际宽/高 = `params_json` 宽/高 ×（`is_upscale=1` 且 `upscale_json.scale` 存在时 `scale`，否则 1）；`distinct_resolutions()` 与 `search_images(width,height)` 都改用该表达式。无尺寸旧图仍只在“任意”可见。
- 实测（真实索引副本）：菜单现在有 `3136×1344(853)`、`1568×672(853)`、`1720×720(415)`、`3440×1440(313)`、`3136×1440(38)`、`1568×720(38)`；选 `3440×1440` → 313 行全为超分图；选 `1720×720` → 262 行（全为未折叠原图，无超分图）；选 3136×1344 → 853 行全为超分图；清空回 `任意` 1942 行。UI 按钮文案/结果标签正常。
- 说明：菜单张数=索引行数（含被优先超分折叠的原图）；可见数可能更少。超分图若缺 `params_json`/`upscale.scale` 无法归类；当前数据 1206 张超分图均有参数与 scale。
- 文档：README / 使用说明 / 项目文档 / 功能大全 / 交接日志 §26 同步；重新打包部署。

## “结束后进行”自动开队列 + 图库分辨率筛选（2026-12-19 下午）

- **项目队列“结束后进行”**：
  - 队列上方新增按钮 `结束后进行`。当前正在生成时点它 = 安排：当前任务**正常结束**后自动开始已勾选的项目队列；按钮变“已安排·点击取消”，再点取消；当前没在生成时点 = 立即开始队列。
  - 按队列当前勾选/顺序执行；当前项目若也被勾选会按队列再跑一次（断点续跑会跳过已完成）；空/全禁用项目仍自动跳过。
  - 停止 / 彻底停止 / 生成失败 / 队列停止会自动取消安排；队列运行时按钮禁用；完成后恢复。`on_generated` 仅正常完成才自动开队列（等 worker 退出后启动）。
  - 重构 `_queue_plan()` 供 `start_queue()` 与安排共用校验；新增 `_queue_after_current`、`_update_queue_after_button()`、`_cancel_queue_after()`、`start_queue_after_current()`、`_start_queue_after_current_now()`；`start_queue(after_current=False)` 兼容原按钮信号。
  - 测试：生成中点击→按钮变“已安排·点击取消”且标记为真；再点取消；正常完成→自动调用 `start_queue(after_current=True)`；stop→取消且完成后不自动开；空闲点击→立即 `start_queue()`；按钮可见/初始文字正确；C/E smoke。
- **图库分辨率筛选按钮**：
  - 图库搜索筛选栏新增 `分辨率：` 按钮（默认“任意”）；点开 `QMenu` 列出索引里出现过的 `W×H（N 张）` 及“任意分辨率”；选后按当前图片实际尺寸筛选（超分版按超分后尺寸）；选任意/清空条件恢复。
  - `image_library.distinct_resolutions()`（JSON1 `json_extract` + `json_valid`，无尺寸旧图不列）；`distinct_values()` 增加 `resolutions`；`search_images(width=, height=)` 成对过滤；`_has_search_criteria` 计入分辨率；索引刷新后若分辨率不存在自动回退任意。
  - 测试：索引分辨率 1568×672(1706)/1720×720(720)/1568×720(76)；全量 1934 可见，选 1720×720 → 567（每行 params 均匹配）；选 1568×672 → 853；按钮文字 `1720×720` / 清空回 `任意`；仅填分辨率时标签为“找到 N 张”；未填尺寸旧图仅“任意”可见。
- 文档：README / 使用说明 / 项目文档 / 功能大全 / 交接日志 §25 同步；未新建文件。

## 文档同步：功能总览 / 队列行面板 / 配置安全 / 交接（2026-12-19 16:20）

- `README.md`：新增“当前功能总览（2026-12-19）”；修正双人队列行说明（`双人N组/M张`、点行开右侧人物面板，不再写“角色栏隐藏/用编辑器”）；补充配置备份目录、断点键 `环境|项目|m<组>|第k张`、双人限制与预览图时效说明。
- `使用说明.txt`：顶部加当前版本摘要；“项目角色栏”改为“项目角色栏 / 项目人物（双人）”，说明双人组张数/跑不跑与单人一致；队列运行中右侧面板跟随；修正项目删除/角色条目排版；补 `enabled` 重启保留。
- `项目文档.md`：配置结构加入 `multi.groups[]` 示例；数据文件表加入 `配置备份/` 与双人断点键；修正“角色栏对双人隐藏”等过时描述；补队列右侧面板实现、`load_base_config` 根因、单实例/备份、LoRA 备注/预览、已知限制与当前能力。
- 本地（桌面交接资料，未入库）：《功能大全与使用方法》加 0.1 当前版本速览、补 0.1/队列面板/根因/当前状态；《融合交接日志》更新头部/TL;DR 与本批 §24（功能总结、当前数据、未做项、接手提示）。未新建任何文件。
- 公开仓库仍只跟踪原有 26 个文件；`配置.json`、`配置备份/`、`LoRA备注.json`、`LoRA预览/`、图片/统计/DB 等仍不入库；C/E exe 仍为 16:14:58 的 `e5a0da4`。

## 队列里点双人项目行 → 右侧“项目人物（双人）”面板（2026-12-19 下午）

- 之前点双人项目队列行会直接隐藏右侧栏，只能切到主编辑器逐组改“张数/跑不跑”；现在：
  - 点双人项目队列行 → 右侧显示 **项目人物（双人）** 面板（与单人项目点行显示的“项目角色”同一位置/样式）；
  - 每行：`☑ 跑` + `人物N：左×右` + 张数 `SpinBox`；支持 `全跑` / `全不跑`；底部摘要 `启用 x/y 组 · 共 N 张`；
  - 改勾选/张数立即保存并同步队列行 `双人N组/M张`；主编辑器当前激活组同步显示；
  - 单人项目的右侧“项目角色”保持不变；双人项目仍可在主编辑器改场景/prompt/构图等。
- 实现：`ProjectRolesPanel` 增加多组分支 `_refresh_multi`、`_on_multi_enabled/_on_multi_count`、`_set_all` 多组分支；`MainWindow` 增加 `set_multi_group_enabled/count`、`apply_multi_group_change`；`show_project_roles`/`_refresh_roles_panel` 不再对双人隐藏；队列提示文案更新。
- 测试：点队列双人行→面板可见、4 行、标题/摘要正确；取消第 2 组→`启用 3/4 组 · 共 12 张`；第 3 组改 5→13 张；激活组改 7→主编辑器同步 7；激活组取消→主编辑器勾选同步取消；全不跑→0 张；全跑→恢复；单人项目点行仍是 8 行“项目角色”；重启后计数/启用状态保留；C/E smoke。
- 说明：侧栏显示时窗口若小于 1900 会自动拉宽（沿用单人的行为）；主界面直接编辑仍保留。

## 双人项目多组“人物” + 修复重启丢失双人/启用状态（2026-12-19 下午）

- **根因修复（重要）**：`load_base_config()` 重建项目时只保留了 `name` 和 `characters`，把项目级 `kind`/`multi` 以及角色 `enabled` 丢了；结果每次重启/保存后双人项目被降级成单人项目（[14] 丢失的真正原因），禁用角色也会被重置。现在用 `copy.deepcopy(pr)` 保留项目全部字段，角色显式保留 `enabled`，双人项目不再补默认单人角色。**不是旧窗口覆盖**；旧窗口靠自动备份兜底仍是另一层风险。
- **双人项目多组人物**：`multi.groups[]`，每组独立保存 `scene / negative / left{name,prompt} / right{name,prompt} / count / split / global_strength / region_strength / mode / compose / enabled`；项目内共享 LoRA。旧版单组 `multi` 自动迁移成 `groups[0]`。
- **UI**：双人编辑器顶部新增 `人物：` 下拉 + `＋ 人物` / `删除人物` / `跑`；切换人物只切换该组编辑内容；新组默认场景 `2girls, yuri, `、角色A/B、1 张、跑；删除至少保留一组（一次确认）；`清空提示词` 只清当前组。
- **生成/队列**：`_multi_job_count` 累加启用且左右 prompt 齐全的组；`start_run` 遍历组生成 jobs，job key 为 `环境|项目|m<组序号>|k`；输出仍 `项目序号_左名×右名_序号.png`；sidecar 的 `multi` 带 `group_index/group_name`；队列行显示 `双人N组/M张`；队列/进度/停止/环境/断点复用。
- **测试**：旧单组 multi 迁移；双人项目加两组→切换→独立保存→重启后两组仍在（`load_base_config` 修复验证）；禁用组后 job count 2→0/3；队列行 `双人2组/5张`；`start_run` 生成 5 jobs（2+3）；元数据 participants/group_index；删除组/最后组保护；C/E smoke。
- **当前数据提示**：修复前当前 `配置.json` 的 [14] `plana+XX` 已被降级成单人；启动自动备份 `配置备份/配置_20261219_155448_182.json` 里仍保留 multi 版（1 组），需要可恢复；[14] 女同更早丢失的版本无自动备份（只有 sidecar，用户此前决定不恢复）。

## 单实例锁 + 配置自动备份 + 双人张数置顶（2026-12-19 下午）

- **单实例锁**：`main()` 启动时用 `QLockFile`（系统临时目录 `createpicture_gui.lock`，C/E 盘共用）占用；已有新版窗口时，第二个启动直接提示“已经有一个批量生图在运行”，不打开。`--smoke` 也走锁。**旧版 exe 不认此锁**，仍可能覆盖配置；务必不要启动旧 exe。
- **配置自动备份**：`backup_config_file()` 在每次 `save_config()`、`start_run()` 写配置前，以及正常启动（非 `--smoke`）时，把当前 `配置.json` 复制到 `配置备份/配置_YYYYMMDD_HHMMSS_mmm.json`，保留最近 60 份；备份目录已加入 `.gitignore`，不入库。恢复方法：关闭所有窗口 → 选一份备份复制为 `配置.json` → 重开。
- **双人编辑器“张数/布局/构图”行移到顶部**：之前在负向框下方，窗口高度不够时被滚动区遮住，看起来像没有“生成多少张”；现在紧跟提示条，张数、布局、构图、左区占比、场景权重都在首屏可见。
- 测试：`save_config()` 生成备份且内容等于修改前；单实例第一次拿到 QLockFile、第二次被拒、解锁后可再次获取；双人编辑器中 `multi_count`/`multi_mode`/`multi_compose` 可见且位于场景框上方；C/E smoke。
- 说明：自动备份可回滚“旧窗口覆盖配置”导致的项目丢失；单实例只能拦住新版第二开；旧 exe 仍需人工不启动。想做更硬的“保存前检测外部改动/合并”可后续再加（本次未做）。

## 手部/肢体 LoRA 补齐安装（2026-12-19 15:4x）

- 用户手动下载后，已安装并校验：
  - `fingers_adjuster_illustrious2.0stable_v1.0.safetensors`（20.6MB，Fingers adjusters 2.0；safetensors 2166 tensors；基座 metadata 为 SDXL，页面为 Illustrious 2.0 stable；WAI v17 基座 Illustrious 0.1，兼容性需实测）
  - `highresbodyfix_v1.safetensors`（104.3MB，Better Anatomy at High Resolutions；4380 tensors；48 张训练；Noob 系高分辨率人体修正，可能改画风）
- 加上此前 `Better-Hands-IL.safetensors`（54.8MB，触发 `hand`，SFW 0.55 实测正常），E 盘 loras 现 15 个；ComfyUI 服务端 LoRA 列表已识别全部 3 个；无需重打包 exe。
- 建议：Better-Hands 0.55–0.7（加 `hand` 触发）；Fingers 0.5–0.8；highresbodyfix 0.5–0.7（较高分辨率）；**一次只加一个修正 LoRA**，别叠三个；手型怪可换 Fingers 0.1 版；肢体优先调分辨率/CFG。
- 注意：未自动挂到任何项目；在 LoRA 选择里手动勾选，与风格 LoRA 一起用；各文件为本地模型，不入库。

## ＋双人按钮修复 / 项目右键两步删除 / 上下构图 / 手部 LoRA（2026-12-19 下午）

- **修复 `＋双人` 运行一次后变灰**：`on_generated()` 普通结束分支漏了重新启用 `btn_add_multi`；现在普通生成/停止/队列结束后都会恢复。队列运行中/生成中仍按设计禁用。
- **项目删除右键入口**：项目下拉框（`ProjectComboBox`）右键任意项目 → “删除项目「X」…”，项目队列条目右键同样入口；均走**两步确认**（1/2 说明影响 → 2/2 二次确认），默认都选 No。`－项目` 按钮也改成同一套两步确认。删除只移除项目配置/队列项/LoRA 记忆；**不删已生成图片**；运行/队列中禁止删除；至少保留一个项目。
- **构图方向**：双人编辑器新增“构图：自动 / 左右并排 / 上下叠放”。
  - 合并提示词模式：在合并 prompt 末尾追加构图提示（`side-by-side` 或 `one on top of the other, stacked, top and bottom`）；不改图结构，效果取决于提示词/模型。
  - 分区实验模式：切换左右轴/上下轴（上/下按 split 比例）。
  - SFW 实测：左右并排 + Better-Hands 稳定；上下叠放提示词能出上下关系，但一张 896×640 测试出现人物重叠/身体错位/遮挡，**不保证**；建议上下构图用偏竖画布、明确姿势、多挑几张，或等 Phase 2 区域采样器。
- **手部/肢体 LoRA**：
  - 已下载安装 **Better-Hands-IL**（E 盘 loras，54.8MB；触发词 `hand`；建议 0.55–0.7）→ SFW 实测（左右并排，0.55）手部正常、无额外手指问题；
  - `Fingers adjusters`（20.6MB）与 `[NOOBXL] Better Anatomy at High resolutions`（104.3MB）当时在 Civitai 下载被反爬/登录拦住（返回 HTML，不是模型文件），未由我下载；**后续用户手动下载后已安装，见下方最新记录**；
  - **未自动挂到任何项目**：在 LoRA 选择里和风格 LoRA 一起勾即可；手部 LoRA 只是辅助，不是万能；肢体崩坏优先调分辨率/CFG，别一次堆多个修正 LoRA。
- 测试：`＋双人` re-enable；两步确认（第一次 No 取消、两次 Yes 删除、右键/队列路径）；合并 stack prompt、分区 stack 区域；Better-Hands 在服务端 LoRA 列表可见；SFW 侧边+手部 LoRA、以及 stack 测试；C/E smoke。
- 还顺手更新文档；测试输出已清理，公开仓库只提交安全文件。

## 双人项目（Phase 1）+ 队列混跑（2026-12-19 下午）

- 生成页新增 **`＋双人`** 按钮：新建双人项目，项目下拉显示 `（双人）`；选中后中间区域切换为双人编辑器（不再显示角色卡片/角色栏）。
- 双人编辑器字段：**共享场景/动作 prompt、左角色名+prompt、右角色名+prompt、共享负面、张数、布局、左区占比、场景权重**；共享 LoRA 沿用上方 LoRA 选择（按项目记忆）。输出文件名 `项目序号_左名×右名_序号.png`；sidecar 记录 `multi`（左右 prompt、参与者、布局、比例、权重）与 `character.participants`；图库可按项目/合并角色名/提示词搜索；断点 key 为 `环境|项目|multi|k`。
- **布局默认「合并提示词」**：场景 + 左 + 右合并成一条全局 prompt。A/B 实测（WAI v17，SFW，长门×可畏，896×640/18 步）：合并提示词 1/1 双人构图正常、两人特征区分清楚；原生「左右分区」把画面裁成身体特写，不合格。因此 **分区保留为实验选项、默认不推荐**，等 Phase 2 的 regional sampler/attention couple 再重做。**不要期待仅靠原生 `ConditioningSetAreaPercentage` 解决强互动双人。**
- **队列**：双人项目是 `kind: "multi"` 项目，可与普通项目混排/混跑；队列行显示 `双人/N张`；`_project_job_count` 按双人张数计；队列进度/停止/环境/当前项目切换复用原逻辑；角色栏对双人项目自动隐藏。
- **Phase 1 边界**：不做每角色独立 LoRA、三人以上、ControlNet/ADetailer；共享 LoRA 必须由用户自选（新双人项目默认无 LoRA）。
- 测试：合并图构建（经 `build_graph`，无区域节点）；`start_run` 真实 SFW 出图 1 张（约 39s，含 ComfyUI 冷启动/模型切换）、sidecar/元数据/图库搜索；双人/单人切换；混合队列计数 1+40=41；角色栏隐藏；C/E smoke。真实 NSFW 未由我测试，交给你实际验收。
- 说明：SFW 验证用的是 896×640、18 步、无 LoRA；你的实际分辨率/LoRA/NSFW 动作更复杂，可用率需自己跑一批对比；若合并模式仍不够，Phase 2 再做区域采样器/工作流导入。

## Delete 直接删 + 全部显示 + 序号列（2026-12-19 下午）

- **看图器删除去掉确认弹窗**：按 `Delete` 或点“删除”直接移入回收站（图片+同名 JSON），不再弹 Yes/No；保留自动下一张、删最后一张关闭、调用方清理索引并刷新；关闭快捷键自动重复（按住不会连删），底部信息栏显示“已移入回收站：xxx（可从 Windows 回收站恢复）”；仅移动失败时弹警告。
- **图库全部显示**：去掉 500 条上限；`search_images(limit=0)` 返回全部可见结果；标签显示“全部显示”；实测当前可见 1774 行约 0.37s。注意：索引 2820 张中，有超分版的原图会按既有“优先超分”规则折叠，所以可见数少于索引总数；标签已注明“有超分版的原图已折叠”。
- **表格新增“序号”列**：最左侧 1..N，按当前搜索/排序结果重新编号；表格现为 8 列（序号/图片/项目·人物/Seed/时间/LoRA/模型/Prompt）；图片路径列由 0 改为 1，相关选择逻辑已适配。

## 查看器删除键 + 全队列进度（2026-12-19 下午）

- 内置看图器新增 **删除** 按钮与 **Delete** 键（窗口级快捷键，焦点在按钮/滚动区也生效）：确认后把当前图片和同名 `.json` sidecar 移到回收站；只删当前这一张，不删关联原图/超分图；删完自动显示下一张，删最后一张后关闭。图库/单图调用方在查看器关闭后自动清理失效索引并刷新结果；误删可从 Windows 回收站恢复。
- 项目队列底部新增 **全队列进度条 + 标签**（对应原红框空区）：按所有勾选项目的总张数计算，累计已完成项目 + 当前项目进度 + 后续项目当前张数，显示 `全队列：done/total（第 x/y 个项目）`；完成显示 `全队列：完成 total/total`，停止显示 `全队列：已停止 done/total`。队列运行中编辑后续项目张数时，下次进度刷新会动态重算总数；不影响原有当前项目进度条。
- 说明：队列进度按“张”计；当前项目自己的进度仍在生成按钮旁；两者各自独立。

## 索引拆分：增量刷新 + 全量重建（2026-12-19 下午）

- 图库页原「刷新/重建索引」拆成两个按钮：**增量刷新**（默认日常用）和 **全量重建**（首次/索引损坏/去重修复用）。
- 增量逻辑：读取现有 DB 行；文件的 `size + mtime` 未变、且 sidecar 未新于上次 `indexed_at` → 直接复用记录，**不读盘、不重新哈希**；只重读新增/修改/删除和 sidecar 变动的文件；配置里的项目/角色名或 `项目别名.json` 变化时，重读全部元数据但复用已有 sha256；去重、优先超分、`derived_from` 映射规则不变；最后一次性重写索引（`mode=incremental`，统计含 `reused/refreshed/structure_changed`）。
- 性能实测（本机 2796 张、约 7GB）：首次增量（旧索引升级，需重读元数据）**约 1.1–1.2s**；之后无变化 **约 0.3s**；全量重建 **约 7.9s**；此前全量约 8–14s。
- `default_roots()` 增加 `output_2x` 旁路目录（如 `ComfyUI/ComfyUI/output_2x` 及其子目录），避免此前约 467 张超分图在重建/增量时被漏掉。
- 增量标签会显示：扫描/复用/重读/去重后/重复/用时；首次升级或配置变化时注明“已重读元数据”；全量重建单独显示。
- 保留全量重建作为兜底；两者共用 `_build_index()`，全量强制重新哈希与重读。

## 界面小修（2026-12-19 下午）

- 生成页“出图目录”一行新增 **打开文件夹** 按钮：创建（如不存在）并在资源管理器打开当前出图目录。
- 主窗口复选框统一为 **绿色=选中 / 白色=未选中**（角色“跑”、断点续跑等；之前角色卡片“跑”没吃到复选框样式，显示成系统默认白框）。
- 说明：角色“跑”的勾选状态与队列/角色栏一致；绿色填充不再依赖系统主题。

## LoRA 路径推导修复（2026-12-19 下午）

- `default_start_bat()` / `profile_lora_dir()` 改为从当前 profile 的 `start_bat` / `comfy_output` / `output_dir` 祖先目录推导，兼容 C 盘与 E 盘两套 ComfyUI 便携版；**E 盘 8189 环境不再错误使用 C 盘空的 LoRA 目录**。
- 本地 `配置.json` 两个 profile 补上 `start_bat`：C 盘 Animagine → `C:\Users\17797\Desktop\createpicture\ComfyUI\run_nvidia_gpu.bat`；E 盘 WAI → `E:\createpicture\ComfyUI\run_nvidia_gpu.bat`。
- 说明：LoRA 文件一直在 `E:\createpicture\ComfyUI\ComfyUI\models\loras`（12 个）；C 盘 `models\loras` 为空是正常的（没有给 Animagine 放 LoRA）。切到 8188 环境前需要把 LoRA 放到 C 盘目录或改用 8189。

## 删除图片 / 孤立 JSON 处理（2026-12-19）

- 索引仍只扫描图片，单独 JSON 永不被索引；`search_images` 跳过不存在路径。
- `prune_missing()`：打开图库/搜索/重建时自动清理“图片已删除”的失效 DB 行（含关联 LoRA 表）。
- 图库页新增 `清理孤立JSON`：只识别“图片已不存在”的 sidecar（按 schema 字段过滤普通 JSON），确认后移到回收站；只清 JSON、不动图片，不自动删，保留恢复可能。
- 超分勾选“完成后删除原图”时，原图 sidecar 一起移到回收站，避免产生孤立 JSON。
- 文档补充：删图片/删 JSON/误删恢复各自行为；超分图 JSON 不要删。

## 交互修复（2026-12-19）

- **队列运行时可查看/编辑其他项目**：不再禁用项目下拉、角色栏、跳转和提示词/张数编辑；切换项目时角色栏跟随，队列行人数/张数实时刷新；队列列表顺序、`+项目/-项目`、`开始队列` 在运行中锁定。当前项目跑完切下一个前会先保存正在编辑的内容。
- **图库默认列表 + 时间排序**：空条件直接列出图片（当时上限 500，后续已取消）；新增“排序：时间最新在前 / 时间最早在前 / 文件名 A→Z”和“时间”列；固定列宽 + 暂停重绘，500 行从约 38s 优化到约 0.1–0.2s。
- **搜索筛选跟随配置**：项目/人物/模型下拉合并当前配置与索引；新建项目、角色即使没出图也会出现；切到图库页或打开查图时自动刷新并保留已选值。
- **按钮启用状态修正**：图库底部“查看详情 / 跳到人物 / 打开图片”仅在选中结果行后启用；“开始队列”仅在至少勾选一个项目时启用。

## 公开整理版（2026-12-19）

- 整理公开仓库：移除 iCloud 自动上传（`upload_icloud.py`、上传 UI/配置/命令行逻辑）与失效的 `双击-批量抽卡.bat`（依赖未入库的 `batch_gen.py`）。
- 清理个人绝对路径与账号目录，默认路径改为相对程序目录；图库默认扫描改由配置/程序目录推导。
- 重写 `README.md`、`项目文档.md`、`使用说明.txt`；新增本更新记录与打码预览图。
- `配置.example.json` 更新为当前结构并改成 SFW 示例；移除上传字段，加入角色 `enabled`、`project_loras` 示例。
- `preview/` 新增 3 张打码演示截图（NSFW 提示词 / 项目名 / LoRA / 本地路径已遮挡）。
- 公开文档不再包含个人项目名、提示词、统计、路径与私有数据。

## 功能版本记录

### 单窗口 + 项目队列

- 主窗口顶部三标签页：`生成 / 队列`、`查图 / 图库`、`超分 / 分类`；查图与超分从独立窗口改为嵌入页面。
- 项目队列：勾选/拖动排序、开始/停止队列、自动切项目并加载每项目 LoRA、空项目跳过。
- 项目角色栏：点队列项目行展开；角色 `跑/不跑`、张数、全跑/全不跑；写回项目并同步主界面和队列统计。
- 队列拖拽改为鼠标事件驱动重排，拖到列表外不丢项目；复选框选中绿、未选中白。

### 查图 / 图库 / 看图器

- sidecar 元数据 + SQLite 图库索引 + 内容哈希去重 + 旧 PNG `prompt` 回填。
- 搜索：Prompt、LoRA 组合、Seed、项目、角色、模型；单图反查与跳转。
- 优先超分版：搜索/打开优先超分图，原图折叠回退；详情显示 `派生自/超分`。
- 内置看图器：缩放/1:1/适应/Ctrl+滚轮/滚动；`←/→` 翻页、`Esc` 关闭、`+/-`/`0`/`1`；窗口级快捷键。
- 旧项目名别名：`项目别名.json`。

### 超分与元数据

- waifu2x 批量超分 2×/4×/8×、降噪、跳过已有、原图移回收站。
- 超分图继承原图元数据，写 `derived_from` 与 `upscale`，并写入图库。
- 图库表新增 `derived_from` / `derived_from_name` / `is_upscale` / `upscale_json` 字段与 schema 迁移。

### 生成 / 项目

- 项目 → 角色卡片；正/负提示词、张数、`跑/不跑`、拖动排序、项目/角色改名。
- 断点续跑；停止 / 彻底停止；人物排序时进度重映射。
- 每项目 LoRA 记忆（`profiles[].project_loras`）；切项目/环境自动恢复；LoRA 备注与预览。
- 出图文件名 `项目序号_角色名_序号.png`；统计计数器。
- 旧项目名归一化（按项目序号/别名）；`项目别名.json` 本地映射。

### 人体初筛

- DWPose 133 关键点风险评分；CSV + 疑似/无法判断文件夹；与超分页的 AI 分类共用缓存。

## 更早

- 初始版本：PySide6 批量生图、项目/人物提示词管理、断点续跑、模型环境切换、自定义输出目录、waifu2x、2K/图生图工作流、DWPose 初筛。
