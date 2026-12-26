# Agent 操控 createpicture 教程

- 适用版本：2026-12-26 的 createpicture（`gui.py` 现行版，包含本教程与 `agent_run.py` 的提交）
- 目标读者：需要**无人值守**操作「批量生图」的 AI Agent / 自动化脚本
- 配套脚本：[`agent/agent_run.py`](agent/agent_run.py)
- 核心命令均在本机实测；批量循环示例与实测记录见第 9、13 节

> 一句话：**别去点 GUI。改 `配置.json`，用 `agent/agent_run.py` 离屏调用 app 自己的 worker，然后核对出图、LoRA 执行图和 sidecar。**

---

## 0. 一分钟版本

```powershell
$app   = "C:\Users\17797\Desktop\01_生图\批量生图工具"
$py    = Join-Path $app "ComfyUI\python_embeded\python.exe"
$agent = Join-Path $app "agent\agent_run.py"

# 1) 先确认 ComfyUI 在 8188
Invoke-RestMethod http://127.0.0.1:8188/queue

# 2) 只校验，不写配置、不连 ComfyUI、不生图
& $py $agent --dry-run --project 53

# 3) 跑已有项目（--project 是显示编号，从 1 开始；53 = 初音未来·月下樱庭）
& $py $agent --project 53 --result-json .\out.json

# 4) 跑一个临时新场景（自动追加项目；名字必须唯一）
& $py $agent `
  --name "初音未来·测试场景" `
  --char-name "初音未来" `
  --prompt-file .\prompt.txt --negative-file .\negative.txt `
  --width 5160 --height 2160 --steps 8 --cfg 1 --lora-set krea3 `
  --count 1 --timeout 2700 --result-json .\out.json
```

`agent_run.py` 会：校验 → 写配置（先备份）→ 离屏启动 app → 等出图 → 找新 PNG → 读 sidecar → 回查 ComfyUI `/history` 的实际 LoRA → 输出 JSON。
**以 `result.lora_match` 和 `exit_code` 为准**，别只看 PNG 有没有出现。

---

## 1. 先记住这 10 条铁律

1. **`cfg["project"]` 是 0 开始的索引；`--project` 是 1 开始的显示编号。** `project=49` → 显示 50 → 输出文件名以 `50_` 开头。
2. **只改顶层 `cfg["loras"]` 不保证 LoRA 生效。** 真正被 `start_run()` 用的是当前 profile 的 `loras`，它来自 `profiles[i]["project_loras"][项目名]`。必须同时写 `profiles[i]["project_loras"][名字]` 和 `profiles[i]["loras"]`，并用执行图核对。
3. **sidecar 里的 `loras` 不可全信。** 它按 cfg 记录；曾经出现过 sidecar 写 4 个 LoRA、实际执行图里 0 个 LoRA 的情况（见第 10 节）。以 ComfyUI `/history/<prompt_id>` 的 `prompt[2]` 为准。
4. **一个 GPU、一个 ComfyUI、一个 worker。** Agent 必须串行；不要同时开 GUI 自动跑 + 脚本跑，也不要在 ComfyUI 队列非空时抢跑（`agent_run.py` 会直接拒绝）。
5. **5K 很慢，不是卡死。** 5160×2160 + 3 LoRA 实测 16–28 分钟一张；8GB 显存贴上限，步时可能从 90 秒掉到 200 秒。给 `--timeout` 留 2700 秒以上。
6. **同一个项目想换提示词重跑，必须 `--no-resume` 或换新项目名。** 否则 `批量进度.json` 里同 key 已完成且文件存在，会直接“跳过（已完成）”。
7. **输出文件名由“项目显示编号 + 角色名 + 序号”决定，不是项目名。** 例：项目 53、角色 `初音未来` → `53_初音未来_001.png`；下一张 `_002`。
8. **改配置前先备份，且不要在 GUI / worker 正在跑时改。** `agent_run.py` 会自动备份到 `配置备份\配置_agent_*.json`。
9. **本脚本只支持单人项目。** `kind: multi` / `dual` 项目直接用会报错；需要多人请走 GUI 或单独扩展。
10. **ComfyUI 没开时 `agent_run.py` 会快速失败（exit 2），不会自动拉起。** 先用 `启动ComfyUI.lnk` 或下面的命令启动它。

---

## 2. 环境与目录

| 项 | 值 |
|---|---|
| 应用目录 | `C:\Users\17797\Desktop\01_生图\批量生图工具` |
| 入口（GUI） | `gui.py`（打包版是 `批量生图.exe`） |
| 专用 Python | `...\ComfyUI\python_embeded\python.exe` |
| 配置 | `...\配置.json`（UTF-8 BOM，app 用 `utf-8-sig` 读写） |
| 输出目录 | `C:\Users\17797\Desktop\出图`（`custom_output_dir`，当前值 `C:/Users/17797/Desktop/出图`） |
| 续跑状态 | `...\批量进度.json` |
| ComfyUI | `http://127.0.0.1:8188`，profile 3 = `Krea 2 官方 13G（C盘 · 8188）` |
| 备用环境 | profile 1 是 E 盘 8189；本机该端口当前不可用，别选它 |
| 脚本 | `...\agent\agent_run.py` |

