# createpicture

一套本地的 **ComfyUI 二次元出图工作台**（Windows / NVIDIA，推荐 8GB+ 显存）：
在 ComfyUI 便携版外面封了一层 PySide6 图形界面，把“项目 → 角色 → 批量抽卡 → 断点续跑 → 队列 → 超分 → 图库 / 反查 → 看图”串成一套顺手的本地工作流。

> 个人自用 / 折腾向项目，不是商业产品。仓库**不含模型、ComfyUI 本体或 NSFW 内容**；预览图/示例成图使用 SFW 示例，UI 截图只遮挡队列里的敏感项目名与本机路径，示例配置使用 SFW 提示词。
>
> 工具本身不限制生成内容，请自行遵守所在地法律、模型许可和发布平台规则；请勿用其生成或传播违法、侵权或涉及未成年人的内容。

**快速链接：** [预览图](#预览) · [示例成图](#示例成图) · [三件套示例](Krea2三件套_Grok宫殿示例.md) · [Agent 操控教程](AGENT操控教程.md) · [开发交接](开发交接.md) · [项目文档](项目文档.md) · [使用说明](使用说明.txt) · [更新记录](CHANGELOG.md) · [问题反馈](https://github.com/chang-nagato-meng/createpicture/issues) · [GitHub 仓库](https://github.com/chang-nagato-meng/createpicture)

![主界面：生成 / 队列 / Krea2 / 每步 ETA（敏感队列项目名已遮挡）](preview/01-main-masked.png)

<p align="center"><sub>演示截图（2026-12-23 新版）：仅对队列中的敏感项目名和本机路径做模糊遮挡，SFW 提示词保留可见。</sub></p>

## 预览

| 生成 / 队列 / Krea2 | 查图 / 图库 | 超分 / 分类 |
|---|---|---|
| ![生成与队列](preview/01-main-masked.png) | ![图库搜索](preview/02-library-masked.png) | ![超分](preview/03-upscale-masked.png) |

更多说明在 [`preview/README.md`](preview/README.md)；预览仅展示 SFW 示例，队列敏感项目名与本机路径已遮挡。

## 示例成图

Krea 2 官方 13G + **极光旧梦 1.3（0.90）+ 写实增强 3.1（0.90）+ Z3Z4（0.40）**；角色 Grok；`3440×1440`（21:9）/ 8 步 / CFG 1.0 / seed `1286639885`。完整提示词、来源和复现步骤见 [Krea2 三件套 · Grok 宫殿示例](Krea2三件套_Grok宫殿示例.md)。

![Grok 宫殿示例：Krea2 三件套](preview/04-grok-palace.jpg)

<p align="center"><sub>示例成图（SFW）：三件套 + Krea2 官方 13G；LoRA 权重不随仓库分发，来源见示例文档。</sub></p>

## 当前功能总览（2026-12-25 晚）

一句话：**一个窗口里完成“项目/角色 → 批量生成 → 队列混跑 → 图库反查 → 超分分类”**。

- **项目体系**：单人项目（多角色卡片，各自正/负提示词、张数、`跑/不跑`）；双人项目（一个项目内多组“双人人物”，每组独立场景/左右 prompt/张数/构图/跑不跑；项目级 LoRA 共享，RS 模式下左右角色可各挂一个角色 LoRA）。
- **Anima Base v1.0 环境**：C 盘 8188 新增独立 Anima 环境，使用 `UNETLoader + CLIPLoader(Qwen 3 0.6B, stable_diffusion) + VAELoader(Qwen Image VAE)`，Anima LoRA 走 `LoraLoaderModelOnly`；默认 1024×1024 / 30 步 / CFG 4 / `er_sde+simple`。每个环境独立记住宽高/步数/CFG，切回 SDXL 环境恢复原值。Anima 双人只支持“合并提示词”，RS/左右角色 LoRA 会明确拦截。
- **Krea 2 环境**：新增两个 profile：“Krea 2 官方 13G”和“Krea 2 Cat Tower 小模型”；使用 `UNETLoader + CLIPLoader(type=krea2, qwen3vl_4b_fp8_scaled) + VAELoader(qwen_image_vae) + LoraLoaderModelOnly`。官方版默认 8 步 / CFG 1.0 / `euler+simple`；Cat Tower 默认 12 步 / CFG 1.0 / `er_sde+simple`。Krea2 双人只支持合并提示词，RS/分区按合并处理，RS 会在启动前拦截。
- **LoRA 按模型分类**：按 safetensors metadata / 文件名 / 键名识别 `Anima` / `Krea 2` / `SDXL/Illustrious` / 其他；Anima、Krea2、SDXL 三个家族严格隔离，弹窗和生成前都会按当前引擎过滤。Krea2 识别 `transformer.*` / `text_fusion`，不会把 SDXL 的 `transformer_blocks` 误判成 Krea2。
- **显存卸载启动模式**：LoRA 行新增复选框，勾选后下次自动启动 ComfyUI 走低显存脚本（当前 C/E 支持 `--lowvram --disable-smart-memory --reserve-vram 2 --cpu-vae --cache-none`；切换后需重启 ComfyUI），不勾选按正常启动；状态保存为 `low_vram_launch`。
- **每步 / 整批 ETA**：进度条内显示 `%p% · 本图还要多久：MM:SS（x/y 步）`，按 ComfyUI WebSocket 的每步耗时估算；上方显示整批 `已进行 / 还剩`（按本次已完成图片平均耗时）。采样完成显示“收尾中…”，保存完成显示“已完成”。
- **预设分辨率**：模型栏右侧下拉包含“无”和 1024×1024 / 1280×720 / 1536×1024 / 1920×1080 / 2048×1024 / 2048×1152 / 2560×1080 / 2560×1440 / 3440×1440 / 1080×1920 / 1440×2560 / 2048×2048；预设优先于上方宽高，选“无”则用上方值。
- **队列**：勾选项目混跑、拖动排序、全队列进度；队列运行中仍可编辑其他项目；**点队列项目行，右侧出现编辑面板**（单人=角色，双人=人物组），直接改张数/跑不跑、全跑/全不跑，立即保存；**“结束后进行”**：当前生成还没结束时点一下，结束后自动开始已勾选的项目队列（再点取消；没在生成时点=直接开队列）。**模型/环境、预设分辨率、自定义宽高、步数、CFG 都按项目保存**；队列切到每个项目时自动切到该项目自己的设置，不再所有项目共用当前这一套。
- **项目级预设分辨率**：每个项目独立记住自己的预设分辨率和宽高（预设选“无”时用宽高，比如图 2 那种 1344×768 / 2048×1152）；不是全局共用；新建项目继承当前设置，之后各改各的。
- **双采样项目（WAI→Krea2 等）**：`＋双采样` 新建；①首采（文生图）→ ②二采（img2img）。两阶段可各自选模型/环境、正/负提示词、LoRA、预设/自定义宽高、步数/CFG、denoise，顺序任意；默认 WAI（E盘 8189）→ Krea2（C盘 8188），二采 denoise 0.45。首采图会自动上传到二采 ComfyUI 并按二采宽高缩放；两个 ComfyUI 可以不同服务器，程序会先释放另一端模型。队列/项目队列同样支持，输出 `项目序号_双采样_序号.png`，sidecar 带 `dual` 两阶段记录。
- **独立图生图 / 二采（Krea 2 img2img）**：顶部新增 **图生图** 按钮（紫粉双画框 + 金色星芒图标，`preview/img2img_icon.png`）。选一张已有图（默认最新出图，可拖入/选择），沿用当前项目提示词与 Krea 2 LoRA，选 Krea 2 环境、denoise（默认 0.30）、张数/种子，跟随原图尺寸或自定宽高；不新建项目、不进项目队列，结果直接写进 `出图`，命名 `NN_二采_原图名_序号.png`。sidecar 顶层 `source:"img2img"` + `img2img` 块记录原图/denoise/参数；运行前会释放另一端 ComfyUI（如 E 盘 WAI）模型；生成/队列期间按钮禁用。
- **双采样限制**：固定两阶段，二采是 img2img；不做 mask / inpaint / ControlNet；二采 denoise 0–1（建议 0.25–0.60）；①提示词必填，②留空会自动用①；两阶段共用一个数量/种子；LoRA 按各自环境家族过滤；C/E 两个 ComfyUI 共用一张显卡，8GB 卡 lowvram 会慢。
- **双人项目**：合并提示词默认（左右并排/上下叠放构图提示），**RS 区域采样**支持左右各自角色 LoRA（需在 ComfyUI 安装 RS MultiCharacter Sampler 节点），左右分区为实验项；上下叠放不保证；`＋人物/删除人物/切换人物`；输出和 sidecar 带组信息。
- **LoRA**：按“环境+项目”记忆、多 LoRA 叠加、强度、备注、预览缩略图、拖动排序（顺序存本地 LoRA整理.json，并决定生成时 LoRA 链顺序）；按模型家族自动分类并在弹窗/生成时过滤（Anima 只显示 Anima LoRA，Krea2 只显示 Krea2 LoRA，SDXL/Illustrious 只显示 SDXL LoRA）；手部/肢体修正 LoRA 可手动选（本地模型不入库）。
- **LoRA 默认强度**：`配置.json` 的 `lora_default_weights` 可按文件名单独指定默认强度（选中新 LoRA 时自动填入，已有项目/角色强度不变）；例如 Krea2 三件套可设 0.90 / 0.90 / 0.40，不再统一 0.8。
- **防丢配置**：单实例锁、自动备份 `配置.json`（保留 60 份）、重启保留双人项目和角色/人物组启用状态、项目右键两步删除。
- **图库 / 元数据**：每图 sidecar、SQLite 索引（增量/全量）、搜索/反查/优先超分版/内置看图器、**分辨率筛选按钮**、**收藏 / 仅收藏筛选**、**随机排序**、旧项目别名、孤立 JSON 清理。
- **额外图库扫描目录**：`配置.json` 的 `library_extra_dirs` 可填多个目录（如桌面整理后的 `02_图片`）；图库搜索/全量重建会一并扫描，用于整理桌面后补回旧图与收藏命中。默认仍自动扫各 profile 的输出目录。
- **超分 / 分类**：waifu2x 批量超分 + 元数据继承；DWPose 疑似姿态分类；独立人体初筛工具。
- **验证边界**：手部/肢体 LoRA 只辅助、不保证；双人特征互串不能根治；RS 区域采样已接入（每侧一个角色 LoRA），通用工作流导入、三人以上和强互动/复杂姿势仍未支持。

> 预览图为 **2026-12-23 新版界面**：生成页已包含 Krea2、显存卸载、每步 ETA 与预设分辨率；图库/超分页同步更新。预览仅遮挡队列敏感项目名与本机路径，其余为 SFW 示例内容。

## 这个工具适合谁

- 已经装好 **ComfyUI** 和一个可用的 SDXL 检查点，能出单张图，但每次跑多个角色 / 多个项目都要手动切提示词、改数量、盯进度；
- 想用“项目 → 角色”的方式管理图，不希望每个角色都维护一份 ComfyUI 工作流；
- 需要断点续跑、失败重试、按项目记住 LoRA、批量超分、出图后能反查 Prompt / Seed / LoRA；
- 能接受本地部署和少量配置（需要自己准备 ComfyUI、模型和 LoRA）。

**不适合：** 完全没装过 ComfyUI 的纯新手（仓库不提供一键安装/模型下载）；需要任意工作流 JSON 导入、Flux/其他分离式模型或多检查点流水线的用户（当前支持单检查点 SDXL、Anima Base v1.0、Krea 2 Turbo/Cat Tower 固定结构，见“已知限制”）。

## 功能

### 生成

- **项目 → 角色卡片**：每个角色维护 正/负提示词、张数、`跑/不跑` 开关；支持添加/删除、改名、拖动排序、一键清空。
- **局部重绘（框选）**：工具栏 `局部重绘`；选图后在预览上拖动框住要重绘的区域，只重绘框内，**框外逐像素保持原样**。框内会裁出、放大到 768–1536 长边，用 Krea 2 img2img（denoise 默认 0.60）重绘后羽化贴回；自动沿用原图 sidecar 的提示词、LoRA 与环境；输出 `项目序号_局部重绘_原图名_序号.png`，sidecar `source:"local_redraw"`，不新建项目、不进队列、不改进度断点。提示词只写框内内容；框选过大或 denoise 过高会把周围纸包/衣料一起改；结果另存，不覆盖原图。窗口可拖拽缩放/最大化/全屏（双击图片也可切换）；默认源图跳过 `_预览_`；框内步数可调；Krea2 手部仍是弱项，可能只出四指，建议多抽几版或改用手部 LoRA/SDXL 环境。
- **双人项目（Phase 2，RS 区域采样）**：`＋双人` 新建；一个项目可放多组“双人人物”（`＋人物` 新建、`删除人物`、`跑/不跑`、下拉切换）；每组独立保存场景/负面/左+右 prompt/张数/布局/构图/左区占比/场景权重/角色 LoRA，项目 LoRA 共享。布局有三档：默认“合并提示词”（场景+左+右合成全局 prompt）；“RS 区域采样”（WAI/Illustrious 测试通过：共享场景单独传，左右/上下各自区域，左右角色可各挂一个角色 LoRA；需当前 ComfyUI 安装 RS MultiCharacter Sampler 节点）；“左右分区（原生实验）”（ConditioningSetAreaPercentage，易裁成特写，不推荐）。“构图：自动/左右并排/上下叠放”仍控制左右/上下区域或追加提示。双人项目 `kind:"multi"`，可加入队列混跑；队列行显示 `双人N组/M张`；点队列行可在右侧“项目人物（双人）”面板改每组张数/跑不跑；RS 模式左右角色 LoRA 写入 sidecar 的 `loras`（带 `role:left/right`）及 `multi.groups`；左右角色 LoRA 用按钮打开和图库 LoRA 选择一样的预览弹窗（单选，可看预览/备注/强度）。输出名 `项目序号_左名×右名_序号.png`；不支持三人以上（Phase 2 仍未做）。重启保留逻辑不变（已修复此前降级/丢启用状态问题）。
- **防覆盖/备份**：新版启动时加**单实例锁**（已有新版窗口时第二开会被拒绝）；每次保存配置前/启动时自动备份当前 `配置.json` 到 `配置备份/`（保留最近 60 份，已 gitignore），误覆盖时可将某份备份复制回 `配置.json`。**旧版 exe 不认锁**，仍可能覆盖配置；请只开新版并关闭所有旧窗口。
- **项目删除**：项目下拉框/项目队列条目**右键 → 删除项目**；`－项目` 同入口；均两步确认（默认 No）；只删项目配置/队列项/LoRA 记忆，不删已生成图片；运行/队列中禁止删除。
- **队列行编辑**：点项目队列行，右侧出现编辑面板；单人项目是“项目角色”（每个角色 `跑/不跑` + 张数），双人项目是“项目人物（双人）”（每个人物组 `跑/不跑` + 张数）；都支持全跑/全不跑、摘要和即时保存同步队列。
- **手部/肢体 LoRA / 单人默认**：E 盘 loras 已放 `Better-Hands-IL`（触发 `hand`，0.55–0.7）、`fingers_adjuster_illustrious2.0stable_v1.0`（Fingers adjusters 2.0；WAI v17 基座是 Illustrious 0.1，兼容性需实测）与 `highresbodyfix_v1`（Better Anatomy at High Resolutions，Noob 系高分辨率人体修正，48 张训练；可能影响画风）。**单人项目的项目级 LoRA 弹窗新增「默认」框**：绿色=默认选中，白色=未选中；默认项对所有单人项目生效，普通勾选只对当前单人项目生效；每行默认/普通只能选一个。初始默认为 `fingers_adjuster_illustrious2.0stable_v1.0` ×0.55 + `highresbodyfix_v1` ×0.55（当前环境存在时），可在弹窗修改；双人项目不显示默认框、原有 LoRA 逻辑不变。手部/肢体 LoRA 只辅助，不保证；肢体优先调分辨率/CFG。
- **出图目录**：一行里可直接“打开文件夹”（不存在会自动创建）、“选择...”改目录、“恢复默认”回 profile 默认；只读路径框显示最终落盘位置。
- **项目队列**：右侧队列勾选要连跑的项目，按住条目上下拖动排序；`开始队列` 后自动切项目、加载该项目在当前环境记住的 LoRA，逐个跑完。空的/全禁用的项目自动跳过。**队列运行中仍可切换项目查看/编辑其他项目**（提示词、张数、角色开关、LoRA）；队列列表顺序、增删项目和开始队列会锁定，避免跑一半改乱队列。双人项目也可勾选进队列、与单项目混跑（队列行显示 `双人N组/M张`）。队列上方有 **`结束后进行`**：当前生成/当前人物还没结束时点它，当前任务正常结束后自动开始已勾选的项目队列（按钮变为“已安排·点击取消”，再点取消；当前没在生成时点=立即开始队列；按点击时/开始时的队列勾选与顺序执行）；按停止/彻底停止或生成异常结束会自动取消安排。队列底部有**全队列进度条**：累计已完成项目 + 当前项目 + 后续项目张数，显示全队列 done/total 和当前是第几个项目；完成/停止会保留结果。
- **项目角色栏 / 项目人物（双人）**：点队列里的项目行，右侧展开编辑面板；单人项目是“项目角色”（每个角色 `跑/不跑` + 张数），双人项目是“项目人物（双人）”（每个人物组 `跑/不跑` + 张数）；都支持 `全跑/全不跑`、摘要、即时保存并同步队列计数。主界面卡片/多组编辑器和面板双向同步；队列运行中切换项目下拉时面板跟随。
- **断点续跑**：每完成一张记录进度，重开自动跳过已完成；`断点续跑` 可开关。
- **角色级种子**：每个角色卡的 `种子` 输入框（双人项目在每组人物行）留空 = 每张随机；填 `0–2147483647` = 该角色/组的固定基准 seed，按本角色/组的张数依次 +1（第 1 张为该值，第 2 张 +1…）；实际 seed 写入图旁 sidecar。固定 seed 会加入该角色任务的断点续跑 key（`|seed=N`），换 seed 不会被旧完成记录跳过；顶部不再有全局种子。
- **停止 / 彻底停止**：`停止` 中断当前任务并清空 ComfyUI 队列、保留断点；`彻底停止` 额外清除当前项目在当前环境的断点。两者都会让项目队列停下。
- **模型环境切换**：一个下拉切换多套 ComfyUI / 检查点 / 服务器 / 启动脚本；支持自动拉起 ComfyUI（配置了 `start_bat` 时）。每个 profile 可保存自己的宽高/步数/CFG；切到 Anima 自动恢复 1024×1024 / 30 / CFG 4，切到 Krea 2 官方恢复 8 步 / CFG 1.0 / euler，Krea 2 Cat Tower 恢复 12 步 / CFG 1.0 / er_sde，切回 SDXL 恢复原值。
- **释放显存**：LoRA 行 `选择...` 左边有 `释放显存` 按钮；点击向已配置的 C/E ComfyUI 发送 `/free`，卸载模型并清空显存。生成或队列运行中会提示先停止。
- **显存卸载启动模式**：同一行新增 `显存卸载` 复选框；勾选后下次启动 ComfyUI 使用低显存脚本，不勾选按正常启动。切换后重启 ComfyUI 才生效。
- **LoRA**：按「环境 + 项目」分别记住选择；支持多个叠加、强度、备注、预览缩略图；**拖动左侧 `≡` 可排序**（顺序存本地 `LoRA整理.json`，下次打开保留，勾选的 LoRA 按此顺序写入生成配置）；生成时自动串到 CheckpointLoader 后面。LoRA 目录按该 profile 的 `start_bat` / `comfy_output` 推导到对应 ComfyUI 的 `ComfyUI\models\loras`（C/E 两套便携版各自独立）。
- **自定义出图目录**：新图从 ComfyUI 输出目录移动到你指定的目录；文件名规则为 `项目序号_角色名_序号.png`。
- **统计**：累计张数 / 今日张数 / 平均耗时 / 约每小时张数。
- **本次生成倒计时**：进度条右侧新增 `已进行 … / 还剩 …`。剩余时间只按**本次运行**已完成图片的平均耗时估算（不是“累计/今日”的绿字平均）；不足 60 分钟显示 `MM:SS`，满 60 分钟显示 `X天 X小时 X分钟 X秒`；开始新项目/重跑时重新计时。
- **本图每步 ETA**：进度条内按 ComfyUI WebSocket 的每步进度与耗时显示 `本图还要多久：MM:SS（x/y 步）`；首步“计算中…”，采样结束“收尾中…”，保存完“已完成”。VAE 等收尾时间不包含在采样步 ETA 内。
- **预设分辨率**：模型栏右侧下拉，含“无”和多个常用分辨率；预设优先于顶部宽高，选“无”时用顶部宽高。

### 查图 / 图库

- 每张新图生成时同时写同名 `.json` sidecar（Prompt、Negative、Seed、模型、LoRA、参数、项目/角色、启用状态来源）。
- `图库索引.sqlite` 是**可丢弃的派生缓存**：可随时刷新/重建；旧图从 PNG 内嵌的 `prompt` 元数据回填。
- **两个索引按钮**：`增量刷新`（日常用：未变文件直接复用，不读盘、不重新哈希，只处理新增/修改/删除、sidecar 变化、项目/角色/别名变化）与 `全量重建`（首次建库、索引损坏、去重修复；会重新哈希全部图片，较慢）。打开图库/搜索时也会自动清掉已删图片的失效行。
- 支持按 Prompt 关键词、LoRA 组合、Seed、项目、角色、模型、**分辨率**搜索；**不填条件时列出全部可见图片**，按条件可缩小范围；分辨率用筛选栏的 **`分辨率`** 按钮：弹出索引里出现过的 W×H（带张数，**原图和超分后的尺寸都会列出**，如 1720×720、3440×1440、3136×1344、3136×1440），选后按当前图片实际尺寸筛选（超分图 = 生成尺寸 × `upscale.scale`），选“任意分辨率”清除；旧图没有尺寸参数的只在“任意”下可见；结果按文件时间排序（最新在前 / 最早在前 / 文件名 A→Z），也可勾选筛选栏最右侧的 **`随机排序`** 打乱当前筛选结果（取消后恢复上方排序；随机勾选时排序下拉暂时禁用）；表格含“序号”（1..N）与“时间”列。注意：有可用超分版的原图会按“优先超分”规则折叠，所以“可见张数”可能小于索引总数，结果上方会注明。筛选栏勾选 **`仅收藏`** 只显示收藏图（图片列前带 `★`）；收藏在看图器里点“收藏”或按小键盘 5 切换。
- **筛选选项自动跟随配置**：搜索里的“项目 / 人物 / 模型”下拉会合并当前 `配置.json` 与图库索引；新建的项目、角色即使还没出过图也会出现（切换回图库页或点“查图/图库”时刷新）。
- 结果表选中一行后“跳到人物 / 打开图片”才会启用；双击表格行仍可进入单图详情；单图反查、匹配当前项目、跳到对应角色、复制 Prompt / Seed。
- **优先超分版**：有可用超分图时，搜索/查看器默认优先显示超分图，原图折叠隐藏；没有超分图时回退原图。
- **旧项目名别名**：本地 `项目别名.json` 把历史项目名映射到当前项目名（该文件不入库）。
- **内置看图器**：按结果顺序上一张/下一张，窗口可缩放/最大化，支持 适应窗口 / 1:1 / 放大 / 缩小 / Ctrl+滚轮 / 滚动；**无边框仅图片全屏**（点“全屏”/双击图片/`F11` 切换，`Esc` 退出全屏）；方向键 `←` `→` 翻页、`↑` `↓` 放大/缩小、`Esc` 关闭、`+` `-` 缩放、`0` 适应、`1` 1:1（按钮或滚动区有焦点也生效）；**NumLock 关**时数字小键盘 `8/4/6/2` 当方向键平移图片（8 上 / 4 左 / 6 右 / 2 下；NumLock 开时这些键不动作，与多数软件一致）；**收藏**：顶部 `☆ 收藏` 按钮或小键盘 `5`（NumLock 关；开时不动作）收藏/取消当前图，收藏后变 `★ 已收藏`（原图与超分版算同一张）；`Delete` 键或“删除”按钮**直接**把当前图片+同名 JSON 移到回收站（不弹确认、忽略按键连发，只删当前一张，不删关联原图/超分图；误删可从回收站恢复）；另有“用系统看图器打开”；顶栏“查看详情”会关闭看图并跳到当前图的单图详情（Seed / Prompt / LoRA）。**自动播放**：顶部第二行有 `▶ 自动播放` 按钮和 `播放间隔`（秒，默认 3.0）；数字小键盘 `7` 向左/上一张播放、`9` 向右/下一张播放；播放中任意按一次 `7` 或 `9` 停止（NumLock 开/关都支持，焦点在间隔框里也生效）。

### 超分 / 分类

- **waifu2x 批量超分**：2×/4×/8×、降噪、跳过已有输出、可选将原图移到回收站；输出默认在 `<源文件夹>/超分/原名_2x.png`。
- **图库联动 / 全图库**：超分页状态行有 `分辨率：` 筛选；顶部 `打开文件夹` 打开当前目录，`全图库` 按当前分辨率从图库索引取出全部匹配图片（不做优先超分折叠，含已超分图和有超分版的原图，可继续重复超分，如 3440×1440 → 6880×2880；菜单张数与结果一致）并全选。全图库模式下输出目录留空 = 每张图写到各自 `<原图目录>/超分/`（原图已在 `超分` 目录则直接放该目录），填了目录则统一输出；`AI 分类` 仅文件夹模式可用。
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
2. 准备一个 SDXL 检查点，放到 `ComfyUI/ComfyUI/models/checkpoints/`（示例用 Animagine XL 4.0 或 WAI-illustrious v17；模型不随仓库提供）；如需 Anima，另放 `anima-base-v1.0.safetensors` 到 `models/diffusion_models/`、`qwen_3_06b_base.safetensors` 到 `models/text_encoders/`、`qwen_image_vae.safetensors` 到 `models/vae/`，Anima LoRA 放 `models/loras/`（三个 Anima 文件也会在配置里声明，见 `配置.example.json`；模型不随仓库提供）；如需 Krea 2，另放 `krea2_turbo_fp8.safetensors`（官方 Turbo）或 `krea2_cat_tower_turbo_int4_convrot_v1.0.safetensors`（Cat Tower）到 `models/diffusion_models/`、`qwen3vl_4b_fp8_scaled.safetensors` 到 `models/text_encoders/`、`qwen_image_vae.safetensors` 到 `models/vae/`，Krea2 LoRA 放 `models/loras/`；
3. 把 `配置.example.json` 复制为 `配置.json`，按本机路径改 `profiles` 里的 `comfy_output` / `output_dir` / `start_bat` / `checkpoint`；
4. 在 ComfyUI 的便携 Python 里安装 GUI 依赖：`ComfyUI\python_embeded\python.exe -m pip install PySide6`；AI 分类另需 `rtmlib onnxruntime opencv-python-headless`；超分需要 `waifu2x/waifu2x-ncnn-vulkan.exe`（见[相关链接](#相关链接与致谢)）；双人 RS 区域采样需要在当前 ComfyUI 的 `custom_nodes` 安装 [RS MultiCharacter Sampler](https://github.com/raspie10032/ComfyUI_RS_MultiCharacter_Sampler) 并重启 ComfyUI（Python 3.11+；本机 E 盘 WAI 环境已验证，C 盘未装时启动前会提示）；
5. 运行 `python gui.py`（或双击打包好的 exe / `双击-批量生图.bat` 使用命令行版）。

### 2. 第一次跑

1. 顶部选项目 / 环境，填好角色卡片的提示词和张数；
2. 右上角 `超分` 切到“超分 / 分类”页可先进行超分/分类，`查图 / 图库` 切到图库页；
3. 需要连续跑多个项目：在右侧队列里勾选项目、拖好顺序，点 `开始队列`；
4. 想只跑某个项目的部分角色/双人人物组：点队列里的项目行，在右侧面板勾选/改张数（单人=角色，双人=人物组）。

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
├─ preview/                预览图（敏感队列名与本机路径已遮挡）
├─ 工作流/                 手动用的 01-文生图 / 02-图生图 / 03-2K放大
├─ 人体初筛/               pose_screen.py + 使用说明 + bat
├─ 双击-批量生图.bat       命令行版启动脚本（auto_gen.py）
└─ .gitignore
```

运行时会生成（**不入库**）：`ComfyUI/`（便携版+模型）、`waifu2x/`、`出图/`、`待上传/`、`配置.json`、`配置备份/`（自动备份，保留 60 份）、`批量进度.json`、`生图统计.json`、`图库索引.sqlite`、每张新图旁边的 `.json` sidecar、`项目别名.json`、`LoRA备注.json`、`LoRA预览/`、`LoRA整理.json`、`图片收藏.json`、`*.exe`。

## 数据与元数据

- **sidecar**：新图旁边的同名 `.json`，可在缺 PNG 元数据时恢复 Prompt/Seed/LoRA 等信息；超分图的 sidecar 额外带 `derived_from` 与 `upscale`。
- **图库索引**：`图库索引.sqlite`，派生缓存，可删除重建；路径/项目/角色来自配置、sidecar 和文件名。
- **删除图片 / JSON 的规则**：索引只扫描图片文件，**单独的 JSON 永远不会被当成一张图索引**。图片被删除或移走后，打开图库/执行搜索会自动清掉失效索引行，“增量刷新/全量重建”也会；对应 sidecar JSON 会留在磁盘但不会出现在搜索结果里。图库页有 `清理孤立JSON`，会先确认再把“图片已不存在”的 sidecar 移到回收站（只移 JSON，不动图片；不自动删，方便误删图片后从回收站恢复再重建）。超分勾选“删除原图”时，会把原图 sidecar 一起移到回收站。只删 JSON 保留图片时，图库/重建可从 PNG `prompt` 回填；但**超分图的 JSON 很关键**（waifu2x 输出本身没有 prompt/派生信息），不要手动删。
- **断点**：`批量进度.json` 的 `done` 记录以 `环境|项目|角色序号|第k张` 为键；双人项目以 `环境|项目|m<组序号>|第k张` 为键；支持人物排序后的进度重映射；彻底停止/强制清空按项目清断点。
- **统计**：`生图统计.json` 保存累计/今日与生成记录。
- **项目别名**：`项目别名.json` 是本地隐私文件（不入库），用于把历史项目名映射到当前项目名；新项目改名后可在 `项目别名.json` 追加映射并重建索引。

## 已知限制

- **只支持 Windows + NVIDIA**；显存建议 8GB+。4GB 卡可尝试 `--lowvram` 和更低分辨率，但速度/稳定性不保证。
- **需要先装好 ComfyUI 和模型**；仓库不包含模型、ComfyUI 本体、LoRA 和工作流所需的第三方节点。
- **模型结构限制**：SDXL 图由 `CheckpointLoaderSimple` + `LoraLoader` + `KSampler` 构建；Anima 图由 `UNETLoader + CLIPLoader(Qwen 3 0.6B) + VAELoader + LoraLoaderModelOnly` 构建；Krea 2 图由 `UNETLoader + CLIPLoader(type=krea2, Qwen3-VL 4B) + VAELoader + LoraLoaderModelOnly` 构建。目前支持固定结构的 SDXL/Illustrious、Anima Base v1.0、Krea 2 Turbo/Cat Tower；不支持任意工作流 JSON 导入、Flux 等其他架构；Anima/Krea2 双人 RS/分区未支持。
- **双人项目限制（Phase 2）**：默认“合并提示词”本质仍是单条全局 prompt；RS 区域采样使用 `RSMultiCharacterSampler`，每侧**一个**角色 LoRA，仍需加载独立 LoRA 注意显存/速度（两个不同 LoRA 会分别计算），且身份互串/多手多脚仍不能根治；RS 要求宽、高均为 16 的倍数，程序会自动就近取整（如 1720×720 → 1728×720）并在日志提示，sidecar 记录实际尺寸。`左右分区（原生实验）` 用 `ConditioningSetAreaPercentage`，SFW 实测容易裁成特写，默认不推荐。不支持三人以上、强互动/复杂姿势、通用工作流导入；上下叠放构图仅提示或 RS 区域，不保证不重叠/不错位。C 盘 ComfyUI 如未安装 RS 节点，使用 RS 模式会被程序拦截并提示。
- **没有一键安装器**；首次配置需要手动改 `配置.json`。
- **不包含 iCloud 自动上传**（旧版功能已移除，图片请手动上传）。
- 图库/队列/角色栏为单机单用户设计；没有多用户、权限与云同步。
- 预览图为 2026-12-23 新版 SFW 示例；只对队列中的敏感项目名和本机路径做模糊遮挡。替换截图时请确认 SFW，且不暴露 NSFW 内容、私有项目名或账号路径。

## 相关链接与致谢

- [ComfyUI](https://github.com/comfyanonymous/ComfyUI) · [ComfyUI Releases](https://github.com/comfyanonymous/ComfyUI/releases)
- [waifu2x-ncnn-vulkan](https://github.com/nihui/waifu2x-ncnn-vulkan)（超分）
- [RS MultiCharacter Sampler](https://github.com/raspie10032/ComfyUI_RS_MultiCharacter_Sampler)（双人 RS 区域采样；自定义节点，不随仓库分发）
- [rtmlib](https://github.com/Tau-J/rtmlib)（DWPose / RTMPose，AI 分类与人体初筛）
- [PySide6](https://pypi.org/project/PySide6/)（Qt for Python）
- [Animagine XL 4.0](https://huggingface.co/cagliostrolab/animagine-xl-4.0)（示例检查点；模型许可以模型页为准）
- [Anima Base v1.0](https://huggingface.co/circlestone-labs/Anima)（Anima 环境；模型许可以模型页为准）
- [GitHub 仓库](https://github.com/chang-nagato-meng/createpicture) · [Issues](https://github.com/chang-nagato-meng/createpicture/issues) · [预览图](preview/) · [项目文档](项目文档.md) · [使用说明](使用说明.txt)

## 隐私与内容

- 除 `preview/` 里的 SFW 示例成图外，仓库不包含任何人的 `配置.json`、生成图片、图库、统计、`项目别名.json`、LoRA 备注/预览或测试截图原图；预览图中的 SFW 提示词为演示内容。
- `preview/` 里的 UI 截图只对队列中的敏感项目名和本机路径做模糊遮挡；`04-grok-palace.jpg` 是 SFW 示例成图（不遮挡）；不包含 NSFW 内容；不要用未确认 SFW 的图片替换。
- 如果你基于本项目生成和分享内容，请自行确认模型许可、平台规则和年龄限制；不要生成或传播违法、侵权或涉及未成年人的内容。

## License

仓库当前未附带开源许可证。如需复用/分发，请先联系仓库作者确认授权；如果希望开放使用，建议补充 MIT / Apache-2.0 等许可证（尚未添加）。
