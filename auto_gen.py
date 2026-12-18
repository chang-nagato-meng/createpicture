# -*- coding: utf-8 -*-
"""
批量生图 + 自动上传 iCloud 网页版
================================

用法：
  1. 先启动 ComfyUI（黑色窗口开着）
  2. 编辑 同目录的「配置.json」：人物、提示词、张数
  3. 双击「双击-批量生图.bat」

命令行的特殊开关：
  python auto_gen.py --test      快速自测（每组只出1张、512x512、8步，不写进度、不上传）
  python auto_gen.py --no-upload 正常生成，但跳过上传

说明：
  - 进度记录在「批量进度.json」，中断后重跑会自动跳过已完成的图
  - 生成完的图都在 ComfyUI\\ComfyUI\\output；上传时只传本次新生成的
  - iCloud 上传用的是你已登录过网页版的 Edge 配置（首次需手动登录一次）
"""

import json
import os
import random
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "配置.json")
STATE_PATH = os.path.join(BASE, "批量进度.json")
OUTPUT_DIR = os.path.join(BASE, "ComfyUI", "ComfyUI", "output")


def resolve_output_dir(cfg):
    d = cfg.get("output_dir") or "ComfyUI/ComfyUI/output"
    if not os.path.isabs(d):
        d = os.path.join(BASE, d)
    return d


def resolve_synced_dir(cfg):
    d = cfg.get("synced_dir") or ""
    if not d:
        return ""
    if not os.path.isabs(d):
        d = os.path.join(BASE, d)
    return d


# ------------------------------ 基础 ------------------------------

def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
        cfg = json.load(f)
    # 默认值
    cfg.setdefault("server", "http://127.0.0.1:8188")
    cfg.setdefault("checkpoint", "animagine-xl-4.0.safetensors")
    cfg.setdefault("width", 1568)
    cfg.setdefault("height", 672)
    cfg.setdefault("steps", 28)
    cfg.setdefault("cfg", 6.0)
    cfg.setdefault("sampler_name", "euler_ancestral")
    cfg.setdefault("scheduler", "normal")
    cfg.setdefault("negative", "")
    cfg.setdefault("resume", True)
    cfg.setdefault("output_dir", "ComfyUI/ComfyUI/output")
    cfg.setdefault("synced_dir", "")
    cfg.setdefault("loras", [])   # [{"name": "...safetensors", "strength": 0.8}, ...]
    cfg.setdefault("characters", [])
    cfg.setdefault("upload", {})
    cfg["upload"].setdefault("enabled", True)
    cfg["upload"].setdefault("photos_url", "https://www.icloud.com/photos/")
    cfg["upload"].setdefault("browser", "chrome")
    cfg["upload"].setdefault("profile_dir", os.path.join(BASE, ".chrome_icloud"))
    cfg["upload"].setdefault("fallback_dir", os.path.join(BASE, "待上传"))
    cfg["upload"].setdefault("wait_seconds", 0)  # 0 = 按文件大小自动估算
    return cfg


def load_state(cfg):
    if not cfg["resume"] or not os.path.exists(STATE_PATH):
        return {"done": {}}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"done": {}}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


# ------------------------------ ComfyUI ------------------------------

def get_json(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def post_json(url, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def build_graph(cfg, prompt, negative, seed, prefix):
    graph = {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": cfg["checkpoint"]}},
        "2": {"class_type": "CLIPTextEncode",
              "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode",
              "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage",
              "inputs": {"width": cfg["width"], "height": cfg["height"], "batch_size": 1}},
        "5": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0],
                         "latent_image": ["4", 0], "seed": seed, "steps": cfg["steps"],
                         "cfg": cfg["cfg"], "sampler_name": cfg["sampler_name"],
                         "scheduler": cfg["scheduler"], "denoise": 1.0}},
        "6": {"class_type": "VAEDecode",
              "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage",
              "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
    }

    # LoRA：在 CheckpointLoader 之后、CLIP 编码/KSampler 之前串起来
    model_ref = ["1", 0]
    clip_ref = ["1", 1]
    for i, l in enumerate(cfg.get("loras") or []):
        name = str(l.get("name") or "").strip()
        if not name:
            continue
        try:
            strength = float(l.get("strength", 0.8))
        except (TypeError, ValueError):
            strength = 0.8
        nid = str(10 + i)
        graph[nid] = {
            "class_type": "LoraLoader",
            "inputs": {
                "model": [model_ref[0], model_ref[1]],
                "clip": [clip_ref[0], clip_ref[1]],
                "lora_name": name,
                "strength_model": strength,
                "strength_clip": strength,
            },
        }
        model_ref = [nid, 0]
        clip_ref = [nid, 1]
    if len(graph) > 7:
        graph["2"]["inputs"]["clip"] = [clip_ref[0], clip_ref[1]]
        graph["3"]["inputs"]["clip"] = [clip_ref[0], clip_ref[1]]
        graph["5"]["inputs"]["model"] = [model_ref[0], model_ref[1]]
    return graph


def wait_done(server, prompt_id, timeout=1800):
    start = time.time()
    while time.time() - start < timeout:
        try:
            h = get_json(server + "/history/" + prompt_id)
        except Exception:
            time.sleep(1)
            continue
        if prompt_id in h:
            return h[prompt_id]
        time.sleep(1)
    raise TimeoutError("等太久，ComfyUI 可能卡住了")


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|\s]+', "_", s).strip("_") or "char"