**ComfyUI 启动**（和 app 自己拉起时相同的参数）：

```powershell
$comfy = "C:\Users\17797\Desktop\01_生图\批量生图工具\ComfyUI"
Start-Process -FilePath (Join-Path $comfy "python_embeded\python.exe") `
  -ArgumentList @("-s","ComfyUI\main.py","--windows-standalone-build","--lowvram","--disable-smart-memory","--reserve-vram","2","--cpu-vae","--cache-none") `
  -WorkingDirectory $comfy -WindowStyle Hidden
```

启动后确认：

```powershell
Invoke-RestMethod http://127.0.0.1:8188/queue
```

`agent_run.py` 运行前会检查 `/queue`；有 running/pending 就 exit 2。

---

## 3. 三种操作路径

| 路径 | 适用 | 说明 |
|---|---|---|
| **A. `agent_run.py`（推荐）** | 单人项目、单张/多张、新建场景 | 走 app 自己的 `start_run()`；保留命名、sidecar、状态、图库、统计；自动核对 LoRA |
| B. 自己写 Python 调 `gui.MainWindow` | 需要自定义流程/多项目/多人 | 见第 8 节最小骨架；核心和 A 一样 |
| C. 直接 ComfyUI `/prompt` | 只要图、不要 app 产物 | 快，但**没有**命名规则、sidecar、图库、续跑；需要自己拼 Krea2 图；不推荐 |

为什么不用 C：`auto_gen.build_krea2_graph` 已经封好了 UNET/CLIP/VAE、LoRA 链、采样器、`--cpu-vae` 参数；自己拼容易漏 LoRA 或改错 sampler。

---

## 4. 配置模型

### 4.1 顶层常用键

| 键 | 含义 |
|---|---|
| `project` | 当前项目索引，**0 起** |
| `profile` | 当前环境索引；Krea2 是 `3` |
| `width` / `height` / `steps` / `cfg` | 当前运行参数（启动时会从项目设置同步） |
| `preset_resolution` | `"无"` 表示用自定义宽高；不要设成别的预设 |
| `custom_output_dir` | 最终出图目录；当前 `C:/Users/17797/Desktop/出图` |
| `loras` | 顶层/旧工具用的 LoRA 列表；**不是**“项目 LoRA”的唯一来源 |
| `profiles` | 环境数组；每项有 `name/server/engine/loras/project_loras/...` |
| `projects` | 项目数组；见 4.2 |
| `resume` | 是否按 `批量进度.json` 跳过已完成 |
| `image_timeout_sec` | worker 等待单图的超时；当前 3600 |
| `custom_output_dir` 之外还有 `output_dir` / `synced_dir` / `library_extra_dirs` 等；日常不用改 |

### 4.2 项目对象

```json
{
  "name": "初音未来·月下樱庭",
  "profile": 3,
  "preset_resolution": "无",
  "width": 5160,
  "height": 2160,
  "steps": 8,
  "cfg": 1.0,
  "characters": [
    {
      "name": "初音未来",
      "prompt": "A cinematic 21:9 ultra-wide 5K anime fantasy illustration ...",
      "negative": "2girls, multiple girls, ...",
      "count": 1,
      "enabled": true,
      "seed": ""
    }
  ]
}
```

- `characters` 是**一个项目内的角色列表**；`name` 决定输出文件名里的角色名。
- `enabled: false` 的角色不会跑；`count` 是该角色的张数。
- `seed` 为空 = 随机；填 `"676176871"` 这类字符串可复现（多张时按任务派生，具体 seed 看 sidecar）。
- 项目里 **没有** `loras` 字段；LoRA 存在 profile 的 `project_loras[项目名]` 里（见第 5 节）。
- 只有单人项目能直接用 `agent_run.py`；`kind: multi` / `dual` 会被拒绝。

