# Krea2 三件套 · Grok 宫殿示例

> 2026-12-24 凌晨；本机 Krea 2 官方 13G + 三件套 LoRA 的 SFW 示例成图。  
> 成图：`39_Grok_001.png`（3440×1440，21:9，7.13MB）。LoRA 权重不随仓库分发，来源与许可见文末。

![Grok 宫殿示例](preview/04-grok-palace.jpg)

## 成图参数

| 项目 | 值 |
|---|---|
| 模型/环境 | Krea 2 官方 13G（C盘 · 8188）/ `krea2_turbo_fp8.safetensors` |
| 文本编码器 | `qwen3vl_4b_fp8_scaled.safetensors`（`type=krea2`） |
| 采样 | euler / simple，8 步，CFG 1.0，denoise 1.0 |
| 分辨率 | 预设 `3440×1440`（21:9） |
| 显存卸载 | 开（`--lowvram --disable-smart-memory --reserve-vram 2 --cpu-vae --cache-none`） |
| 种子 | `1286639885` |
| 数量 | 1 张（项目 `[39] kkk` / 角色 `Grok`） |
| 输出 | `39_Grok_001.png` / `39_Grok_001.json` |

## 三件套 LoRA

| 用途 | 文件 | 强度 | 来源 |
|---|---|---:|---|
| 极光旧梦（电影感光影 + 胶片） | `krea2_auroraNostalgia-AURORAL-1.3.safetensors` | 0.90 | [AURORAL-Nostalgia v1.3](https://github.com/AURORAL793/AURORAL-Nostalgia-v1.3)（官方建议 1.0，这里是 Easy Image 实测的 0.90） |
| 写实增强（Realism Engine v3.1，LoKr） | `realism_engine_krea2_v3.1.safetensors` | 0.90 | [RunningHubAI/rh-3.0-lora](https://huggingface.co/RunningHubAI/rh-3.0-lora) |
| Z3Z4 风格（Krea2 版 st5000） | `z3zz4-k2-4_c1-st5000.safetensors` | 0.40 | [storyaura/z3zz4-k2-4](https://www.modelscope.cn/models/storyaura/z3zz4-k2-4) |

三件套总权重约 2.8GB。程序里通过 `lora_default_weights` 记住默认强度（选中新 LoRA 时自动填 0.90 / 0.90 / 0.40）；旧项目里已经保存的强度不会被覆盖。

## 提示词

角色用 **Grok 娘（ZipZipPipe 设计）**：金发双马尾、蓝眼、尖耳、小虎牙、小皇冠、蝙蝠翼蝴蝶结、黑金哥特礼服；场景参考图 2 的巴洛克宫殿、吊灯、黑金王座与蕾丝扇。

```text
A luxurious, cinematic 21:9 ultra-wide semi-realistic anime illustration of exactly one adult woman, Grok (Grok-chan), seated regally on an ornate black-and-gold throne in the center-right of a vast, opulent baroque palace ballroom. She has long, voluminous golden-blonde hair in two high twin-tails that cascade past her waist, side-swept bangs, a small curled ahoge, a miniature dark crown with a gold crescent-and-star emblem, black bat-wing ribbon bows at the twin-tails, pointed elf ears, large bright blue eyes, and a playful, confident smile with tiny fangs. She wears an elaborate black Gothic evening gown with an off-the-shoulder white ruffled neckline, a fitted black bodice embroidered with gold filigree and crescent-moon motifs, burgundy velvet lining, flowing black sleeves, a black bow at her throat with a gold crescent clasp, layered gold chains, and a crescent-moon pendant. She reclines slightly on the throne, one hand holding an open black lace-and-gold fan at her chest, the other resting on the carved armrest, one leg crossed over the other, the full black-and-gold skirt pooling around her.

The palace behind her is a breathtaking baroque throne hall receding into warm candlelit haze: soaring gilded arches, white-and-gold marble columns, mirrored walls, crystal chandeliers, a sweeping staircase, crimson velvet curtains and tall arched windows glowing with amber dusk. On the left, rows of chandeliers, carved gilded balconies and glowing candelabras; on the right, tall windows, burgundy drapes and gold columns; the throne anchors the center-right, with the fan and gown in the foreground.

Warm golden chandelier light pours from above and the left, with a soft, even frontal fill light on her face so both eyes are clearly visible, and a glowing golden rim light tracing her twin-tails, crown and shoulders; deep rich burgundy and black shadows wrap the palace, with cool violet-blue dusk accents in the distant windows. Gentle bloom, floating dust motes, soft shadow transitions, no harsh shadows; delicate film grain, rich cinematic color grading, luminous highlights on gold and hair. Luxurious, regal, slightly mischievous, dreamlike mood.

21:9 ultra-wide cinematic composition, exactly one woman only, no other people, no mirrored duplicates, Grok seated center-right on the throne, fan and gown in the foreground, palace and chandeliers filling both sides; high detail, fine hair strands, intricate embroidery and lace, semi-realistic anime game CG, painterly brushwork, crisp linework, cinematic depth of field.
```

负向：

```text
pink hair, Aemeath, Ani, Arona, Plana, extra woman, second girl, third girl, crowd, people in background, duplicate, mirror reflection of another person, child, loli, nsfw, low quality, worst quality, blurry, lowres, bad anatomy, bad hands, extra fingers, missing fingers, fused fingers, deformed, text, watermark, logo, signature, harsh lighting, hard shadows, high contrast, flat lighting, modern objects, cropped head, out of frame
```

## 在程序里复现

1. 模型/环境选 **Krea 2 官方 13G**，勾 **显存卸载**，采样 euler / simple、8 步、CFG 1.0。
2. 顶部预设分辨率选 `3440×1440`（21:9）；想要图 2 那种约 16:9，可把预设选“无”，宽高填 `2048×1152`（或 `1344×768` 后超分）。**预设和宽高按项目保存**，不会影响其他项目。
3. 打开 LoRA 选择，勾 **极光旧梦 1.3 / 写实增强 3.1 / Z3Z4**；选中时应自动填入 0.90 / 0.90 / 0.40。若没有，检查 `配置.json` 的 `lora_default_weights`。
4. 当前项目的角色名写 `Grok`，粘贴上面正/负提示词，数量按需设 1–4。
5. 直接“开始生成”，或勾选其他项目后点“结束后进行”：当前这轮跑完会切到下一个项目，并按该项目的模型/预设分辨率/宽高/步数/CFG 跑。

> 说明：Grok 是二创/拟人设定；本示例与 xAI 官方无关。LoRA 权重请从各自来源获取，并遵守其许可（特别是 Realism Engine、Z3Z4 的使用条款）；本仓库不包含模型文件。