# ------------------------------ 上传 iCloud ------------------------------

def copy_fallback(files, cfg):
    dst_dir = cfg["upload"]["fallback_dir"]
    os.makedirs(dst_dir, exist_ok=True)
    for f in files:
        try:
            name = os.path.basename(f)
            dst = os.path.join(dst_dir, name)
            base, ext = os.path.splitext(name)
            i = 1
            while os.path.exists(dst):
                dst = os.path.join(dst_dir, "%s_%d%s" % (base, i, ext))
                i += 1
            shutil.copy2(f, dst)
        except Exception as e:
            print("  复制失败：", e)
    print("  已把本次图片复制到：", dst_dir)
    return dst_dir


def upload_to_icloud(files, cfg):
    from upload_icloud import upload_files
    return upload_files(files, cfg["upload"])


def main():
    quick = "--test" in sys.argv
    no_upload = "--no-upload" in sys.argv

    cfg = load_config()
    global OUTPUT_DIR
    OUTPUT_DIR = resolve_output_dir(cfg)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if quick:
        cfg.update({"width": 512, "height": 512, "steps": 8})
        cfg["upload"]["enabled"] = False

    server = cfg["server"].rstrip("/")
    try:
        get_json(server + "/system_stats")
    except Exception:
        print("[错误] 连不上 ComfyUI：%s" % server)
        print("       先把 ComfyUI 启动起来（双击 启动ComfyUI.lnk），再运行。")
        return 1

    chars = cfg.get("characters", [])
    if not chars:
        print("[错误] 配置里没有 characters（人物组）")
        return 1

    state = load_state(cfg)
    done = state.setdefault("done", {})

    jobs = []
    for ci, ch in enumerate(chars):
        name = ch.get("name", "人物%d" % (ci + 1))
        ch_neg = ch.get("negative") or cfg["negative"]
        for pi, pr in enumerate(ch.get("prompts", []), 1):
            if pr.get("enabled", True) is False:
                continue
            count = 1 if quick else int(pr.get("count", 1))
            neg = pr.get("negative") or ch_neg
            for k in range(1, count + 1):
                jobs.append({
                    "char": name, "pi": pi, "k": k, "count": count,
                    "prompt": pr.get("prompt") or pr.get("positive") or "",
                    "negative": neg,
                    "prefix": "%s_%02d" % (safe_name(name), pi),
                })

    print("人物 %d 组，任务合计 %d 张" % (len(chars), len(jobs)))
    if not quick and cfg["resume"]:
        skip = 0
        for j in jobs:
            key = "%s|%d|%d" % (j["char"], j["pi"], j["k"])
            if key in done:
                skip += 1
        if skip:
            print("进度文件里已完成 %d 张，本次会跳过" % skip)

    client_id = str(uuid.uuid4())
    new_files = []
    t_start = time.time()

    for idx, j in enumerate(jobs, 1):
        key = "%s|%d|%d" % (j["char"], j["pi"], j["k"])
        if not quick and cfg["resume"] and key in done:
            f = done[key].get("file")
            if f and os.path.exists(os.path.join(OUTPUT_DIR, f)):
                continue
        seed = random.randint(1, 2**31 - 1)
        graph = build_graph(cfg, j["prompt"], j["negative"], seed, j["prefix"])
        try:
            resp = post_json(server + "/prompt", {"prompt": graph, "client_id": client_id})
        except urllib.error.HTTPError as e:
            print("[错误] 提交失败：", e.read().decode("utf-8", "ignore")[:400])
            return 1
        t0 = time.time()
        try:
            hist = wait_done(server, resp["prompt_id"])
        except Exception as e:
            print("[错误] %s %02d-%d 失败：%s" % (j["char"], j["pi"], j["k"], e))
            continue

        names = []
        for node_out in hist.get("outputs", {}).values():
            for img in node_out.get("images", []):
                names.append(img.get("filename", "?"))
        for n in names:
            p = os.path.join(OUTPUT_DIR, n)
            if os.path.exists(p):
                new_files.append(p)

        if not quick:
            done[key] = {"file": names[0] if names else "", "time": time.strftime("%Y-%m-%d %H:%M:%S")}
            save_state(state)

        print("  [%d/%d] %s 第%d组 第%d/%d张  %.1fs  %s" % (
            idx, len(jobs), j["char"], j["pi"], j["k"], j["count"],
            time.time() - t0, ", ".join(names) or "(未返回文件名)"))

    print("\n生成结束，合计 %.1f 分钟，本次新生成 %d 张" % (
        (time.time() - t_start) / 60, len(new_files)))

    if cfg["upload"]["enabled"] and not no_upload and not quick:
        ok = upload_to_icloud(new_files, cfg)
        if not ok:
            print("提示：上传没有完全成功，图片已保存在 output 或「待上传」文件夹。")
        else:
            synced = resolve_synced_dir(cfg)
            if synced and new_files:
                os.makedirs(synced, exist_ok=True)
                moved = 0
                for f in new_files:
                    try:
                        shutil.move(f, os.path.join(synced, os.path.basename(f)))
                        moved += 1
                    except Exception as e:
                        print("  移动失败：%s" % e)
                print("已把 %d 张上传完成的图移到：%s" % (moved, synced))
    else:
        print("（已跳过上传）")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已手动中断。已完成的图都保存在 output，重跑会自动跳过。")