### 4.3 `profiles` 和 `project_loras`

```json
"profiles": [
  { "name": "Animagine XL 4.0（C盘 · 8188）", "engine": "sdxl", ... },
  { "name": "WAI-illustrious v17（E盘 · 8189）", "engine": "sdxl", ... },
  { "name": "Anima Base v1.0（C盘 · 8188）", "engine": "anima", ... },
  {
    "name": "Krea 2 官方 13G（C盘 · 8188）",
    "engine": "krea2",
    "server": "http://127.0.0.1:8188",
    "loras": [ /* 当前正在用的 LoRA；start_run 实际读这里 */ ],
    "project_loras": {
      "初音未来·月下樱庭": [ /* 这个项目保存的 LoRA */ ]
    }
  }
]
```

**Agent 修改 LoRA 时的正确做法**（`agent_run.py` 已代做）：

```python
prof = cfg["profiles"][3]
prof["project_loras"][project_name] = loras
prof["loras"] = loras
cfg["loras"] = loras  # 兼容/记录；不要只写这一个
```

---

## 5. LoRA 与 Krea2 配方

当前 Krea2 用到的 LoRA：

| 简称 | 文件 | 作用 |
|---|---|---|
| aurora | `krea2_auroraNostalgia-AURORAL-1.3.safetensors` | 氛围/胶片感 |
| realism | `realism_engine_krea2_v3.1.safetensors` | 半写实质感 |
| z3zz4 | `z3zz4-k2-4_c1-st5000.safetensors` | 细节/风格 |
| Kaguya | `COSMIC_PRINCES_KAGUYA_Kaguya_Iroha_Sakayori_Yachiyo_Tsukimi_12138.safetensors` | 八千代/彩叶角色 LoRA |

脚本内置两组：

```text
krea3 = aurora 0.85 + realism 0.55 + z3zz4 0.40
krea4 = Kaguya 0.90 + aurora 0.85 + realism 0.55 + z3zz4 0.40
```

- **krea3**：5K 初音三连（雪国夜行 / 极光天文台 / 月下樱庭）已实测；月下樱庭的构图/光色也最接近参考图。
- **krea4**：4K 单人八千代有实测（`47_8000_002`，1 人）；5K + 4 LoRA 很慢且容易多出人（历史坑），不要在 5K 默认用；要角色 LoRA 时优先 4K，或先 `--dry-run` 再小规模试。
- 注意：5K 雨夜水族馆（`50_004`）虽然 sidecar 写了 4 个 LoRA，但实际执行图里 0 个 LoRA；不要拿它当“5K + 4 LoRA 成功案例”，详见第 10 节。
- 自定义：`--loras-file loras.json`，内容：

```json
[
  {"name": "krea2_auroraNostalgia-AURORAL-1.3.safetensors", "strength": 0.85},
  {"name": "realism_engine_krea2_v3.1.safetensors", "strength": 0.55},
  {"name": "z3zz4-k2-4_c1-st5000.safetensors", "strength": 0.40}
]
```

- 所有名字必须是 `...\ComfyUI\ComfyUI\models\loras\` 下的真实文件；脚本会检查。
- Krea2 的 LoRA 节点是 `LoraLoaderModelOnly`；不要套 CLIP LoRA。
- `--dry-run` 会真实调用 `auto_gen.build_graph()`，把图里的 LoRA 节点打出来，不连 ComfyUI、不写项目。

---

## 6. `agent_run.py` 用法

### 6.1 运行已有项目

```powershell
& $py $agent --project 53 --result-json .\out53.json
```

`--project 53` 对应 `配置.json` 的 `project=52`；也可以 `--project-name "初音未来·月下樱庭"`（精确匹配）。

默认会沿用项目里的宽高、步数、角色、count、LoRA、seed。需要覆盖时：

```powershell
& $py $agent --project 50 --lora-set krea3 --no-resume --timeout 2700 --result-json .\out50.json
```

> 项目 50（雨夜水族馆）的 `project_loras` 是空的，直接跑＝不挂 LoRA。`--lora-set krea3` 才会给它挂上三件套；`--no-resume` 才不会被旧进度跳过。

### 6.2 新建场景

```powershell
& $py $agent `
  --name "初音未来·月下樱庭2" `
  --char-name "初音未来" `
  --prompt-file .\prompt.txt --negative-file .\negative.txt `
  --width 5160 --height 2160 --steps 8 --cfg 1 --lora-set krea3 `
  --count 1 --seed "" --timeout 2700 --result-json .\out.json
```

