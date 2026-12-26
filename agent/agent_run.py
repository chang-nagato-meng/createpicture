#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Agent bridge for createpicture (批量生图).

Run one project (existing or ad-hoc) through the GUI's own worker, offscreen,
then verify the output and what ComfyUI actually executed.

See ../AGENT操控教程.md for the full manual. Quick examples:

  & "C:\\...\\ComfyUI\\python_embeded\\python.exe" .\\agent\\agent_run.py --project 53 --result-json out.json
  & "C:\\...\\ComfyUI\\python_embeded\\python.exe" .\\agent\\agent_run.py --dry-run --project 53
  & "C:\\...\\ComfyUI\\python_embeded\\python.exe" .\\agent\\agent_run.py ^
        --name "初音·测试" --prompt-file prompt.txt --negative-file neg.txt ^
        --char-name "初音未来" --width 5160 --height 2160 --lora-set krea3 --result-json out.json

Only single-character projects are supported. Multi/dual projects are rejected
on purpose; drive those through the GUI or extend this script carefully.
"""
from __future__ import annotations

import argparse
import copy
import glob
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

# ---------------------------------------------------------------------------
# Paths and constants
# ---------------------------------------------------------------------------
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(APP_DIR, "配置.json")
BACKUP_DIR = os.path.join(APP_DIR, "配置备份")
LORA_DIR = os.path.join(APP_DIR, "ComfyUI", "ComfyUI", "models", "loras")
STATE_PATH = os.path.join(APP_DIR, "批量进度.json")

# The Krea2 LoRA recipes used in production. Keep strengths in sync with the
# app's project_loras entries; the graph is built from the profile's lora list.
KREA3 = [
    {"name": "krea2_auroraNostalgia-AURORAL-1.3.safetensors", "strength": 0.85},
    {"name": "realism_engine_krea2_v3.1.safetensors", "strength": 0.55},
    {"name": "z3zz4-k2-4_c1-st5000.safetensors", "strength": 0.40},
]
KREA4 = [
    {"name": "COSMIC_PRINCES_KAGUYA_Kaguya_Iroha_Sakayori_Yachiyo_Tsukimi_12138.safetensors", "strength": 0.90},
    {"name": "krea2_auroraNostalgia-AURORAL-1.3.safetensors", "strength": 0.85},
    {"name": "realism_engine_krea2_v3.1.safetensors", "strength": 0.55},
    {"name": "z3zz4-k2-4_c1-st5000.safetensors", "strength": 0.40},
]
LORA_SETS = {"krea3": KREA3, "krea4": KREA4, "none": []}

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_COMFY = 2
EXIT_TIMEOUT = 3
EXIT_START = 4
EXIT_NO_OUTPUT = 5
EXIT_VALIDATION = 6
EXIT_LORA_MISMATCH = 7


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    print("[agent %s] %s" % (now(), msg), flush=True)


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path, data):
    with open(path, "w", encoding="utf-8-sig") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def http_json(url, timeout=8):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def lora_pairs(loras):
    out = []
    for l in loras or []:
        if isinstance(l, (tuple, list)) and len(l) == 2:
            name, raw = str(l[0] or "").strip(), l[1]
        elif isinstance(l, dict):
            name, raw = str(l.get("name") or "").strip(), l.get("strength", 0.8)
        else:
            continue
        if not name:
            continue
        try:
            strength = round(float(raw), 3)
        except (TypeError, ValueError):
            strength = 0.8
        out.append((name, strength))
    return out


def graph_loras(graph):
    """Extract Lora* nodes from a ComfyUI prompt graph, in execution order."""
    pairs = []
    if not isinstance(graph, dict):
        return pairs
    for node in graph.values():
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "")
        if "Lora" not in cls:
            continue
        inputs = node.get("inputs") or {}
        name = str(inputs.get("lora_name") or inputs.get("lora") or "").strip()
        if not name:
            continue
        try:
            strength = round(float(inputs.get("strength_model", inputs.get("strength", 0.8))), 3)
        except (TypeError, ValueError):
            strength = 0.8
        pairs.append((name, strength))
    return pairs


def lora_match(expected, actual):
    if actual is None:
        return None
    return lora_pairs(expected) == lora_pairs(actual)


def resolve_target_dir(cfg):
    custom = str(cfg.get("custom_output_dir") or "").strip()
    if custom:
        return custom if os.path.isabs(custom) else os.path.join(APP_DIR, custom)
    prof = (cfg.get("profiles") or [])[int(cfg.get("profile") or 0)]
    d = str(prof.get("output_dir") or prof.get("comfy_output") or "ComfyUI/ComfyUI/output")
    return d if os.path.isabs(d) else os.path.join(APP_DIR, d)


def resolve_prompt(args):
    if args.prompt is not None:
        return args.prompt.strip()
    if args.prompt_file:
        with open(args.prompt_file, "r", encoding="utf-8-sig") as f:
            return f.read().strip()
    return ""


def resolve_negative(args):
    if args.negative is not None:
        return args.negative.strip()
    if args.negative_file:
        with open(args.negative_file, "r", encoding="utf-8-sig") as f:
            return f.read().strip()
    return ""


def backup_config():
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = os.path.join(BACKUP_DIR, "配置_agent_%s_%d.json" % (stamp, os.getpid()))
        shutil.copy2(CONFIG_PATH, dst)
        return dst
    except Exception as e:
        log("WARN backup failed: %s" % e)
        return None


def emit(result, code, result_json=None):
    result["exit_code"] = code
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if result_json:
        try:
            d = os.path.dirname(os.path.abspath(result_json))
            os.makedirs(d, exist_ok=True)
            with open(result_json, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            log("result written: %s" % result_json)
        except Exception as e:
            log("WARN could not write result json: %s" % e)
    print("\nRESULT_JSON")
    print(text, flush=True)
    return code


def fail(result, code, msg, result_json=None):
    result["ok"] = False
    result["status"] = "error"
    result["error"] = msg
    log("ERROR %s" % msg)
    return emit(result, code, result_json)


# ---------------------------------------------------------------------------
# Config preparation
# ---------------------------------------------------------------------------
def find_project(cfg, project_no=None, project_name=None):
    projects = cfg.get("projects") or []
    if project_no is not None:
        idx = int(project_no) - 1
        if idx < 0 or idx >= len(projects):
            raise ValueError("项目编号超出范围：%s（1..%d）" % (project_no, len(projects)))
        return idx
    if project_name:
        for i, p in enumerate(projects):
            if str(p.get("name") or "") == project_name:
                return i
        raise ValueError("找不到项目名称：%s" % project_name)
    raise ValueError("需要 --project 或 --project-name")


def is_multi_or_dual(proj):
    kind = str(proj.get("kind") or "").strip().lower()
    return kind in ("multi", "dual") or isinstance(proj.get("multi"), dict) or isinstance(proj.get("dual"), dict)


def resolve_loras(args, cfg, proj, profile_idx, adhoc):
    if args.loras_file:
        data = read_json(args.loras_file)
        if not isinstance(data, list):
            raise ValueError("--loras-file 必须是 [{name,strength}, ...]")
        loras = [{"name": str(x.get("name") or "").strip(),
                  "strength": float(x.get("strength", 0.8))} for x in data if isinstance(x, dict)]
    elif args.lora_set:
        loras = copy.deepcopy(LORA_SETS[args.lora_set])
    elif adhoc:
        loras = copy.deepcopy(KREA3)
    else:
        store = cfg["profiles"][profile_idx].get("project_loras") or {}
        saved = store.get(proj["name"])
        loras = copy.deepcopy(saved) if isinstance(saved, list) else []
        if not loras:
            log("WARN 项目 %r 没有保存的 project_loras，本次不会挂 LoRA；"
                "需要挂 LoRA 请加 --lora-set krea3 或 --loras-file。" % proj["name"])

    out = []
    for l in loras:
        name = str(l.get("name") or "").strip()
        if not name:
            continue
        if not os.path.isfile(os.path.join(LORA_DIR, name)):
            raise ValueError("LoRA 文件不存在：%s" % os.path.join(LORA_DIR, name))
        out.append({"name": name, "strength": float(l.get("strength", 0.8))})
    return out


def apply_config(args):
    """Return (cfg, idx, project_name, charname, prompt, negative, loras, profile_idx)."""
    cfg = read_json(CONFIG_PATH)
    projects = cfg.setdefault("projects", [])
    adhoc = bool(args.name)

    if adhoc:
        if args.project is not None or args.project_name:
            raise ValueError("--name 不能和 --project / --project-name 同时使用")
        if any(str(p.get("name") or "") == args.name for p in projects):
            raise ValueError("项目名已存在：%r；换一个唯一名字，或用 --project-name 重跑已有项目" % args.name)
        prompt = resolve_prompt(args)
        if not prompt:
            raise ValueError("新建项目需要 --prompt 或 --prompt-file")
        negative = resolve_negative(args)
        profile_idx = 3 if args.profile is None else int(args.profile)
        if not (0 <= profile_idx < len(cfg.get("profiles") or [])):
            raise ValueError("profile 越界：%s" % profile_idx)
        idx = len(projects)
        proj = {
            "name": args.name,
            "profile": profile_idx,
            "preset_resolution": args.preset or "无",
            "width": int(args.width if args.width is not None else 1344),
            "height": int(args.height if args.height is not None else 768),
            "steps": int(args.steps if args.steps is not None else 8),
            "cfg": float(args.cfg if args.cfg is not None else 1.0),
            "characters": [{
                "name": args.char_name or "人物1",
                "prompt": prompt,
                "negative": negative,
                "count": int(args.count if args.count is not None else 1),
                "enabled": True,
                "seed": "" if args.seed is None else str(args.seed),
            }],
        }
        projects.append(proj)
    else:
        idx = find_project(cfg, args.project, args.project_name)
        proj = projects[idx]
        if is_multi_or_dual(proj):
            raise ValueError("本脚本只支持单人项目；%r 是 multi/dual 项目" % proj["name"])
        chars = [c for c in (proj.get("characters") or []) if c.get("enabled", True) is not False]
        if len(chars) != 1:
            raise ValueError("本脚本只支持 1 个启用角色；项目 %r 有 %d 个" % (proj["name"], len(chars)))
        ch = chars[0]
        prompt = str(ch.get("prompt") or "")
        negative = str(ch.get("negative") or "")
        profile_idx = int(args.profile if args.profile is not None else (proj.get("profile") if proj.get("profile") is not None else cfg.get("profile", 3)))
        if not (0 <= profile_idx < len(cfg.get("profiles") or [])):
            raise ValueError("profile 越界：%s" % profile_idx)
        if args.count is not None:
            ch["count"] = int(args.count)
        if args.seed is not None:
            ch["seed"] = str(args.seed)
        if args.width is not None:
            proj["width"] = int(args.width)
        if args.height is not None:
            proj["height"] = int(args.height)
        if args.steps is not None:
            proj["steps"] = int(args.steps)
        if args.cfg is not None:
            proj["cfg"] = float(args.cfg)
        if args.preset is not None:
            proj["preset_resolution"] = args.preset
        proj["profile"] = profile_idx
        args.char_name = str(ch.get("name") or "人物1")

    # Normalize project fields.
    proj["profile"] = profile_idx
    proj.setdefault("preset_resolution", "无")
    for key, default in (("width", 1344), ("height", 768), ("steps", 8), ("cfg", 1.0)):
        if proj.get(key) is None:
            proj[key] = default
    if not proj.get("characters"):
        raise ValueError("项目没有角色")

    cfg["project"] = idx
    cfg["profile"] = profile_idx
    cfg["engine"] = None  # filled after gui import below; kept here for clarity
    cfg["width"] = int(proj["width"])
    cfg["height"] = int(proj["height"])
    cfg["steps"] = int(proj["steps"])
    cfg["cfg"] = float(proj["cfg"])
    cfg["preset_resolution"] = str(proj.get("preset_resolution") or "无")
    cfg["image_timeout_sec"] = max(3600, int(args.timeout) + 300)
    if args.output_dir:
        od = args.output_dir
        cfg["custom_output_dir"] = od if os.path.isabs(od) else os.path.join(APP_DIR, od)
    if args.no_resume:
        cfg["resume"] = False

    prof = cfg["profiles"][profile_idx]
    cfg["server"] = str(prof.get("server") or cfg.get("server") or "http://127.0.0.1:8188")

    loras = resolve_loras(args, cfg, proj, profile_idx, adhoc)
    cfg["loras"] = loras
    prof["loras"] = copy.deepcopy(loras)
    prof.setdefault("project_loras", {})[proj["name"]] = copy.deepcopy(loras)

    ch = [c for c in proj["characters"] if c.get("enabled", True) is not False][0]
    charname = str(ch.get("name") or "人物1")
    return cfg, idx, proj["name"], charname, str(ch.get("prompt") or ""), str(ch.get("negative") or ""), loras, profile_idx


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(
        description="Run one createpicture project offscreen and verify the result.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--project", type=int, help="项目显示编号（1 起）")
    p.add_argument("--project-name", help="项目名称（精确匹配）")
    p.add_argument("--name", help="新建项目名（ad-hoc 模式；必须唯一）")
    p.add_argument("--char-name", default="人物1", help="ad-hoc 人物名（决定输出文件名）")
    p.add_argument("--prompt", help="ad-hoc 正面提示词（也可用 --prompt-file）")
    p.add_argument("--prompt-file", help="UTF-8 正面提示词文件")
    p.add_argument("--negative", help="ad-hoc 负面提示词")
    p.add_argument("--negative-file", help="UTF-8 负面提示词文件")
    p.add_argument("--width", type=int, help="宽度（ad-hoc 默认 1344；已有项目默认沿用）")
    p.add_argument("--height", type=int, help="高度（ad-hoc 默认 768；已有项目默认沿用）")
    p.add_argument("--steps", type=int, help="步数（ad-hoc 默认 8）")
    p.add_argument("--cfg", type=float, help="CFG（ad-hoc 默认 1.0）")
    p.add_argument("--preset", help="preset_resolution（ad-hoc 默认 无）")
    p.add_argument("--count", type=int, help="张数（覆盖角色 count）")
    p.add_argument("--seed", help="固定种子（字符串；留空随机）；覆盖角色 seed")
    p.add_argument("--profile", type=int, help="profile 索引；Krea2 官方 13G 是 3")
    p.add_argument("--lora-set", choices=sorted(LORA_SETS), help="krea3 / krea4 / none；指定后覆盖项目 LoRA")
    p.add_argument("--loras-file", help='JSON 列表 [{"name":"x.safetensors","strength":0.8}]')
    p.add_argument("--output-dir", help="覆盖 custom_output_dir（默认 桌面\\出图）")
    p.add_argument("--no-resume", action="store_true", help="忽略 批量进度.json，强制重跑")
    p.add_argument("--timeout", type=int, default=2400, help="等待秒数（默认 2400；5K 建议 2700）")
    p.add_argument("--allow-busy", action="store_true", help="允许 ComfyUI 队列非空时继续")
    p.add_argument("--heartbeat", type=int, default=60, help="等待时每 N 秒输出一次进度")
    p.add_argument("--result-json", help="把最终结果 JSON 写到这个路径")
    p.add_argument("--dry-run", action="store_true", help="只校验配置/图结构，不写配置、不连 ComfyUI、不生图")
    return p


def main():
    args = build_parser().parse_args()
    result = {
        "ok": False,
        "status": "starting",
        "agent": "createpicture",
        "started_at": now(),
        "args": {k: v for k, v in vars(args).items() if k not in ("prompt", "negative", "prompt_file", "negative_file")},
    }

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if APP_DIR not in sys.path:
        sys.path.insert(0, APP_DIR)

    try:
        cfg, idx, pname, charname, prompt, negative, loras, profile_idx = apply_config(args)
    except Exception as e:
        return fail(result, EXIT_USAGE, str(e), args.result_json)

    result["project"] = {"index": idx, "display": idx + 1, "name": pname}
    result["profile"] = {"index": profile_idx, "name": cfg["profiles"][profile_idx].get("name", "")}
    result["character"] = charname
    result["requested_loras"] = [{"name": n, "strength": s} for n, s in lora_pairs(loras)]
    result["width"] = cfg["width"]
    result["height"] = cfg["height"]
    result["steps"] = cfg["steps"]
    result["cfg"] = cfg["cfg"]
    result["count"] = int([c for c in cfg["projects"][idx]["characters"] if c.get("enabled", True) is not False][0].get("count", 1))

    try:
        import gui
        import auto_gen
    except Exception as e:
        return fail(result, EXIT_VALIDATION, "导入 gui/auto_gen 失败（请用 APP 的 ComfyUI\\python_embeded\\python.exe 运行）：%s" % e, args.result_json)

    cfg["engine"] = gui.profile_engine(cfg["profiles"][profile_idx])
    result["engine"] = cfg["engine"]

    # --- dry run: build the graph the app would submit, no side effects ---
    if args.dry_run:
        try:
            seed_for_graph = int(args.seed) if args.seed not in (None, "") else 1234567
            graph = auto_gen.build_graph(cfg, prompt, negative, seed_for_graph, "agent_dry_run")
            actual = graph_loras(graph)
            result.update({
                "ok": True,
                "status": "dry_run",
                "dry_run": True,
                "config_changed": False,
                "actual_loras": [{"name": n, "strength": s} for n, s in actual],
                "lora_match": lora_match(loras, actual),
                "graph_nodes": len(graph),
                "prompt_chars": len(prompt),
                "negative_chars": len(negative),
            })
            if result["lora_match"] is not True:
                result["ok"] = False
                result["status"] = "error"
                result["error"] = "dry-run 的 LoRA 与请求不一致"
                return emit(result, EXIT_LORA_MISMATCH, args.result_json)
            log("dry-run OK: project=%s display=%d size=%dx%d loras=%d" % (pname, idx + 1, cfg["width"], cfg["height"], len(actual)))
            return emit(result, EXIT_OK, args.result_json)
        except Exception as e:
            return fail(result, EXIT_VALIDATION, "dry-run 构图失败：%s" % e, args.result_json)

    # --- precheck ComfyUI before touching config / UI ---
    server = str(cfg["server"]).rstrip("/")
    try:
        q = http_json(server + "/queue", timeout=6)
    except Exception as e:
        return fail(result, EXIT_COMFY, "连不上 ComfyUI %s：%s\n先启动 ComfyUI（启动ComfyUI.lnk / 批量生图）再跑。" % (server, e), args.result_json)
    running = len(q.get("queue_running") or [])
    pending = len(q.get("queue_pending") or [])
    if (running or pending) and not args.allow_busy:
        return fail(result, EXIT_COMFY, "ComfyUI 队列非空（running=%d pending=%d）。Agent 应串行；等它跑完，或确认后用 --allow-busy。" % (running, pending), args.result_json)

    # --- persist config ---
    backup = backup_config()
    try:
        write_json(CONFIG_PATH, cfg)
    except Exception as e:
        return fail(result, EXIT_USAGE, "写配置失败：%s" % e, args.result_json)

    target_dir = resolve_target_dir(cfg)
    os.makedirs(target_dir, exist_ok=True)
    prefix = "%02d_%s_" % (idx + 1, auto_gen.safe_name(charname))
    before = set(os.path.abspath(p) for p in glob.glob(os.path.join(target_dir, prefix + "*.png")))

    # --- create the offscreen app and swap modal dialogs for logs ---
    from PySide6.QtWidgets import QApplication, QMessageBox

    class _AutoMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def warning(*a, **k):
            log("DIALOG warning: %s" % (" | ".join(str(x) for x in a[:2])))
            return QMessageBox.StandardButton.Ok

        @staticmethod
        def information(*a, **k):
            log("DIALOG information: %s" % (" | ".join(str(x) for x in a[:2])))
            return QMessageBox.StandardButton.Ok

        @staticmethod
        def critical(*a, **k):
            log("DIALOG critical: %s" % (" | ".join(str(x) for x in a[:2])))
            return QMessageBox.StandardButton.Ok

        @staticmethod
        def question(*a, **k):
            log("DIALOG question: %s" % (" | ".join(str(x) for x in a[:2])))
            return QMessageBox.StandardButton.Yes

    gui.QMessageBox = _AutoMessageBox
    qapp = QApplication.instance() or QApplication([])
    win = None
    t_start = time.time()
    try:
        win = gui.MainWindow()
        if win.pidx != idx or str(win.projects[win.pidx].get("name") or "") != pname:
            return fail(result, EXIT_VALIDATION,
                        "启动后当前项目不是目标项目：pidx=%s name=%r（期望 %d / %r）"
                        % (win.pidx, win.projects[win.pidx].get("name") if 0 <= win.pidx < len(win.projects) else None, idx, pname),
                        args.result_json)
        log("start project=%s display=%d size=%sx%s loras=%d adapter_profile=%s"
            % (pname, idx + 1, cfg["width"], cfg["height"], len(loras), cfg["profiles"][profile_idx].get("name", "")))

        ok = win.start_run()
        if not ok:
            log_tail = win.log_edit.toPlainText()[-2000:] if getattr(win, "log_edit", None) else ""
            result["log_tail"] = log_tail
            return fail(result, EXIT_START, "start_run() 返回 False；看 log_tail / 上面的 DIALOG。", args.result_json)

        last_beat = 0.0
        while time.time() - t_start < args.timeout:
            qapp.processEvents()
            w = getattr(win, "worker", None)
            if w is None or not w.isRunning():
                break
            if args.heartbeat and time.time() - last_beat >= args.heartbeat:
                last_beat = time.time()
                cur = [p for p in glob.glob(os.path.join(target_dir, prefix + "*.png")) if os.path.abspath(p) not in before]
                log("waiting %.0fs; new_png=%d" % (time.time() - t_start, len(cur)))
            time.sleep(0.25)
        qapp.processEvents()

        w = getattr(win, "worker", None)
        still_running = bool(w is not None and w.isRunning())
        if still_running:
            log("timeout after %ss, stopping worker" % args.timeout)
            try:
                win.stop_run()
            except Exception:
                pass
            for _ in range(40):
                qapp.processEvents()
                if not (getattr(win, "worker", None) and win.worker.isRunning()):
                    break
                time.sleep(0.25)
            log_tail = win.log_edit.toPlainText()[-2000:] if getattr(win, "log_edit", None) else ""
            result.update({"status": "timeout", "log_tail": log_tail, "elapsed_sec": round(time.time() - t_start, 1)})
            return fail(result, EXIT_TIMEOUT, "等待超过 %ss；已尝试停止，请检查 ComfyUI 队列/日志。" % args.timeout, args.result_json)

        elapsed = round(time.time() - t_start, 1)
        qapp.processEvents()
        time.sleep(0.5)
        qapp.processEvents()
        log_tail = win.log_edit.toPlainText()[-4000:] if getattr(win, "log_edit", None) else ""
        files = sorted(
            [p for p in glob.glob(os.path.join(target_dir, prefix + "*.png")) if os.path.abspath(p) not in before],
            key=os.path.getmtime,
        )
        result.update({"elapsed_sec": elapsed, "log_tail": log_tail, "output_dir": target_dir})
        if not files:
            if "跳过（已完成）" in log_tail:
                result.update({"ok": True, "status": "skipped", "files": [], "resume_skipped": True,
                               "message": "进度文件里已完成，本次没有新图；需要重跑加 --no-resume。"})
                return emit(result, EXIT_OK, args.result_json)
            return fail(result, EXIT_NO_OUTPUT, "进程结束了但没有发现新 PNG（prefix=%s）。若被 resume 跳过，加 --no-resume；否则看 log_tail。" % prefix, args.result_json)

        # --- inspect outputs and actual ComfyUI graph ---
        try:
            from PIL import Image
            have_pil = True
        except Exception:
            have_pil = False

        out_files = []
        all_actual = None
        sidecar_loras = None
        prompt_ids = []
        for p in files:
            sidecar = os.path.splitext(p)[0] + ".json"
            meta = None
            if os.path.exists(sidecar):
                try:
                    meta = read_json(sidecar)
                except Exception:
                    meta = None
            w = h = None
            if have_pil:
                try:
                    with Image.open(p) as im:
                        w, h = im.size
                except Exception:
                    pass
            pid = str((meta or {}).get("comfy_prompt_id") or "")
            if pid and pid not in prompt_ids:
                prompt_ids.append(pid)
            if sidecar_loras is None and meta:
                sidecar_loras = lora_pairs(meta.get("loras") or [])
            out_files.append({
                "path": os.path.abspath(p),
                "name": os.path.basename(p),
                "bytes": os.path.getsize(p),
                "width": w,
                "height": h,
                "sidecar": sidecar if os.path.exists(sidecar) else None,
                "comfy_prompt_id": pid or None,
                "seed": (meta or {}).get("seed"),
                "sidecar_loras": [{"name": n, "strength": s} for n, s in lora_pairs((meta or {}).get("loras") or [])],
            })

        for pid in prompt_ids:
            try:
                rec = http_json(server + "/history/" + pid, timeout=8).get(pid)
            except Exception:
                rec = None
            if not rec:
                continue
            graph = None
            try:
                graph = rec.get("prompt", [None, None, None])[2]
            except Exception:
                graph = None
            all_actual = graph_loras(graph)
            break

        actual_pairs = all_actual
        expected_pairs = lora_pairs(loras)
        match = None if actual_pairs is None else (actual_pairs == expected_pairs)
        warnings = []
        if actual_pairs is None:
            warnings.append("无法从 ComfyUI /history 读取执行图，LoRA 未校验（sidecar 可能不准）")
        elif not match:
            warnings.append("执行图 LoRA 与请求不一致：期望 %s，实际 %s" % (expected_pairs, actual_pairs))
        if sidecar_loras is not None and actual_pairs is not None and sidecar_loras != actual_pairs:
            warnings.append("sidecar 记录的 LoRA 与执行图不一致：sidecar=%s actual=%s" % (sidecar_loras, actual_pairs))

        result.update({
            "ok": True,
            "status": "generated",
            "files": out_files,
            "actual_loras": None if actual_pairs is None else [{"name": n, "strength": s} for n, s in actual_pairs],
            "sidecar_loras": None if sidecar_loras is None else [{"name": n, "strength": s} for n, s in sidecar_loras],
            "lora_match": match,
            "warnings": warnings,
            "backup": backup,
        })
        if actual_pairs is not None and not match:
            return emit(result, EXIT_LORA_MISMATCH, args.result_json)
        return emit(result, EXIT_OK, args.result_json)
    except Exception as e:
        result["log_tail"] = (win.log_edit.toPlainText()[-2000:] if win is not None and getattr(win, "log_edit", None) else "")
        return fail(result, EXIT_START, "运行异常：%r" % (e,), args.result_json)
    finally:
        try:
            if win is not None:
                win.close()
        except Exception:
            pass
        try:
            qapp.quit()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