- `--name` 必须唯一；重名直接报错。新项目会**追加到 `projects` 末尾**，显示编号 = 新长度。
- 输出前缀由新项目的显示编号决定；例如当前 53 个项目，新项目是 54 → `54_角色名_001.png`。
- 想要同一场景换提示词再跑：用**新名字**，不要改旧项目硬重跑。旧项目改提示词要手动改配置 + `--no-resume`，但输出会顺延序号。
- prompt / negative 建议放 UTF-8 文件；命令行内联也可以，但 PowerShell 引号容易翻车。

### 6.3 只校验（强烈建议先跑）

```powershell
& $py $agent --dry-run --project 53
& $py $agent --dry-run --name "测试" --prompt-file .\prompt.txt --width 5160 --height 2160 --lora-set krea3
```

`--dry-run`：

- 不写 `配置.json`、不备份、不连 ComfyUI、不出图
- 会显示 `width/height/steps/count/engine`、`requested_loras`、`actual_loras`（从真实图节点提取）
- `lora_match` 必须为 `true`；否则 exit 7

### 6.4 选项表

| 选项 | 说明 |
|---|---|
| `--project N` | 运行已有项目，N 是**显示编号（1 起）** |
| `--project-name NAME` | 按项目名精确运行 |
| `--name NAME` | 新建项目（ad-hoc），必须唯一；不能和 `--project*` 同用 |
| `--char-name NAME` | 新项目角色名；决定输出文件名；默认 `人物1` |
| `--prompt` / `--prompt-file` | 正面提示词（新建必填其一） |
| `--negative` / `--negative-file` | 负面提示词；可空 |
| `--width` / `--height` | 新建默认 1344×768；已有项目默认沿用 |
| `--steps` / `--cfg` | 新建默认 8 / 1.0；已有项目默认沿用 |
| `--count` | 张数；覆盖角色 count |
| `--seed` | 固定种子；覆盖角色 seed；留空随机 |
| `--profile` | 环境索引；Krea2 = 3；新建默认 3 |
| `--lora-set krea3\|krea4\|none` | 覆盖 LoRA；已有项目不传则用 `project_loras` |
| `--loras-file` | 自定义 LoRA JSON 列表；优先于 `--lora-set` |
| `--output-dir` | 覆盖 `custom_output_dir` |
| `--no-resume` | 忽略 `批量进度.json`，强制重跑；同项目换 prompt 必用 |
| `--timeout SEC` | 等待上限，默认 2400；5K 建议 2700 |
| `--allow-busy` | ComfyUI 队列非空也跑（不推荐；会排队/超时风险） |
| `--heartbeat SEC` | 每 N 秒打印等待心跳；0 关闭 |
| `--result-json PATH` | 结果 JSON 落盘（建议总是传） |
| `--dry-run` | 只校验 |

### 6.5 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（或 `--dry-run` 通过；或 `status=skipped` 被续跑跳过） |
| 2 | 用法错误 / ComfyUI 连不上 / 队列非空 |
| 3 | 等待超时（已尝试 `stop_run()`） |
| 4 | `start_run()` 返回 False 或运行异常（看 `log_tail`） |
| 5 | 进程结束但没有新 PNG（常见：被 resume 跳过；加 `--no-resume`） |
| 6 | 校验失败（导入、构图、配置） |
| 7 | LoRA 与请求不一致（dry-run 或真实执行图） |

> 注意：真实出图后若 `lora_match=false`，脚本仍会返回 exit 7，但 `files` 里已经有 PNG；这是故意让 Agent 注意到“图有了但 LoRA 不对”。

### 6.6 结果 JSON

```json
{
  "ok": true,
  "status": "generated",
  "exit_code": 0,
  "project": {"index": 52, "display": 53, "name": "初音未来·月下樱庭"},
  "profile": {"index": 3, "name": "Krea 2 官方 13G（C盘 · 8188）"},
  "character": "初音未来",
  "requested_loras": [
    {"name": "krea2_auroraNostalgia-AURORAL-1.3.safetensors", "strength": 0.85}
  ],
  "actual_loras": [ /* 从 ComfyUI /history 执行图里读出来的 */ ],
  "sidecar_loras": [ /* 从 .json 里读出来的 */ ],
  "lora_match": true,
  "warnings": [],
  "elapsed_sec": 1665.1,
  "output_dir": "C:/Users/17797/Desktop/出图",
  "files": [
    {
      "path": "C:\\Users\\17797\\Desktop\\出图\\53_初音未来_001.png",
      "name": "53_初音未来_001.png",
      "bytes": 17305213,
      "width": 5160,
      "height": 2160,
      "sidecar": "C:\\Users\\17797\\Desktop\\出图\\53_初音未来_001.json",
      "comfy_prompt_id": "……",
      "seed": 676176871
    }
  ],
  "log_tail": "……"
}
```

- `actual_loras` 读的是 `/history/<comfy_prompt_id>` 里的 `prompt[2]`；`lora_match` 是它和 `requested_loras` 的精确比较（顺序 + 名字 + 强度 3 位小数）。
- `sidecar_loras` 和 `actual_loras` 不一致时，`warnings` 会写 `sidecar 记录的 LoRA 与执行图不一致`。
- `files` 只包含本次新产生的 PNG；`--no-resume` 时也一样（按运行前快照过滤）。
- `status` 可为 `generated` / `skipped` / `timeout` / `error` / `dry_run`。

---

## 7. 输出、sidecar 与验收

### 7.1 文件命名

```text
<项目显示编号两位>_<auto_gen.safe_name(角色名)>_<三位序号>.png
```

- 例：显示 53，角色 `初音未来` → `53_初音未来_001.png`，旁边 `53_初音未来_001.json`。
- 序号由输出目录中已存在的同前缀文件自动递增。
- 项目名**不**出现在文件名里；角色名才出现。
- 多张（`count>1`）会在同一前缀下生成 `_001`、`_002`……

### 7.2 sidecar 字段（`image_meta.py`）

| 字段 | 说明 |
|---|---|
| `schema`, `created_at`, `image` | 基础信息 |
| `project` | `{index: 显示编号, name: 项目名}` |
| `character` | `{index, name, k, count}` |
| `prompt`, `negative` | 实际提交的文本 |
| `seed` | 实际种子（`--seed` 或随机） |
| `model`, `checkpoint`, `profile` | Krea2 / profile 名 |
| `loras` | 记录值；**以执行图为准** |
| `params` | `width/height/steps/cfg/sampler_name/scheduler/denoise` |
| `comfy_prompt_id` | 回查执行图的 ID |

### 7.3 验收清单

- [ ] `exit_code == 0`（或明确接受 `skipped`）
- [ ] `files[*].width/height` 等于预期（5K = 5160×2160）
- [ ] `files[*].path` 存在，PNG 能打开
- [ ] `lora_match == true`（若请求了 LoRA；`actual_loras` 与 `requested_loras` 等）
- [ ] `warnings` 为空；若不为空，读内容
- [ ] 角色数 / 人物数量符合预期（看图，别只看文本）
- [ ] 需要交付时：原图 + 压缩预览 + 文件名，一起给用户

### 7.4 手工回查

```powershell
$cfg = Get-Content "C:\Users\17797\Desktop\01_生图\批量生图工具\配置.json" -Raw -Encoding UTF8 | ConvertFrom-Json
Invoke-RestMethod "http://127.0.0.1:8188/history/<comfy_prompt_id>"
```

图里找 `class_type` 含 `Lora` 的节点，核对 `lora_name` 与 `strength_model`。

---

## 8. 自己写 Agent 时的最小骨架

如果不想用 `agent_run.py`，核心就是下面这段（以 5K 为例）：

```python
import os, sys, time, json, glob
os.environ["QT_QPA_PLATFORM"] = "offscreen"

APP = r"C:\Users\17797\Desktop\01_生图\批量生图工具"
sys.path.insert(0, APP)
import gui, auto_gen
from PySide6.QtWidgets import QApplication, QMessageBox

# 可选：避免错误路径弹出模态框卡死离屏进程
class _MB:
    StandardButton = QMessageBox.StandardButton
    @staticmethod
    def warning(*a, **k):
        print("DIALOG", a[:2], flush=True); return QMessageBox.StandardButton.Ok
    information = warning
    critical = warning
    @staticmethod
    def question(*a, **k):
        print("DIALOG", a[:2], flush=True); return QMessageBox.StandardButton.Yes
gui.QMessageBox = _MB

# 1) 先改好 配置.json（project / width / height / steps / cfg / profile_loras / profile.loras）
#    强烈建议：不要在 GUI 正在跑时改；先备份
cfg = gui.auto_gen.load_config()          # 或自行 json.load(..., encoding="utf-8-sig")

qapp = QApplication([])
win = gui.MainWindow()                     # 离屏初始化，读取当前 project
print("PROJECT", win.pidx + 1, win.projects[win.pidx]["name"], flush=True)

t0 = time.time()
ok = win.start_run()                       # 关键：app 自己的 worker
print("START", ok, flush=True)
while time.time() - t0 < 2700:
    qapp.processEvents()
    w = win.worker
    if w is None or not w.isRunning():
        break
    time.sleep(0.25)
qapp.processEvents()

print("LOG", win.log_edit.toPlainText()[-1500:], flush=True)
win.close(); qapp.quit()
```

要点：

- `start_run()` 会读**当前项目**与 profile；`configuration` 里的 `project` 必须先设对。
- 离屏启动前必须设 `QT_QPA_PLATFORM=offscreen`；字体警告可忽略。
- `start_run()` 失败路径会弹 `QMessageBox`；离屏下会卡死，建议像上面一样替换，或者至少把整段放进有超时的子进程。
- `win.worker` 结束后，文件移动/写 sidecar 需要一点时间；先 `processEvents()`，再扫描 PNG。
- 不要把“进程结束”当成“出图成功”；按第 7 节验收。

---

## 9. 批量 / 连续跑

原则：**串行**；每个任务唯一项目名或 `--no-resume`；每张出完立刻验收并交付；不要并发。

### 9.1 PowerShell 循环

```powershell
$py    = "C:\Users\17797\Desktop\01_生图\批量生图工具\ComfyUI\python_embeded\python.exe"
$agent = "C:\Users\17797\Desktop\01_生图\批量生图工具\agent\agent_run.py"

$jobs = @(
  @{ name="初音未来·雪国夜行"; prompt="prompt1.txt"; negative="neg1.txt"; width=5160; height=2160; lora="krea3"; timeout=2700 },
  @{ name="初音未来·极光天文台"; prompt="prompt2.txt"; negative="neg2.txt"; width=5160; height=2160; lora="krea3"; timeout=2700 }
)

foreach ($j in $jobs) {
  & $py $agent --name $j.name --char-name "初音未来" `
    --prompt-file $j.prompt --negative-file $j.negative `
    --width $j.width --height $j.height --steps 8 --cfg 1 `
    --lora-set $j.lora --count 1 --timeout $j.timeout `
    --result-json ("result_" + $j.name + ".json")
  if ($LASTEXITCODE -ne 0) {
    Write-Host "STOP: $($j.name) exit=$LASTEXITCODE"
    break
  }
}
```

### 9.2 Python 循环（更好解析）

```python
import json, subprocess, sys
PY = r"C:\Users\17797\Desktop\01_生图\批量生图工具\ComfyUI\python_embeded\python.exe"
AGENT = r"C:\Users\17797\Desktop\01_生图\批量生图工具\agent\agent_run.py"

jobs = [
    {"name": "初音未来·雪国夜行", "prompt_file": r"prompt1.txt", "negative_file": r"neg1.txt", "lora_set": "krea3"},
    {"name": "初音未来·极光天文台", "prompt_file": r"prompt2.txt", "negative_file": r"neg2.txt", "lora_set": "krea3"},
]

for i, j in enumerate(jobs, 1):
    result_file = r"result_%02d.json" % i
    args = [PY, AGENT, "--name", j["name"], "--char-name", "初音未来",
            "--prompt-file", j["prompt_file"], "--negative-file", j["negative_file"],
            "--width", "5160", "--height", "2160", "--steps", "8", "--cfg", "1",
            "--lora-set", j["lora_set"], "--count", "1", "--timeout", "2700",
            "--result-json", result_file]
    r = subprocess.run(args)
    if r.returncode != 0:
        print("STOP at", j["name"], "exit", r.returncode); break
    result = json.load(open(result_file, encoding="utf-8"))
    for f in result["files"]:
        print("SEND", f["path"])
```

### 9.3 什么时候该重启 ComfyUI

- 同 5K 3 LoRA 出现 27:45 / 16:10 / 26:05 的差异；有一次从 90 秒/步掉到 180–217 秒/步，重启 ComfyUI 后回到 91 秒/步。
- 判定：GPU 100% 但功率在 30–75W 间跳、显存 7.6GB 顶满、步时明显变长；不是降频（P0/2565MHz/73°C 正常）。
- 处理：等当前任务结束（不要中途杀 ComfyUI），重启后再跑；或把 4 LoRA 5K 降到 4K。
- 不要并发跑两张 5K；8GB 显存不够。

---

## 10. 已知坑与证据（2026-12-26 实测）

### 10.1 “4 个 LoRA”实际 0 个 LoRA

- `50_八千代×彩叶_004` 的 sidecar 记录 `loras: 4 个`，但 ComfyUI `/history/90ac…` 的执行图里 `KSampler.model` 直接接 `UNETLoader`，**没有任何 `LoraLoaderModelOnly`**。
- 该项目的 `profiles[3].project_loras["八千代×彩叶·雨夜水族馆"]` 是空的；顶层的 4 个 LoRA 没有进入实际执行图。
- 结果：采样 10:49、总 17:01，比真正挂 LoRA 的运行快；也更容易跑出多个人物。
- 教训：**只看 sidecar / 配置 = 会被骗；必须看 `/history` 执行图。** 本脚本会返回 `actual_loras` / `lora_match` / `sidecar_lora_mismatch`。

### 10.2 5K 的耗时和显存

- 5160×2160，8 步，`--lowvram --disable-smart-memory --reserve-vram 2 --cpu-vae --cache-none`，RTX 4060 Laptop 8GB。
- 5K 3 LoRA：`51_雪国夜行` 27:45（采样 23:48 + VAE 约 4 分钟）；`52_极光天文台` 16:10；`53_月下樱庭` 26:05。
- 5K 4 LoRA 一次采样约 27–28 分钟、总约 30–31 分钟；VRAM 7.8GB，VAE 阶段也占显存。
- 5K 贴 8GB 上限时，LoRA 数量 / prompt token / 系统状态都会影响步时；不能按“上一张 17 分钟”硬估。
- 4K 4 LoRA 单人的实测约 10 分钟；5K 4 LoRA 不建议作为默认。

### 10.3 输出与状态

- `--project 50` 是显示 50，即 `projects[49]`；`--project 53` 是 `projects[52]`。
- `批量进度.json` 按 `profile|项目名|角色序号|k` 记录；同 key 已完成且文件存在 → 跳过。想重跑加 `--no-resume`。
- 旧项目改 prompt 再跑，如果 `--no-resume` 不加，会得到 `status=skipped`、`files=[]`（exit 0）；不要误以为没出图就报错。
- 新项目追加到末尾；不要手动改中间项目的 `project` 索引而不更新输出前缀预期。
- 文件序号按目录现有文件递增；删除旧图后再跑，序号可能复用；不要用“序号固定”做幂等。

### 10.4 其他

- `QT_QPA_PLATFORM=offscreen` 下 Qt 会打字体目录警告；无害。
- PowerShell 里读取中文配置/输出可能因编码显示乱码；用 `-Encoding UTF8`，或直接读脚本写出的 `--result-json`。
- `start_run()` 失败会弹 `QMessageBox`；离屏不处理会挂住；`agent_run.py` 已替换为日志。
- 多角色项目：`agent_run.py` 拒绝；`start_run()` 能跑，但输出/角色序号更复杂，不在本教程范围。
- 不要在 GUI 正跑时改 `配置.json`；GUI 退出或新一轮启动时可能写回；也不要在同一个 ComfyUI 上并发两个 worker。
- 不要手动杀 ComfyUI 正在执行的进程来“加速”；超时用 `--timeout` 让脚本 `stop_run()`，并检查队列。
- 不要删除用户已有输出/图库/备份；Agent 只清理自己创建的测试数据。

---

## 11. 故障排查

| 现象 | 原因 / 处理 |
|---|---|
| exit 2，连不上 8188 | ComfyUI 没开；用第 2 节命令或 `启动ComfyUI.lnk`；`Invoke-RestMethod http://127.0.0.1:8188/queue` 确认 |
| exit 2，队列非空 | 正在跑别的任务；等它完；不要 `--allow-busy` 抢跑 |
| exit 4，`start_run()` False | 看 `log_tail` / DIALOG；常见：prompt 空、项目没有启用角色、配置 project 不对、ComfyUI 刚断 |
| exit 5，没有新 PNG | 看是否 `log_tail` 有“跳过（已完成）”；加 `--no-resume`；或查 `files` 是否被移到别的输出目录 |
| exit 7 / `lora_match=false` | 执行图的 LoRA 与请求不同；检查 `project_loras`、`--lora-set`、LoRA 文件名；不要用 `sidecar` 代替 |
| `warnings` 有 sidecar 不一致 | 以 `actual_loras` 为准；检查 `agent_run.py` 是否和 app 同版本 |
| 5K 特别慢 | 正常波动；看 GPU 功率/显存；等完；必要时重启 ComfyUI；4 LoRA 改 4K |
| 同项目重跑没新图 | `--no-resume`；或换新项目名 |
| 输出名字和预期不符 | 记 `--project` 显示编号 + 角色名，不是项目名；`--name` 新项目追加后的显示号 |
| `--dry-run` OK 但真跑失败 | 检查 ComfyUI/队列/显存；看 `log_tail` |
| 中文输出乱码 | PowerShell 用 `-Encoding UTF8`；看 `--result-json` 文件（UTF-8） |
| 配置被改坏 | `agent_run.py` 每次备份到 `配置备份\配置_agent_*.json`；或 `配置备份\` 里 app 自己的备份 |

---

## 12. Agent 操作 SOP（照这个顺序）

1. **确认环境**：`/queue` 可达、队列空；当前 `配置.json` 的 `project`、`profile=3`、输出目录。
2. **确认目标**：跑已有项目 → `--project N` / `--project-name`；新场景 → 唯一 `--name` + prompt/negative 文件。
3. **定 LoRA**：Krea2 默认 `krea3`；需要角色 LoRA → `krea4` 且优先 4K；已有项目没有 `project_loras` → 显式 `--lora-set`。
4. **定尺寸/张数/种子/超时**：5K → 5160×2160、8 步、CFG1、`--timeout 2700`；先 1 张。
5. **`--dry-run`**：确认大小、LoRA、`lora_match=true`。
6. **正式跑**：`--result-json`；等待心跳；不要并发。
7. **验收**：exit 0、尺寸、`actual_loras`、`lora_match`、`warnings`、看图（人数/构图/细节）。
8. **交付**：原图 + 2000px 预览 + 文件名；需要的话附 prompt/seed/LoRA。
9. **收尾**：保留配置备份；不要删用户输出；清理自己建的测试项目/测试图/临时 prompt；不要把参数改回错误状态。

---

## 13. 实测记录

- 2026-12-26 凌晨：初音三连 5K（3 LoRA、8 步、5160×2160）：
  - `51_初音未来_001.png` 雪国夜行：27:45
  - `52_初音未来_001.png` 极光天文台：16:10（重启 ComfyUI 后）
  - `53_初音未来_001.png` 月下樱庭：26:05
- 2026-12-26 11:10：`agent_run.py` 真跑自检：1024×1024、4 步、krea3、1 张 → 49.8 秒；`actual_loras` 与 `requested_loras` 一致，`lora_match=true`；结果 JSON 约 5KB。测试项目/图已清理。
- 2026-12-26 11:10：`--dry-run --project 53` 通过，图节点 12 个、3 个 LoRA，`lora_match=true`。

---

## 14. 相关文件

| 文件 | 用途 |
|---|---|
| `agent/agent_run.py` | Agent 单任务桥；建议作为唯一入口 |
| `配置.json` | 项目/角色/LoRA/输出配置 |
| `auto_gen.py` | ComfyUI 图构建（`build_krea2_graph`）、状态、HTTP/WS |
| `gui.py` | `MainWindow`、`start_run`、worker、输出命名、元数据 |
| `image_meta.py` | sidecar 写入 |
| `批量进度.json` | 续跑状态 |
| `README.md` / `项目文档.md` | app 自身说明；本教程不重复 UI 操作 |
| `配置.example.json` | 配置结构示例（旧版字段，可对照） |

> 本教程不覆盖：多角色/双人（`multi`/`dual`）项目、RS 区域采样、双采样、图库/超分/人体初筛的 Agent 化。需要时先读 `项目文档.md` / `gui.py` 对应入口，再扩展 `agent_run.py`。

---

*最后更新：2026-12-26 11:12（Asia/Shanghai）*
