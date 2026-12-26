# -*- coding: utf-8 -*-
"""
批量生图 图形界面（PySide6）
- 人物分组，每个人物下多条提示词（提示词1/2/3...）
- 每条提示词可填：数目（出几张）、正、负
- 支持添加/删除提示词、添加/删除人物
- 项目队列、项目角色开关、按项目 LoRA、断点续跑、元数据图库、超分与内置看图器
"""

import copy
import glob
import io
import json
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QUrl, QMimeData, QLockFile, QPoint, QPointF, QSize, QRectF
from PySide6.QtGui import (QFont, QPixmap, QDesktopServices, QDrag, QIntValidator, QIcon, QPainter,
                           QColor, QPen, QBrush, QLinearGradient, QImage, QPolygonF)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFrame, QGroupBox, QHBoxLayout, QFileDialog, QInputDialog, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QSpinBox, QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
    QFormLayout, QSizePolicy,
)

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import auto_gen
import image_library
import image_meta
from image_library import DEFAULT_DB_PATH as IMAGE_DB_PATH
from library_ui import ImageDropButton, ImageLookupDialog
from postprocess import PostProcessWindow

auto_gen.BASE = APP_DIR
auto_gen.CONFIG_PATH = os.path.join(APP_DIR, "配置.json")
auto_gen.STATE_PATH = os.path.join(APP_DIR, "批量进度.json")
auto_gen.OUTPUT_DIR = os.path.join(APP_DIR, "ComfyUI", "ComfyUI", "output")

CONFIG_PATH = auto_gen.CONFIG_PATH

SEED_MAX = 2 ** 31 - 1


def parse_seed_input(value):
    """空字符串 -> None（随机）；合法整数 -> int；其它 -> None。"""
    s = str(value if value is not None else "").strip()
    if not s:
        return None
    try:
        n = int(s)
    except (TypeError, ValueError):
        return None
    if n < 0 or n > SEED_MAX:
        return None
    return n


def pick_job_seed(base_seed, job_index):
    """没有基准 seed 时随机；有则按本角色/本组第几张递增（job_index 从 1 开始）。"""
    if base_seed is None:
        return random.randint(1, SEED_MAX)
    return (base_seed + (job_index - 1)) % (SEED_MAX + 1)


def image_wait_timeout(cfg):
    """Max seconds to wait for one ComfyUI image (default 60 min).

    5K + 4 LoRA + lowvram can exceed 30 min; override via config
    `image_timeout_sec` (600..14400).
    """
    try:
        v = int((cfg or {}).get("image_timeout_sec") or 3600)
        return max(600, min(14400, v))
    except (TypeError, ValueError):
        return 3600


def config_backup_dir():
    return os.path.join(os.path.dirname(os.path.abspath(CONFIG_PATH)), "配置备份")


def backup_config_file(keep=60):
    """Snapshot the current 配置.json before it is overwritten (auto-backup)."""
    try:
        if not CONFIG_PATH or not os.path.exists(CONFIG_PATH):
            return ""
        d = config_backup_dir()
        os.makedirs(d, exist_ok=True)
        base = time.strftime("%Y%m%d_%H%M%S")
        ms = int((time.time() % 1) * 1000)
        dst = os.path.join(d, "配置_%s_%03d.json" % (base, ms))
        i = 1
        while os.path.exists(dst):
            dst = os.path.join(d, "配置_%s_%03d_%d.json" % (base, ms, i))
            i += 1
        shutil.copy2(CONFIG_PATH, dst)
        try:
            files = sorted(f for f in os.listdir(d) if f.lower().endswith(".json"))
            for old in files[:-max(1, int(keep))]:
                os.remove(os.path.join(d, old))
        except Exception:
            pass
        return dst
    except Exception:
        return ""


def _acquire_single_instance():
    """One GUI instance per machine (temp lock shared by C/E copies). False = already running."""
    try:
        lock = QLockFile(os.path.join(tempfile.gettempdir(), "createpicture_gui.lock"))
        try:
            lock.setStaleLockTime(30000)
        except Exception:
            pass
        if lock.tryLock(150):
            return lock
        return False
    except Exception:
        return None


def default_chars():
    return [{
        "name": "人物1", "negative": "",
        "prompts": [{"prompt": "", "negative": "", "count": 4}],
    }]


def default_profiles():
    return [
        {
            "name": "Animagine XL 4.0（本地 8188）",
            "server": "http://127.0.0.1:8188",
            "engine": "sdxl",
            "checkpoint": "animagine-xl-4.0.safetensors",
            "comfy_output": os.path.join(APP_DIR, "ComfyUI", "ComfyUI", "output"),
            "output_dir": "",
            "start_bat": os.path.join(APP_DIR, "ComfyUI", "run_nvidia_gpu.bat"),
            "loras": [],
        },
        {
            "name": "WAI-illustrious v17（本地 8189）",
            "server": "http://127.0.0.1:8189",
            "engine": "sdxl",
            "checkpoint": "waiIllustriousSDXL_v170.safetensors",
            "comfy_output": os.path.join(APP_DIR, "出图", "未同步"),
            "output_dir": os.path.join(APP_DIR, "出图", "未同步"),
            "start_bat": os.path.join(APP_DIR, "ComfyUI", "run_nvidia_gpu.bat"),
            "loras": [],
        },
        {
            "name": "Anima Base v1.0（C盘 · 8188）",
            "server": "http://127.0.0.1:8188",
            "engine": "anima",
            "checkpoint": "anima-base-v1.0.safetensors",
            "comfy_output": os.path.join(APP_DIR, "ComfyUI", "ComfyUI", "output"),
            "output_dir": "",
            "start_bat": os.path.join(APP_DIR, "ComfyUI", "run_nvidia_gpu.bat"),
            "anima_unet": "anima-base-v1.0.safetensors",
            "anima_clip": "qwen_3_06b_base.safetensors",
            "anima_vae": "qwen_image_vae.safetensors",
            "ui_width": 1024,
            "ui_height": 1024,
            "ui_steps": 30,
            "ui_cfg": 4.0,
            "loras": [],
            "single_default_loras": [],
            "project_loras": {},
        },
        {
            "name": "Krea 2 官方 13G（C盘 · 8188）",
            "server": "http://127.0.0.1:8188",
            "engine": "krea2",
            "checkpoint": "krea2_turbo_fp8.safetensors",
            "comfy_output": os.path.join(APP_DIR, "ComfyUI", "ComfyUI", "output"),
            "output_dir": "",
            "start_bat": os.path.join(APP_DIR, "ComfyUI", "run_nvidia_gpu.bat"),
            "krea_unet": "krea2_turbo_fp8.safetensors",
            "krea_clip": "qwen3vl_4b_fp8_scaled.safetensors",
            "krea_vae": "qwen_image_vae.safetensors",
            "krea_sampler": "euler",
            "krea_scheduler": "simple",
            "ui_width": 1024,
            "ui_height": 1024,
            "ui_steps": 8,
            "ui_cfg": 1.0,
            "loras": [],
            "single_default_loras": [],
            "project_loras": {},
        },
        {
            "name": "Krea 2 Cat Tower 小模型（C盘 · 8188）",
            "server": "http://127.0.0.1:8188",
            "engine": "krea2",
            "checkpoint": "krea2_cat_tower_turbo_int4_convrot_v1.0.safetensors",
            "comfy_output": os.path.join(APP_DIR, "ComfyUI", "ComfyUI", "output"),
            "output_dir": "",
            "start_bat": os.path.join(APP_DIR, "ComfyUI", "run_nvidia_gpu.bat"),
            "krea_unet": "krea2_cat_tower_turbo_int4_convrot_v1.0.safetensors",
            "krea_clip": "qwen3vl_4b_fp8_scaled.safetensors",
            "krea_vae": "qwen_image_vae.safetensors",
            "krea_sampler": "er_sde",
            "krea_scheduler": "simple",
            "ui_width": 1024,
            "ui_height": 1024,
            "ui_steps": 12,
            "ui_cfg": 1.0,
            "loras": [],
            "single_default_loras": [],
            "project_loras": {},
        },
    ]


def _path_ancestors(path, limit=8):
    out = []
    try:
        d = os.path.abspath(str(path or ""))
    except Exception:
        return out
    if not d:
        return out
    for _ in range(limit):
        if not d:
            break
        out.append(d)
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return out


def default_start_bat(prof):
    """Derive the ComfyUI launcher from this profile's output dir (C/E portable layouts)."""
    candidates = []
    co = resolve_path(prof.get("comfy_output") or "")
    for d in _path_ancestors(co):
        candidates.append(os.path.join(d, "run_nvidia_gpu.bat"))
        candidates.append(os.path.join(d, "ComfyUI", "run_nvidia_gpu.bat"))
    candidates.append(os.path.join(APP_DIR, "ComfyUI", "run_nvidia_gpu.bat"))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return candidates[-1] if candidates else ""


def resolve_path(p):
    if not p:
        return ""
    if os.path.isabs(p):
        return os.path.normpath(p)
    return os.path.normpath(os.path.join(APP_DIR, p))


def pick_profile(cfg):
    profs = cfg.get("profiles") or default_profiles()
    idx = int(cfg.get("profile") or 0)
    idx = max(0, min(idx, len(profs) - 1))
    return profs[idx]


def effective_paths(cfg):
    """返回 (ComfyUI 实际输出目录, 最终目标目录)。"""
    prof = pick_profile(cfg)
    comfy_out = resolve_path(prof.get("comfy_output") or "ComfyUI/ComfyUI/output")
    custom = (cfg.get("custom_output_dir") or "").strip()
    if custom:
        target = resolve_path(custom)
    else:
        target = resolve_path(prof.get("output_dir") or prof.get("comfy_output") or "ComfyUI/ComfyUI/output")
    return comfy_out, target


# ---------------- LoRA ----------------
def profile_lora_dir(prof):
    """当前环境 ComfyUI 的 LoRA 目录（按启动脚本/输出目录推导，兼容 C/E 两套便携版）。"""
    candidates = []

    def add_for(base):
        if not base:
            return
        candidates.append(os.path.join(base, "ComfyUI", "ComfyUI", "models", "loras"))
        candidates.append(os.path.join(base, "ComfyUI", "models", "loras"))
        candidates.append(os.path.join(base, "models", "loras"))

    bat = prof.get("start_bat") or default_start_bat(prof)
    if bat:
        add_for(os.path.dirname(resolve_path(bat)))
    for key in ("comfy_output", "output_dir"):
        p = resolve_path(prof.get(key) or "")
        for d in _path_ancestors(p):
            add_for(d)
    for c in candidates:
        if c and os.path.isdir(c):
            return c
    return candidates[0] if candidates else ""


def scan_loras(prof):
    d = profile_lora_dir(prof)
    if not d or not os.path.isdir(d):
        return []
    exts = (".safetensors", ".ckpt", ".pt", ".pth", ".bin")
    names = []
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in files:
            if f.lower().endswith(exts):
                names.append(os.path.relpath(os.path.join(root, f), d).replace("\\", "/"))
    return sorted(names, key=str.lower)


def server_loras(server):
    try:
        info = auto_gen.get_json(str(server).rstrip("/") + "/object_info/LoraLoader")
        node = (info or {}).get("LoraLoader") or {}
        req = (node.get("input") or {}).get("required") or {}
        lst = req.get("lora_name") or []
        if lst and isinstance(lst[0], list):
            return [str(x) for x in lst[0]]
    except Exception:
        pass
    return []


def available_loras(prof):
    """只返回当前 profile 引擎可用的 LoRA（Anima 与 SDXL/Illustrious 严格隔离）。"""
    engine = profile_engine(prof)
    names = set(scan_loras(prof))
    names.update(server_loras(prof.get("server", "")))
    out = []
    for name in names:
        family = lora_family_by_name(name, prof)
        if family is None:
            # 服务端列表里但本地找不到的文件：SDXL 环境保留兼容行为，Anima/Krea2 不混入。
            if engine not in ("anima", "krea2"):
                out.append(name)
        elif lora_family_allowed(family, engine):
            out.append(name)
    return sorted(out, key=str.lower)


LORA_FAMILY_SDXL = "sdxl"
LORA_FAMILY_ANIMA = "anima"
LORA_FAMILY_KREA2 = "krea2"
LORA_FAMILY_OTHER = "other"
_LORA_HEADER_CACHE = {}
_ANIMA_LORA_RX = re.compile(
    r"lora_unet_(?:llm_adapter|blocks[._-]?\d+[._-]?(?:self_attn|cross_attn|mlp|adaln))",
    re.I,
)
_SDXL_LORA_RX = re.compile(
    r"lora_(?:unet[._-](?:input_blocks|output_blocks|middle_block|time_embed|label_emb|down_blocks|up_blocks)|te1_|te2_)",
    re.I,
)
_KREA2_LORA_RX = re.compile(r"text_fusion|(?:^|\n)transformer\.", re.I)


def profile_engine(prof):
    """当前环境的底模引擎；旧配置没有 engine 字段时按 SDXL 处理。"""
    e = str((prof or {}).get("engine") or "").strip().lower()
    if e in ("illustrious", "sd_xl", "stable-diffusion-xl"):
        return LORA_FAMILY_SDXL
    if e in ("krea2", "krea 2", "krea_2", "krea-2"):
        return LORA_FAMILY_KREA2
    return e or LORA_FAMILY_SDXL


def engine_display_name(engine):
    e = str(engine or "").strip().lower()
    if e == LORA_FAMILY_ANIMA:
        return "Anima"
    if e == LORA_FAMILY_KREA2:
        return "Krea 2"
    if e in (LORA_FAMILY_SDXL, "illustrious"):
        return "SDXL / Illustrious"
    return e.upper() or "SDXL"


RESOLUTION_PRESETS = (
    "无",
    "1024×1024",
    "1280×720",
    "1536×1024",
    "1920×1080",
    "2048×1024",
    "2048×1152",
    "2560×1080",
    "2560×1440",
    "3440×1440",
    "1080×1920",
    "1440×2560",
    "2048×2048",
)

PROFILE_UI_KEYS = (
    ("width", "ui_width", int),
    ("height", "ui_height", int),
    ("steps", "ui_steps", int),
    ("cfg", "ui_cfg", float),
)


def ensure_profile_ui_fields(prof, cfg):
    """旧配置没有按环境保存尺寸/步数时，用当前全局值补齐。"""
    for key, ui_key, cast in PROFILE_UI_KEYS:
        if ui_key in prof:
            continue
        try:
            prof[ui_key] = cast(cfg.get(key))
        except (TypeError, ValueError):
            pass


def apply_profile_ui_to_cfg(prof, cfg):
    """让 cfg 的宽高/步数/CFG 跟随当前环境的独立设置。"""
    for key, ui_key, cast in PROFILE_UI_KEYS:
        if ui_key in prof:
            try:
                cfg[key] = cast(prof.get(ui_key))
            except (TypeError, ValueError):
                pass


def lora_family_allowed(family, engine):
    e = str(engine or "").strip().lower()
    if e in (LORA_FAMILY_ANIMA, LORA_FAMILY_KREA2):
        return family == e
    if e in (LORA_FAMILY_SDXL, "illustrious"):
        return family == LORA_FAMILY_SDXL
    return family == e


def _safetensors_header(path):
    try:
        st = os.stat(path)
        key = (os.path.normcase(os.path.abspath(path)), int(st.st_mtime_ns), int(st.st_size))
        if key in _LORA_HEADER_CACHE:
            return _LORA_HEADER_CACHE[key]
    except OSError:
        return None
    header = None
    try:
        with open(path, "rb") as f:
            prefix = f.read(8)
            if len(prefix) != 8:
                raise ValueError("bad safetensors prefix")
            size = struct.unpack("<Q", prefix)[0]
            if size <= 0 or size > 128 * 1024 * 1024:
                raise ValueError("bad safetensors header size")
            header = json.loads(f.read(size).decode("utf-8"))
            if not isinstance(header, dict):
                header = None
    except Exception:
        header = None
    _LORA_HEADER_CACHE[key] = header
    return header


def lora_family_from_path(path):
    """按 safetensors 头识别家族；读不到头时旧格式（ckpt/pt）按 SDXL 兜底。"""
    header = _safetensors_header(path)
    if header is None:
        return LORA_FAMILY_SDXL if str(path).lower().endswith((".ckpt", ".pt", ".pth", ".bin")) else LORA_FAMILY_OTHER
    meta = header.get("__metadata__")
    meta = meta if isinstance(meta, dict) else {}
    arch = str(meta.get("modelspec.architecture") or "").lower()
    base = str(meta.get("ss_base_model_version") or "").lower()
    # Krea 2 LoRAs can use DiT-like keys similar to Anima, so metadata/filename
    # detection must run before the Anima key heuristic.
    meta_text = " ".join(str(v) for v in meta.values()).lower()
    fname = os.path.basename(str(path)).lower()
    if re.search(r"krea[\s._-]?2", " ".join((arch, base, meta_text, fname))):
        return LORA_FAMILY_KREA2
    if "anima" in arch or "anima" in base:
        return LORA_FAMILY_ANIMA
    keys = [k for k in header.keys() if k != "__metadata__"]
    joined = "\n".join(keys)
    # Krea 2 LoRAs (Comfy-Org style) use transformer.* / text_fusion.* keys,
    # often without __metadata__; detect these before the generic Anima/SDXL
    # key heuristics.
    if _KREA2_LORA_RX.search(joined):
        return LORA_FAMILY_KREA2
    # Anima DiT LoRA keys (e.g. lora_unet_blocks_0_cross_attn_*), including
    # llm_adapter blocks in newer Anima training.
    if _ANIMA_LORA_RX.search(joined):
        return LORA_FAMILY_ANIMA
    if "stable-diffusion-xl" in arch or "sdxl" in base or _SDXL_LORA_RX.search(joined):
        return LORA_FAMILY_SDXL
    return LORA_FAMILY_OTHER


def lora_family_by_name(name, prof):
    """按当前环境的 LoRA 目录查找并分类；文件不在本地时返回 None。"""
    try:
        d = profile_lora_dir(prof)
        rel = str(name or "").strip().replace("\\", "/")
        if not d or not rel:
            return None
        path = os.path.join(d, *[part for part in rel.split("/") if part not in ("", ".")])
        if not os.path.isfile(path):
            return None
        return lora_family_from_path(path)
    except Exception:
        return None


def filter_lora_entries(entries, prof):
    """清理出当前引擎可用的 LoRA 条目；缺失文件保留，避免因临时断盘丢失配置。"""
    out = []
    engine = profile_engine(prof)
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        name = _lora_dict_name(entry)
        if not name:
            continue
        family = lora_family_by_name(name, prof)
        if family is None or lora_family_allowed(family, engine):
            out.append(copy.deepcopy(entry))
    return out


DEFAULT_PROJECT_LORA_SPECS = (
    ("fingers_adjuster_illustrious2.0stable_v1.0.safetensors", 0.55),
    ("highresbodyfix_v1.safetensors", 0.55),
)


def default_project_loras(prof):
    """Default LoRAs for newly-created projects, filtered by what this environment has."""
    try:
        names = set(available_loras(prof))
    except Exception:
        names = set()
    return [{"name": n, "strength": s} for n, s in DEFAULT_PROJECT_LORA_SPECS if n in names]


def _lora_dict_name(entry):
    return str((entry or {}).get("name") or "").strip()


def ensure_single_default_loras(prof):
    """Lazily initialize per-profile defaults for single-person projects."""
    d = prof.get("single_default_loras")
    if not isinstance(d, list):
        d = default_project_loras(prof)
        prof["single_default_loras"] = d
    cleaned = filter_lora_entries(d, prof)
    if cleaned != prof.get("single_default_loras"):
        prof["single_default_loras"] = cleaned
    return prof["single_default_loras"]


def merge_single_loras(defaults, normals):
    """Effective LoRA list for a single project: defaults first, then project-only LoRAs."""
    out = []
    seen = set()
    for source in (defaults or [], normals or []):
        for entry in source:
            if not isinstance(entry, dict):
                continue
            name = _lora_dict_name(entry)
            if not name or name in seen:
                continue
            seen.add(name)
            out.append(copy.deepcopy(entry))
    return out


def split_single_defaults(loras, defaults):
    """Project-specific LoRA entries only (used in project_loras for single projects)."""
    default_names = {_lora_dict_name(x) for x in (defaults or []) if _lora_dict_name(x)}
    out = []
    for entry in loras or []:
        if not isinstance(entry, dict):
            continue
        name = _lora_dict_name(entry)
        if name and name not in default_names:
            out.append(copy.deepcopy(entry))
    return out


SHARED_ROOT = APP_DIR
LORA_NOTES_PATH = os.path.join(SHARED_ROOT if os.path.isdir(SHARED_ROOT) else APP_DIR, "LoRA备注.json")


def load_lora_notes():
    try:
        with open(LORA_NOTES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_lora_notes(notes):
    try:
        tmp = LORA_NOTES_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(notes, f, ensure_ascii=False, indent=1)
        os.replace(tmp, LORA_NOTES_PATH)
    except Exception:
        pass


LORA_ORDER_PATH = os.path.join(SHARED_ROOT if os.path.isdir(SHARED_ROOT) else APP_DIR, "LoRA整理.json")


def load_lora_order():
    """Saved LoRA order (list of file names). Kept in LoRA整理.json with other local LoRA data."""
    try:
        with open(LORA_ORDER_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("order") or []
    if isinstance(data, list):
        return [str(x) for x in data if str(x).strip()]
    return []


def save_lora_order(order):
    """Persist the full LoRA order; preserve any other keys already in LoRA整理.json."""
    try:
        data = {}
        try:
            with open(LORA_ORDER_PATH, "r", encoding="utf-8") as f:
                old = json.load(f)
            if isinstance(old, dict):
                data = old
        except Exception:
            pass
        data["order"] = [str(x) for x in (order or [])]
        tmp = LORA_ORDER_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, LORA_ORDER_PATH)
    except Exception:
        pass


LORA_PREVIEW_DIR = os.path.join(SHARED_ROOT if os.path.isdir(SHARED_ROOT) else APP_DIR, "LoRA预览")
LORA_PREVIEW_MAP_PATH = os.path.join(SHARED_ROOT if os.path.isdir(SHARED_ROOT) else APP_DIR, "LoRA预览.json")


def load_lora_previews():
    try:
        with open(LORA_PREVIEW_MAP_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_lora_previews(mapping):
    try:
        tmp = LORA_PREVIEW_MAP_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(mapping, f, ensure_ascii=False, indent=1)
        os.replace(tmp, LORA_PREVIEW_MAP_PATH)
    except Exception:
        pass


class PreviewLabel(QLabel):
    doubleClicked = Signal()

    def mouseDoubleClickEvent(self, event):
        self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)


# ---------------- 出图计数（累计 / 今日 / 效率） ----------------
STATS_PATH = os.path.join(SHARED_ROOT if os.path.isdir(SHARED_ROOT) else APP_DIR, "生图统计.json")
BASELINE = {
    "total_base": 835,
    "today_base_date": "2026-12-16",
    "today_base_count": 80,
    "today_base_seconds": 2008.0,   # 80 张 × 约 25.1 秒（按上一轮进度估算）
}


def save_stats(st):
    tmp = STATS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATS_PATH)


def load_stats():
    st = {}
    if os.path.exists(STATS_PATH):
        try:
            with open(STATS_PATH, "r", encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            st = {}
    if not st:
        st = dict(BASELINE)
        st["records"] = []
        try:
            save_stats(st)
        except Exception:
            pass
    for k, v in BASELINE.items():
        st.setdefault(k, v)
    st.setdefault("records", [])
    return st


def add_stat_record(rec):
    st = load_stats()
    st.setdefault("records", []).append(rec)
    save_stats(st)


def stats_summary():
    st = load_stats()
    today = time.strftime("%Y-%m-%d")
    recs = st.get("records", [])
    total = int(st.get("total_base", 0)) + len(recs)
    base_cnt, base_sec = 0, 0.0
    if today == st.get("today_base_date"):
        base_cnt = int(st.get("today_base_count", 0) or 0)
        base_sec = float(st.get("today_base_seconds", 0) or 0)
    trecs = [r for r in recs if str(r.get("date") or str(r.get("time", ""))[:10]) == today]
    cnt = base_cnt + len(trecs)
    sec = base_sec + sum(float(r.get("seconds") or 0) for r in trecs)
    eff = (cnt * 3600.0 / sec) if cnt and sec > 0 else 0.0
    return total, cnt, eff, (sec / cnt if cnt else 0.0)


def load_base_config():
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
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
    cfg.pop("seed", None)  # 旧版全局 seed 已废弃，改为角色/双人组级
    cfg.setdefault("output_dir", "ComfyUI/ComfyUI/output")
    cfg.setdefault("profiles", default_profiles())
    profs = [p for p in cfg["profiles"] if isinstance(p, dict) and p.get("name")]
    if not profs:
        profs = default_profiles()
    cfg["profiles"] = profs
    # LoRA 列表（挂在每个环境下面，C/E 各自独立）
    for p in profs:
        p.setdefault("engine", "sdxl")
        ensure_profile_ui_fields(p, cfg)
        cleaned = []
        for l in (p.get("loras") or []):
            if isinstance(l, dict) and str(l.get("name") or "").strip():
                try:
                    st = float(l.get("strength", 0.8))
                except (TypeError, ValueError):
                    st = 0.8
                cleaned.append({"name": str(l["name"]).strip(), "strength": st,
                                "note": str(l.get("note") or "").strip()})
        # 按当前底模过滤历史 LoRA 配置，Anima 与 SDXL 不互相泄露。
        p["loras"] = filter_lora_entries(cleaned, p)
        if isinstance(p.get("single_default_loras"), list):
            p["single_default_loras"] = filter_lora_entries(p.get("single_default_loras"), p)
        store = p.get("project_loras")
        if isinstance(store, dict):
            for name, vals in list(store.items()):
                if isinstance(vals, list):
                    store[name] = filter_lora_entries(vals, p)
    if "profile" not in cfg:
        cfg["profile"] = 1 if "8189" in str(cfg.get("server", "")) else 0
    cfg["profile"] = max(0, min(int(cfg.get("profile") or 0), len(profs) - 1))
    apply_profile_ui_to_cfg(profs[cfg["profile"]], cfg)
    cfg.setdefault("custom_output_dir", "")
    # ---- 新结构：projects = [{name, characters:[{name/prompt/negative/count/enabled}]}] ----
    # 旧结构 characters = [{name, prompts:[...]}] 会自动迁移成 项目→人物
    projects = []
    raw_projects = cfg.get("projects")
    if isinstance(raw_projects, list) and raw_projects:
        for pr in raw_projects:
            if not isinstance(pr, dict):
                continue
            pname = str(pr.get("name") or "项目")
            is_multi = (str(pr.get("kind") or "").strip().lower() == "multi"
                        or isinstance(pr.get("multi"), dict))
            is_dual = (str(pr.get("kind") or "").strip().lower() == "dual"
                       or isinstance(pr.get("dual"), dict))
            characters = []
            for i, c in enumerate(pr.get("characters", []) or [], 1):
                if not isinstance(c, dict):
                    continue
                characters.append({
                    "name": str(c.get("name") or ("人物%d" % i)),
                    "prompt": str(c.get("prompt") or ""),
                    "negative": str(c.get("negative") or ""),
                    "count": max(1, int(c.get("count") or 1)),
                    "enabled": _char_enabled(c),
                    "seed": str(c.get("seed") or "").strip(),
                    "width": _char_dimension(c.get("width")),
                    "height": _char_dimension(c.get("height")),
                })
            if not characters and not is_multi and not is_dual:
                characters = [{"name": "人物1", "prompt": "", "negative": "", "count": 4, "enabled": True, "seed": ""}]
            # IMPORTANT: preserve project-level fields (kind/multi/anything else).
            # Rebuilding only {name, characters} silently downgraded multi projects and dropped enabled flags.
            new_pr = copy.deepcopy(pr)
            new_pr["name"] = pname
            new_pr["characters"] = characters
            if is_multi:
                new_pr["kind"] = "multi"
                if not isinstance(new_pr.get("multi"), dict):
                    new_pr["multi"] = {"groups": [_new_multi_group()], "active": 0}
            projects.append(new_pr)
    if not projects:
        chars = cfg.get("characters") or default_chars()
        for pj, ch in enumerate(chars, 1):
            pname = str(ch.get("name") or ("项目%d" % pj))
            characters = []
            for i, pr in enumerate(ch.get("prompts", []) or [], 1):
                characters.append({
                    "name": "人物%d" % i,
                    "prompt": str(pr.get("prompt") or pr.get("positive") or ""),
                    "negative": str(pr.get("negative") or ""),
                    "count": max(1, int(pr.get("count") or 1)),
                    "seed": str(pr.get("seed") or "").strip(),
                })
            if not characters:
                characters = [{"name": "人物1", "prompt": "", "negative": "", "count": 4, "seed": ""}]
            projects.append({"name": pname, "characters": characters})
    if "project" not in cfg:
        names = [p["name"] for p in projects]
        cfg["project"] = names.index("wuzang") if "wuzang" in names else 0
    cfg["project"] = max(0, min(int(cfg.get("project") or 0), len(projects) - 1))
    cfg.setdefault("preset_resolution", "无")
    # Project-level run presets: each project keeps its own model/env, preset resolution,
    # custom width/height, steps and CFG. Old configs inherit current globals once; after
    # that they are edited and saved per project.
    for pr in projects:
        try:
            pr["profile"] = max(0, min(int(pr.get("profile", cfg.get("profile", 0))), len(profs) - 1))
        except (TypeError, ValueError):
            pr["profile"] = int(cfg.get("profile", 0))
        preset = str(pr.get("preset_resolution") or cfg.get("preset_resolution") or "无").strip()
        pr["preset_resolution"] = preset or "无"
        for key, lo, hi in (("width", 64, 8192), ("height", 64, 8192), ("steps", 1, 150)):
            try:
                pr[key] = max(lo, min(hi, int(pr.get(key, cfg.get(key)))))
            except (TypeError, ValueError):
                pr[key] = max(lo, min(hi, int(cfg.get(key) or lo)))
        try:
            pr["cfg"] = max(0.5, min(20.0, float(pr.get("cfg", cfg.get("cfg")))))
        except (TypeError, ValueError):
            pr["cfg"] = float(cfg.get("cfg") or 1.0)
    cfg["projects"] = projects
    # 旧字段镜像（给命令行脚本兜底）：当前项目按旧格式写一份
    cur_proj = projects[cfg["project"]]
    cfg["characters"] = [{
        "name": cur_proj["name"], "negative": "",
        "prompts": [{"prompt": c["prompt"], "negative": c["negative"], "count": c["count"]}
                    for c in cur_proj["characters"]],
    }]
    return cfg


class CharDragHandle(QLabel):
    """Apple Music 风格的拖动手柄，按住拖动调整人物顺序。"""

    def __init__(self, card):
        super().__init__("≡")
        self.card = card
        self._press_pos = None
        self.setObjectName("dragHandle")
        self.setToolTip("按住拖动，调整人物顺序")
        self.setCursor(Qt.OpenHandCursor)
        self.setFixedWidth(18)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("color: #8a8f98; font-size: 16px; font-weight: bold;")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_pos is None or not (event.buttons() & Qt.LeftButton):
            return
        if (event.position().toPoint() - self._press_pos).manhattanLength() < QApplication.startDragDistance():
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(CARD_MIME, str(self.card.index).encode("utf-8"))
        drag.setMimeData(mime)
        drag.exec(Qt.MoveAction)
        self._press_pos = None
        self.setCursor(Qt.OpenHandCursor)

    def mouseReleaseEvent(self, event):
        self._press_pos = None
        self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(event)


def _char_enabled(ch):
    try:
        v = ch.get("enabled", True)
    except Exception:
        return False
    if isinstance(v, str):
        return v.strip().lower() not in ("0", "false", "no", "off")
    return bool(v)


def _char_dimension(value):
    """Per-character resolution override; 0/empty means use the project default."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(8192, n))


MULTI_DEFAULT_NEGATIVE = (
    "feature mixing, features bleeding between characters, mixed hair colors, swapped outfits, "
    "3girls, multiple girls, crowd, bad anatomy, bad hands, extra fingers, missing fingers")


def _is_multi_project(proj):
    if not isinstance(proj, dict):
        return False
    return str(proj.get("kind") or "").strip().lower() == "multi" or isinstance(proj.get("multi"), dict)


def _is_dual_project(proj):
    if not isinstance(proj, dict):
        return False
    return str(proj.get("kind") or "").strip().lower() == "dual" or isinstance(proj.get("dual"), dict)


def _dual_config(proj):
    d = proj.get("dual") if isinstance(proj, dict) else None
    return d if isinstance(d, dict) else {}


def _find_dual_profile(profs, want_wai=False, want_krea=False, fallback=0):
    for i, p in enumerate(profs or []):
        nm = str(p.get("name") or "").lower()
        eng = str(p.get("engine") or "").lower()
        if want_wai and ("wai" in nm or "illustrious" in nm):
            return i
        if want_krea and (eng == "krea2" or "krea 2" in nm or "krea2" in nm):
            return i
    return max(0, min(int(fallback or 0), max(0, len(profs or []) - 1)))


def _dual_default_loras(prof, project_name):
    """LoRAs for a new dual stage: current project's saved set, else last saved set, else profile global."""
    try:
        store = prof.get("project_loras") or {}
        if project_name and store.get(project_name):
            return copy.deepcopy(store.get(project_name) or [])
        for v in store.values():
            if v:
                return copy.deepcopy(v or [])
        return copy.deepcopy(prof.get("loras") or [])
    except Exception:
        return []


def default_dual_config(cfg):
    """Default general dual-sampling project: WAI (E:8189) -> Krea2 (C:8188)."""
    cfg = cfg or {}
    profs = cfg.get("profiles") or []
    cur = int(cfg.get("profile") or 0)
    wai_i = _find_dual_profile(profs, want_wai=True, fallback=cur)
    krea_i = _find_dual_profile(profs, want_krea=True, fallback=cur)
    wai = profs[wai_i] if profs else {}
    krea = profs[krea_i] if profs else {}
    try:
        cur_name = str((cfg.get("projects") or [])[int(cfg.get("project", 0))].get("name") or "")
    except Exception:
        cur_name = ""
    def _f(v, d):
        try:
            return float(v)
        except (TypeError, ValueError):
            return d
    def _i(v, d):
        try:
            return int(v)
        except (TypeError, ValueError):
            return d
    return {
        "count": 1,
        "seed": "",
        "stage1": {
            "profile": wai_i,
            "prompt": "",
            "negative": "",
            "loras": _dual_default_loras(wai, cur_name),
            "preset_resolution": "无",
            "width": 1536,
            "height": 640,
            "steps": _i(wai.get("ui_steps"), 28),
            "cfg": _f(wai.get("ui_cfg"), 6.0),
            "denoise": 1.0,
        },
        "stage2": {
            "profile": krea_i,
            "prompt": "",
            "negative": "",
            "loras": _dual_default_loras(krea, cur_name),
            "preset_resolution": "3440×1440",
            "width": 3440,
            "height": 1440,
            "steps": _i(krea.get("ui_steps"), 8),
            "cfg": _f(krea.get("ui_cfg"), 1.0),
            "denoise": 0.45,
        },
    }


MULTI_GROUP_KEYS = ("scene", "negative", "left", "right", "count", "split",
                    "global_strength", "region_strength", "mode", "compose", "enabled", "seed")


def _new_multi_group():
    return {
        "scene": "2girls, yuri, ",
        "negative": MULTI_DEFAULT_NEGATIVE,
        "left": {"name": "角色A", "prompt": "", "lora": "", "lora_strength": 0.8},
        "right": {"name": "角色B", "prompt": "", "lora": "", "lora_strength": 0.8},
        "count": 1,
        "split": 0.5,
        "global_strength": 0.8,
        "region_strength": 1.0,
        "mode": "merged",
        "compose": "auto",
        "enabled": True,
        "seed": "",
    }


def _normalize_multi_group(g):
    """Normalize one two-person '人物' group (a pair of left/right prompts)."""
    if not isinstance(g, dict):
        g = {}
    g.setdefault("scene", "2girls, yuri, ")
    g.setdefault("negative", MULTI_DEFAULT_NEGATIVE)
    for side, default_name in (("left", "角色A"), ("right", "角色B")):
        sd = g.get(side)
        if not isinstance(sd, dict):
            sd = {}
            g[side] = sd
        sd.setdefault("name", default_name)
        sd.setdefault("prompt", "")
        sd["lora"] = str(sd.get("lora") or "").strip()
        try:
            sd["lora_strength"] = max(0.0, min(2.0, float(sd.get("lora_strength", 0.8))))
        except (TypeError, ValueError):
            sd["lora_strength"] = 0.8
    try:
        g["count"] = max(1, min(99, int(g.get("count", 1) or 1)))
    except Exception:
        g["count"] = 1
    try:
        g["split"] = max(0.2, min(0.8, float(g.get("split", 0.5))))
    except Exception:
        g["split"] = 0.5
    try:
        g["global_strength"] = max(0.0, min(2.0, float(g.get("global_strength", 0.8))))
    except Exception:
        g["global_strength"] = 0.8
    try:
        g["region_strength"] = max(0.0, min(2.0, float(g.get("region_strength", 1.0))))
    except Exception:
        g["region_strength"] = 1.0
    if str(g.get("mode") or "").strip().lower() not in ("merged", "regional", "rs"):
        g["mode"] = "merged"
    else:
        g["mode"] = str(g["mode"]).strip().lower()
    if str(g.get("compose") or "").strip().lower() not in ("auto", "side", "stack"):
        g["compose"] = "auto"
    else:
        g["compose"] = str(g["compose"]).strip().lower()
    g["enabled"] = bool(g.get("enabled", True))
    g["seed"] = str(g.get("seed") or "").strip()
    return g


def _sync_multi_active(m):
    """Mirror the active group into legacy top-level keys (older readers / compatibility)."""
    try:
        gi = max(0, min(int(m.get("active", 0) or 0), len(m.get("groups") or []) - 1))
        m["active"] = gi
        g = m["groups"][gi]
        for k in MULTI_GROUP_KEYS:
            m[k] = copy.deepcopy(g.get(k))
    except Exception:
        pass
    return m


def _multi_config(proj):
    """Normalize a multi project in place: groups[] of pairs; migrates legacy single-set multi."""
    if not isinstance(proj, dict):
        return {}
    m = proj.get("multi")
    if not isinstance(m, dict):
        m = {}
        proj["multi"] = m
    groups = m.get("groups")
    if not isinstance(groups, list) or not groups:
        legacy = {}
        for k in MULTI_GROUP_KEYS:
            if k in m:
                legacy[k] = copy.deepcopy(m[k])
        groups = [legacy] if legacy else []
    groups = [_normalize_multi_group(g) for g in groups]
    if not groups:
        groups = [_new_multi_group()]
    m["groups"] = groups
    try:
        m["active"] = max(0, min(int(m.get("active", 0) or 0), len(groups) - 1))
    except Exception:
        m["active"] = 0
    return _sync_multi_active(m)


def _multi_group_label(g, index):
    left = str((g.get("left") or {}).get("name") or "角色A")
    right = str((g.get("right") or {}).get("name") or "角色B")
    return "人物%d：%s×%s%s" % (index + 1, left, right, "" if g.get("enabled", True) else "（不跑）")


def _multi_job_count(proj):
    m = _multi_config(proj)
    total = 0
    for g in m.get("groups") or []:
        if not g.get("enabled", True):
            continue
        if not (str((g.get("left") or {}).get("prompt") or "").strip()
                and str((g.get("right") or {}).get("prompt") or "").strip()):
            continue
        try:
            total += max(1, int(g.get("count", 1) or 1))
        except Exception:
            total += 1
    return total


class PromptCard(QFrame):
    def __init__(self, win, index, data):
        super().__init__()
        self.win = win
        self.index = index
        self.setObjectName("card")
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.addWidget(CharDragHandle(self))
        self.name_label = QLabel(data.get("name") or ("人物%d" % (index + 1)))
        self.name_label.setObjectName("title")
        head.addWidget(self.name_label)
        btn_rename = QPushButton("改名")
        btn_rename.setObjectName("small")
        btn_rename.setToolTip("修改这个人物显示的名称")
        btn_rename.clicked.connect(lambda: win.rename_prompt(self.index))
        head.addWidget(btn_rename)
        self.chk_run = QCheckBox("跑")
        self.chk_run.setToolTip("勾选=参与生成；取消后保留提示词但不生成（可随时再勾上）")
        self.chk_run.setChecked(bool(data.get("enabled", True)))
        self.chk_run.toggled.connect(lambda v: win.on_card_enabled_changed(self.index, bool(v)))
        head.addWidget(self.chk_run)
        head.addSpacing(10)
        head.addWidget(QLabel("数目："))
        self.spin = QSpinBox()
        self.spin.setRange(1, 999)
        self.spin.setValue(int(data.get("count", 4)))
        self.spin.setFixedWidth(80)
        self.spin.valueChanged.connect(lambda v: win.on_card_count_changed(self.index, int(v)))
        head.addWidget(self.spin)
        head.addSpacing(12)
        head.addWidget(QLabel("种子："))
        self.ed_seed = QLineEdit()
        self.ed_seed.setPlaceholderText("留空=随机")
        self.ed_seed.setToolTip("这个角色自己的 seed：留空=每张随机；填 0–2147483647 后，本角色第 1 张用该 seed，之后依次 +1；实际 seed 写入图片旁 JSON。")
        self.ed_seed.setValidator(QIntValidator(0, SEED_MAX, self))
        self.ed_seed.setText(str(data.get("seed") or ""))
        self.ed_seed.setClearButtonEnabled(True)
        self.ed_seed.setFixedWidth(120)
        head.addWidget(self.ed_seed)
        head.addSpacing(12)
        head.addWidget(QLabel("宽"))
        self.sp_w = QSpinBox()
        self.sp_w.setRange(0, 8192)
        self.sp_w.setSingleStep(64)
        self.sp_w.setSpecialValueText("默认")
        self.sp_w.setFixedWidth(92)
        self.sp_w.setToolTip(
            "只控制这个人物的出图宽度：显示“默认”=跟随上方项目宽/高（若选了预设分辨率也按预设）；"
            "填数字后这个人物的图按此宽度生成。")
        self.sp_w.setValue(_char_dimension(data.get("width")))
        head.addWidget(self.sp_w)
        head.addWidget(QLabel("高"))
        self.sp_h = QSpinBox()
        self.sp_h.setRange(0, 8192)
        self.sp_h.setSingleStep(64)
        self.sp_h.setSpecialValueText("默认")
        self.sp_h.setFixedWidth(92)
        self.sp_h.setToolTip(
            "只控制这个人物的出图高度：显示“默认”=跟随上方项目宽/高（若选了预设分辨率也按预设）；"
            "填数字后这个人物的图按此高度生成。")
        self.sp_h.setValue(_char_dimension(data.get("height")))
        head.addWidget(self.sp_h)
        self.sp_w.valueChanged.connect(lambda v: win.on_card_resolution_changed(self.index))
        self.sp_h.valueChanged.connect(lambda v: win.on_card_resolution_changed(self.index))
        head.addStretch(1)
        btn_del = QPushButton("删除")
        btn_del.setObjectName("small")
        btn_del.clicked.connect(lambda: win.remove_prompt(self.index))
        head.addWidget(btn_del)
        layout.addLayout(head)

        row_pos = QHBoxLayout()
        lab_pos = QLabel("正")
        lab_pos.setFixedWidth(18)
        row_pos.addWidget(lab_pos, 0, Qt.AlignTop)
        self.pos_edit = QPlainTextEdit()
        self.pos_edit.setPlainText(data.get("prompt", ""))
        self.pos_edit.setPlaceholderText("正面提示词（英文标签，逗号分隔）")
        self.pos_edit.setFixedHeight(70)
        row_pos.addWidget(self.pos_edit, 1)
        layout.addLayout(row_pos)

        row_neg = QHBoxLayout()
        lab_neg = QLabel("负")
        lab_neg.setFixedWidth(18)
        row_neg.addWidget(lab_neg, 0, Qt.AlignTop)
        self.neg_edit = QPlainTextEdit()
        self.neg_edit.setPlainText(data.get("negative", ""))
        self.neg_edit.setPlaceholderText("负面提示词（留空则用配置里的通用负向）")
        self.neg_edit.setFixedHeight(56)
        row_neg.addWidget(self.neg_edit, 1)
        layout.addLayout(row_neg)
        self._apply_enabled_style()

    def data(self):
        return {
            "prompt": self.pos_edit.toPlainText().strip(),
            "negative": self.neg_edit.toPlainText().strip(),
            "count": int(self.spin.value()),
            "enabled": bool(self.chk_run.isChecked()),
            "seed": str(self.ed_seed.text() or "").strip(),
            "width": int(self.sp_w.value()),
            "height": int(self.sp_h.value()),
        }

    def set_name(self, name):
        self.name_label.setText(name)

    def _apply_enabled_style(self):
        on = bool(self.chk_run.isChecked())
        self.name_label.setStyleSheet("" if on else "color: #999;")
        self.setToolTip("" if on else "这个角色当前不参与生成；提示词仍保留")

    def set_enabled(self, on):
        self.chk_run.blockSignals(True)
        self.chk_run.setChecked(bool(on))
        self.chk_run.blockSignals(False)
        self._apply_enabled_style()

    def set_count(self, count):
        self.spin.blockSignals(True)
        self.spin.setValue(max(1, min(999, int(count))))
        self.spin.blockSignals(False)

    def set_resolution(self, width, height):
        self.sp_w.blockSignals(True)
        self.sp_w.setValue(_char_dimension(width))
        self.sp_w.blockSignals(False)
        self.sp_h.blockSignals(True)
        self.sp_h.setValue(_char_dimension(height))
        self.sp_h.blockSignals(False)

    def _set_drop_highlight(self, on):
        self.setStyleSheet("QFrame#card { border: 2px solid #3b82f6; border-radius: 8px; }" if on else "")

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(CARD_MIME):
            event.acceptProposedAction()
            self._set_drop_highlight(True)

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(CARD_MIME):
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._set_drop_highlight(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_drop_highlight(False)
        if not event.mimeData().hasFormat(CARD_MIME):
            return
        try:
            src = int(bytes(event.mimeData().data(CARD_MIME)).decode("utf-8"))
        except Exception:
            return
        insert_index = self.index + (1 if event.position().y() > self.height() / 2 else 0)
        self.win.move_prompt_card(src, insert_index)
        event.acceptProposedAction()


class LoraDragHandle(QLabel):
    """Small grab handle for reordering LoRA rows (mouse-driven, no Qt drag/drop)."""

    dragStarted = Signal(object)
    dragMoved = Signal(object, int)
    dragFinished = Signal(object)

    def __init__(self, parent=None):
        super().__init__("≡", parent)
        self.setFixedWidth(18)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("color: #888; font-size: 16px;")
        self.setToolTip("按住拖动调整 LoRA 顺序")
        self.setCursor(Qt.OpenHandCursor)
        self._dragging = False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            self.grabMouse()
            self.dragStarted.emit(self)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self.dragMoved.emit(self, int(event.globalPosition().toPoint().y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor)
            try:
                self.releaseMouse()
            except Exception:
                pass
            self.dragFinished.emit(self)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class LoraDialog(QDialog):
    def __init__(self, parent, names, selected, lora_dir="", notes=None, single=False,
                 allow_defaults=False, defaults=None, model_label="", blocked_names=None,
                 default_weights=None):
        super().__init__(parent)
        self.single = bool(single)
        self.allow_defaults = bool(allow_defaults) and not self.single
        self.model_label = str(model_label or "").strip()
        self.blocked_names = {str(x) for x in (blocked_names or [])}
        self.default_weights = {}
        for k, v in (default_weights or {}).items():
            try:
                self.default_weights[str(k)] = max(0.0, min(2.0, float(v)))
            except (TypeError, ValueError):
                pass
        suffix = ("（%s）" % self.model_label) if self.model_label else ""
        if self.single:
            self.setWindowTitle("选择角色 LoRA（单选）" + suffix)
        elif self.allow_defaults:
            self.setWindowTitle("选择 LoRA（单人项目默认）" + suffix)
        else:
            self.setWindowTitle("选择 LoRA" + suffix)
        self.resize(1000, 620)
        self.setStyleSheet("""
            QCheckBox { font-size: 14px; color: #222; }
            QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #b0b0b0; border-radius: 4px; background: #ffffff; }
            QCheckBox::indicator:checked { background: #2ea44f; border: 1px solid #2ea44f; }
        """)
        self.rows = []
        self.default_cbs = {}
        self.row_widgets = []
        self._row_info = {}
        self._drag_handle = None
        self._drag_row_widget = None
        self._drag_last_y = None
        self._autoscroll = QTimer(self)
        self._autoscroll.setInterval(60)
        self._autoscroll.timeout.connect(self._autoscroll_tick)
        self.preview_map = load_lora_previews()
        sel = {}
        dflt = {}
        note_map = dict(notes or {})
        for l in selected or []:
            n = str(l.get("name") or "").strip()
            if n and n not in self.blocked_names:
                try:
                    sel[n] = float(l.get("strength", 0.8))
                except (TypeError, ValueError):
                    sel[n] = 0.8
                if str(l.get("note") or "").strip() and not note_map.get(n):
                    note_map[n] = str(l.get("note"))
        if self.allow_defaults:
            for l in defaults or []:
                n = str(l.get("name") or "").strip()
                if n and n not in self.blocked_names:
                    try:
                        dflt[n] = float(l.get("strength", 0.8))
                    except (TypeError, ValueError):
                        dflt[n] = 0.8
                    if str(l.get("note") or "").strip() and not note_map.get(n):
                        note_map[n] = str(l.get("note"))
            sel = {k: v for k, v in sel.items() if k not in dflt}
        if self.single and len(sel) > 1:
            first = next(iter(sel))
            sel = {first: sel[first]}
        all_names = [n for n in names if n not in self.blocked_names]
        for n in sel:
            if n not in all_names:
                all_names.append(n)
        for n in dflt:
            if n not in all_names:
                all_names.append(n)
        order = load_lora_order()
        pos = {n: i for i, n in enumerate(order)}
        all_names.sort(key=lambda n: pos.get(n, 10 ** 9))
        layout = QVBoxLayout(self)
        if self.single:
            tip_text = ("每个角色只选一个 LoRA；勾选新的会自动取消当前选择。可看预览/备注、改强度。\n"
                        "LoRA 目录：" + (lora_dir or "（未找到）"))
        elif self.allow_defaults:
            tip_text = ("普通勾选=只在当前单人项目启用；『默认』=所有单人项目默认启用；每行两者只能选一个。"
                        "可看预览/备注、改强度。\nLoRA 目录：" + (lora_dir or "（未找到）"))
        else:
            tip_text = ("勾选要启用的 LoRA，设强度（建议 0.6–0.9），可填备注（触发词/底模/版本/来源）。触发词要写进人物提示词里。\n"
                        "LoRA 目录：" + (lora_dir or "（未找到）"))
        if self.model_label:
            tip_text = ("当前模型引擎：%s；只显示该模型可用的 LoRA（其他模型已自动过滤）。\n" % self.model_label) + tip_text
        tip = QLabel(tip_text)
        tip.setWordWrap(True)
        layout.addWidget(tip)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.scroll = scroll
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(6)
        self._list_layout = v
        known = set(names)
        for n in all_names:
            roww = QWidget()
            outer = QHBoxLayout(roww)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(6)
            handle = LoraDragHandle(roww)
            handle.dragStarted.connect(self._on_lora_drag_start)
            handle.dragMoved.connect(self._on_lora_drag_move)
            handle.dragFinished.connect(self._on_lora_drag_finish)
            outer.addWidget(handle)
            thumb = PreviewLabel()
            thumb.setFixedSize(96, 96)
            thumb.setAlignment(Qt.AlignCenter)
            thumb.setStyleSheet("border:1px solid #c9c9c9; background:#fafafa; color:#999; font-size:11px;")
            thumb.setCursor(Qt.PointingHandCursor)
            thumb.doubleClicked.connect(lambda name=n: self.open_preview(name))
            outer.addWidget(thumb)
            right = QVBoxLayout()
            line1 = QHBoxLayout()
            cb = QCheckBox(n)
            cb.setChecked(n in sel)
            cb.setStyleSheet("color: #1a7f37; font-weight: bold;" if n in sel else "")
            cb.toggled.connect(lambda checked, w=cb, nm=n: self._on_normal_lora_toggled(nm, w, checked))
            cb.setToolTip(n if n in known else n + "（未找到文件）")
            if self.allow_defaults:
                check_row = QHBoxLayout()
                check_row.setContentsMargins(0, 0, 0, 0)
                check_row.addWidget(cb)
                dcb = QCheckBox("默认")
                dcb.setToolTip("默认勾选：所有单人项目默认启用；与普通勾选只能选一个；不作用于双人项目")
                dcb.setChecked(n in dflt)
                dcb.setStyleSheet("color: #1a7f37; font-weight: bold;" if n in dflt else "")
                dcb.toggled.connect(lambda checked, w=dcb, nm=n: self._on_default_lora_toggled(nm, w, checked))
                self.default_cbs[n] = dcb
                check_row.addWidget(dcb)
                check_row.addStretch(1)
                line1.addLayout(check_row, 1)
            else:
                line1.addWidget(cb, 1)
            line1.addWidget(QLabel("强度"))
            sp = QDoubleSpinBox()
            sp.setRange(0.0, 2.0)
            sp.setSingleStep(0.05)
            sp.setDecimals(2)
            sp.setValue(dflt.get(n, sel.get(n, self.default_weights.get(n, 0.8))))
            sp.setFixedWidth(70)
            line1.addWidget(sp)
            btn_prev = QPushButton("上传预览")
            btn_prev.setToolTip("选一张图作为这个 LoRA 的预览（存到 createpicture\\LoRA预览\\）")
            btn_prev.clicked.connect(lambda checked=False, name=n: self.upload_preview(name))
            line1.addWidget(btn_prev)
            line1.addStretch(1)
            right.addLayout(line1)
            line2 = QHBoxLayout()
            line2.addWidget(QLabel("备注"))
            note = QLineEdit()
            note.setPlaceholderText("触发词 / 底模 / 版本 / 来源...")
            note.setText(note_map.get(n, ""))
            line2.addWidget(note, 1)
            right.addLayout(line2)
            outer.addLayout(right, 1)
            v.addWidget(roww)
            self.row_widgets.append(roww)
            self.rows.append((n, cb, sp, note, thumb))
            self._row_info[roww] = (n, cb, sp, note, thumb)
            self._apply_thumb(thumb, n)
        if not all_names:
            v.addWidget(QLabel("（没有找到 LoRA 文件）"))
        v.addStretch(1)
        scroll.setWidget(host)
        layout.addWidget(scroll, 1)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _on_lora_drag_start(self, handle):
        self._drag_handle = handle
        self._drag_row_widget = handle.parentWidget()
        self._drag_last_y = None
        self._autoscroll.stop()

    def _on_lora_drag_move(self, handle, global_y):
        if handle is not self._drag_handle:
            return
        self._drag_last_y = int(global_y)
        self._move_dragged_row(self._drag_last_y)
        self._maybe_autoscroll()

    def _on_lora_drag_finish(self, handle):
        if handle is not self._drag_handle:
            return
        self._autoscroll.stop()
        self._drag_handle = None
        self._drag_row_widget = None
        self._drag_last_y = None
        save_lora_order([r[0] for r in self.rows])

    def _move_dragged_row(self, global_y):
        row = self._drag_row_widget
        if row is None or row not in self.row_widgets:
            return
        widgets = self.row_widgets
        idx = widgets.index(row)
        new_idx = 0
        for w in widgets:
            if w is row:
                continue
            cy = w.mapToGlobal(w.rect().center()).y()
            if global_y > cy:
                new_idx += 1
        if new_idx == idx:
            return
        self._list_layout.removeWidget(row)
        self._list_layout.insertWidget(new_idx, row)
        self._list_layout.activate()
        widgets.pop(idx)
        widgets.insert(new_idx, row)
        self.rows = [self._row_info[w] for w in self.row_widgets]

    def _maybe_autoscroll(self):
        if self._drag_row_widget is None or self._drag_last_y is None:
            self._autoscroll.stop()
            return
        vp = self.scroll.viewport()
        local_y = vp.mapFromGlobal(QPoint(0, self._drag_last_y)).y()
        bar = self.scroll.verticalScrollBar()
        up = local_y < 40 and bar.value() > bar.minimum()
        down = local_y > vp.height() - 40 and bar.value() < bar.maximum()
        if up or down:
            if not self._autoscroll.isActive():
                self._autoscroll.start()
        else:
            self._autoscroll.stop()

    def _autoscroll_tick(self):
        if self._drag_row_widget is None or self._drag_last_y is None:
            self._autoscroll.stop()
            return
        vp = self.scroll.viewport()
        local_y = vp.mapFromGlobal(QPoint(0, self._drag_last_y)).y()
        bar = self.scroll.verticalScrollBar()
        moved = False
        if local_y < 40 and bar.value() > bar.minimum():
            bar.setValue(max(bar.minimum(), bar.value() - 28))
            moved = True
        elif local_y > vp.height() - 40 and bar.value() < bar.maximum():
            bar.setValue(min(bar.maximum(), bar.value() + 28))
            moved = True
        if moved:
            self._move_dragged_row(self._drag_last_y)
        else:
            self._autoscroll.stop()

    def _preview_path(self, name):
        fn = self.preview_map.get(name)
        if not fn:
            return ""
        return os.path.join(LORA_PREVIEW_DIR, fn)

    def _apply_thumb(self, thumb, name):
        path = self._preview_path(name)
        pm = QPixmap(path) if path and os.path.isfile(path) else QPixmap()
        if pm.isNull():
            thumb.setPixmap(QPixmap())
            thumb.setText("无预览\n双击/上传")
            thumb.setToolTip("还没上传预览图；点右侧「上传预览」")
        else:
            thumb.setText("")
            thumb.setPixmap(pm.scaled(thumb.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            thumb.setToolTip("双击打开预览\n" + path)

    def upload_preview(self, name):
        src, _ = QFileDialog.getOpenFileName(self, "选择预览图", "",
                                             "图片 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not src:
            return
        try:
            os.makedirs(LORA_PREVIEW_DIR, exist_ok=True)
            ext = os.path.splitext(src)[1].lower() or ".png"
            key = auto_gen.safe_name(name) + ext
            dst = os.path.join(LORA_PREVIEW_DIR, key)
            shutil.copy2(src, dst)
            self.preview_map[name] = key
            save_lora_previews(self.preview_map)
            for n, cb, sp, note, thumb in self.rows:
                if n == name:
                    self._apply_thumb(thumb, name)
                    break
        except Exception as e:
            QMessageBox.warning(self, "上传预览失败", str(e))

    def open_preview(self, name):
        path = self._preview_path(name)
        if path and os.path.isfile(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            QMessageBox.information(self, "提示", "这个 LoRA 还没有上传预览图。")

    def _on_normal_lora_toggled(self, name, cb, checked):
        self._on_lora_checkbox_toggled(cb, checked)
        if not checked:
            return
        dcb = self.default_cbs.get(name)
        if dcb is not None and dcb.isChecked():
            dcb.blockSignals(True)
            dcb.setChecked(False)
            dcb.setStyleSheet("")
            dcb.blockSignals(False)

    def _on_default_lora_toggled(self, name, cb, checked):
        cb.setStyleSheet("color: #1a7f37; font-weight: bold;" if checked else "")
        if not checked:
            return
        for n, ncb, sp, note, thumb in self.rows:
            if n == name and ncb.isChecked():
                ncb.blockSignals(True)
                ncb.setChecked(False)
                ncb.setStyleSheet("")
                ncb.blockSignals(False)

    def _on_lora_checkbox_toggled(self, cb, checked):
        cb.setStyleSheet("color: #1a7f37; font-weight: bold;" if checked else "")
        if not checked or not self.single:
            return
        for n, other, sp, note, thumb in self.rows:
            if other is cb or not other.isChecked():
                continue
            other.blockSignals(True)
            other.setChecked(False)
            other.setStyleSheet("")
            other.blockSignals(False)

    def _entry(self, n, sp, note, default=False):
        d = {"name": n, "strength": round(float(sp.value()), 2),
             "note": note.text().strip()}
        if default:
            d["default"] = True
        return d

    def result_normal_loras(self):
        return [self._entry(n, sp, note) for n, cb, sp, note, thumb in self.rows if cb.isChecked()]

    def result_default_loras(self):
        out = []
        for n, cb, sp, note, thumb in self.rows:
            dcb = self.default_cbs.get(n)
            if dcb is not None and dcb.isChecked():
                out.append(self._entry(n, sp, note))
        return out

    def result_active_loras(self):
        out = []
        for n, cb, sp, note, thumb in self.rows:
            dcb = self.default_cbs.get(n)
            is_default = bool(dcb is not None and dcb.isChecked())
            if cb.isChecked() or is_default:
                out.append(self._entry(n, sp, note, default=is_default))
        return out

    def result_loras(self):
        out = []
        for n, cb, sp, note, thumb in self.rows:
            if cb.isChecked():
                out.append(self._entry(n, sp, note))
                if self.single:
                    break
        return out

    def result_notes(self):
        return {n: note.text().strip() for n, cb, sp, note, thumb in self.rows}


def make_img2img_icon(size=64):
    """Feature icon: two overlapping photo frames + a gold sparkle on a violet-pink tile."""
    size = max(16, int(size or 64))
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0.0, QColor("#6a4cff"))
    g.setColorAt(0.55, QColor("#b44cff"))
    g.setColorAt(1.0, QColor("#ff6fae"))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawRoundedRect(1, 1, size - 2, size - 2, size * 0.24, size * 0.24)
    # back frame
    p.save()
    p.translate(size * 0.45, size * 0.47)
    p.rotate(-14)
    p.setPen(QPen(QColor("#ffffff"), max(1.0, size * 0.055)))
    p.setBrush(QColor(255, 255, 255, 45))
    p.drawRoundedRect(-size * 0.30, -size * 0.22, size * 0.46, size * 0.38, size * 0.08, size * 0.08)
    p.restore()
    # front frame
    p.save()
    p.translate(size * 0.57, size * 0.57)
    p.rotate(8)
    p.setPen(QPen(QColor("#ffffff"), max(1.0, size * 0.06)))
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(-size * 0.28, -size * 0.22, size * 0.48, size * 0.40, size * 0.09, size * 0.09)
    ix, iy, iw, ih = -size * 0.23, -size * 0.17, size * 0.38, size * 0.29
    p.setPen(Qt.NoPen)
    ig = QLinearGradient(ix, iy, ix, iy + ih)
    ig.setColorAt(0.0, QColor("#5c6cff"))
    ig.setColorAt(0.55, QColor("#ff9ac7"))
    ig.setColorAt(1.0, QColor("#ffd38a"))
    p.setBrush(QBrush(ig))
    p.drawRoundedRect(ix, iy, iw, ih, size * 0.05, size * 0.05)
    p.setBrush(QColor("#fff7cf"))
    p.drawEllipse(QPointF(ix + iw * 0.72, iy + ih * 0.30), size * 0.075, size * 0.075)
    p.setBrush(QColor("#5b3f8f"))
    p.drawPolygon(QPolygonF([
        QPointF(ix, iy + ih), QPointF(ix + iw * 0.35, iy + ih * 0.45),
        QPointF(ix + iw * 0.58, iy + ih * 0.75), QPointF(ix + iw * 0.78, iy + ih * 0.55),
        QPointF(ix + iw, iy + ih)]))
    p.restore()
    # sparkle
    cx, cy, r = size * 0.80, size * 0.20, size * 0.13
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffe36e"))
    p.drawPolygon(QPolygonF([
        QPointF(cx, cy - r), QPointF(cx + r * 0.26, cy - r * 0.26), QPointF(cx + r, cy),
        QPointF(cx + r * 0.26, cy + r * 0.26), QPointF(cx, cy + r),
        QPointF(cx - r * 0.26, cy + r * 0.26), QPointF(cx - r, cy),
        QPointF(cx - r * 0.26, cy - r * 0.26)]))
    p.end()
    return QIcon(pm)


def make_local_redraw_icon(size=64):
    """Feature icon: a photo with a dashed selection box and a brush stroke."""
    size = max(16, int(size or 64))
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0.0, QColor("#3f5bff"))
    g.setColorAt(0.55, QColor("#9a4cff"))
    g.setColorAt(1.0, QColor("#ff5f9e"))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawRoundedRect(1, 1, size - 2, size - 2, size * 0.24, size * 0.24)
    # photo frame
    p.setPen(QPen(QColor("#ffffff"), max(1.0, size * 0.055)))
    p.setBrush(QColor(255, 255, 255, 235))
    p.drawRoundedRect(size * 0.19, size * 0.23, size * 0.62, size * 0.54, size * 0.08, size * 0.08)
    p.setPen(Qt.NoPen)
    ig = QLinearGradient(0, size * 0.23, 0, size * 0.77)
    ig.setColorAt(0.0, QColor("#7fd7ff"))
    ig.setColorAt(0.55, QColor("#ffd0e2"))
    ig.setColorAt(1.0, QColor("#ffe7a6"))
    p.setBrush(QBrush(ig))
    p.drawRoundedRect(size * 0.25, size * 0.29, size * 0.50, size * 0.42, size * 0.04, size * 0.04)
    # dashed selection box
    pen = QPen(QColor("#ff3b5c"), max(1.2, size * 0.065))
    pen.setStyle(Qt.DashLine)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRect(size * 0.38, size * 0.40, size * 0.34, size * 0.28)
    # brush stroke / handle
    p.setPen(QPen(QColor("#fff3b0"), max(1.2, size * 0.075)))
    p.drawLine(QPointF(size * 0.40, size * 0.60), QPointF(size * 0.68, size * 0.47))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffe36e"))
    p.drawEllipse(QPointF(size * 0.83, size * 0.20), size * 0.075, size * 0.075)
    p.end()
    return QIcon(pm)


class ImageBoxSelector(QWidget):
    """Preview an image and let the user drag a rectangle (image-pixel coords)."""

    selectionChanged = Signal()
    doubleClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix = None
        self._img_size = (0, 0)
        self._sel = None          # (x, y, w, h) in original image pixels
        self._drag_start = None
        self.setMinimumSize(680, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("按住鼠标左键拖动，框住要重绘的区域；松手后框外保持原样。双击可全屏/还原。")

    def set_image(self, path):
        pm = QPixmap(str(path)) if path and os.path.isfile(str(path)) else QPixmap()
        if pm.isNull():
            self._pix = None
            self._img_size = (0, 0)
        else:
            self._pix = pm
            self._img_size = (pm.width(), pm.height())
        self._sel = None
        self._drag_start = None
        self.update()
        self.selectionChanged.emit()

    def clear_selection(self):
        self._sel = None
        self._drag_start = None
        self.update()
        self.selectionChanged.emit()

    def selection(self):
        return tuple(self._sel) if self._sel else None

    def _layout(self):
        if not self._pix or not self._img_size[0] or not self._img_size[1]:
            return (0.0, 0.0, 0.0, 0.0, 1.0)
        m = 10.0
        iw, ih = self._img_size
        avail_w = max(1.0, self.width() - 2 * m)
        avail_h = max(1.0, self.height() - 2 * m)
        scale = min(avail_w / iw, avail_h / ih)
        dw, dh = iw * scale, ih * scale
        ox = (self.width() - dw) / 2.0
        oy = (self.height() - dh) / 2.0
        return (ox, oy, dw, dh, scale)

    def _to_image(self, pos):
        ox, oy, dw, dh, scale = self._layout()
        iw, ih = self._img_size
        x = int(round((pos.x() - ox) / max(scale, 1e-6)))
        y = int(round((pos.y() - oy) / max(scale, 1e-6)))
        return max(0, min(iw, x)), max(0, min(ih, y))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#1f1f24"))
        if not self._pix:
            p.setPen(QColor("#c8c8d4"))
            p.setFont(QFont("Microsoft YaHei UI", 10))
            p.drawText(self.rect(), Qt.AlignCenter, "选择原图后，在这里按住左键拖动\n框住要重绘的部分")
            p.end()
            return
        ox, oy, dw, dh, scale = self._layout()
        p.drawPixmap(int(round(ox)), int(round(oy)), int(round(dw)), int(round(dh)), self._pix)
        if self._sel:
            x, y, w, h = self._sel
            sx, sy = ox + x * scale, oy + y * scale
            sw, sh = w * scale, h * scale
            dim = QColor(0, 0, 0, 120)
            p.fillRect(QRectF(ox, oy, dw, max(0.0, sy - oy)), dim)
            p.fillRect(QRectF(ox, sy + sh, dw, max(0.0, oy + dh - (sy + sh))), dim)
            p.fillRect(QRectF(ox, sy, max(0.0, sx - ox), sh), dim)
            p.fillRect(QRectF(sx + sw, sy, max(0.0, ox + dw - (sx + sw)), sh), dim)
            p.setPen(QPen(QColor("#ff3b5c"), 2.2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(sx, sy, sw, sh))
            # corner handles
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ff3b5c"))
            hs = 6.0
            for hx, hy in ((sx, sy), (sx + sw, sy), (sx, sy + sh), (sx + sw, sy + sh)):
                p.drawRect(QRectF(hx - hs / 2, hy - hs / 2, hs, hs))
        p.end()

    def mousePressEvent(self, event):
        if not self._pix or event.button() != Qt.LeftButton:
            return
        x, y = self._to_image(event.position().toPoint())
        self._drag_start = (x, y)
        self._sel = (x, y, 1, 1)
        self.update()

    def mouseMoveEvent(self, event):
        if not self._pix or self._drag_start is None:
            return
        x0, y0 = self._drag_start
        x1, y1 = self._to_image(event.position().toPoint())
        x, y = min(x0, x1), min(y0, y1)
        w, h = max(1, abs(x1 - x0)), max(1, abs(y1 - y0))
        iw, ih = self._img_size
        w = min(w, iw - x)
        h = min(h, ih - y)
        self._sel = (x, y, max(1, w), max(1, h))
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag_start is None:
            return
        self._drag_start = None
        if self._sel and (self._sel[2] < 8 or self._sel[3] < 8):
            self._sel = None
        self.update()
        self.selectionChanged.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class LocalRedrawDialog(QDialog):
    """框选局部重绘：选原图 → 画框 → 只重绘框内，框外像素保持原样。"""

    def __init__(self, parent, cfg, defaults=None):
        super().__init__(parent)
        self.cfg = cfg or {}
        self.defaults = copy.deepcopy(defaults or {})
        self.result_data = None
        self._src_size = None
        self.setWindowTitle("局部重绘（框选）· Krea 2")
        self.setWindowIcon(make_local_redraw_icon(48))
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(900, 650)
        self.resize(1320, 900)
        self.setAcceptDrops(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(9)
        head = QLabel(
            "<b>局部重绘（框选）</b>　<span style='color:#666'>在图上拖一个框，只重绘框内；框外保持原样</span><br>"
            "<span style='color:#666'>框内会裁出、放大到指定分辨率重绘，再羽化贴回；结果另存为新图，不覆盖原图。</span>")
        head.setWordWrap(True)
        root.addWidget(head)

        src_row = QHBoxLayout()
        src_row.addWidget(QLabel("原图："))
        self.ed_source = QLineEdit(str(self.defaults.get("source") or ""))
        self.ed_source.setPlaceholderText("选择或拖入一张已有图片（PNG / JPG / WebP）")
        self.ed_source.returnPressed.connect(lambda: self._set_source(self.ed_source.text()))
        src_row.addWidget(self.ed_source, 1)
        self.btn_pick = QPushButton("选择图片…")
        self.btn_pick.clicked.connect(self.pick_source)
        src_row.addWidget(self.btn_pick)
        root.addLayout(src_row)

        self.lbl_src_warn = QLabel("")
        self.lbl_src_warn.setWordWrap(True)
        self.lbl_src_warn.setStyleSheet("color:#b00020;")
        self.lbl_src_warn.hide()
        root.addWidget(self.lbl_src_warn)

        self.canvas = ImageBoxSelector()
        self.canvas.selectionChanged.connect(self._on_selection_changed)
        self.canvas.doubleClicked.connect(self._toggle_fullscreen)
        root.addWidget(self.canvas, 1)

        sel_row = QHBoxLayout()
        self.lbl_sel = QLabel("未框选：在图上按住左键拖动，框住要重绘的区域")
        self.lbl_sel.setStyleSheet("color:#555;")
        sel_row.addWidget(self.lbl_sel, 1)
        self.btn_clear_sel = QPushButton("清除选区")
        self.btn_clear_sel.clicked.connect(self.canvas.clear_selection)
        sel_row.addWidget(self.btn_clear_sel)
        root.addLayout(sel_row)

        hint = QLabel("局部提示词只描述<b>框内内容</b>（例如：一只手握着向日葵花束，五指自然、拇指可见）；"
                      "不要照抄整张场景提示词，否则模型容易在框里重画整个人。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8a4b00; background:#fff7e6; border:1px solid #ffe0a3; border-radius:6px; padding:5px 8px;")
        root.addWidget(hint)

        self.ed_prompt = QPlainTextEdit()
        self.ed_prompt.setPlainText(str(self.defaults.get("prompt") or ""))
        self.ed_prompt.setPlaceholderText("框内正面提示词，例如：one hand holding a bouquet of sunflowers, five fingers, natural grip, detailed hand")
        self.ed_prompt.setFixedHeight(82)
        self.ed_neg = QPlainTextEdit()
        self.ed_neg.setPlainText(str(self.defaults.get("negative") or ""))
        self.ed_neg.setPlaceholderText("框内负面提示词，例如：bad hands, extra fingers, missing fingers, fused fingers, deformed hand, extra arm")
        self.ed_neg.setFixedHeight(56)
        prompt_head = QHBoxLayout()
        prompt_head.addWidget(QLabel("框内正面提示词："))
        prompt_head.addStretch(1)
        self.btn_clear_prompt = QPushButton("清空提示词")
        self.btn_clear_prompt.setToolTip("把整张场景的提示词清掉，改写成框内内容")
        self.btn_clear_prompt.clicked.connect(lambda: self.ed_prompt.clear())
        prompt_head.addWidget(self.btn_clear_prompt)
        root.addLayout(prompt_head)
        root.addWidget(self.ed_prompt)
        root.addWidget(QLabel("框内负面提示词："))
        root.addWidget(self.ed_neg)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        env_row = QHBoxLayout()
        _pname = str(self.defaults.get("profile_name") or "")
        try:
            for _pi, _pn in self.defaults.get("profiles") or []:
                if int(_pi) == int(self.defaults.get("profile", 0)):
                    _pname = str(_pn)
                    break
        except Exception:
            pass
        self.lbl_env = QLabel(_pname or "Krea 2")
        env_row.addWidget(self.lbl_env)
        env_row.addSpacing(16)
        self.lbl_lora = QLabel("")
        self.lbl_lora.setStyleSheet("color:#555;")
        env_row.addWidget(self.lbl_lora, 1)
        form.addRow("Krea 2 环境：", env_row)

        row_d = QHBoxLayout()
        self.sp_denoise = QDoubleSpinBox()
        self.sp_denoise.setRange(0.10, 1.0)
        self.sp_denoise.setSingleStep(0.05)
        self.sp_denoise.setDecimals(2)
        self.sp_denoise.setValue(float(self.defaults.get("local_denoise", 0.60) or 0.60))
        self.sp_denoise.setFixedWidth(80)
        self.sp_denoise.setToolTip("0.55–0.75 常用；太低修不动手，太高会换手/改袖子。")
        row_d.addWidget(self.sp_denoise)
        row_d.addWidget(QLabel("重绘幅度；0.55–0.75 常用"))
        row_d.addSpacing(14)
        row_d.addWidget(QLabel("张数："))
        self.sp_count = QSpinBox()
        self.sp_count.setRange(1, 10)
        self.sp_count.setValue(1)
        self.sp_count.setFixedWidth(60)
        row_d.addWidget(self.sp_count)
        row_d.addSpacing(14)
        row_d.addWidget(QLabel("步数："))
        self.sp_steps = QSpinBox()
        self.sp_steps.setRange(1, 30)
        self.sp_steps.setValue(8)
        self.sp_steps.setFixedWidth(58)
        self.sp_steps.setToolTip("Krea 2 官方默认 8；手部/细节可试 10–12，耗时随之增加。")
        row_d.addWidget(self.sp_steps)
        row_d.addSpacing(14)
        row_d.addWidget(QLabel("种子："))
        self.ed_seed = QLineEdit("")
        self.ed_seed.setPlaceholderText("留空随机")
        self.ed_seed.setFixedWidth(150)
        row_d.addWidget(self.ed_seed)
        row_d.addStretch(1)
        form.addRow("denoise：", row_d)

        row_w = QHBoxLayout()
        row_w.addWidget(QLabel("框内长边："))
        self.combo_work = QComboBox()
        for v in (768, 1024, 1280, 1536):
            self.combo_work.addItem("%d px" % v, v)
        self.combo_work.setCurrentIndex(1)
        self.combo_work.setFixedWidth(100)
        self.combo_work.setToolTip("框内裁剪后放大到该长边再重绘；手部小框建议 1024。")
        row_w.addWidget(self.combo_work)
        row_w.addWidget(QLabel("（框外像素不动）"))
        row_w.addStretch(1)
        form.addRow("重绘分辨率：", row_w)
        root.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_full = QPushButton("全屏")
        self.btn_full.setToolTip("全屏/还原；也可以直接点标题栏最大化、拖窗口边缘放大，或双击图片")
        self.btn_full.clicked.connect(self._toggle_fullscreen)
        btns.addWidget(self.btn_full)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        btns.addWidget(self.btn_cancel)
        self.btn_go = QPushButton("开始局部重绘")
        self.btn_go.setObjectName("primary")
        self.btn_go.setIcon(make_local_redraw_icon(20))
        self.btn_go.setEnabled(False)
        self.btn_go.clicked.connect(self.accept)
        btns.addWidget(self.btn_go)
        root.addLayout(btns)

        self._refresh_lora_label()
        src0 = str(self.defaults.get("source") or "").strip()
        if src0:
            self._set_source(src0, quiet=True)

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            self.btn_full.setText("全屏")
        else:
            self.showFullScreen()
            self.btn_full.setText("还原")

    def _refresh_lora_label(self):
        loras = self.defaults.get("loras") or []
        if loras:
            txt = "、".join("%s ×%.2f" % (str(l.get("name") or ""), float(l.get("strength", 0.8) or 0.8))
                           for l in loras[:6])
            if len(loras) > 6:
                txt += " 等 %d 个" % len(loras)
        else:
            txt = "无"
        self.lbl_lora.setText("LoRA：" + txt)

    def _on_selection_changed(self):
        sel = self.canvas.selection()
        if sel:
            x, y, w, h = sel
            self.lbl_sel.setText("框选：x=%d, y=%d, %d × %d px（只重绘框内）" % (x, y, w, h))
        else:
            self.lbl_sel.setText("未框选：在图上按住左键拖动，框住要重绘的区域")
        self.btn_go.setEnabled(bool(sel and os.path.isfile(self.ed_source.text().strip().strip('"'))))

    @staticmethod
    def _read_size(path):
        try:
            im = QImage(str(path))
            if not im.isNull():
                return int(im.width()), int(im.height())
        except Exception:
            pass
        return None

    @staticmethod
    def _sidecar_meta(path):
        try:
            jp = os.path.splitext(str(path))[0] + ".json"
            if os.path.isfile(jp):
                with open(jp, "r", encoding="utf-8-sig") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    return d
        except Exception:
            pass
        return None

    def _set_source(self, path, quiet=False):
        path = str(path or "").strip().strip('"')
        if not path or not os.path.isfile(path):
            if not quiet:
                QMessageBox.warning(self, "局部重绘", "找不到这张图片：\n%s" % path)
            return
        self.ed_source.setText(path)
        self._src_size = self._read_size(path)
        self.canvas.set_image(path)
        fn = os.path.basename(path)
        if ("预览" in fn) or ("preview" in fn.lower()) or ("_thumb" in fn.lower()):
            self.lbl_src_warn.setText("⚠ 这是预览图，不是原图：%s\n局部重绘会基于它（最高 2000px），而且读不到原图 sidecar；建议改选原 PNG。" % fn)
            self.lbl_src_warn.show()
        else:
            self.lbl_src_warn.hide()
        meta = self._sidecar_meta(path)
        if meta:
            p = str(meta.get("prompt") or "")
            n = str(meta.get("negative") or "")
            if p.strip():
                self.ed_prompt.setPlainText(p)
            if n.strip():
                self.ed_neg.setPlainText(n)
            # 原图如果是别的项目/环境生成，沿用它的 LoRA 与环境，避免风格跑掉。
            sl = [x for x in (meta.get("loras") or []) if isinstance(x, dict)]
            if sl:
                self.defaults["loras"] = copy.deepcopy(sl)
                self._refresh_lora_label()
            prof_name = str(meta.get("profile") or "")
            if prof_name:
                for pi, pn in self.defaults.get("profiles") or []:
                    if str(pn) == prof_name:
                        self.defaults["profile"] = int(pi)
                        self.lbl_env.setText(prof_name)
                        break
        self._on_selection_changed()

    def pick_source(self):
        start = str(self.defaults.get("out_dir") or self.ed_source.text() or "")
        if start and os.path.isfile(start):
            start = os.path.dirname(start)
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要做局部重绘的原图", start,
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)")
        if path:
            self._set_source(path)

    def dragEnterEvent(self, event):
        try:
            if event.mimeData().hasUrls():
                event.acceptProposedAction()
            else:
                event.ignore()
        except Exception:
            event.ignore()

    def dropEvent(self, event):
        try:
            for u in event.mimeData().urls():
                p = u.toLocalFile()
                if p and os.path.isfile(p):
                    self._set_source(p)
                    event.acceptProposedAction()
                    return
        except Exception:
            pass
        event.ignore()

    def accept(self):
        src = self.ed_source.text().strip().strip('"')
        if not src or not os.path.isfile(src):
            QMessageBox.warning(self, "局部重绘", "请先选择一张存在的原图。")
            return
        sel = self.canvas.selection()
        if not sel:
            QMessageBox.warning(self, "局部重绘", "请先在图上按住左键拖动，框住要重绘的区域。")
            return
        x, y, w, h = [int(v) for v in sel]
        if w < 16 or h < 16:
            QMessageBox.warning(self, "局部重绘", "框选区域太小（至少 16×16 px）；请框大一点。")
            return
        seed_text = self.ed_seed.text().strip()
        seed_base = parse_seed_input(seed_text)
        if seed_text and seed_base is None:
            QMessageBox.warning(self, "种子", "种子必须是 0–2147483647 的整数；留空随机。")
            return
        loras = []
        for l in self.defaults.get("loras") or []:
            if not isinstance(l, dict):
                continue
            nm = str(l.get("name") or "").strip()
            if not nm:
                continue
            try:
                st = float(l.get("strength", 0.8))
            except (TypeError, ValueError):
                st = 0.8
            loras.append({"name": nm, "strength": st, "note": str(l.get("note") or "")})
        self.result_data = {
            "source": src,
            "box": [x, y, w, h],
            "prompt": self.ed_prompt.toPlainText().strip(),
            "negative": self.ed_neg.toPlainText().strip(),
            "denoise": float(self.sp_denoise.value()),
            "count": int(self.sp_count.value()),
            "steps": int(self.sp_steps.value()),
            "seed": seed_text,
            "working": int(self.combo_work.currentData() or 1024),
            "profile": int(self.defaults.get("profile", 0) or 0),
            "profile_name": str(self.lbl_env.text() or ""),
            "loras": loras,
            "out_dir": str(self.defaults.get("out_dir") or ""),
        }
        super().accept()


class DualDialog(QDialog):
    """Krea 2 图生图 / 二采：pick an existing image + prompt/denoise, run img2img via current project setup."""

    def __init__(self, parent, cfg, defaults=None):
        super().__init__(parent)
        self.cfg = cfg or {}
        self.defaults = copy.deepcopy(defaults or {})
        self.result_data = None
        self._src_size = None
        self.setWindowTitle("图生图 / 二采 · Krea 2")
        self.setWindowIcon(make_img2img_icon(48))
        self.setMinimumWidth(780)
        self.setAcceptDrops(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        head = QLabel(
            "<b>图生图 / 二采（img2img）</b>　<span style='color:#666'>Krea 2 把已有图当底图重绘精修</span><br>"
            "<span style='color:#666'>不新建项目；沿用当前项目的提示词与 Krea 2 LoRA，结果直接写进 出图 目录。</span>")
        head.setWordWrap(True)
        root.addWidget(head)

        src_row = QHBoxLayout()
        src_row.addWidget(QLabel("原图："))
        self.ed_source = QLineEdit(str(self.defaults.get("source") or ""))
        self.ed_source.setPlaceholderText("选择或拖入一张已有图片（PNG / JPG / WebP）")
        src_row.addWidget(self.ed_source, 1)
        self.btn_pick = QPushButton("选择图片…")
        self.btn_pick.clicked.connect(self.pick_source)
        src_row.addWidget(self.btn_pick)
        root.addLayout(src_row)

        prev_row = QHBoxLayout()
        self.lbl_preview = QLabel("未选择原图\n\n可以把图片直接拖进这个窗口")
        self.lbl_preview.setAlignment(Qt.AlignCenter)
        self.lbl_preview.setFixedSize(340, 210)
        self.lbl_preview.setStyleSheet(
            "QLabel { border:1px solid #c9c9d6; border-radius:8px; background:#fafafa; color:#888; }")
        prev_row.addWidget(self.lbl_preview)
        right = QVBoxLayout()
        self.lbl_src_info = QLabel("原图尺寸：—")
        self.lbl_src_info.setStyleSheet("color:#555;")
        right.addWidget(self.lbl_src_info)
        self.lbl_lora = QLabel("")
        self.lbl_lora.setWordWrap(True)
        self.lbl_lora.setStyleSheet("color:#555;")
        right.addWidget(self.lbl_lora)
        right.addWidget(QLabel("默认 denoise 0.30；越大改得越多、越容易丢原图细节。"))
        right.addStretch(1)
        prev_row.addLayout(right, 1)
        root.addLayout(prev_row)

        self.ed_prompt = QPlainTextEdit()
        self.ed_prompt.setPlainText(str(self.defaults.get("prompt") or ""))
        self.ed_prompt.setPlaceholderText("正面提示词（默认取当前项目；可改）")
        self.ed_prompt.setFixedHeight(92)
        self.ed_neg = QPlainTextEdit()
        self.ed_neg.setPlainText(str(self.defaults.get("negative") or ""))
        self.ed_neg.setPlaceholderText("负向提示词（默认取当前项目；可改）")
        self.ed_neg.setFixedHeight(62)
        root.addWidget(QLabel("正面提示词："))
        root.addWidget(self.ed_prompt)
        root.addWidget(QLabel("负向提示词："))
        root.addWidget(self.ed_neg)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.combo_prof = QComboBox()
        for pi, pname in self.defaults.get("profiles") or []:
            self.combo_prof.addItem(str(pname), int(pi))
        try:
            di = self.combo_prof.findData(int(self.defaults.get("profile", 0)))
            if di >= 0:
                self.combo_prof.setCurrentIndex(di)
        except Exception:
            pass
        self.combo_prof.setToolTip("二采固定走 Krea 2 环境（官方 13G 或 Cat Tower）")
        form.addRow("Krea 2 环境：", self.combo_prof)

        row_d = QHBoxLayout()
        self.sp_denoise = QDoubleSpinBox()
        self.sp_denoise.setRange(0.05, 1.0)
        self.sp_denoise.setSingleStep(0.05)
        self.sp_denoise.setDecimals(2)
        self.sp_denoise.setValue(float(self.defaults.get("denoise", 0.30) or 0.30))
        self.sp_denoise.setFixedWidth(80)
        row_d.addWidget(self.sp_denoise)
        row_d.addWidget(QLabel("重绘幅度；0.25–0.40 常用"))
        row_d.addSpacing(18)
        row_d.addWidget(QLabel("张数："))
        self.sp_count = QSpinBox()
        self.sp_count.setRange(1, 20)
        self.sp_count.setValue(int(self.defaults.get("count", 1) or 1))
        self.sp_count.setFixedWidth(64)
        row_d.addWidget(self.sp_count)
        row_d.addSpacing(18)
        row_d.addWidget(QLabel("种子："))
        self.ed_seed = QLineEdit(str(self.defaults.get("seed") or ""))
        self.ed_seed.setPlaceholderText("留空随机")
        self.ed_seed.setFixedWidth(150)
        row_d.addWidget(self.ed_seed)
        row_d.addStretch(1)
        form.addRow("denoise：", row_d)

        row_s = QHBoxLayout()
        self.chk_follow = QCheckBox("跟随原图尺寸")
        self.chk_follow.setChecked(True)
        self.chk_follow.setToolTip("勾选：按原图宽高做二采；取消后手动指定宽高")
        row_s.addWidget(self.chk_follow)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(64, 8192)
        self.sp_w.setSingleStep(64)
        self.sp_w.setValue(int(self.defaults.get("width", 1024) or 1024))
        self.sp_w.setFixedWidth(84)
        row_s.addWidget(self.sp_w)
        row_s.addWidget(QLabel("×"))
        self.sp_h = QSpinBox()
        self.sp_h.setRange(64, 8192)
        self.sp_h.setSingleStep(64)
        self.sp_h.setValue(int(self.defaults.get("height", 1024) or 1024))
        self.sp_h.setFixedWidth(84)
        row_s.addWidget(self.sp_h)
        row_s.addWidget(QLabel("px"))
        row_s.addStretch(1)
        form.addRow("输出尺寸：", row_s)
        self.chk_follow.toggled.connect(self._on_follow_toggled)
        self._on_follow_toggled(True)
        root.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        btns.addWidget(self.btn_cancel)
        self.btn_go = QPushButton("开始二采")
        self.btn_go.setObjectName("primary")
        self.btn_go.setIcon(make_img2img_icon(20))
        self.btn_go.clicked.connect(self.accept)
        btns.addWidget(self.btn_go)
        root.addLayout(btns)

        self._refresh_lora_label()
        src0 = str(self.defaults.get("source") or "").strip()
        if src0:
            self._set_source(src0, quiet=True)

    @staticmethod
    def _read_size(path):
        try:
            im = QImage(str(path))
            if not im.isNull():
                return int(im.width()), int(im.height())
        except Exception:
            pass
        return None

    def _refresh_lora_label(self):
        loras = self.defaults.get("loras") or []
        if loras:
            txt = "、".join("%s ×%.2f" % (str(l.get("name") or ""), float(l.get("strength", 0.8) or 0.8))
                           for l in loras[:8])
            if len(loras) > 8:
                txt += " 等 %d 个" % len(loras)
        else:
            txt = "无（当前项目没有 Krea 2 LoRA）"
        self.lbl_lora.setText("LoRA（沿用当前项目）：" + txt)

    def _on_follow_toggled(self, checked):
        self.sp_w.setEnabled(not checked)
        self.sp_h.setEnabled(not checked)
        if checked and self._src_size:
            self.sp_w.setValue(max(64, min(8192, int(self._src_size[0]))))
            self.sp_h.setValue(max(64, min(8192, int(self._src_size[1]))))

    def _set_source(self, path, quiet=False):
        path = str(path or "").strip().strip('"')
        if not path or not os.path.isfile(path):
            if not quiet:
                QMessageBox.warning(self, "图生图", "找不到这张图片：\n%s" % path)
            return
        self.ed_source.setText(path)
        self._src_size = self._read_size(path)
        pm = QPixmap(path)
        if not pm.isNull():
            self.lbl_preview.setPixmap(pm.scaled(330, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.lbl_preview.setText("无法预览这张图片")
        if self._src_size:
            self.lbl_src_info.setText("原图尺寸：%d × %d px" % self._src_size)
            if self.chk_follow.isChecked():
                self.sp_w.setValue(max(64, min(8192, self._src_size[0])))
                self.sp_h.setValue(max(64, min(8192, self._src_size[1])))
        else:
            self.lbl_src_info.setText("原图尺寸：未知（仍可尝试生成）")

    def pick_source(self):
        start = str(self.defaults.get("out_dir") or self.ed_source.text() or "")
        if start and os.path.isfile(start):
            start = os.path.dirname(start)
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要做二采的原图", start,
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)")
        if path:
            self._set_source(path)

    def dragEnterEvent(self, event):
        try:
            if event.mimeData().hasUrls():
                event.acceptProposedAction()
            else:
                event.ignore()
        except Exception:
            event.ignore()

    def dropEvent(self, event):
        try:
            for u in event.mimeData().urls():
                p = u.toLocalFile()
                if p and os.path.isfile(p):
                    self._set_source(p)
                    event.acceptProposedAction()
                    return
        except Exception:
            pass
        event.ignore()

    def accept(self):
        src = self.ed_source.text().strip().strip('"')
        if not src or not os.path.isfile(src):
            QMessageBox.warning(self, "图生图", "请先选择一张存在的原图。")
            return
        sz = self._src_size or self._read_size(src)
        if self.chk_follow.isChecked():
            if not sz:
                QMessageBox.warning(self, "图生图", "读不到原图尺寸，请取消“跟随原图尺寸”后手动填写宽高。")
                return
            w, h = sz
        else:
            w, h = int(self.sp_w.value()), int(self.sp_h.value())
        w = max(64, min(8192, int(w)))
        h = max(64, min(8192, int(h)))
        seed_text = self.ed_seed.text().strip()
        seed_base = parse_seed_input(seed_text)
        if seed_text and seed_base is None:
            QMessageBox.warning(self, "种子", "种子必须是 0–2147483647 的整数；留空随机。")
            return
        loras = []
        for l in self.defaults.get("loras") or []:
            if not isinstance(l, dict):
                continue
            nm = str(l.get("name") or "").strip()
            if not nm:
                continue
            try:
                st = float(l.get("strength", 0.8))
            except (TypeError, ValueError):
                st = 0.8
            loras.append({"name": nm, "strength": st, "note": str(l.get("note") or "")})
        self.result_data = {
            "source": src,
            "prompt": self.ed_prompt.toPlainText().strip(),
            "negative": self.ed_neg.toPlainText().strip(),
            "denoise": float(self.sp_denoise.value()),
            "count": int(self.sp_count.value()),
            "seed": seed_text,
            "profile": int(self.combo_prof.currentData() if self.combo_prof.currentData() is not None else 0),
            "profile_name": str(self.combo_prof.currentText() or ""),
            "loras": loras,
            "width": w,
            "height": h,
            "follow_source": bool(self.chk_follow.isChecked()),
        }
        super().accept()


class DualDialog(QDialog):
    """General two-stage sampler: each stage has its own model, prompt, LoRA,
    resolution, steps/CFG and denoise. Stage 2 uses stage 1's image as img2img."""
    def __init__(self, parent, cfg, dual=None, project_name=""):
        super().__init__(parent)
        self.cfg = cfg
        self.loras = {}
        self.widgets = {}
        base = default_dual_config(cfg)
        src = dual if isinstance(dual, dict) else {}
        self.dual = copy.deepcopy(base)
        for sk in ("stage1", "stage2"):
            if isinstance(src.get(sk), dict):
                self.dual[sk].update(copy.deepcopy(src[sk]))
        self.dual["count"] = int(src.get("count", base.get("count", 1)) or 1)
        self.dual["seed"] = str(src.get("seed", base.get("seed", "")) or "").strip()
        for sk in ("stage1", "stage2"):
            self.dual[sk].setdefault("prompt", "")
            self.dual[sk].setdefault("negative", "")
            self.dual[sk].setdefault("loras", [])
            self.dual[sk].setdefault("preset_resolution", "无")
            self.dual[sk].setdefault("denoise", 1.0 if sk == "stage1" else 0.45)
        self.result_dual = None
        self.setWindowTitle("双采样设置" + ((" — " + project_name) if project_name else ""))
        self.resize(1360, 900)
        root = QVBoxLayout(self)
        tip = QLabel(
            "双采样：① 首采（文生图）→ ② 二采（用首采图做 img2img）。\n"
            "两个阶段可以任意选模型/环境（C盘 8188 / E盘 8189 会自动跨服务器传图），各自独立 prompt、LoRA、分辨率、步数/CFG、denoise。\n"
            "② denoise 建议 0.25–0.60：太低只改细节，太高会改构图；② 的宽高可以不同于 ①，会自动缩放后再细化。")
        tip.setWordWrap(True)
        root.addWidget(tip)
        row = QHBoxLayout()
        for sk, title in (("stage1", "① 首采（文生图）"), ("stage2", "② 二采（img2img 细化）")):
            box = QGroupBox(title)
            v = QVBoxLayout(box)
            st = self.dual[sk]
            profs = cfg.get("profiles") or []
            pr_combo = QComboBox()
            for p in profs:
                pr_combo.addItem(str(p.get("name") or "?"))
            pr_combo.setCurrentIndex(max(0, min(int(st.get("profile", 0) or 0), max(0, len(profs) - 1))))
            pr_combo.currentIndexChanged.connect(lambda _i, k=sk: self._update_lora_label(k))
            v.addWidget(QLabel("模型 / 环境"))
            v.addWidget(pr_combo)

            lrow = QHBoxLayout()
            lb = QPushButton("选择 LoRA…")
            lb.clicked.connect(lambda _c=False, k=sk: self._pick_loras(k))
            lrow.addWidget(lb)
            ll = QLabel("")
            ll.setWordWrap(True)
            ll.setStyleSheet("color:#555;")
            lrow.addWidget(ll, 1)
            v.addLayout(lrow)

            v.addWidget(QLabel("正面提示词"))
            pe = QPlainTextEdit()
            pe.setPlainText(str(st.get("prompt") or ""))
            pe.setMinimumHeight(170)
            v.addWidget(pe)
            v.addWidget(QLabel("负向提示词"))
            ne = QPlainTextEdit()
            ne.setPlainText(str(st.get("negative") or ""))
            ne.setMinimumHeight(90)
            v.addWidget(ne)

            rr = QHBoxLayout()
            pc = QComboBox()
            pc.addItems(RESOLUTION_PRESETS)
            preset = str(st.get("preset_resolution") or "无").strip() or "无"
            ix = pc.findText(preset)
            pc.setCurrentIndex(ix if ix >= 0 else 0)
            rr.addWidget(QLabel("预设"))
            rr.addWidget(pc, 1)
            sw = QSpinBox(); sw.setRange(64, 8192); sw.setSingleStep(64); sw.setValue(int(st.get("width", 1024) or 1024))
            sh = QSpinBox(); sh.setRange(64, 8192); sh.setSingleStep(64); sh.setValue(int(st.get("height", 1024) or 1024))
            rr.addWidget(QLabel("宽")); rr.addWidget(sw)
            rr.addWidget(QLabel("高")); rr.addWidget(sh)
            v.addLayout(rr)

            rr2 = QHBoxLayout()
            ss = QSpinBox(); ss.setRange(1, 150); ss.setValue(int(st.get("steps", 20) or 20))
            sc = QDoubleSpinBox(); sc.setRange(0.5, 20.0); sc.setSingleStep(0.5); sc.setDecimals(2); sc.setValue(float(st.get("cfg", 1.0) or 1.0))
            dn = QDoubleSpinBox(); dn.setRange(0.0, 1.0); dn.setSingleStep(0.05); dn.setDecimals(2); dn.setValue(float(st.get("denoise", 1.0 if sk == "stage1" else 0.45)))
            if sk == "stage1":
                dn.setValue(1.0)
                dn.setEnabled(False)
                dn.setToolTip("首采是文生图，denoise 固定 1.0")
            rr2.addWidget(QLabel("步数")); rr2.addWidget(ss)
            rr2.addWidget(QLabel("CFG")); rr2.addWidget(sc)
            rr2.addWidget(QLabel("denoise")); rr2.addWidget(dn)
            v.addLayout(rr2)

            self.loras[sk] = copy.deepcopy(st.get("loras") or [])
            self.widgets[sk] = {"profile": pr_combo, "lora_lbl": ll, "prompt": pe, "negative": ne,
                                "preset": pc, "width": sw, "height": sh, "steps": ss, "cfg": sc, "denoise": dn}
            row.addWidget(box, 1)
        root.addLayout(row, 1)
        bot = QHBoxLayout()
        cp = QPushButton("复制 ① 提示词 → ②")
        cp.clicked.connect(self._copy_prompt)
        bot.addWidget(cp)
        bot.addSpacing(12)
        bot.addWidget(QLabel("数量"))
        self.sp_count = QSpinBox(); self.sp_count.setRange(1, 99); self.sp_count.setValue(int(self.dual.get("count", 1) or 1)); self.sp_count.setFixedWidth(64)
        bot.addWidget(self.sp_count)
        bot.addWidget(QLabel("种子"))
        self.ed_seed = QLineEdit(str(self.dual.get("seed") or ""))
        self.ed_seed.setPlaceholderText("留空=随机；0–2147483647")
        self.ed_seed.setFixedWidth(180)
        bot.addWidget(self.ed_seed)
        bot.addStretch(1)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self._accept)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        bot.addWidget(ok); bot.addWidget(cancel)
        root.addLayout(bot)
        for sk in ("stage1", "stage2"):
            self._update_lora_label(sk)

    def _profile(self, sk):
        try:
            idx = int(self.widgets[sk]["profile"].currentIndex())
            return self.cfg["profiles"][idx], idx
        except Exception:
            return {}, 0

    def _update_lora_label(self, sk):
        try:
            names = ["%s ×%.2f" % (str(x.get("name") or "?"), float(x.get("strength", 0.8) or 0)) for x in self.loras.get(sk) or []]
            self.widgets[sk]["lora_lbl"].setText("、".join(names) if names else "（无 LoRA）")
        except Exception:
            pass

    def _pick_loras(self, sk):
        prof, _idx = self._profile(sk)
        lora_dir = profile_lora_dir(prof)
        try:
            names = available_loras(prof)
        except Exception:
            names = []
        selected = copy.deepcopy(self.loras.get(sk) or [])
        if not names and not selected:
            QMessageBox.information(self, "没有 LoRA", "当前环境没有找到 LoRA 文件。\n\n目录：%s" % (lora_dir or "（未找到）"))
            return
        dlg = LoraDialog(self, names, selected, lora_dir, notes=load_lora_notes(),
                         model_label=engine_display_name(profile_engine(prof)),
                         default_weights=self.cfg.get("lora_default_weights") or {},
                         blocked_names=set(scan_loras(prof)) - set(names))
        if dlg.exec() == QDialog.Accepted:
            self.loras[sk] = dlg.result_loras()
            self._update_lora_label(sk)

    def _copy_prompt(self):
        self.widgets["stage2"]["prompt"].setPlainText(self.widgets["stage1"]["prompt"].toPlainText())
        self.widgets["stage2"]["negative"].setPlainText(self.widgets["stage1"]["negative"].toPlainText())

    def _accept(self):
        out = {"count": int(self.sp_count.value()), "seed": self.ed_seed.text().strip(), "stage1": {}, "stage2": {}}
        if out["seed"]:
            if parse_seed_input(out["seed"]) is None:
                QMessageBox.warning(self, "种子", "种子必须是 0–2147483647 的整数；留空随机。")
                return
        for sk in ("stage1", "stage2"):
            w = self.widgets[sk]
            prof, idx = self._profile(sk)
            preset = str(w["preset"].currentText() or "无").strip() or "无"
            out[sk] = {
                "profile": idx,
                "prompt": w["prompt"].toPlainText().strip(),
                "negative": w["negative"].toPlainText().strip(),
                "loras": filter_lora_entries(copy.deepcopy(self.loras.get(sk) or []), prof),
                "preset_resolution": preset,
                "width": int(w["width"].value()),
                "height": int(w["height"].value()),
                "steps": int(w["steps"].value()),
                "cfg": float(w["cfg"].value()),
                "denoise": 1.0 if sk == "stage1" else float(w["denoise"].value()),
            }
        if not out["stage1"]["prompt"]:
            QMessageBox.warning(self, "提示", "① 首采的正面提示词不能为空。")
            return
        if not out["stage2"]["prompt"]:
            out["stage2"]["prompt"] = out["stage1"]["prompt"]
            out["stage2"]["negative"] = out["stage2"]["negative"] or out["stage1"]["negative"]
        self.result_dual = out
        self.accept()


def output_file_name(project_no, charname, seq):
    base = auto_gen.safe_name(charname or "人物")
    return "%02d_%s_%03d.png" % (project_no, base, seq)


def next_output_seq(target_out, project_no, charname):
    base = auto_gen.safe_name(charname or "人物")
    pat = re.compile(r"^%02d_%s_(\d+)\.png$" % (project_no, re.escape(base)))
    mx = 0
    try:
        for n in os.listdir(target_out):
            m = pat.match(n)
            if m:
                mx = max(mx, int(m.group(1)))
    except Exception:
        pass
    return mx + 1


def alloc_output_path(target_out, project_no, charname, seq):
    base = auto_gen.safe_name(charname or "人物")
    while True:
        p = os.path.join(target_out, "%02d_%s_%03d.png" % (project_no, base, seq))
        if not os.path.exists(p):
            return p, seq + 1
        seq += 1


def move_generated_file(src, dst):
    """Move/rename a freshly written ComfyUI image, retrying Windows sharing locks."""
    same = os.path.normcase(os.path.abspath(os.path.dirname(src))) == os.path.normcase(os.path.abspath(os.path.dirname(dst)))
    last = None
    for _ in range(40):
        try:
            if same:
                os.replace(src, dst)
            else:
                shutil.move(src, dst)
            return
        except OSError as e:
            last = e
            if getattr(e, "winerror", None) not in (5, 32, 33) and not isinstance(e, PermissionError):
                raise
            time.sleep(0.25)
    raise last


CARD_MIME = "application/x-prompt-card-index"


class ClickableCheckBox(QCheckBox):
    """Checkbox whose entire label area toggles it (not just the tiny square)."""

    def hitButton(self, pos):
        return self.rect().contains(pos)


class GenerateWorker(QThread):
    sig_log = Signal(str)
    sig_progress = Signal(int, int)
    sig_job_seconds = Signal(float)
    sig_step_eta = Signal(float, int, int)
    sig_done = Signal(bool, list)

    def __init__(self, cfg, state, jobs, stop_event, comfy_out, target_out):
        super().__init__()
        self.cfg = cfg
        self.state = state
        self.jobs = jobs
        self.stop = stop_event
        self.comfy_out = comfy_out
        self.target_out = target_out

    @staticmethod
    def _unique_path(path):
        if not os.path.exists(path):
            return path
        base, ext = os.path.splitext(path)
        i = 1
        while True:
            p = "%s_%d%s" % (base, i, ext)
            if not os.path.exists(p):
                return p
            i += 1

    def _handle_step_message(self, msg, pid, tracker):
        """Update per-step ETA from ComfyUI /ws progress events."""
        try:
            if not isinstance(msg, dict) or str(msg.get("type") or "") != "progress":
                return
            data = msg.get("data") or {}
            if str(data.get("prompt_id") or "") != str(pid):
                return
            value = int(data.get("value") or 0)
            maxv = int(data.get("max") or 0)
            # 只跟踪真正的多步采样器；普通节点 max=1 的进度不算本图采样步。
            if maxv <= 1 or value <= 0:
                return
            prev = tracker.get("value")
            prev_t = tracker.get("time")
            now = time.time()
            if prev is not None and prev >= value:
                return
            if prev is not None and prev_t is not None:
                dt = now - prev_t
                if dt > 0:
                    tracker["intervals"].append(dt / float(value - prev))
            tracker["value"] = value
            tracker["time"] = now
            if value >= maxv:
                self.sig_step_eta.emit(-2.0, value, maxv)
            elif tracker["intervals"]:
                samples = tracker["intervals"][-8:]
                avg = sum(samples) / float(len(samples))
                remaining = max(0.0, float(maxv - value) * avg)
                self.sig_step_eta.emit(remaining, value, maxv)
            else:
                self.sig_step_eta.emit(-1.0, value, maxv)
        except Exception:
            pass

    def run(self):
        cfg = self.cfg
        server = cfg["server"].rstrip("/")
        client_id = str(uuid.uuid4())
        done = self.state.setdefault("done", {})
        ws = None
        try:
            ws = auto_gen.ComfyProgressWS(server, client_id)
            ws.connect()
        except Exception:
            ws = None
        if ws is None:
            self.sig_step_eta.emit(-4.0, 0, 0)
        new_files = []
        completed = True
        project_no = int(cfg.get("project", 0)) + 1
        seq_map = {}
        for j in self.jobs:
            sk = (j["pi"], j.get("charname") or ("人物%d" % j["pi"]))
            if sk not in seq_map:
                seq_map[sk] = next_output_seq(self.target_out, project_no, sk[1])

        for idx, j in enumerate(self.jobs, 1):
            if self.stop.is_set():
                completed = False
                break

            key = j["key"]
            if cfg.get("resume", True):
                rec = done.get(key)
                if rec:
                    f = os.path.join(self.target_out, rec.get("file", ""))
                    if rec.get("file") and os.path.exists(f):
                        self.sig_progress.emit(idx, len(self.jobs))
                        self.sig_log.emit("[%d/%d] 跳过（已完成） %s 人物%d" % (idx, len(self.jobs), j["char"], j["pi"]))
                        continue

            seed = j.get("seed")
            if seed is None:
                seed = pick_job_seed(None, idx)
            seed = int(seed)
            run_cfg = cfg
            if j.get("width") or j.get("height"):
                run_cfg = dict(cfg)
                if j.get("width"):
                    run_cfg["width"] = int(j["width"])
                if j.get("height"):
                    run_cfg["height"] = int(j["height"])
            if j.get("multi"):
                graph = auto_gen.build_multi_graph(run_cfg, j["multi"], seed, j["prefix"])
            else:
                graph = auto_gen.build_graph(run_cfg, j["prompt"], j["negative"], seed, j["prefix"])
            try:
                resp = auto_gen.post_json(server + "/prompt", {"prompt": graph, "client_id": client_id})
            except Exception as e:
                self.sig_log.emit("[错误] 提交失败：%s" % e)
                completed = False
                break

            pid = resp["prompt_id"]
            t0 = time.time()
            tracker = {"value": None, "time": None, "intervals": []}
            self.sig_step_eta.emit(-1.0, 0, 0)
            hist = None
            last_hist = 0.0
            timeout = image_wait_timeout(cfg)
            while time.time() - t0 < timeout:
                if self.stop.is_set():
                    break
                if ws is not None:
                    msg = ws.recv_json(timeout=0.15)
                    if msg:
                        self._handle_step_message(msg, pid, tracker)
                now = time.time()
                if now - last_hist >= 1.0:
                    last_hist = now
                    try:
                        h = auto_gen.get_json(server + "/history/" + pid)
                    except Exception:
                        h = {}
                    if pid in h:
                        hist = h[pid]
                        break
                if ws is None:
                    time.sleep(0.2)
            if hist is not None:
                self.sig_step_eta.emit(-3.0, 0, 0)

            if hist is None:
                if self.stop.is_set():
                    self.sig_log.emit("[停止] %s 人物%d 已中止" % (j["char"], j["pi"]))
                else:
                    self.sig_log.emit("[超时] %s 人物%d 等待 %d 秒未完成（可调 image_timeout_sec）" % (
                        j["char"], j["pi"], timeout))
                completed = False
                break

            status = hist.get("status") or {}
            if str(status.get("status_str") or "").strip().lower() == "error":
                detail = ""
                for item in (status.get("messages") or []):
                    try:
                        if isinstance(item, (list, tuple)) and len(item) >= 2 and item[0] == "execution_error":
                            d = item[1] or {}
                            node = str(d.get("node_type") or d.get("node_id") or "").strip()
                            msg = str(d.get("exception_message") or "").strip()
                            detail = ("%s：%s" % (node, msg)) if node else msg
                            break
                    except Exception:
                        pass
                self.sig_log.emit("[ComfyUI错误] %s" % (detail or "执行失败（看 ComfyUI 日志）"))
                completed = False
                break

            names = []
            for node_out in hist.get("outputs", {}).values():
                for img in node_out.get("images", []):
                    names.append(img.get("filename", "?"))

            final_paths = []
            charname = j.get("charname") or ("人物%d" % j["pi"])
            sk = (j["pi"], charname)
            seq = seq_map.get(sk, 1)
            for n in names:
                src = os.path.join(self.comfy_out, n)
                if not os.path.exists(src):
                    continue
                try:
                    os.makedirs(self.target_out, exist_ok=True)
                    dst, seq = alloc_output_path(self.target_out, project_no, charname, seq)
                    if os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(dst)):
                        move_generated_file(src, dst)
                    final_paths.append(dst)
                except Exception as e:
                    self.sig_log.emit("[移动] %s" % e)
            seq_map[sk] = seq
            new_files.extend(final_paths)
            final_names = [os.path.basename(p) for p in final_paths]

            # 元数据 sidecar + 图库索引（写入失败不影响出图）
            for pth in final_paths:
                try:
                    meta = image_meta.build_run_meta(run_cfg, j, seed, pid, pth)
                    image_meta.write_sidecar(pth, meta)
                    try:
                        image_library.upsert_generated(pth, IMAGE_DB_PATH)
                    except Exception as e:
                        self.sig_log.emit("[索引] %s" % e)
                except Exception as e:
                    self.sig_log.emit("[元数据] %s" % e)

            if final_names:
                done[key] = {"file": final_names[0], "time": time.strftime("%Y-%m-%d %H:%M:%S")}
                try:
                    auto_gen.save_state(self.state)
                except Exception:
                    pass
                try:
                    add_stat_record({
                        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "date": time.strftime("%Y-%m-%d"),
                        "seconds": round(time.time() - t0, 2),
                        "project": j.get("char", ""),
                        "char": j.get("pi"),
                        "k": j.get("k"),
                    })
                except Exception:
                    pass

            dur = time.time() - t0
            self.sig_job_seconds.emit(dur)
            self.sig_progress.emit(idx, len(self.jobs))
            self.sig_log.emit("[%d/%d] %s 人物%d 第%d/%d张  %.1fs  %s" % (
                idx, len(self.jobs), j["char"], j["pi"], j["k"], j["count"],
                dur, ", ".join(final_names) or "(未返回文件名)"))

        if ws is not None:
            ws.close()
        self.sig_done.emit(completed, new_files)



class DualWorker(GenerateWorker):
    """Two-stage sampler worker with cross-ComfyUI image handoff.

    Stage 1 is text-to-image on stage1's server; stage 2 uploads the stage-1
    image to stage2's server and runs img2img (denoise from stage2). Each
    stage uses its own model/env, prompt, LoRA, resolution, steps/CFG.
    """
    def __init__(self, cfg, state, jobs, stop_event, comfy_out, target_out):
        super().__init__(cfg, state, jobs, stop_event, comfy_out, target_out)
        self._ws_map = {}

    def _ws_for(self, server):
        server = str(server or "").rstrip("/")
        if server in self._ws_map:
            return self._ws_map[server]
        client_id = str(uuid.uuid4())
        ws = None
        try:
            ws = auto_gen.ComfyProgressWS(server, client_id)
            ws.connect()
        except Exception:
            ws = None
        if ws is None:
            try:
                self.sig_step_eta.emit(-4.0, 0, 0)
            except Exception:
                pass
        self._ws_map[server] = (ws, client_id)
        return ws, client_id

    @staticmethod
    def _first_image(hist):
        for node_out in (hist.get("outputs") or {}).values():
            for img in (node_out.get("images") or []):
                fn = img.get("filename")
                if fn:
                    return img
        return None

    @staticmethod
    def _detail_from_hist(hist):
        status = hist.get("status") or {}
        for item in (status.get("messages") or []):
            try:
                if isinstance(item, (list, tuple)) and len(item) >= 2 and item[0] == "execution_error":
                    d = item[1] or {}
                    node = str(d.get("node_type") or d.get("node_id") or "").strip()
                    msg = str(d.get("exception_message") or "").strip()
                    return ("%s：%s" % (node, msg)) if node else msg
            except Exception:
                pass
        return "执行失败（看 ComfyUI 日志）"

    def _run_graph(self, server, graph, stage_label):
        """Submit a graph, optionally read step ETA, wait for history; returns (pid, hist) or (None, None)."""
        server = str(server or "").rstrip("/")
        ws, client_id = self._ws_for(server)
        try:
            resp = auto_gen.post_json(server + "/prompt", {"prompt": graph, "client_id": client_id})
            pid = str(resp["prompt_id"])
        except Exception as e:
            self.sig_log.emit("[错误] %s提交失败：%s" % (stage_label, e))
            return None, None
        t0 = time.time()
        tracker = {"value": None, "time": None, "intervals": []}
        self.sig_step_eta.emit(-1.0, 0, 0)
        hist = None
        last_hist = 0.0
        timeout = image_wait_timeout(self.cfg)
        while time.time() - t0 < timeout:
            if self.stop.is_set():
                break
            if ws is not None:
                try:
                    msg = ws.recv_json(timeout=0.15)
                except Exception:
                    msg = None
                if msg:
                    self._handle_step_message(msg, pid, tracker)
            now = time.time()
            if now - last_hist >= 1.0:
                last_hist = now
                try:
                    h = auto_gen.get_json(server + "/history/" + pid)
                except Exception:
                    h = {}
                if pid in h:
                    hist = h[pid]
                    break
            if ws is None:
                time.sleep(0.2)
        if hist is None:
            if self.stop.is_set():
                self.sig_log.emit("[停止] %s已中止" % stage_label)
            else:
                self.sig_log.emit("[超时] %s 等待 %d 秒未完成（可调 image_timeout_sec）" % (stage_label, timeout))
            return pid, None
        self.sig_step_eta.emit(-3.0, 0, 0)
        if str((hist.get("status") or {}).get("status_str") or "").strip().lower() == "error":
            self.sig_log.emit("[ComfyUI错误] %s：%s" % (stage_label, self._detail_from_hist(hist)))
            return pid, None
        return pid, hist

    def run(self):
        cfg = self.cfg
        done = self.state.setdefault("done", {})
        new_files = []
        completed = True
        project_no = int(cfg.get("project", 0)) + 1
        seq_map = {}
        for j in self.jobs:
            sk = (j["pi"], j.get("charname") or "双采样")
            if sk not in seq_map:
                seq_map[sk] = next_output_seq(self.target_out, project_no, sk[1])
        try:
            for idx, j in enumerate(self.jobs, 1):
                if self.stop.is_set():
                    completed = False
                    break
                key = j["key"]
                if cfg.get("resume", True):
                    rec = done.get(key)
                    if rec:
                        f = os.path.join(self.target_out, rec.get("file", ""))
                        if rec.get("file") and os.path.exists(f):
                            self.sig_progress.emit(idx, len(self.jobs))
                            self.sig_log.emit("[%d/%d] 跳过（已完成） %s" % (idx, len(self.jobs), j.get("charname")))
                            continue
                seed = j.get("seed")
                if seed is None:
                    seed = pick_job_seed(None, idx)
                seed = int(seed)
                s1, s2 = j["stages"][0], j["stages"][1]
                srv1, srv2 = s1["server"], s2["server"]
                charname = j.get("charname") or "双采样"
                t0 = time.time()
                try:
                    # Free the other server's model before stage 1 so both model
                    # families don't fight for the same 8GB GPU.
                    if srv1 != srv2:
                        auto_gen.free_server(srv2)
                    g1 = auto_gen.build_graph(s1["graph_cfg"], s1["prompt"], s1["negative"], seed,
                                              "%s_s1" % j["prefix"])
                    self.sig_log.emit("[双采样 %d/%d] ①首采 %s × %s..." % (
                        idx, len(self.jobs), s1["profile_name"], "%dx%d" % (s1["width"], s1["height"])))
                    pid1, hist1 = self._run_graph(srv1, g1, "①首采")
                    if hist1 is None:
                        completed = False
                        break
                    img1 = self._first_image(hist1)
                    if not img1:
                        self.sig_log.emit("[错误] ①首采没有返回图片")
                        completed = False
                        break
                    data1 = auto_gen.fetch_image_bytes(srv1, img1.get("filename"), img1.get("subfolder", ""), img1.get("type", "output"))
                    tmp = tempfile.NamedTemporaryFile(prefix="cp_dual_", suffix=".png", delete=False)
                    try:
                        tmp.write(data1)
                        tmp.close()
                        uploaded = auto_gen.upload_image(srv2, tmp.name)
                    finally:
                        try:
                            os.unlink(tmp.name)
                        except Exception:
                            pass
                    auto_gen.free_server(srv1)
                    self.sig_log.emit("[双采样 %d/%d] ②二采 %s × %s, denoise=%.2f..." % (
                        idx, len(self.jobs), s2["profile_name"], "%dx%d" % (s2["width"], s2["height"]),
                        float(s2.get("denoise", 0.45))))
                    g2 = auto_gen.build_graph(s2["graph_cfg"], s2["prompt"], s2["negative"], seed,
                                              "%s_s2" % j["prefix"], init_image=uploaded)
                    pid2, hist2 = self._run_graph(srv2, g2, "②二采")
                    if hist2 is None:
                        completed = False
                        break
                    img2 = self._first_image(hist2)
                    if not img2:
                        self.sig_log.emit("[错误] ②二采没有返回图片")
                        completed = False
                        break
                    data2 = auto_gen.fetch_image_bytes(srv2, img2.get("filename"), img2.get("subfolder", ""), img2.get("type", "output"))
                    sk = (j["pi"], charname)
                    seq = seq_map.get(sk, 1)
                    os.makedirs(self.target_out, exist_ok=True)
                    dst, seq = alloc_output_path(self.target_out, project_no, charname, seq)
                    with open(dst, "wb") as f:
                        f.write(data2)
                    seq_map[sk] = seq
                    final_names = [os.path.basename(dst)]
                    new_files.append(dst)
                    # sidecar: stage-2 fields at top level + full dual recipe
                    try:
                        job_meta = {"char": j["char"], "pi": j["pi"], "k": j["k"], "count": j["count"],
                                    "charname": charname, "prompt": s2["prompt"], "negative": s2["negative"],
                                    "loras": s2["loras"]}
                        meta = image_meta.build_run_meta(s2["graph_cfg"], job_meta, seed, pid2, dst,
                                                         profile_name=s2.get("profile_name"))
                        meta["params"]["denoise"] = float(s2.get("denoise", 0.45))
                        meta["source"] = "dual"
                        def _st(s, pid):
                            return {"profile": s.get("profile_name"), "prompt": s["prompt"], "negative": s["negative"],
                                    "loras": s["loras"], "width": s["width"], "height": s["height"],
                                    "steps": s["steps"], "cfg": s["cfg"], "denoise": s.get("denoise", 1.0),
                                    "prompt_id": str(pid or "")}
                        meta["dual"] = {"stage1": _st(s1, pid1), "stage2": _st(s2, pid2)}
                        image_meta.write_sidecar(dst, meta)
                        try:
                            image_library.upsert_generated(dst, IMAGE_DB_PATH)
                        except Exception as e:
                            self.sig_log.emit("[索引] %s" % e)
                    except Exception as e:
                        self.sig_log.emit("[元数据] %s" % e)
                    done[key] = {"file": final_names[0], "time": time.strftime("%Y-%m-%d %H:%M:%S")}
                    try:
                        auto_gen.save_state(self.state)
                    except Exception:
                        pass
                    try:
                        add_stat_record({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "date": time.strftime("%Y-%m-%d"),
                                         "seconds": round(time.time() - t0, 2), "project": j.get("char", ""),
                                         "char": j.get("pi"), "k": j.get("k")})
                    except Exception:
                        pass
                    dur = time.time() - t0
                    self.sig_job_seconds.emit(dur)
                    self.sig_progress.emit(idx, len(self.jobs))
                    self.sig_log.emit("[%d/%d] %s 第%d/%d张  %.1fs  %s" % (
                        idx, len(self.jobs), charname, j["k"], j["count"], dur, ", ".join(final_names)))
                except Exception as e:
                    self.sig_log.emit("[双采样异常] %s" % e)
                    completed = False
                    break
        finally:
            for ws, _cid in self._ws_map.values():
                try:
                    if ws is not None:
                        ws.close()
                except Exception:
                    pass
        self.sig_done.emit(completed, new_files)


class Img2ImgWorker(DualWorker):
    """Standalone Krea 2 img2img / 二采 worker.

    One source image is uploaded to the Krea 2 ComfyUI and refined for
    `count` seeds. Results go straight to the output dir with sidecars
    tagged source=img2img; no project progress/state is touched.
    """

    def run(self):
        cfg = self.cfg
        new_files = []
        completed = True
        project_no = int(cfg.get("project", 0)) + 1
        seq_map = {}
        upload_cache = {}
        try:
            for idx, j in enumerate(self.jobs, 1):
                if self.stop.is_set():
                    completed = False
                    break
                seed = j.get("seed")
                if seed is None:
                    seed = pick_job_seed(None, idx)
                seed = int(seed)
                server = str(j.get("server") or cfg.get("server") or "").rstrip("/")
                charname = j.get("charname") or "二采"
                t0 = time.time()
                try:
                    src = str(j.get("source") or "")
                    if not src or not os.path.isfile(src):
                        self.sig_log.emit("[错误] 原图不存在：%s" % src)
                        completed = False
                        break
                    if src not in upload_cache:
                        upload_cache[src] = auto_gen.upload_image(server, src)
                    uploaded = upload_cache[src]
                    prefix = "%s_%02d" % (j.get("prefix") or "i2i", int(j.get("k") or 1))
                    graph = auto_gen.build_graph(j["graph_cfg"], j["prompt"], j["negative"], seed,
                                                 prefix, init_image=uploaded)
                    self.sig_log.emit("[图生图 %d/%d] Krea 2 二采 %s × %s, denoise=%.2f, LoRA %d个..." % (
                        idx, len(self.jobs), j.get("profile_name") or "Krea 2",
                        "%dx%d" % (int(j["graph_cfg"].get("width", 0)), int(j["graph_cfg"].get("height", 0))),
                        float(j.get("denoise", 0.30)), len(j.get("loras") or [])))
                    pid, hist = self._run_graph(server, graph, "图生图")
                    if hist is None:
                        completed = False
                        break
                    img = self._first_image(hist)
                    if not img:
                        self.sig_log.emit("[错误] 图生图没有返回图片")
                        completed = False
                        break
                    data = auto_gen.fetch_image_bytes(
                        server, img.get("filename"), img.get("subfolder", ""), img.get("type", "output"))
                    sk = (j.get("pi", 1), charname)
                    seq = seq_map.get(sk, 1)
                    os.makedirs(self.target_out, exist_ok=True)
                    dst, seq = alloc_output_path(self.target_out, project_no, charname, seq)
                    with open(dst, "wb") as f:
                        f.write(data)
                    seq_map[sk] = seq
                    final_names = [os.path.basename(dst)]
                    new_files.append(dst)
                    # sidecar + gallery index; failures must not block the image
                    try:
                        job_meta = {"char": j.get("char", ""), "pi": j.get("pi", 1),
                                    "k": j.get("k", 1), "count": j.get("count", 1),
                                    "charname": charname, "prompt": j["prompt"],
                                    "negative": j["negative"], "loras": j.get("loras") or []}
                        meta = image_meta.build_run_meta(
                            j["graph_cfg"], job_meta, seed, pid, dst,
                            profile_name=j.get("profile_name"))
                        meta["params"]["denoise"] = float(j.get("denoise", 0.30))
                        meta["source"] = "img2img"
                        meta["img2img"] = {
                            "source_image": src,
                            "source_name": os.path.basename(src),
                            "denoise": float(j.get("denoise", 0.30)),
                            "profile": j.get("profile_name"),
                            "prompt": j["prompt"], "negative": j["negative"],
                            "loras": j.get("loras") or [],
                            "width": int(j["graph_cfg"].get("width", 0)),
                            "height": int(j["graph_cfg"].get("height", 0)),
                            "steps": int(j["graph_cfg"].get("steps", 0)),
                            "cfg": float(j["graph_cfg"].get("cfg", 1.0)),
                            "prompt_id": str(pid or ""),
                        }
                        image_meta.write_sidecar(dst, meta)
                        try:
                            image_library.upsert_generated(dst, IMAGE_DB_PATH)
                        except Exception as e:
                            self.sig_log.emit("[索引] %s" % e)
                    except Exception as e:
                        self.sig_log.emit("[元数据] %s" % e)
                    try:
                        add_stat_record({"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                                         "date": time.strftime("%Y-%m-%d"),
                                         "seconds": round(time.time() - t0, 2),
                                         "project": j.get("char", "图生图"), "char": 1,
                                         "k": j.get("k", 1)})
                    except Exception:
                        pass
                    dur = time.time() - t0
                    self.sig_job_seconds.emit(dur)
                    self.sig_progress.emit(idx, len(self.jobs))
                    self.sig_log.emit("[%d/%d] 图生图 第%d/%d张  %.1fs  %s" % (
                        idx, len(self.jobs), j.get("k", 1), j.get("count", 1),
                        dur, ", ".join(final_names)))
                except Exception as e:
                    self.sig_log.emit("[图生图异常] %s" % e)
                    completed = False
                    break
        finally:
            for ws, _cid in self._ws_map.values():
                try:
                    if ws is not None:
                        ws.close()
                except Exception:
                    pass
        self.sig_done.emit(completed, new_files)


class LocalRedrawWorker(Img2ImgWorker):
    """框选局部重绘：裁剪框内 → 放大到指定分辨率用 Krea 2 img2img 重绘 → 羽化贴回。

    框外像素不动；结果另存为新图，不写项目进度/队列。
    """

    def run(self):
        cfg = self.cfg
        new_files = []
        completed = True
        project_no = int(cfg.get("project", 0)) + 1
        seq_map = {}
        upload_cache = {}
        temp_paths = []
        try:
            from PIL import Image, ImageDraw, ImageFilter
            for idx, j in enumerate(self.jobs, 1):
                if self.stop.is_set():
                    completed = False
                    break
                seed = j.get("seed")
                if seed is None:
                    seed = pick_job_seed(None, idx)
                seed = int(seed)
                server = str(j.get("server") or cfg.get("server") or "").rstrip("/")
                charname = j.get("charname") or "局部重绘"
                t0 = time.time()
                try:
                    src = str(j.get("source") or "")
                    if not src or not os.path.isfile(src):
                        self.sig_log.emit("[错误] 原图不存在：%s" % src)
                        completed = False
                        break
                    base = Image.open(src).convert("RGB")
                    ow, oh = base.size
                    box = list(j.get("box") or [])
                    if len(box) < 4:
                        self.sig_log.emit("[错误] 缺少框选区域")
                        completed = False
                        break
                    x, y, w, h = [int(v) for v in box[:4]]
                    x = max(0, min(ow - 1, x))
                    y = max(0, min(oh - 1, y))
                    w = max(16, min(w, ow - x))
                    h = max(16, min(h, oh - y))
                    crop = base.crop((x, y, x + w, y + h))
                    work = max(256, min(2048, int(j.get("working") or 1024)))
                    scale = float(work) / float(max(w, h))
                    tw = max(64, int(round(w * scale)))
                    th = max(64, int(round(h * scale)))
                    tw = max(64, (tw // 8) * 8)
                    th = max(64, (th // 8) * 8)
                    crop_resized = crop.resize((tw, th), Image.LANCZOS)
                    tmp_dir = os.path.join(tempfile.gettempdir(), "createpicture_local")
                    os.makedirs(tmp_dir, exist_ok=True)
                    cp = os.path.join(tmp_dir, "crop_%d_%d_%d.png" % (os.getpid(), idx, int(time.time() * 1000)))
                    crop_resized.save(cp, "PNG")
                    temp_paths.append(cp)
                    ukey = (src, (x, y, w, h), work)
                    if ukey not in upload_cache:
                        upload_cache[ukey] = auto_gen.upload_image(server, cp)
                    uploaded = upload_cache[ukey]
                    prefix = "%s_%02d" % (j.get("prefix") or "local", int(j.get("k") or 1))
                    graph_cfg = copy.deepcopy(j["graph_cfg"])
                    graph_cfg["width"] = tw
                    graph_cfg["height"] = th
                    graph = auto_gen.build_graph(graph_cfg, j["prompt"], j["negative"], seed,
                                                 prefix, init_image=uploaded)
                    self.sig_log.emit("[局部重绘 %d/%d] 框 (%d,%d) %d×%d → %d×%d，denoise=%.2f，LoRA %d个..." % (
                        idx, len(self.jobs), x, y, w, h, tw, th,
                        float(j.get("denoise", 0.60)), len(j.get("loras") or [])))
                    pid, hist = self._run_graph(server, graph, "局部重绘")
                    if hist is None:
                        completed = False
                        break
                    img = self._first_image(hist)
                    if not img:
                        self.sig_log.emit("[错误] 局部重绘没有返回图片")
                        completed = False
                        break
                    data = auto_gen.fetch_image_bytes(
                        server, img.get("filename"), img.get("subfolder", ""), img.get("type", "output"))
                    patch = Image.open(io.BytesIO(data)).convert("RGB").resize((w, h), Image.LANCZOS)
                    # feather inside the box only; outside the box is never touched
                    feather = max(4, min(28, int(min(w, h) * 0.08)))
                    mask = Image.new("L", (w, h), 0)
                    draw = ImageDraw.Draw(mask)
                    if w - 2 * feather > 0 and h - 2 * feather > 0:
                        draw.rectangle([feather, feather, w - feather - 1, h - feather - 1], fill=255)
                    else:
                        draw.rectangle([0, 0, w - 1, h - 1], fill=255)
                    if feather >= 2:
                        mask = mask.filter(ImageFilter.GaussianBlur(feather / 2.0))
                    out_img = base.copy()
                    out_img.paste(patch, (x, y), mask)
                    sk = (j.get("pi", 1), charname)
                    seq = seq_map.get(sk, 1)
                    os.makedirs(self.target_out, exist_ok=True)
                    dst, seq = alloc_output_path(self.target_out, project_no, charname, seq)
                    out_img.save(dst, "PNG")
                    seq_map[sk] = seq
                    new_files.append(dst)
                    final_names = [os.path.basename(dst)]
                    try:
                        job_meta = {"char": j.get("char", ""), "pi": j.get("pi", 1),
                                    "k": j.get("k", 1), "count": j.get("count", 1),
                                    "charname": charname, "prompt": j["prompt"],
                                    "negative": j["negative"], "loras": j.get("loras") or []}
                        meta_cfg = copy.deepcopy(graph_cfg)
                        meta_cfg["width"] = ow
                        meta_cfg["height"] = oh
                        meta = image_meta.build_run_meta(
                            meta_cfg, job_meta, seed, pid, dst,
                            profile_name=j.get("profile_name"))
                        meta["params"]["denoise"] = float(j.get("denoise", 0.60))
                        meta["source"] = "local_redraw"
                        meta["local_redraw"] = {
                            "source_image": src,
                            "source_name": os.path.basename(src),
                            "box": [x, y, w, h],
                            "working": [tw, th],
                            "denoise": float(j.get("denoise", 0.60)),
                            "profile": j.get("profile_name"),
                            "prompt": j["prompt"], "negative": j["negative"],
                            "loras": j.get("loras") or [],
                            "width": ow, "height": oh,
                            "steps": int(graph_cfg.get("steps", 0)),
                            "cfg": float(graph_cfg.get("cfg", 1.0)),
                            "prompt_id": str(pid or ""),
                        }
                        image_meta.write_sidecar(dst, meta)
                        try:
                            image_library.upsert_generated(dst, IMAGE_DB_PATH)
                        except Exception as e:
                            self.sig_log.emit("[索引] %s" % e)
                    except Exception as e:
                        self.sig_log.emit("[元数据] %s" % e)
                    try:
                        add_stat_record({"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                                         "date": time.strftime("%Y-%m-%d"),
                                         "seconds": round(time.time() - t0, 2),
                                         "project": j.get("char", "局部重绘"), "char": 1,
                                         "k": j.get("k", 1)})
                    except Exception:
                        pass
                    dur = time.time() - t0
                    self.sig_job_seconds.emit(dur)
                    self.sig_progress.emit(idx, len(self.jobs))
                    self.sig_log.emit("[%d/%d] 局部重绘 第%d/%d张  %.1fs  %s" % (
                        idx, len(self.jobs), j.get("k", 1), j.get("count", 1),
                        dur, ", ".join(final_names)))
                except Exception as e:
                    self.sig_log.emit("[局部重绘异常] %s" % e)
                    completed = False
                    break
        finally:
            for ws, _cid in self._ws_map.values():
                try:
                    if ws is not None:
                        ws.close()
                except Exception:
                    pass
            for cp in temp_paths:
                try:
                    if os.path.isfile(cp):
                        os.remove(cp)
                except Exception:
                    pass
        self.sig_done.emit(completed, new_files)


class ProjectRolesPanel(QWidget):
    """Right-hand panel: per-project character enable/count editing (embedded, shown on project click)."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.project_index = -1
        self.rows = []
        self._loading = False
        self.setObjectName("rolesPanel")
        self.setMinimumWidth(330)
        self.setStyleSheet(
            "QWidget#rolesPanel { background: #f2f3f5; border-left: 1px solid #d8d8d8; }"
            "QLabel#rtitle { font-size: 15px; font-weight: bold; color: #222; }"
            "QLabel#rproj { font-size: 14px; font-weight: bold; color: #1a5fb4; }"
            "QLabel#rhint { color: #666; }"
            "QFrame#roleRow { background: #ffffff; border: 1px solid #e0e0e0; border-radius: 5px; }"
            "QFrame#roleRow:hover { border-color: #9cc2f5; }"
            "QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #b0b0b0; border-radius: 4px; background: #ffffff; }"
            "QCheckBox::indicator:checked { background: #2ea44f; border: 1px solid #2ea44f; }"
            "QSpinBox { padding: 2px 4px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 8)
        lay.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("项目角色")
        title.setObjectName("rtitle")
        self.lbl_title = title
        head.addWidget(title)
        head.addStretch(1)
        self.btn_hide = QPushButton("收起")
        self.btn_hide.setObjectName("small")
        self.btn_hide.setToolTip("收起右侧角色栏")
        self.btn_hide.clicked.connect(win.hide_roles_panel)
        head.addWidget(self.btn_hide)
        lay.addLayout(head)
        self.lbl_project = QLabel("未选择项目")
        self.lbl_project.setObjectName("rproj")
        self.lbl_project.setWordWrap(True)
        lay.addWidget(self.lbl_project)
        hint = QLabel("勾选=跑，取消=不跑；张数直接改，立即保存并同步队列。")
        hint.setObjectName("rhint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        host = QWidget()
        host.setObjectName("roleHost")
        host.setStyleSheet("QWidget#roleHost { background: transparent; }")
        self.rows_layout = QVBoxLayout(host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(6)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(host)
        lay.addWidget(self.scroll, 1)

        foot = QHBoxLayout()
        self.btn_all = QPushButton("全跑")
        self.btn_all.setObjectName("small")
        self.btn_all.clicked.connect(lambda: self._set_all(True))
        foot.addWidget(self.btn_all)
        self.btn_none = QPushButton("全不跑")
        self.btn_none.setObjectName("small")
        self.btn_none.clicked.connect(lambda: self._set_all(False))
        foot.addWidget(self.btn_none)
        foot.addStretch(1)
        self.lbl_summary = QLabel("")
        self.lbl_summary.setStyleSheet("color: #444;")
        foot.addWidget(self.lbl_summary)
        lay.addLayout(foot)

    def set_project(self, index):
        self.project_index = int(index)
        self.refresh()

    def _clear_rows(self):
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.rows = []
        self.rows_layout.addStretch(1)

    def refresh(self):
        self._loading = True
        self._clear_rows()
        proj = None
        if 0 <= self.project_index < len(self.win.projects):
            proj = self.win.projects[self.project_index]
        if proj is None:
            self.lbl_project.setText("未选择项目")
            self.lbl_summary.setText("")
            self._loading = False
            return
        if _is_multi_project(proj):
            self._refresh_multi(proj)
            self._loading = False
            return
        chars = proj.get("characters", [])
        if hasattr(self, "lbl_title"):
            self.lbl_title.setText("项目角色")
        self.lbl_project.setText("[%02d] %s" % (self.project_index + 1, proj.get("name") or ""))
        for ci, ch in enumerate(chars):
            row = QFrame()
            row.setObjectName("roleRow")
            h = QHBoxLayout(row)
            h.setContentsMargins(8, 5, 8, 5)
            h.setSpacing(8)
            cb = QCheckBox()
            cb.setChecked(_char_enabled(ch))
            cb.setToolTip("勾选=这个角色参与生成；取消=不跑（保留提示词）")
            lab = QLabel(str(ch.get("name") or ("人物%d" % (ci + 1))))
            lab.setStyleSheet("" if _char_enabled(ch) else "color: #999;")
            prompt = str(ch.get("prompt") or "").strip()
            lab.setToolTip((prompt[:240] + ("..." if len(prompt) > 240 else "")) if prompt else "（提示词为空，不会生成）")
            sp = QSpinBox()
            sp.setRange(1, 999)
            sp.setValue(max(1, int(ch.get("count", 1) or 1)))
            sp.setFixedWidth(72)
            sp.setToolTip("这个角色跑几张")
            cb.toggled.connect(lambda v, i=ci: self._on_enabled(i, bool(v)))
            sp.valueChanged.connect(lambda v, i=ci: self._on_count(i, int(v)))
            h.addWidget(cb)
            h.addWidget(lab, 1)
            h.addWidget(QLabel("张"))
            h.addWidget(sp)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            self.rows.append({"frame": row, "cb": cb, "label": lab, "spin": sp})
        self._update_summary()
        self._loading = False

    def _refresh_multi(self, proj):
        """Double-person project: list its 人物 groups with 跑/不跑 + 张数, like single characters."""
        if hasattr(self, "lbl_title"):
            self.lbl_title.setText("项目人物（双人）")
        m = _multi_config(proj)
        groups = m.get("groups") or []
        self.lbl_project.setText("[%02d] %s  ·  %d 组人物" % (
            self.project_index + 1, proj.get("name") or "", len(groups)))
        for gi, g in enumerate(groups):
            row = QFrame()
            row.setObjectName("roleRow")
            h = QHBoxLayout(row)
            h.setContentsMargins(8, 5, 8, 5)
            h.setSpacing(8)
            on = bool(g.get("enabled", True))
            cb = QCheckBox()
            cb.setChecked(on)
            cb.setToolTip("勾选=这组人物参与生成；取消=不跑（保留提示词/场景）")
            lname = str((g.get("left") or {}).get("name") or "角色A")
            rname = str((g.get("right") or {}).get("name") or "角色B")
            lab = QLabel("人物%d：%s×%s" % (gi + 1, lname, rname))
            lab.setStyleSheet("" if on else "color: #999;")
            lp = str((g.get("left") or {}).get("prompt") or "").strip()
            rp = str((g.get("right") or {}).get("prompt") or "").strip()
            if not lp or not rp:
                tip = "（左右 prompt 未填全，即使勾选也不会生成）"
            else:
                tip = "场景：%s\n左：%s\n右：%s" % (str(g.get("scene") or ""), lp, rp)
            lab.setToolTip(tip[:420] + ("..." if len(tip) > 420 else ""))
            sp = QSpinBox()
            sp.setRange(1, 999)
            sp.setValue(max(1, int(g.get("count", 1) or 1)))
            sp.setFixedWidth(72)
            sp.setToolTip("这组人物跑几张")
            cb.toggled.connect(lambda v, i=gi: self._on_multi_enabled(i, bool(v)))
            sp.valueChanged.connect(lambda v, i=gi: self._on_multi_count(i, int(v)))
            h.addWidget(cb)
            h.addWidget(lab, 1)
            h.addWidget(QLabel("张"))
            h.addWidget(sp)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            self.rows.append({"frame": row, "cb": cb, "label": lab, "spin": sp, "gi": gi})
        self._update_summary()

    def _update_summary(self):
        proj = None
        if 0 <= self.project_index < len(self.win.projects):
            proj = self.win.projects[self.project_index]
        if proj is None:
            self.lbl_summary.setText("")
            return
        if _is_multi_project(proj):
            m = _multi_config(proj)
            groups = m.get("groups") or []
            enabled = sum(1 for g in groups if g.get("enabled", True))
            self.lbl_summary.setText("启用 %d/%d 组 · 共 %d 张" % (
                enabled, len(groups), _multi_job_count(proj)))
            return
        chars = proj.get("characters", [])
        enabled = sum(1 for c in chars if _char_enabled(c))
        jobs = sum(max(1, int(c.get("count", 1) or 1)) for c in chars
                   if _char_enabled(c) and (c.get("prompt") or "").strip())
        self.lbl_summary.setText("启用 %d/%d 人 · 共 %d 张" % (enabled, len(chars), jobs))

    def _on_enabled(self, ci, checked):
        if self._loading:
            return
        self.win.set_character_enabled(self.project_index, ci, checked, refresh_panel=False)
        if 0 <= ci < len(self.rows):
            self.rows[ci]["label"].setStyleSheet("" if checked else "color: #999;")
        self._update_summary()

    def _on_count(self, ci, value):
        if self._loading:
            return
        self.win.set_character_count(self.project_index, ci, value, refresh_panel=False)
        self._update_summary()

    def _on_multi_enabled(self, gi, checked):
        if self._loading:
            return
        self.win.set_multi_group_enabled(self.project_index, gi, checked, refresh_panel=False)
        if 0 <= gi < len(self.rows):
            self.rows[gi]["label"].setStyleSheet("" if checked else "color: #999;")
        self._update_summary()

    def _on_multi_count(self, gi, value):
        if self._loading:
            return
        self.win.set_multi_group_count(self.project_index, gi, value, refresh_panel=False)
        self._update_summary()

    def _set_all(self, on):
        if not (0 <= self.project_index < len(self.win.projects)):
            return
        proj = self.win.projects[self.project_index]
        if _is_multi_project(proj):
            m = _multi_config(proj)
            for g in m.get("groups") or []:
                g["enabled"] = bool(on)
            self.win.apply_multi_group_change(self.project_index, refresh_panel=False)
            self.refresh()
            return
        for ch in proj.get("characters", []):
            ch["enabled"] = bool(on)
        self.win.apply_character_change(self.project_index, refresh_panel=False)
        self.refresh()


class ProjectComboBox(QComboBox):
    """Project dropdown with right-click -> delete action (two-step confirm in MainWindow)."""

    projectDeleteRequested = Signal(int)

    def contextMenuEvent(self, event):
        idx = self.indexAt(event.pos())
        if idx < 0:
            idx = self.currentIndex()
        if idx < 0:
            return
        menu = QMenu(self)
        act = menu.addAction("删除项目「%s」…" % self.itemText(idx))
        chosen = menu.exec(event.globalPos())
        if chosen == act:
            self.projectDeleteRequested.emit(int(idx))


class QueueListWidget(QListWidget):
    """Queue list with mouse-driven reorder.

    Qt's native drag/drop is disabled on purpose: this list moves rows manually on mouse release,
    so a row can never be dropped outside and removed, and the drag works regardless of windows.
    """

    projectDeleteRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press_pos = None
        self._press_row = -1
        self._drag_row = -1
        self._dragging = False
        self.setContextMenuPolicy(Qt.DefaultContextMenu)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setDropIndicatorShown(False)
        self.setSelectionMode(QAbstractItemView.SingleSelection)

    def _row_at(self, pos):
        it = self.itemAt(pos)
        return self.row(it) if it is not None else -1

    def _drop_index(self, pos):
        idx = self.indexAt(pos)
        if idx.isValid():
            rect = self.visualItemRect(self.item(idx.row()))
            return idx.row() + (1 if pos.y() > rect.center().y() else 0)
        if self.count() == 0:
            return 0
        first = self.visualItemRect(self.item(0))
        return 0 if pos.y() < first.top() else self.count()

    def _move_row(self, src, dest):
        if src < 0 or src >= self.count():
            return False
        dest = max(0, min(int(dest), self.count() - 1))
        if dest == src:
            return False
        item = self.takeItem(src)
        if item is None:
            return False
        self.insertItem(dest, item)
        self.setCurrentRow(dest)
        self.viewport().update()
        return True

    def contextMenuEvent(self, event):
        it = self.itemAt(event.pos())
        if it is None:
            return
        name = str(it.data(Qt.UserRole) or "")
        if not name:
            return
        menu = QMenu(self)
        act = menu.addAction("删除项目「%s」…" % name)
        chosen = menu.exec(event.globalPos())
        if chosen == act:
            self.projectDeleteRequested.emit(name)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            self._press_pos = pos
            self._press_row = self._row_at(pos)
            self._drag_row = self._press_row
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (event.buttons() & Qt.LeftButton) and self._press_pos is not None and self._press_row >= 0:
            pos = event.position().toPoint()
            if not self._dragging and (pos - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                self._dragging = True
                self.setCursor(Qt.ClosedHandCursor)
            if self._dragging:
                raw = self._drop_index(pos)
                hi = min(max(raw, 0), self.count() - 1)
                if hi >= 0 and hi != self.currentRow():
                    self.setCurrentRow(hi)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            raw = self._drop_index(pos)
            src = self._drag_row
            dest = raw - (1 if raw > src else 0)
            self._dragging = False
            self._drag_row = -1
            self._press_pos = None
            self._press_row = -1
            self.unsetCursor()
            self._move_row(src, dest)
            event.accept()
            return
        self._press_pos = None
        self._press_row = -1
        self._drag_row = -1
        self._dragging = False
        super().mouseReleaseEvent(event)


class ProjectQueuePanel(QWidget):
    """Right-side project queue panel embedded in the main window."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setObjectName("queuePanel")
        self.setMinimumWidth(360)
        self.setStyleSheet(
            "QWidget#queuePanel { background: #f2f3f5; border-left: 1px solid #d8d8d8; }"
            "QLabel#hint { color: #555; } QLabel#qtitle { font-size: 15px; font-weight: bold; color: #222; }"
            "QLabel#qprog { color: #444; font-size: 12px; }"
            "QProgressBar { border: 1px solid #c8c8c8; border-radius: 5px; background: #ffffff; text-align: center; height: 16px; font-size: 11px; color: #333; }"
            "QProgressBar::chunk { background: #2f7bd6; border-radius: 4px; }"
            "QFrame#queueBox { border: 1px solid #d8d8d8; border-radius: 6px; background: #fafafa; }"
            "QListWidget { background: #ffffff; border: 1px solid #d8d8d8; border-radius: 4px; outline: 0; }"
            "QListWidget::item { padding: 5px 4px; border-radius: 4px; }"
            "QListWidget::item:selected { background: #e8f1ff; color: #111; }"
            "QListWidget::item:hover { background: #f2f7ff; }"
            "QListWidget::indicator { width: 18px; height: 18px; border: 1px solid #b0b0b0; border-radius: 4px; background: #ffffff; }"
            "QListWidget::indicator:hover { border-color: #2ea44f; }"
            "QListWidget::indicator:checked { background: #2ea44f; border: 1px solid #2ea44f; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 8)
        lay.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("项目队列")
        title.setObjectName("qtitle")
        head.addWidget(title)
        self.lbl_queue_status = QLabel("未选择项目")
        self.lbl_queue_status.setStyleSheet("color: #666;")
        head.addWidget(self.lbl_queue_status, 1)
        lay.addLayout(head)
        hint = QLabel("勾选=项目参与队列；按住条目上下拖动排序；点项目行可在右侧改“张数/跑不跑”（单人=角色，双人=人物组）。模型/预设分辨率/宽高/步数/CFG 按项目保存，切项目和队列都自动用该项目自己的设置。“结束后进行”=当前生成结束后自动开队列。日志在主窗口。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        box = QFrame()
        box.setObjectName("queueBox")
        qlay = QVBoxLayout(box)
        qlay.setContentsMargins(8, 6, 8, 6)
        qlay.setSpacing(5)
        qhead = QHBoxLayout()
        self.btn_queue_all = QPushButton("全选")
        self.btn_queue_all.setObjectName("small")
        self.btn_queue_all.clicked.connect(win.queue_select_all)
        qhead.addWidget(self.btn_queue_all)
        self.btn_queue_clear = QPushButton("清空")
        self.btn_queue_clear.setObjectName("small")
        self.btn_queue_clear.clicked.connect(win.queue_select_none)
        qhead.addWidget(self.btn_queue_clear)
        qhead.addStretch(1)
        self.btn_queue_after = QPushButton("结束后进行")
        self.btn_queue_after.setToolTip(
            "当前生成结束后，自动开始跑已勾选的项目队列。\n"
            "正在生成时点击 = 安排（再点一次取消）；当前没在生成时点击 = 立即开始队列；\n"
            "按队列当前的勾选和顺序执行。")
        self.btn_queue_after.clicked.connect(win.start_queue_after_current)
        qhead.addWidget(self.btn_queue_after)
        self.btn_queue_start = QPushButton("开始队列")
        self.btn_queue_start.setObjectName("primary")
        self.btn_queue_start.clicked.connect(win.start_queue)
        qhead.addWidget(self.btn_queue_start)
        self.btn_queue_stop = QPushButton("停止队列")
        self.btn_queue_stop.setEnabled(False)
        self.btn_queue_stop.clicked.connect(win.stop_queue)
        qhead.addWidget(self.btn_queue_stop)
        qlay.addLayout(qhead)

        self.queue_list = QueueListWidget()
        self.queue_list.setMinimumHeight(140)
        self.queue_list.setTextElideMode(Qt.ElideRight)
        self.queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.queue_list.setToolTip("勾选要连续跑的项目；按住条目上下拖动可调整顺序")
        self.queue_list.itemChanged.connect(win._on_queue_item_changed)
        qlay.addWidget(self.queue_list, 1)
        self.lbl_queue_progress = QLabel("全队列：未选择")
        self.lbl_queue_progress.setObjectName("qprog")
        self.lbl_queue_progress.setToolTip("全队列进度：所有勾选项目的总张数；运行中按项目累计")
        qlay.addWidget(self.lbl_queue_progress)
        self.queue_progress = QProgressBar()
        self.queue_progress.setRange(0, 1)
        self.queue_progress.setValue(0)
        self.queue_progress.setFormat("%p%")
        self.queue_progress.setMinimumHeight(18)
        self.queue_progress.setToolTip("全队列进度：所有勾选项目的总张数；运行中按项目累计")
        qlay.addWidget(self.queue_progress)
        lay.addWidget(box, 1)
        tip = QLabel("中间分隔条可左右拖动，调整队列宽度；队列顺序只在本次打开有效。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        lay.addWidget(tip)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("批量生图")
        self.resize(1520, 820)
        self.cfg = load_base_config()
        self.projects = self.cfg["projects"]
        self.pidx = int(self.cfg["project"])
        self.chars = self.projects[self.pidx]["characters"]
        self.cards = []
        self.worker = None
        self.post_win = None
        self.stop_event = threading.Event()
        self._loading = False
        # Guard project presets while the window is being built: some child widgets
        # save early; those saves must not overwrite the project's own saved preset
        # with the global config values.
        self._project_settings_loading = True
        self.queue_running = False
        self._queue_after_current = False
        self._queue_indices = []
        self._queue_pos = 0
        self._queue_loading = False
        self._queue_abort = False
        self._queue_base_done = 0
        self._queue_current_total = 0
        self._queue_current_done = 0
        self._queue_last_done = 0
        self._queue_last_total = 0
        self._multi_loading = False
        self._run_started_at = None
        self._run_finished_at = None
        self._run_total_jobs = 0
        self._run_done_jobs = 0
        self._run_job_times = []
        self._eta_timer = QTimer(self)
        self._eta_timer.setInterval(1000)
        self._eta_timer.timeout.connect(self._update_eta_label)

        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.main_tabs = QTabWidget()
        self.main_tabs.setDocumentMode(True)
        self.main_tabs.currentChanged.connect(self._on_main_tab_changed)
        outer.addWidget(self.main_tabs)

        self.gen_page = QWidget()
        gen_lay = QHBoxLayout(self.gen_page)
        gen_lay.setContentsMargins(0, 0, 0, 0)
        gen_lay.setSpacing(0)
        self.gen_split = QSplitter(Qt.Horizontal)
        self.gen_split.setHandleWidth(6)
        self.gen_split.setStyleSheet(
            "QSplitter::handle { background: #d0d0d0; } QSplitter::handle:hover { background: #8ab4f8; }")
        gen_lay.addWidget(self.gen_split)
        left = QWidget()
        root = QVBoxLayout(left)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        self.gen_split.addWidget(left)
        self.queue_panel = ProjectQueuePanel(self)
        self.gen_split.addWidget(self.queue_panel)
        self.roles_panel = ProjectRolesPanel(self)
        self.gen_split.addWidget(self.roles_panel)
        self.roles_panel.hide()
        self.gen_split.setStretchFactor(0, 1)
        self.gen_split.setStretchFactor(1, 0)
        self.gen_split.setStretchFactor(2, 0)
        self.gen_split.setCollapsible(0, False)
        self.gen_split.setCollapsible(1, False)
        self.gen_split.setCollapsible(2, True)
        self.gen_split.setSizes([1000, 430, 0])
        self.main_tabs.addTab(self.gen_page, "生成 / 队列")

        self.lookup_page = QWidget()
        self.lookup_page.setLayout(QVBoxLayout())
        self.lookup_page.layout().setContentsMargins(0, 0, 0, 0)
        self.post_page = QWidget()
        self.post_page.setLayout(QVBoxLayout())
        self.post_page.layout().setContentsMargins(0, 0, 0, 0)
        self.lookup_win = None
        self.main_tabs.addTab(self.lookup_page, "查图 / 图库")
        self.main_tabs.addTab(self.post_page, "超分 / 分类")

        # ---------------- 顶部：人物 & 参数 ----------------
        top = QHBoxLayout()
        top.addWidget(QLabel("项目："))
        self.combo = ProjectComboBox()
        self.combo.setMinimumWidth(160)
        self.combo.setToolTip("切换项目；右键项目可删除（两步确认）")
        self.combo.currentIndexChanged.connect(self.on_char_changed)
        self.combo.projectDeleteRequested.connect(self.delete_project_by_index)
        top.addWidget(self.combo)
        self.btn_add_project = QPushButton("＋项目")
        self.btn_add_project.clicked.connect(self.add_char)
        top.addWidget(self.btn_add_project)
        self.btn_add_multi = QPushButton("＋双人")
        self.btn_add_multi.setToolTip("新建双人项目：左右角色各自写 prompt、共享场景/负面/LoRA；可加入项目队列")
        self.btn_add_multi.clicked.connect(self.add_multi_project)
        top.addWidget(self.btn_add_multi)
        self.btn_add_dual = QPushButton("＋双采样")
        self.btn_add_dual.setToolTip("新建双采样项目：①首采 → ②二采；两阶段可各自选模型、prompt、LoRA、分辨率、denoise（默认 WAI→Krea2）")
        self.btn_add_dual.clicked.connect(self.add_dual_project)
        top.addWidget(self.btn_add_dual)
        self.btn_add_img2img = QPushButton("图生图")
        self.btn_add_img2img.setIcon(make_img2img_icon(20))
        self.btn_add_img2img.setIconSize(QSize(20, 20))
        self.btn_add_img2img.setToolTip(
            "Krea 2 图生图 / 二采（img2img）：选一张已有图片精修，沿用当前项目提示词与 Krea 2 LoRA；"
            "不新建项目、不进项目队列，结果直接进 出图 目录。")
        self.btn_add_img2img.clicked.connect(self.open_img2img_dialog)
        top.addWidget(self.btn_add_img2img)
        self.btn_add_local = QPushButton("局部重绘")
        self.btn_add_local.setIcon(make_local_redraw_icon(20))
        self.btn_add_local.setIconSize(QSize(20, 20))
        self.btn_add_local.setToolTip(
            "局部重绘（框选）：选一张图，在图上拖框，只重绘框内；框外像素保持原样。"
            "框内会裁出放大重绘再羽化贴回，结果另存到 出图 目录。")
        self.btn_add_local.clicked.connect(self.open_local_redraw_dialog)
        top.addWidget(self.btn_add_local)
        self.btn_del_project = QPushButton("－项目")
        self.btn_del_project.clicked.connect(self.remove_char)
        top.addWidget(self.btn_del_project)
        btn_rename_project = QPushButton("改名")
        btn_rename_project.setToolTip("修改当前项目的名称（会作为新图的文件名前缀）")
        btn_rename_project.clicked.connect(self.rename_project)
        top.addWidget(btn_rename_project)
        top.addSpacing(16)

        top.addWidget(QLabel("宽"))
        self.sp_w = QSpinBox(); self.sp_w.setRange(64, 8192); self.sp_w.setSingleStep(64)
        self.sp_w.setValue(int(self.cfg["width"])); self.sp_w.setFixedWidth(78)
        top.addWidget(self.sp_w)
        top.addWidget(QLabel("高"))
        self.sp_h = QSpinBox(); self.sp_h.setRange(64, 8192); self.sp_h.setSingleStep(64)
        self.sp_h.setValue(int(self.cfg["height"])); self.sp_h.setFixedWidth(78)
        top.addWidget(self.sp_h)
        top.addWidget(QLabel("步数"))
        self.sp_steps = QSpinBox(); self.sp_steps.setRange(1, 150)
        self.sp_steps.setValue(int(self.cfg["steps"])); self.sp_steps.setFixedWidth(64)
        top.addWidget(self.sp_steps)
        top.addWidget(QLabel("CFG"))
        self.sp_cfg = QDoubleSpinBox(); self.sp_cfg.setRange(0.5, 20.0); self.sp_cfg.setSingleStep(0.5)
        self.sp_cfg.setValue(float(self.cfg["cfg"])); self.sp_cfg.setFixedWidth(70)
        top.addWidget(self.sp_cfg)
        self.sp_w.setToolTip("当前项目的自定义宽（预设分辨率为“无”时生效；按项目保存）")
        self.sp_h.setToolTip("当前项目的自定义高（预设分辨率为“无”时生效；按项目保存）")
        self.sp_steps.setToolTip("当前项目的步数（按项目保存；切项目自动切换）")
        self.sp_cfg.setToolTip("当前项目的 CFG（按项目保存；切项目自动切换）")
        for _spin in (self.sp_w, self.sp_h, self.sp_steps, self.sp_cfg):
            _spin.valueChanged.connect(self.on_project_run_setting_changed)
        top.addStretch(1)
        self.btn_post = QPushButton("超分")
        self.btn_post.setCheckable(True)
        self.btn_post.setToolTip("打开/关闭 图片超分 / AI 分类窗口")
        self.btn_post.setStyleSheet(
            "QPushButton:checked { background:#2ea44f; color:white; border-color:#2ea44f; font-weight:bold; }")
        self.btn_post.toggled.connect(self.toggle_post)
        top.addWidget(self.btn_post)
        root.addLayout(top)

        top2 = QHBoxLayout()
        self.chk_resume = ClickableCheckBox("断点续跑（跳过已完成的）")
        self.chk_resume.setChecked(bool(self.cfg.get("resume", True)))
        self.chk_resume.setCursor(Qt.PointingHandCursor)
        self.chk_resume.setToolTip("开启：跳过已完成的图；关闭：每次全部重跑。切换后立即保存，下一次开始生成生效。")
        self.chk_resume.setStyleSheet(
            "QCheckBox { padding: 2px 4px; } QCheckBox:checked { color: #1a7f37; font-weight: bold; }")
        self.chk_resume.toggled.connect(self.on_resume_toggled)
        top2.addWidget(self.chk_resume)
        top2.addSpacing(16)
        top2.addWidget(QLabel("模型/环境："))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(280)
        for p in self.cfg["profiles"]:
            self.model_combo.addItem(p["name"])
        self.model_combo.setCurrentIndex(int(self.cfg["profile"]))
        self.model_combo.setToolTip("当前项目的模型/环境（按项目保存；切项目自动切换；队列按各项目自己的环境跑）")
        self.model_combo.currentIndexChanged.connect(self.on_model_changed)
        top2.addWidget(self.model_combo)
        top2.addSpacing(16)
        top2.addWidget(QLabel("预设分辨率："))
        self.combo_preset_res = QComboBox()
        self.combo_preset_res.setMinimumWidth(150)
        self.combo_preset_res.addItems(RESOLUTION_PRESETS)
        preset0 = str(self.cfg.get("preset_resolution") or "无").strip()
        pidx = self.combo_preset_res.findText(preset0)
        self.combo_preset_res.setCurrentIndex(pidx if pidx >= 0 else 0)
        self.combo_preset_res.setToolTip(
            "选中预设分辨率后，实际生成优先使用它；选“无”则使用上方的宽/高。\n"
            "按项目保存，不全局共用；上方宽高仅作为“无”时的备用值。")
        self.combo_preset_res.currentTextChanged.connect(self.on_preset_resolution_changed)
        top2.addWidget(self.combo_preset_res)
        top2.addStretch(1)
        self.btn_lookup = ImageDropButton("查图 / 图库")
        self.btn_lookup.setToolTip("点击打开图库搜索；也可以把图片直接拖到这个按钮上反查参数")
        self.btn_lookup.clicked.connect(lambda: self.open_library())
        self.btn_lookup.fileDropped.connect(self.open_library)
        top2.addWidget(self.btn_lookup)
        root.addLayout(top2)

        top3 = QHBoxLayout()
        top3.addWidget(QLabel("出图目录："))
        self.edit_out = QLineEdit()
        self.edit_out.setReadOnly(True)
        top3.addWidget(self.edit_out, 1)
        self.btn_open_out = QPushButton("打开文件夹")
        self.btn_open_out.setToolTip("在资源管理器中打开当前出图目录（不存在会自动创建）")
        self.btn_open_out.clicked.connect(self.open_output_folder)
        top3.addWidget(self.btn_open_out)
        btn_out = QPushButton("选择...")
        btn_out.clicked.connect(self.browse_output)
        top3.addWidget(btn_out)
        btn_out_reset = QPushButton("恢复默认")
        btn_out_reset.clicked.connect(self.reset_output)
        top3.addWidget(btn_out_reset)
        root.addLayout(top3)

        lora_row = QHBoxLayout()
        lora_row.addWidget(QLabel("LoRA："))
        self.lbl_loras = QLabel("无（未启用）")
        self.lbl_loras.setWordWrap(True)
        lora_row.addWidget(self.lbl_loras, 1)
        self.chk_low_vram = ClickableCheckBox("显存卸载")
        self.chk_low_vram.setChecked(bool(self.cfg.get("low_vram_launch", False)))
        self.chk_low_vram.setCursor(Qt.PointingHandCursor)
        self.chk_low_vram.setToolTip(
            "勾选：下次自动启动 ComfyUI 时使用低显存参数\n"
            "--lowvram --disable-smart-memory --reserve-vram 2 --cpu-vae --cache-none\n"
            "不勾选：正常启动。当前已经运行的 ComfyUI 需要重启后生效。\n"
            "本机 ComfyUI 不支持 --auto-offload / --model-cache-size，已用受支持的等效参数。")
        self.chk_low_vram.setStyleSheet(
            "QCheckBox { padding: 2px 4px; } QCheckBox:checked { color: #1a7f37; font-weight: bold; }")
        self.chk_low_vram.toggled.connect(self.on_low_vram_toggled)
        lora_row.addWidget(self.chk_low_vram)
        self.btn_free_vram = QPushButton("释放显存")
        self.btn_free_vram.setToolTip("向已配置的 ComfyUI 发送 /free，卸载模型并清空显存；生成/队列运行中请先停止")
        self.btn_free_vram.clicked.connect(self.free_vram)
        lora_row.addWidget(self.btn_free_vram)
        btn_lora = QPushButton("选择...")
        btn_lora.clicked.connect(self.choose_loras)
        lora_row.addWidget(btn_lora)
        btn_lora_clear = QPushButton("清空")
        btn_lora_clear.clicked.connect(self.clear_loras)
        lora_row.addWidget(btn_lora_clear)
        root.addLayout(lora_row)

        stats_row = QHBoxLayout()
        self.lbl_stats = QLabel("统计加载中...")
        self.lbl_stats.setObjectName("stats")
        stats_row.addWidget(self.lbl_stats)
        stats_row.addStretch(1)
        root.addLayout(stats_row)

        # ---------------- 中间：提示词列表 ----------------
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.cards_host = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_host)
        self.cards_layout.setContentsMargins(2, 2, 2, 2)
        self.cards_layout.setSpacing(10)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.cards_host)
        self.multi_scroll = self._build_multi_editor()
        self.dual_page = self._build_dual_page()
        self.editor_stack = QStackedWidget()
        self.editor_stack.addWidget(self.scroll)
        self.editor_stack.addWidget(self.multi_scroll)
        self.editor_stack.addWidget(self.dual_page)
        root.addWidget(self.editor_stack, 1)

        add_row = QHBoxLayout()
        self.btn_add_prompt = QPushButton("＋ 添加人物")
        self.btn_add_prompt.clicked.connect(self.add_prompt)
        add_row.addWidget(self.btn_add_prompt)
        self.btn_clear = QPushButton("一键清空")
        self.btn_clear.clicked.connect(self.clear_current)
        add_row.addWidget(self.btn_clear)
        add_row.addStretch(1)
        root.addLayout(add_row)

        # ---------------- 底部：运行控制 ----------------
        run_row = QHBoxLayout()
        self.btn_start = QPushButton("开始生成")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.start_run)
        run_row.addWidget(self.btn_start)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setToolTip("中断当前任务并清空 ComfyUI 队列；保留断点进度，下次可接着跑")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_run)
        run_row.addWidget(self.btn_stop)
        self.btn_force_stop = QPushButton("彻底停止")
        self.btn_force_stop.setToolTip("立即中断当前任务、清空队列，并清除当前项目断点；下次按当前提示词/LoRA 从头跑")
        self.btn_force_stop.setEnabled(False)
        self.btn_force_stop.clicked.connect(self.force_stop_run)
        run_row.addWidget(self.btn_force_stop)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setFormat("%p% · 本图还要多久：—")
        self.progress.setToolTip("进度条内会按当前图片的每步耗时估算本图剩余时间；上方还显示整批剩余时间")
        run_row.addWidget(self.progress, 1)
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setMinimumWidth(110)
        run_row.addWidget(self.lbl_status)
        self.lbl_eta = QLabel("")
        self.lbl_eta.setMinimumWidth(250)
        self.lbl_eta.setStyleSheet("color: #555;")
        self.lbl_eta.setToolTip("本次生成：已进行时间 / 按本次已完成图片的平均耗时估算的剩余时间（不使用历史总平均）")
        run_row.addWidget(self.lbl_eta)
        root.addLayout(run_row)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setFixedHeight(150)
        self.log_edit.setPlaceholderText("运行日志...")
        root.addWidget(self.log_edit)

        self.apply_style()

        # 初始化人物下拉
        self.refresh_combo()
        self.load_char(0)
        self._ensure_project_lora_state()
        self.update_output_display()
        self.update_lora_label()
        self.update_stats_label()
        self.queue_list = self.queue_panel.queue_list
        self.lbl_queue_status = self.queue_panel.lbl_queue_status
        self.queue_progress = self.queue_panel.queue_progress
        self.lbl_queue_progress = self.queue_panel.lbl_queue_progress
        self.btn_queue_all = self.queue_panel.btn_queue_all
        self.btn_queue_clear = self.queue_panel.btn_queue_clear
        self.btn_queue_start = self.queue_panel.btn_queue_start
        self.btn_queue_stop = self.queue_panel.btn_queue_stop
        self.btn_queue_after = self.queue_panel.btn_queue_after
        self._update_queue_after_button()
        self.queue_list.itemClicked.connect(self._on_queue_item_clicked)
        self.queue_list.projectDeleteRequested.connect(self._on_queue_delete_project)
        self.refresh_queue_list()
        try:
            self._apply_project_run_settings(self.pidx)
        except Exception:
            pass
        self._project_settings_loading = False

    # ---------------- LoRA 选择 ----------------
    def _current_project_name(self):
        try:
            return str(self.projects[self.pidx]["name"])
        except Exception:
            return ""

    def _project_name_is_multi(self, name):
        try:
            for p in self.projects:
                if str(p.get("name") or "") == str(name or ""):
                    return _is_multi_project(p)
        except Exception:
            pass
        return False

    def _project_name_is_dual(self, name):
        try:
            for p in self.projects:
                if str(p.get("name") or "") == str(name or ""):
                    return _is_dual_project(p)
        except Exception:
            pass
        return False

    def _store_project_lora(self, profile_idx, project_name=None):
        try:
            prof = self.cfg["profiles"][int(profile_idx)]
            name = project_name if project_name is not None else self._current_project_name()
            if not name:
                return
            loras = filter_lora_entries(prof.get("loras") or [], prof)
            if not self._project_name_is_multi(name):
                defaults = ensure_single_default_loras(prof)
                loras = split_single_defaults(loras, defaults)
            prof.setdefault("project_loras", {})[name] = loras
        except Exception:
            pass

    def _store_current_project_lora(self):
        try:
            self._store_project_lora(int(self.model_combo.currentIndex()), self._current_project_name())
        except Exception:
            pass

    def _seed_default_project_loras(self, project_name, profile_idx=None):
        try:
            idx = int(profile_idx if profile_idx is not None else self.model_combo.currentIndex())
            prof = self.cfg["profiles"][idx]
            prof.setdefault("project_loras", {})[project_name] = default_project_loras(prof)
        except Exception:
            pass

    def _load_project_lora(self, profile_idx, project_name=None):
        try:
            prof = self.cfg["profiles"][int(profile_idx)]
            name = project_name if project_name is not None else self._current_project_name()
            store = prof.setdefault("project_loras", {})
            if self._project_name_is_multi(name):
                prof["loras"] = copy.deepcopy(filter_lora_entries(store.get(name, []), prof))
            else:
                defaults = ensure_single_default_loras(prof)
                normal = split_single_defaults(filter_lora_entries(store.get(name, []), prof), defaults)
                store[name] = normal
                prof["loras"] = merge_single_loras(defaults, normal)
        except Exception:
            pass

    def _ensure_project_lora_state(self):
        try:
            idx = int(self.model_combo.currentIndex())
            prof = self.cfg["profiles"][idx]
            name = self._current_project_name()
            if not name:
                return
            store = prof.setdefault("project_loras", {})
            if self._project_name_is_multi(name):
                if name in store:
                    prof["loras"] = copy.deepcopy(filter_lora_entries(store[name], prof))
                else:
                    store[name] = filter_lora_entries(prof.get("loras") or [], prof)
                    prof["loras"] = copy.deepcopy(store[name])
            else:
                defaults = ensure_single_default_loras(prof)
                normal = split_single_defaults(filter_lora_entries(store.get(name, []), prof), defaults)
                store[name] = normal
                prof["loras"] = merge_single_loras(defaults, normal)
        except Exception:
            pass

    def choose_loras(self):
        idx = self.model_combo.currentIndex()
        prof = self.cfg["profiles"][idx]
        model_label = engine_display_name(profile_engine(prof))
        lora_dir = profile_lora_dir(prof)
        names = available_loras(prof)
        is_multi = bool(0 <= self.pidx < len(self.projects) and _is_multi_project(self.projects[self.pidx]))
        if is_multi:
            selected = filter_lora_entries(prof.get("loras") or [], prof)
            if not names and not selected:
                QMessageBox.information(
                    self, "没有 LoRA",
                    "当前环境没有找到 LoRA 文件。\n\n把 .safetensors 放到：\n%s\n\n放好后重新点「选择...」。" % (lora_dir or "（未找到 LoRA 目录）"))
                return
            dlg = LoraDialog(self, names, selected, lora_dir, notes=load_lora_notes(),
                             model_label=model_label,
                             default_weights=self.cfg.get("lora_default_weights") or {},
                             blocked_names=set(scan_loras(prof)) - set(names))
            if dlg.exec() == QDialog.Accepted:
                prof["loras"] = dlg.result_loras()
                merged = load_lora_notes()
                merged.update(dlg.result_notes())
                save_lora_notes({k: v for k, v in merged.items() if v})
                self.update_lora_label()
                self.save_config()
                self.refresh_queue_list()
            return

        name = self._current_project_name()
        defaults = ensure_single_default_loras(prof)
        store = prof.setdefault("project_loras", {})
        normal = split_single_defaults(filter_lora_entries(store.get(name, []), prof), defaults)
        if not names and not normal and not defaults:
            QMessageBox.information(
                self, "没有 LoRA",
                "当前环境没有找到 LoRA 文件。\n\n把 .safetensors 放到：\n%s\n\n放好后重新点「选择...」。" % (lora_dir or "（未找到 LoRA 目录）"))
            return
        dlg = LoraDialog(self, names, normal, lora_dir, notes=load_lora_notes(),
                         allow_defaults=True, defaults=defaults, model_label=model_label,
                         default_weights=self.cfg.get("lora_default_weights") or {},
                         blocked_names=set(scan_loras(prof)) - set(names))
        if dlg.exec() == QDialog.Accepted:
            active = dlg.result_active_loras()
            defaults_new = dlg.result_default_loras()
            normal_new = dlg.result_normal_loras()
            prof["single_default_loras"] = defaults_new
            store[name] = normal_new
            for entry in active:
                entry.pop("default", None)
            prof["loras"] = active
            merged = load_lora_notes()
            merged.update(dlg.result_notes())
            save_lora_notes({k: v for k, v in merged.items() if v})
            self.update_lora_label()
            self.save_config()
            self.refresh_queue_list()

    def free_vram(self):
        """向所有已配置的 ComfyUI 发送 /free，卸载模型并清空显存。"""
        if (self.worker and self.worker.isRunning()) or getattr(self, "queue_running", False):
            QMessageBox.information(self, "释放显存", "正在生成或队列运行中，请先停止再释放显存。")
            return
        servers = []
        for prof in self.cfg.get("profiles") or []:
            server = str(prof.get("server") or "").strip().rstrip("/")
            if server and server not in servers:
                servers.append(server)
        if not servers:
            QMessageBox.warning(self, "释放显存", "当前没有配置 ComfyUI 服务器。")
            return
        done = []
        failed = []
        for server in servers:
            try:
                auto_gen.post_no_content(
                    server + "/free",
                    {"unload_models": True, "free_memory": True},
                    timeout=10,
                )
                done.append(server)
            except Exception as e:
                failed.append("%s（%s）" % (server, e))
        if done:
            self.append_log("已请求释放显存：%s" % "、".join(done))
            self.lbl_status.setText("显存已释放")
        if not done:
            self.append_log("[提示] 没有连上任何 ComfyUI：%s" % "；".join(failed))
            QMessageBox.warning(self, "释放显存", "没有连上任何 ComfyUI：\n\n%s" % "\n".join(failed))

    def update_lora_label(self):
        try:
            idx = self.model_combo.currentIndex()
            prof = self.cfg["profiles"][idx]
            loras = filter_lora_entries(prof.get("loras") or [], prof)
            if loras:
                self.lbl_loras.setText("、".join(
                    "%s ×%.2f" % (l.get("name", "?"), float(l.get("strength", 0.8) or 0)) for l in loras))
                self.lbl_loras.setStyleSheet("color: #1a7f37; font-weight: bold;")
            else:
                self.lbl_loras.setText("")
                self.lbl_loras.setStyleSheet("")
            tips = ["当前模型引擎：" + engine_display_name(profile_engine(prof)),
                    "LoRA 目录：" + (profile_lora_dir(prof) or "（未找到）")]
            shared_notes = load_lora_notes()
            for l in loras:
                tip_line = "%s ×%.2f" % (l.get("name", "?"), float(l.get("strength", 0.8) or 0))
                note = shared_notes.get(l.get("name", "")) or l.get("note")
                if note:
                    tip_line += "    备注：" + str(note)
                tips.append(tip_line)
            self.lbl_loras.setToolTip("\n".join(tips))
        except Exception:
            pass

    def clear_loras(self):
        idx = self.model_combo.currentIndex()
        self.cfg["profiles"][idx]["loras"] = []
        self.update_lora_label()
        self.save_config()
        self.refresh_queue_list()

    def update_stats_label(self):
        try:
            total, cnt, eff, avg = stats_summary()
            if eff > 0:
                self.lbl_stats.setText("累计已出 %d 张 ｜ 今日 %d 张 ｜ 效率约 %.0f 张/小时（平均 %.1f 秒/张）" % (total, cnt, eff, avg))
            else:
                self.lbl_stats.setText("累计已出 %d 张 ｜ 今日 %d 张 ｜ 效率 —" % (total, cnt))
        except Exception:
            pass

    # ---------------- 页面切换：查图 / 超分 ----------------
    def _on_main_tab_changed(self, idx):
        try:
            cur = self.main_tabs.widget(idx)
            if cur is self.post_page:
                self._ensure_post_page()
            elif cur is self.lookup_page:
                win = self._ensure_lookup_page()
                win.refresh_filters()
            self.btn_post.blockSignals(True)
            self.btn_post.setChecked(cur is self.post_page)
            self.btn_post.blockSignals(False)
        except Exception:
            pass

    def _ensure_post_page(self):
        if self.post_win is None:
            self.post_win = PostProcessWindow(self, APP_DIR, embedded=True)
            self.post_page.layout().addWidget(self.post_win)
            cur = self.edit_out.text().strip()
            if cur and os.path.isdir(cur):
                self.post_win.load_folder(cur)
        try:
            # If the embedded page was ever hidden (old Esc bug), restore it on tab switch.
            self.post_win.show()
            self.post_win.raise_()
        except Exception:
            pass
        return self.post_win

    def _ensure_lookup_page(self):
        if self.lookup_win is None:
            self.lookup_win = ImageLookupDialog(
                self, IMAGE_DB_PATH, embedded=True, on_close=self._close_lookup_tab)
            self.lookup_page.layout().addWidget(self.lookup_win)
        try:
            self.lookup_win.show()
            self.lookup_win.raise_()
        except Exception:
            pass
        return self.lookup_win

    def _close_lookup_tab(self):
        try:
            self.main_tabs.setCurrentWidget(self.gen_page)
        except Exception:
            pass

    # ---------------- 后处理 ----------------
    def toggle_post(self, checked):
        if checked:
            self._ensure_post_page()
            self.main_tabs.setCurrentWidget(self.post_page)
        else:
            if self.main_tabs.currentWidget() is self.post_page:
                self.main_tabs.setCurrentWidget(self.gen_page)

    def shutdown_post(self):
        post = getattr(self, "post_win", None)
        if post is not None:
            try:
                post.shutdown()
                if not getattr(post, "embedded", False):
                    post.close()
            except Exception:
                pass

    # ---------------- 样式 ----------------
    def apply_style(self):
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #f5f5f5; }
            QLabel { font-size: 14px; color: #222; }
            QLabel#title { font-weight: bold; }
            QCheckBox { font-size: 14px; color: #222; }
            QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #b0b0b0; border-radius: 4px; background: #ffffff; }
            QCheckBox::indicator:hover { border-color: #2ea44f; }
            QCheckBox::indicator:checked { background: #2ea44f; border: 1px solid #2ea44f; }
            QFrame#card { background: #ffffff; border: 1px solid #d9d9d9; border-radius: 8px; }
            QPlainTextEdit {
                background: #ffffff; border: 1px solid #cfcfcf; border-radius: 4px;
                padding: 4px; font-size: 13px;
            }
            QPushButton {
                padding: 6px 14px; border: 1px solid #c0c0c0; border-radius: 4px;
                background: #ffffff; font-size: 14px;
            }
            QPushButton:hover { background: #eef5ff; border-color: #4a90d9; }
            QPushButton:disabled { color: #999; background: #eeeeee; }
            QPushButton#primary { background: #2f7bd6; color: white; border-color: #2f7bd6; font-weight: bold; }
            QPushButton#primary:hover { background: #2568b8; }
            QPushButton#primary:disabled { background: #9dbfe8; border-color: #9dbfe8; color: #f2f2f2; }
            QPushButton#small { padding: 3px 10px; font-size: 12px; }
            QScrollArea { background: #f5f5f5; }
        """)

    # ---------------- 模型/环境 & 出图目录 ----------------
    def on_resume_toggled(self, checked):
        self.cfg["resume"] = bool(checked)
        self.save_config()
        suffix = "（下一次开始生成生效）" if (self.worker and self.worker.isRunning()) else ""
        self.append_log("断点续跑：%s%s" % ("开启" if checked else "关闭", suffix))

    def on_low_vram_toggled(self, checked):
        self.cfg["low_vram_launch"] = bool(checked)
        self.save_config()
        self.append_log("显存卸载：%s（重启 ComfyUI 后生效）" % ("开启" if checked else "关闭"))

    def on_preset_resolution_changed(self, text):
        self.cfg["preset_resolution"] = str(text or "无").strip()
        if not getattr(self, "_project_settings_loading", False):
            self._save_current_project_run_settings()
        self.save_config()

    def _current_profile_engine(self):
        try:
            return profile_engine(self.cfg["profiles"][int(self.model_combo.currentIndex())])
        except Exception:
            return "sdxl"

    def _save_current_profile_ui(self, prof):
        """把顶部宽高/步数/CFG 存到当前环境，切换环境时可恢复。"""
        try:
            prof["ui_width"] = int(self.sp_w.value())
            prof["ui_height"] = int(self.sp_h.value())
            prof["ui_steps"] = int(self.sp_steps.value())
            prof["ui_cfg"] = float(self.sp_cfg.value())
        except Exception:
            pass

    def _apply_profile_ui_widgets(self, prof):
        """恢复某环境自己的推荐参数（Anima 为 1024² / 30步 / CFG4）。"""
        for key, ui_key, cast in PROFILE_UI_KEYS:
            if ui_key not in prof:
                continue
            try:
                value = cast(prof.get(ui_key))
            except (TypeError, ValueError):
                continue
            if key == "width":
                self.sp_w.setValue(value)
            elif key == "height":
                self.sp_h.setValue(value)
            elif key == "steps":
                self.sp_steps.setValue(value)
            elif key == "cfg":
                self.sp_cfg.setValue(value)
            self.cfg[key] = value

    def on_model_changed(self, idx):
        if self._loading or idx < 0:
            return
        old_idx = int(self.cfg.get("profile", 0))
        old_prof = self.cfg["profiles"][old_idx]
        self._save_current_project_run_settings()
        self._save_current_profile_ui(old_prof)
        self._store_project_lora(old_idx, self._current_project_name())
        self.cfg["profile"] = idx
        if 0 <= self.pidx < len(self.projects):
            self.projects[self.pidx]["profile"] = idx
        new_prof = self.cfg["profiles"][idx]
        # Keep this project's preset resolution across a manual model switch;
        # width/height/steps/CFG start from the new environment's UI defaults.
        preset = "无"
        if 0 <= self.pidx < len(self.projects):
            preset = str(self.projects[self.pidx].get("preset_resolution") or "无").strip() or "无"
        self._project_settings_loading = True
        try:
            self._apply_profile_ui_widgets(new_prof)
            self._set_preset_resolution_widget(preset)
        finally:
            self._project_settings_loading = False
        self._load_project_lora(idx, self._current_project_name())
        self.update_output_display()
        self.update_lora_label()
        try:
            self._update_multi_mode_ui()
            self._update_multi_side_lora_buttons()
        except Exception:
            pass
        self._save_current_project_run_settings()
        self.save_config()
        self.refresh_queue_list()

    def open_output_folder(self):
        try:
            _comfy, target = effective_paths(self.collect_config())
        except Exception:
            target = self.edit_out.text().strip()
        if not target:
            QMessageBox.information(self, "打开文件夹", "当前没有设置出图目录。")
            return
        try:
            os.makedirs(target, exist_ok=True)
        except Exception as e:
            QMessageBox.warning(self, "打开文件夹", "无法创建目录：\n%s\n\n%s" % (target, e))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(target)):
            QMessageBox.warning(self, "打开文件夹", "系统没有打开目录：\n%s" % target)

    def browse_output(self):
        start = self.cfg.get("custom_output_dir") or self.edit_out.text() or ""
        d = QFileDialog.getExistingDirectory(self, "选择出图文件夹（未同步）", start)
        if d:
            self.cfg["custom_output_dir"] = d.replace("\\", "/")
            self.update_output_display()
            self.save_config()

    def reset_output(self):
        self.cfg["custom_output_dir"] = ""
        self.update_output_display()
        self.save_config()

    def update_output_display(self):
        try:
            _comfy, target = effective_paths(self.collect_config())
        except Exception:
            target = ""
        self.edit_out.setText(target)
        self.edit_out.setToolTip("新图会保存到这里（ComfyUI 输出目录会先移动到这里）")

    def ensure_comfyui(self, cfg, prof):
        """连不上就自动启动对应端的 ComfyUI 并等待就绪。"""
        server = cfg["server"].rstrip("/")

        def alive():
            try:
                auto_gen.get_json(server + "/system_stats")
                return True
            except Exception:
                return False

        if alive():
            return True

        bat = prof.get("start_bat") or default_start_bat(prof)
        if bat and getattr(self, "chk_low_vram", None) is not None and self.chk_low_vram.isChecked():
            low_bat = os.path.join(os.path.dirname(bat), "启动ComfyUI_显存卸载.bat")
            if os.path.exists(low_bat):
                bat = low_bat
                self.append_log("显存卸载已勾选：使用低显存启动参数")
            else:
                self.append_log("[提示] 找不到低显存启动脚本，按正常参数启动：%s" % low_bat)
        if bat and os.path.exists(bat):
            self.append_log("ComfyUI 未运行，正在自动启动（%s）..." % prof.get("name", ""))
            self.lbl_status.setText("正在启动 ComfyUI...")
            try:
                subprocess.Popen(["cmd", "/c", bat], cwd=os.path.dirname(bat),
                                 creationflags=subprocess.CREATE_NEW_CONSOLE)
            except Exception as e:
                self.append_log("[错误] 启动 ComfyUI 失败：%s" % e)
            t0 = time.time()
            while time.time() - t0 < 180:
                QApplication.processEvents()
                self.lbl_status.setText("正在启动 ComfyUI... %ds" % int(time.time() - t0))
                if alive():
                    self.append_log("ComfyUI 已就绪")
                    self.lbl_status.setText("就绪")
                    return True
                time.sleep(1.5)
            self.lbl_status.setText("就绪")
            self.append_log("[错误] ComfyUI 启动超时（180 秒）")
            return False
        self.append_log("[错误] 找不到 ComfyUI 启动脚本：%s" % (bat or "（未配置）"))
        return False

    def _build_dual_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(24, 28, 24, 24)
        title = QLabel("双采样项目")
        title.setStyleSheet("font-size: 20px; font-weight: bold; color: #1f3a5f;")
        lay.addWidget(title)
        self.lbl_dual_summary = QLabel("")
        self.lbl_dual_summary.setWordWrap(True)
        self.lbl_dual_summary.setStyleSheet("font-size: 14px; color:#333; line-height: 1.6;")
        self.lbl_dual_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lbl_dual_summary)
        self.btn_dual_edit = QPushButton("双采样设置…")
        self.btn_dual_edit.setToolTip("设置 ①首采 / ②二采 的模型、提示词、LoRA、分辨率、denoise；两阶段顺序可任意")
        self.btn_dual_edit.clicked.connect(self.edit_dual_project)
        lay.addWidget(self.btn_dual_edit, 0, Qt.AlignLeft)
        tip = QLabel("① 首采是文生图；② 二采用首采图做 img2img，denoise 建议 0.25–0.60。\n"
                     "两个阶段可以是不同环境（C盘8188 / E盘8189），程序会自动启动并跨服务器传图。\n"
                     "本项目不需要人物卡片；点“开始生成”/队列即可按当前双采样设置跑。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#666; font-size: 13px;")
        lay.addWidget(tip)
        lay.addStretch(1)
        return w

    def _refresh_dual_page(self):
        try:
            proj = self.projects[self.pidx]
            d = _dual_config(proj)
            profs = self.cfg.get("profiles") or []
            def _st(sk):
                st = d.get(sk) or {}
                try:
                    p = profs[int(st.get("profile", 0))]
                    pname = str(p.get("name") or "?")
                except Exception:
                    pname = "?"
                preset = str(st.get("preset_resolution") or "无")
                res = preset if preset != "无" else "%dx%d" % (int(st.get("width", 0) or 0), int(st.get("height", 0) or 0))
                loras = st.get("loras") or []
                return ("%s | 分辨率 %s | %d步 / CFG %.2f | denoise %.2f | LoRA %d 个 | prompt %d 字" % (
                    pname, res, int(st.get("steps", 0) or 0), float(st.get("cfg", 0) or 0),
                    float(st.get("denoise", 1.0) or 0), len(loras), len(str(st.get("prompt") or ""))))
            self.lbl_dual_summary.setText(
                "① 首采：%s\n② 二采：%s\n数量 %d | 种子 %s" % (
                    _st("stage1"), _st("stage2"), int(d.get("count", 1) or 1),
                    str(d.get("seed") or "").strip() or "留空-随机"))
        except Exception:
            pass

    def add_dual_project(self):
        if self.queue_running or (self.worker and self.worker.isRunning()):
            QMessageBox.information(self, "提示", "生成/队列运行中不能新增项目；可以先切换查看或编辑其他项目。")
            return
        name, ok = QInputDialog.getText(self, "新建双采样项目", "项目名（也会作为文件名前缀）：", text="WAI→Krea2")
        if not ok or not name.strip():
            return
        name = name.strip()
        if any(p["name"] == name for p in self.projects):
            QMessageBox.information(self, "提示", "已经有同名项目了，换个名字。")
            return
        self._store_current_project_lora()
        self.save_ui()
        proj = {"name": name, "kind": "dual", "characters": [], "dual": default_dual_config(self.cfg)}
        self.projects.append(proj)
        self.pidx = len(self.projects) - 1
        self.cfg["project"] = self.pidx
        self.chars = []
        self._apply_project_run_settings(self.pidx)
        self.refresh_combo()
        self.load_char()
        self.update_lora_label()
        self.save_config()
        self.refresh_queue_list()
        if self.roles_panel.isVisible():
            self.hide_roles_panel()
        self.append_log("已新建双采样项目：%s（默认 WAI→Krea2）" % name)
        self.edit_dual_project()

    def edit_dual_project(self):
        if not (0 <= self.pidx < len(self.projects)) or not _is_dual_project(self.projects[self.pidx]):
            return
        proj = self.projects[self.pidx]
        dlg = DualDialog(self, self.cfg, _dual_config(proj), str(proj.get("name") or ""))
        if dlg.exec() == QDialog.Accepted and dlg.result_dual:
            proj["dual"] = dlg.result_dual
            self._refresh_dual_page()
            self.save_config()
            self.refresh_queue_list()
            self.append_log("双采样设置已保存：%s" % proj.get("name"))

    # ---------------- 双人项目编辑器 ----------------
    def _build_multi_editor(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        hint = QLabel(
            "双人项目：一个项目可放多组“双人人物”；每组有独立的场景/左+右 prompt/张数/构图。"
            "布局可选：合并提示词（场景+左右合成一条 prompt，SFW 最稳）；"
            "RS 区域采样（左右/上下各自区域，左右角色可各挂一个角色 LoRA，需要 E 盘 ComfyUI 安装 RS MultiCharacter Sampler）；"
            "左右分区（原生条件实验，容易裁成特写）。"
            "上方项目 LoRA 始终是两边共享的画风/修手；RS 模式下请把角色 LoRA 选在左右各自的“角色 LoRA”里，"
            "不要同时留在项目级 LoRA，否则会两边一起生效。三人以上不承诺；本项目可加入队列混跑。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #555; background: #eef5ff; border: 1px solid #cfe3ff; border-radius: 6px; padding: 8px;")
        lay.addWidget(hint)

        g_row = QHBoxLayout()
        g_row.addWidget(QLabel("人物："))
        self.multi_group = QComboBox()
        self.multi_group.setMinimumWidth(210)
        self.multi_group.setToolTip("当前双人项目里的“双人人物”组；切换会显示该组的场景/左右 prompt/张数/构图")
        self.multi_group.currentIndexChanged.connect(self.on_multi_group_changed)
        g_row.addWidget(self.multi_group)
        self.btn_multi_add = QPushButton("＋ 人物")
        self.btn_multi_add.setToolTip("在当前双人项目里新增一组双人人物（场景/左右 prompt/张数/构图独立；项目 LoRA 共享；RS 模式左右可各自角色 LoRA）")
        self.btn_multi_add.clicked.connect(self.add_multi_group)
        g_row.addWidget(self.btn_multi_add)
        self.btn_multi_del = QPushButton("删除人物")
        self.btn_multi_del.setObjectName("small")
        self.btn_multi_del.setToolTip("删除当前这一组双人人物（至少保留一组；项目与 LoRA 保留）")
        self.btn_multi_del.clicked.connect(self.remove_multi_group)
        g_row.addWidget(self.btn_multi_del)
        self.chk_multi_run = ClickableCheckBox("跑")
        self.chk_multi_run.setChecked(True)
        self.chk_multi_run.setToolTip("勾选=这组双人人物参与生成/队列；取消后保留提示词但不生成")
        self.chk_multi_run.toggled.connect(self.on_multi_run_toggled)
        g_row.addWidget(self.chk_multi_run)
        g_row.addSpacing(12)
        g_row.addWidget(QLabel("种子："))
        self.multi_seed = QLineEdit()
        self.multi_seed.setPlaceholderText("留空=随机")
        self.multi_seed.setToolTip("这一组双人图自己的 seed：留空=每张随机；填 0–2147483647 后，本组第 1 张用该 seed，之后依次 +1；实际 seed 写入图片旁 JSON。")
        self.multi_seed.setValidator(QIntValidator(0, SEED_MAX, self))
        self.multi_seed.setClearButtonEnabled(True)
        self.multi_seed.setFixedWidth(120)
        g_row.addWidget(self.multi_seed)
        g_row.addStretch(1)
        lay.addLayout(g_row)

        lay.addWidget(QLabel("共享场景 / 动作（全局，建议以 2girls, yuri, 互动动作 开头）："))
        self.multi_scene = QPlainTextEdit()
        self.multi_scene.setPlaceholderText("例：2girls, yuri, holding hands, looking at each other, bedroom, ...")
        self.multi_scene.setFixedHeight(70)
        lay.addWidget(self.multi_scene)

        cols = QHBoxLayout()
        cols.setSpacing(10)
        self.multi_left_lora_name = ""
        self.multi_right_lora_name = ""
        for side, title in (("left", "左角色"), ("right", "右角色")):
            box = QVBoxLayout()
            box.setSpacing(4)
            name_row = QHBoxLayout()
            name_row.addWidget(QLabel(title + "名："))
            name_edit = QLineEdit()
            name_edit.setPlaceholderText("角色A" if side == "left" else "角色B")
            name_row.addWidget(name_edit, 1)
            box.addLayout(name_row)
            prompt_edit = QPlainTextEdit()
            prompt_edit.setPlaceholderText(
                ("左" if side == "left" else "右") + "角色的身份 tag + 外观/服装/表情/动作（只写这一个人）")
            prompt_edit.setFixedHeight(135)
            box.addWidget(prompt_edit)
            lora_row = QHBoxLayout()
            lora_row.addWidget(QLabel("角色 LoRA："))
            lora_btn = QPushButton("（无）")
            lora_btn.setMinimumWidth(190)
            lora_btn.setToolTip(
                "点击打开 LoRA 预览窗口（带预览图/备注/强度，每侧选 1 个）。\n"
                "仅 RS 区域采样模式生效；上方项目 LoRA 仍是两边共享的画风/修手。")
            lora_btn.clicked.connect(lambda checked=False, s=side: self.choose_multi_side_lora(s))
            lora_row.addWidget(lora_btn, 1)
            lora_spin = QDoubleSpinBox()
            lora_spin.setRange(0.0, 2.0)
            lora_spin.setSingleStep(0.05)
            lora_spin.setDecimals(2)
            lora_spin.setValue(0.8)
            lora_spin.setFixedWidth(64)
            lora_spin.setToolTip("这个角色 LoRA 的强度（仅 RS 模式）")
            lora_row.addWidget(lora_spin)
            box.addLayout(lora_row)
            cols.addLayout(box, 1)
            if side == "left":
                self.multi_left_name = name_edit
                self.multi_left_prompt = prompt_edit
                self.multi_left_lora_btn = lora_btn
                self.multi_left_lora_strength = lora_spin
            else:
                self.multi_right_name = name_edit
                self.multi_right_prompt = prompt_edit
                self.multi_right_lora_btn = lora_btn
                self.multi_right_lora_strength = lora_spin
        lay.addLayout(cols)

        lay.addWidget(QLabel("共享负面（留空则用配置里的通用负向）："))
        self.multi_negative = QPlainTextEdit()
        self.multi_negative.setPlaceholderText(MULTI_DEFAULT_NEGATIVE)
        self.multi_negative.setFixedHeight(62)
        lay.addWidget(self.multi_negative)

        opts = QHBoxLayout()
        opts.addWidget(QLabel("布局："))
        self.multi_mode = QComboBox()
        self.multi_mode.addItem("合并提示词（推荐 SFW）", "merged")
        self.multi_mode.addItem("RS 区域采样（各自角色 LoRA）", "rs")
        self.multi_mode.addItem("左右分区（原生实验）", "regional")
        self.multi_mode.setToolTip(
            "合并提示词：场景+左+右合成一条全局 prompt；SFW 实测双人构图更稳。\n"
            "RS 区域采样：场景单独传，左右/上下各自区域，左右角色可各挂一个角色 LoRA；\n"
            "  依赖 E 盘 ComfyUI 的 RS MultiCharacter Sampler 节点；两人互串/身份合并时优先用这个。\n"
            "左右分区：原生 ConditioningSetAreaPercentage，实验性，容易把人物裁成特写，默认不推荐。")
        opts.addWidget(self.multi_mode)
        opts.addSpacing(10)
        opts.addWidget(QLabel("构图："))
        self.multi_compose = QComboBox()
        self.multi_compose.addItem("自动", "auto")
        self.multi_compose.addItem("左右并排", "side")
        self.multi_compose.addItem("上下叠放", "stack")
        self.multi_compose.setToolTip(
            "合并模式：在 prompt 末尾追加构图提示（左右并排 / 上下叠放）；\n"
            "分区实验 / RS 模式：切换左右轴 / 上下轴。上下构图在超宽 21:9 里可能比例更怪，建议配合偏竖画布。")
        opts.addWidget(self.multi_compose)
        opts.addSpacing(12)
        opts.addWidget(QLabel("张数："))
        self.multi_count = QSpinBox()
        self.multi_count.setRange(1, 99)
        self.multi_count.setValue(1)
        self.multi_count.setFixedWidth(64)
        opts.addWidget(self.multi_count)
        opts.addSpacing(12)
        opts.addWidget(QLabel("左区占比："))
        self.multi_split = QSpinBox()
        self.multi_split.setRange(20, 80)
        self.multi_split.setSingleStep(5)
        self.multi_split.setValue(50)
        self.multi_split.setSuffix(" %")
        self.multi_split.setFixedWidth(78)
        opts.addWidget(self.multi_split)
        opts.addSpacing(12)
        opts.addWidget(QLabel("场景权重："))
        self.multi_global = QDoubleSpinBox()
        self.multi_global.setRange(0.2, 1.5)
        self.multi_global.setSingleStep(0.05)
        self.multi_global.setDecimals(2)
        self.multi_global.setValue(0.8)
        self.multi_global.setFixedWidth(74)
        self.multi_global.setToolTip("共享场景/动作的全局权重；左右角色区域固定 1.0。特征互串时可尝试 0.5–0.7；场景/互动不够可 0.9–1.1")
        opts.addWidget(self.multi_global)
        opts.addStretch(1)
        self.btn_multi_clear = QPushButton("清空提示词")
        self.btn_multi_clear.setObjectName("small")
        self.btn_multi_clear.clicked.connect(self.clear_multi_editor)
        opts.addWidget(self.btn_multi_clear)
        # Put layout/compose/count at the top so 张数 is always visible without scrolling.
        # Layout order: hint (0), 人物 group row (1), opts (2), scene, prompts, negative.
        lay.insertLayout(2, opts)
        lay.addStretch(1)

        self.multi_scene.textChanged.connect(self.on_multi_changed)
        self.multi_negative.textChanged.connect(self.on_multi_changed)
        self.multi_left_name.textChanged.connect(self.on_multi_changed)
        self.multi_right_name.textChanged.connect(self.on_multi_changed)
        self.multi_left_prompt.textChanged.connect(self.on_multi_changed)
        self.multi_right_prompt.textChanged.connect(self.on_multi_changed)
        self.multi_left_lora_strength.valueChanged.connect(self.on_multi_changed)
        self.multi_right_lora_strength.valueChanged.connect(self.on_multi_changed)
        self.multi_seed.textChanged.connect(self.on_multi_changed)
        self.multi_split.valueChanged.connect(self.on_multi_changed)
        self.multi_global.valueChanged.connect(self.on_multi_changed)
        self.multi_mode.currentIndexChanged.connect(self.on_multi_mode_changed)
        self.multi_compose.currentIndexChanged.connect(self.on_multi_changed)
        self.multi_count.valueChanged.connect(self.on_multi_count_changed)
        scroll.setWidget(host)
        return scroll

    def _refresh_multi_group_combo(self):
        try:
            m = _multi_config(self.projects[self.pidx])
            gi = max(0, min(int(m.get("active", 0) or 0), len(m["groups"]) - 1))
            self.multi_group.blockSignals(True)
            self.multi_group.clear()
            for i, g in enumerate(m["groups"]):
                self.multi_group.addItem(_multi_group_label(g, i), i)
            self.multi_group.setCurrentIndex(gi)
            self.multi_group.blockSignals(False)
            m["active"] = gi
            _sync_multi_active(m)
        except Exception:
            pass

    def _load_multi_group(self, gi):
        m = _multi_config(self.projects[self.pidx])
        groups = m.get("groups") or []
        if not groups:
            return
        gi = max(0, min(int(gi or 0), len(groups) - 1))
        m["active"] = gi
        _sync_multi_active(m)
        g = groups[gi]
        self._multi_loading = True
        try:
            left_side = g.get("left") or {}
            right_side = g.get("right") or {}
            self.multi_scene.setPlainText(str(g.get("scene") or ""))
            self.multi_negative.setPlainText(str(g.get("negative") or ""))
            self.multi_left_name.setText(str(left_side.get("name") or "角色A"))
            self.multi_right_name.setText(str(right_side.get("name") or "角色B"))
            self.multi_left_prompt.setPlainText(str(left_side.get("prompt") or ""))
            self.multi_right_prompt.setPlainText(str(right_side.get("prompt") or ""))
            self.multi_left_lora_name = str(left_side.get("lora") or "").strip()
            self.multi_right_lora_name = str(right_side.get("lora") or "").strip()
            if self.multi_left_lora_name.lower() == "none":
                self.multi_left_lora_name = ""
            if self.multi_right_lora_name.lower() == "none":
                self.multi_right_lora_name = ""
            self._update_multi_side_lora_buttons()
            try:
                self.multi_left_lora_strength.setValue(float(left_side.get("lora_strength", 0.8)))
            except (TypeError, ValueError):
                self.multi_left_lora_strength.setValue(0.8)
            try:
                self.multi_right_lora_strength.setValue(float(right_side.get("lora_strength", 0.8)))
            except (TypeError, ValueError):
                self.multi_right_lora_strength.setValue(0.8)
            self.multi_count.setValue(int(g.get("count", 1) or 1))
            self.multi_seed.setText(str(g.get("seed") or ""))
            self.multi_split.setValue(int(round(float(g.get("split", 0.5)) * 100)))
            self.multi_global.setValue(float(g.get("global_strength", 0.8)))
            mode = str(g.get("mode") or "merged").strip().lower()
            if mode not in ("merged", "regional", "rs"):
                mode = "merged"
            self.multi_mode.setCurrentIndex(max(0, self.multi_mode.findData(mode)))
            compose = str(g.get("compose") or "auto")
            self.multi_compose.setCurrentIndex(max(0, self.multi_compose.findData(compose)))
            self.chk_multi_run.setChecked(bool(g.get("enabled", True)))
            self._update_multi_mode_ui()
            self.multi_group.blockSignals(True)
            if 0 <= gi < self.multi_group.count():
                self.multi_group.setCurrentIndex(gi)
            self.multi_group.blockSignals(False)
        finally:
            self._multi_loading = False

    def _load_multi_editor(self):
        m = _multi_config(self.projects[self.pidx])
        gi = max(0, min(int(m.get("active", 0) or 0), len(m["groups"]) - 1))
        self._multi_loading = True
        try:
            self.multi_group.blockSignals(True)
            self.multi_group.clear()
            for i, g in enumerate(m["groups"]):
                self.multi_group.addItem(_multi_group_label(g, i), i)
            self.multi_group.setCurrentIndex(gi)
            self.multi_group.blockSignals(False)
        finally:
            self._multi_loading = False
        self._load_multi_group(gi)

    def _update_multi_side_lora_buttons(self):
        engine = self._current_profile_engine()
        limited = engine in ("anima", "krea2")
        for side, name, btn in (
            ("left", getattr(self, "multi_left_lora_name", ""), getattr(self, "multi_left_lora_btn", None)),
            ("right", getattr(self, "multi_right_lora_name", ""), getattr(self, "multi_right_lora_btn", None)),
        ):
            if btn is None:
                continue
            name = str(name or "").strip()
            if limited:
                label = engine_display_name(engine)
                btn.setText("（%s 不支持 RS）" % label)
                btn.setToolTip("%s 当前只支持双人合并提示词；RS 角色 LoRA 不会在 %s 环境中生效。" % (label, label))
                btn.setEnabled(False)
                continue
            btn.setText(name or "（无）")
            btn.setToolTip(
                "当前%s角色 LoRA：%s\n点击打开 LoRA 预览选择窗口（带预览图/备注/强度；每侧选 1 个）。"
                % ("左" if side == "left" else "右", name or "（无）"))

    def choose_multi_side_lora(self, side):
        if str(self.multi_mode.currentData() or "merged") != "rs":
            QMessageBox.information(
                self, "角色 LoRA",
                "角色 LoRA 只在 RS 区域采样模式生效；请先把布局改成“RS 区域采样（各自角色 LoRA）”。")
            return
        try:
            idx = int(self.model_combo.currentIndex())
            prof = self.cfg["profiles"][idx]
        except Exception:
            return
        if profile_engine(prof) in ("anima", "krea2"):
            label = engine_display_name(profile_engine(prof))
            QMessageBox.information(
                self, "角色 LoRA",
                "%s 模式暂不支持 RS 双人角色 LoRA。\n\n"
                "请把双人布局改成“合并提示词”，或切回 SDXL / Illustrious 环境使用 RS 模式。" % label)
            return
        lora_dir = profile_lora_dir(prof)
        try:
            names = available_loras(prof)
        except Exception:
            names = []
        is_left = (side == "left")
        cur_name = str(getattr(self, "multi_left_lora_name" if is_left else "multi_right_lora_name", "") or "").strip()
        spin = self.multi_left_lora_strength if is_left else self.multi_right_lora_strength
        cur_strength = float(spin.value())
        selected = []
        if cur_name:
            selected = filter_lora_entries([{"name": cur_name, "strength": cur_strength}], prof)
        if not names and not selected:
            QMessageBox.information(
                self, "没有 LoRA",
                "当前环境没有找到 LoRA 文件。\n\n把 .safetensors 放到：\n%s\n\n放好后重新点角色的 LoRA 按钮。"
                % (lora_dir or "（未找到 LoRA 目录）"))
            return
        dlg = LoraDialog(self, names, selected, lora_dir, notes=load_lora_notes(), single=True,
                         model_label=engine_display_name(profile_engine(prof)),
                         default_weights=self.cfg.get("lora_default_weights") or {},
                         blocked_names=set(scan_loras(prof)) - set(names))
        if dlg.exec() != QDialog.Accepted:
            return
        result = dlg.result_loras()
        name = str(result[0]["name"]).strip() if result else ""
        strength = float(result[0]["strength"]) if result else cur_strength
        if is_left:
            self.multi_left_lora_name = name
        else:
            self.multi_right_lora_name = name
        spin.blockSignals(True)
        spin.setValue(strength)
        spin.blockSignals(False)
        merged = load_lora_notes()
        merged.update(dlg.result_notes())
        save_lora_notes({k: v for k, v in merged.items() if v})
        self._update_multi_side_lora_buttons()
        self.on_multi_changed()
        self.save_config()

    def _update_multi_mode_ui(self):
        mode = str(self.multi_mode.currentData() or "merged")
        regional = (mode == "regional")
        rs = (mode == "rs")
        limited = (self._current_profile_engine() in ("anima", "krea2"))
        self.multi_split.setEnabled(regional or rs)
        self.multi_global.setEnabled(regional)
        for w in (self.multi_left_lora_btn, self.multi_right_lora_btn,
                  self.multi_left_lora_strength, self.multi_right_lora_strength):
            w.setEnabled(rs and not limited)
        if rs:
            self.multi_split.setToolTip("RS 模式：左/上角色区域所占百分比（依构图左右或上下）；默认 50%")
            self.multi_global.setToolTip("仅“左右分区（原生实验）”模式有效；RS 模式不使用这个权重")
        elif regional:
            self.multi_split.setToolTip("左角色区域宽度百分比；默认 50%")
            self.multi_global.setToolTip(
                "共享场景/动作的全局权重；左右角色区域固定 1.0。特征互串时可尝试 0.5–0.7；场景/互动不够可 0.9–1.1")
        else:
            self.multi_split.setToolTip("仅“左右分区（原生实验）”或“RS 区域采样”模式有效")
            self.multi_global.setToolTip("仅“左右分区（原生实验）”模式有效")

    def _update_multi_group_label(self):
        try:
            m = _multi_config(self.projects[self.pidx])
            gi = self.multi_group.currentIndex()
            if 0 <= gi < len(m["groups"]) and gi < self.multi_group.count():
                self.multi_group.blockSignals(True)
                self.multi_group.setItemText(gi, _multi_group_label(m["groups"][gi], gi))
                self.multi_group.blockSignals(False)
        except Exception:
            pass

    def _collect_multi_editor(self):
        m = _multi_config(self.projects[self.pidx])
        groups = m["groups"]
        gi = self.multi_group.currentIndex()
        if not (0 <= gi < len(groups)):
            gi = max(0, min(int(m.get("active", 0) or 0), len(groups) - 1))
        g = groups[gi]
        g["scene"] = self.multi_scene.toPlainText().strip()
        g["negative"] = self.multi_negative.toPlainText().strip()
        left = g.get("left") or {}
        right = g.get("right") or {}
        left["name"] = self.multi_left_name.text().strip() or "角色A"
        right["name"] = self.multi_right_name.text().strip() or "角色B"
        left["prompt"] = self.multi_left_prompt.toPlainText().strip()
        right["prompt"] = self.multi_right_prompt.toPlainText().strip()
        left["lora"] = str(getattr(self, "multi_left_lora_name", "") or "").strip()
        right["lora"] = str(getattr(self, "multi_right_lora_name", "") or "").strip()
        left["lora_strength"] = round(float(self.multi_left_lora_strength.value()), 2)
        right["lora_strength"] = round(float(self.multi_right_lora_strength.value()), 2)
        g["left"] = left
        g["right"] = right
        g["count"] = int(self.multi_count.value())
        g["seed"] = str(self.multi_seed.text() or "").strip()
        g["split"] = round(int(self.multi_split.value()) / 100.0, 2)
        g["global_strength"] = round(float(self.multi_global.value()), 2)
        g["region_strength"] = 1.0
        mode = str(self.multi_mode.currentData() or "merged")
        g["mode"] = mode if mode in ("merged", "regional", "rs") else "merged"
        g["compose"] = str(self.multi_compose.currentData() or "auto")
        g["enabled"] = bool(self.chk_multi_run.isChecked())
        m["active"] = gi
        return _sync_multi_active(m)

    def _save_multi_to_project(self):
        if not (0 <= self.pidx < len(self.projects)) or not _is_multi_project(self.projects[self.pidx]):
            return
        self.projects[self.pidx]["multi"] = self._collect_multi_editor()

    def on_multi_changed(self, *args):
        if getattr(self, "_multi_loading", False) or self._loading:
            return
        self._save_multi_to_project()
        self._update_multi_group_label()
        if not getattr(self, "queue_running", False):
            self._update_queue_summary()

    def on_multi_count_changed(self, *args):
        if getattr(self, "_multi_loading", False) or self._loading:
            return
        self._save_multi_to_project()
        if not getattr(self, "queue_running", False):
            self.refresh_queue_list()

    def on_multi_run_toggled(self, *args):
        if getattr(self, "_multi_loading", False) or self._loading:
            return
        self._save_multi_to_project()
        self._update_multi_group_label()
        if not getattr(self, "queue_running", False):
            self.refresh_queue_list()

    def on_multi_mode_changed(self, *args):
        if getattr(self, "_multi_loading", False) or self._loading:
            return
        self._update_multi_mode_ui()
        self._save_multi_to_project()
        if not getattr(self, "queue_running", False):
            self._update_queue_summary()

    def on_multi_group_changed(self, idx):
        if getattr(self, "_multi_loading", False) or self._loading or idx < 0:
            return
        # Every field edit already saved into the current group; just switch active group.
        m = _multi_config(self.projects[self.pidx])
        if not (0 <= idx < len(m["groups"])):
            return
        m["active"] = int(idx)
        _sync_multi_active(m)
        self._load_multi_group(idx)
        if not getattr(self, "queue_running", False):
            self._update_queue_summary()

    def add_multi_group(self):
        if not (0 <= self.pidx < len(self.projects)) or not _is_multi_project(self.projects[self.pidx]):
            return
        self._save_multi_to_project()
        m = _multi_config(self.projects[self.pidx])
        m["groups"].append(_new_multi_group())
        m["active"] = len(m["groups"]) - 1
        _sync_multi_active(m)
        self._load_multi_editor()
        if not getattr(self, "queue_running", False):
            self.refresh_queue_list()
        self.save_config()
        self.append_log("已新增双人人物：人物%d（左右 prompt/场景/张数独立；共享项目 LoRA）" % len(m["groups"]))

    def remove_multi_group(self):
        if not (0 <= self.pidx < len(self.projects)) or not _is_multi_project(self.projects[self.pidx]):
            return
        self._save_multi_to_project()
        m = _multi_config(self.projects[self.pidx])
        groups = m["groups"]
        if len(groups) <= 1:
            QMessageBox.information(self, "提示", "双人项目至少保留一组人物。")
            return
        gi = max(0, min(int(self.multi_group.currentIndex()), len(groups) - 1))
        g = groups[gi]
        label = _multi_group_label(g, gi)
        ret = QMessageBox.question(
            self, "删除双人人物",
            "确定删除当前这组「%s」？\n\n只删除这组的左右 prompt/场景/张数/构图；项目、其他人物组和共享 LoRA 保留；已生成图片不删。" % label)
        if ret != QMessageBox.Yes:
            return
        groups.pop(gi)
        m["active"] = max(0, min(gi, len(groups) - 1))
        _sync_multi_active(m)
        self._load_multi_editor()
        if not getattr(self, "queue_running", False):
            self.refresh_queue_list()
        self.save_config()
        self.append_log("已删除双人人物：%s" % label)

    def clear_multi_editor(self):
        if not (0 <= self.pidx < len(self.projects)) or not _is_multi_project(self.projects[self.pidx]):
            return
        m = _multi_config(self.projects[self.pidx])
        gi = max(0, min(int(self.multi_group.currentIndex()), len(m["groups"]) - 1))
        label = _multi_group_label(m["groups"][gi], gi)
        ret = QMessageBox.question(self, "清空双人内容", "确定清空当前这组「%s」的场景/角色提示词？（人物组、项目与 LoRA 保留）" % label)
        if ret != QMessageBox.Yes:
            return
        g = m["groups"][gi]
        g["scene"] = "2girls, yuri, "
        g["left"]["prompt"] = ""
        g["right"]["prompt"] = ""
        g["negative"] = MULTI_DEFAULT_NEGATIVE
        g["count"] = 1
        _sync_multi_active(m)
        self._load_multi_group(gi)
        self.save_config()
        if not getattr(self, "queue_running", False):
            self.refresh_queue_list()
        self.append_log("已清空当前双人人物提示词：%s" % label)

    # ---------------- 人物与卡片 ----------------
    def refresh_combo(self):
        self._loading = True
        self.combo.clear()
        for i, pr in enumerate(self.projects, 1):
            label = "[%02d] %s" % (i, pr["name"])
            if _is_multi_project(pr):
                label += "（双人）"
            self.combo.addItem(label)
        idx = max(0, min(self.pidx, self.combo.count() - 1))
        self.combo.setCurrentIndex(idx)
        self.pidx = idx
        self._loading = False

    def on_char_changed(self, idx):
        if self._loading or idx < 0:
            return
        self._store_current_project_lora()
        self.save_ui()
        self._save_current_project_run_settings()
        self.pidx = idx
        self.cfg["project"] = idx
        self.chars = self.projects[idx].get("characters", [])
        self._apply_project_run_settings(idx)
        self.load_char()
        self.update_lora_label()
        self.save_config()
        self.refresh_queue_list()
        if _is_multi_project(self.projects[idx]) or _is_dual_project(self.projects[idx]):
            if self.roles_panel.isVisible():
                self.hide_roles_panel()
        elif self.roles_panel.isVisible():
            self.roles_panel.set_project(idx)

    def load_char(self, idx=None):
        for c in self.cards:
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        if 0 <= self.pidx < len(self.projects) and _is_multi_project(self.projects[self.pidx]):
            self.chars = []
            self._load_multi_editor()
            if hasattr(self, "editor_stack"):
                self.editor_stack.setCurrentWidget(self.multi_scroll)
            if hasattr(self, "btn_add_prompt"):
                self.btn_add_prompt.setVisible(False)
                self.btn_clear.setVisible(False)
            self._ui_pidx = self.pidx
            return
        if 0 <= self.pidx < len(self.projects) and _is_dual_project(self.projects[self.pidx]):
            self.chars = []
            self._refresh_dual_page()
            if hasattr(self, "editor_stack"):
                self.editor_stack.setCurrentWidget(self.dual_page)
            if hasattr(self, "btn_add_prompt"):
                self.btn_add_prompt.setVisible(False)
                self.btn_clear.setVisible(False)
            self._ui_pidx = self.pidx
            return
        self.chars = self.projects[self.pidx].get("characters", []) if 0 <= self.pidx < len(self.projects) else []
        if hasattr(self, "editor_stack"):
            self.editor_stack.setCurrentWidget(self.scroll)
        if hasattr(self, "btn_add_prompt"):
            self.btn_add_prompt.setVisible(True)
            self.btn_clear.setVisible(True)
        for i, p in enumerate(self.chars):
            self.add_card_widget(i, p)
        if self.cards_layout.count() < len(self.cards) + 1:
            self.cards_layout.addStretch(1)
        self._ui_pidx = self.pidx

    def add_card_widget(self, index, data):
        card = PromptCard(self, index, data)
        # 插到 stretch 之前
        self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
        self.cards.append(card)

    def _set_preset_resolution_widget(self, preset):
        preset = str(preset or "无").strip() or "无"
        self.combo_preset_res.blockSignals(True)
        idx = self.combo_preset_res.findText(preset)
        self.combo_preset_res.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_preset_res.blockSignals(False)
        self.cfg["preset_resolution"] = preset

    def _save_current_project_run_settings(self):
        """Persist model/env, resolution and sampler settings onto the current project."""
        if getattr(self, "_project_settings_loading", False):
            return
        if not (0 <= self.pidx < len(self.projects)):
            return
        pr = self.projects[self.pidx]
        try:
            pr["profile"] = max(0, min(int(self.model_combo.currentIndex()), len(self.cfg["profiles"]) - 1))
            pr["preset_resolution"] = str(self.combo_preset_res.currentText() or "无").strip() or "无"
            pr["width"] = int(self.sp_w.value())
            pr["height"] = int(self.sp_h.value())
            pr["steps"] = int(self.sp_steps.value())
            pr["cfg"] = float(self.sp_cfg.value())
        except Exception:
            pass

    def _apply_project_run_settings(self, idx):
        """Switch the top controls to a project's own model/env + resolution preset."""
        if not (0 <= idx < len(self.projects)):
            return False
        pr = self.projects[idx]
        self._project_settings_loading = True
        try:
            try:
                pidx = max(0, min(int(pr.get("profile", self.cfg.get("profile", 0))),
                                  len(self.cfg["profiles"]) - 1))
            except (TypeError, ValueError):
                pidx = 0
            self.model_combo.blockSignals(True)
            self.model_combo.setCurrentIndex(pidx)
            self.model_combo.blockSignals(False)
            self.cfg["profile"] = pidx
            preset = str(pr.get("preset_resolution") or self.cfg.get("preset_resolution") or "无").strip() or "无"
            self._set_preset_resolution_widget(preset)
            for key, widget in (("width", self.sp_w), ("height", self.sp_h), ("steps", self.sp_steps), ("cfg", self.sp_cfg)):
                try:
                    widget.setValue(pr.get(key, self.cfg.get(key)))
                    self.cfg[key] = widget.value()
                except (TypeError, ValueError):
                    pass
            self._load_project_lora(pidx, self._current_project_name())
            self.update_output_display()
            self.update_lora_label()
            try:
                self._update_multi_mode_ui()
                self._update_multi_side_lora_buttons()
            except Exception:
                pass
        finally:
            self._project_settings_loading = False
        return True

    def on_project_run_setting_changed(self, *args):
        if getattr(self, "_loading", False) or getattr(self, "_project_settings_loading", False):
            return
        self._save_current_project_run_settings()
        self.save_config()

    def save_ui(self):
        if 0 <= self.pidx < len(self.projects) and _is_multi_project(self.projects[self.pidx]):
            self._save_multi_to_project()
            return
        if 0 <= self.pidx < len(self.projects) and _is_dual_project(self.projects[self.pidx]):
            return
        # CRITICAL: never write the currently displayed cards into a project
        # they do not belong to. During a project switch pidx changes before
        # load_char() rebuilds the cards; autosave (on_model_changed /
        # save_config) may fire in between. Without this guard the old cards
        # overwrite the newly selected project's prompts.
        if getattr(self, "_ui_pidx", -1) != self.pidx:
            return
        self.chars = self.projects[self.pidx]["characters"]
        names = [str(self.chars[i].get("name") or "").strip() for i in range(len(self.chars))]
        self.chars[:] = [
            dict(name=(names[i] if i < len(names) and names[i] else "人物%d" % (i + 1)), **c.data())
            for i, c in enumerate(self.cards)
        ]

    def save_config(self):
        try:
            self._store_current_project_lora()
            cfg = self.collect_config()
            backup_config_file()
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.append_log("[警告] 保存配置失败：%s" % e)

    def clear_current(self):
        if 0 <= self.pidx < len(self.projects) and _is_multi_project(self.projects[self.pidx]):
            self.clear_multi_editor()
            return
        ret = QMessageBox.question(self, "一键清空", "确定清空当前项目里的所有人物？")
        if ret != QMessageBox.Yes:
            return
        self.chars[:] = [{"name": "人物1", "prompt": "", "negative": "", "count": 4, "enabled": True}]
        self.load_char()
        self.save_config()
        self.refresh_queue_list()
        self._refresh_roles_panel()
        self.append_log("已清空当前项目的人物")

    def add_prompt(self):
        # 「＋ 添加人物」：给当前项目加一个人物卡片
        if 0 <= self.pidx < len(self.projects) and _is_multi_project(self.projects[self.pidx]):
            return
        self.save_ui()
        self.chars.append({"name": "人物%d" % (len(self.chars) + 1),
                           "prompt": "", "negative": "", "count": 4, "enabled": True})
        self.load_char()
        self.save_config()
        self.refresh_queue_list()
        self._refresh_roles_panel()

    def rename_prompt(self, index):
        self.save_ui()
        if not (0 <= index < len(self.chars)):
            return
        cur = self.chars[index].get("name") or ("人物%d" % (index + 1))
        name, ok = QInputDialog.getText(self, "人物改名", "人物名称：", text=cur)
        if not ok:
            return
        name = name.strip()
        if not name:
            return
        self.chars[index]["name"] = name
        if index < len(self.cards):
            self.cards[index].set_name(name)
        self.save_config()
        self._refresh_roles_panel()

    def rename_project(self):
        if self.worker and self.worker.isRunning() and self._current_project_name() == getattr(self, "_run_project", ""):
            QMessageBox.information(self, "提示", "当前正在运行的项目不能改名；可以先切换查看或改名其他项目。")
            return
        self.save_ui()
        if not (0 <= self.pidx < len(self.projects)):
            return
        cur = self.projects[self.pidx]["name"]
        name, ok = QInputDialog.getText(self, "项目改名", "项目名称（也会作为之后的文件名前缀）：", text=cur)
        if not ok:
            return
        name = name.strip()
        if not name or name == cur:
            return
        if any(p["name"] == name for p in self.projects):
            QMessageBox.information(self, "提示", "已经有同名项目了，换个名字。")
            return
        self.projects[self.pidx]["name"] = name
        for prof in self.cfg["profiles"]:
            store = prof.get("project_loras") or {}
            if cur in store:
                store[name] = store.pop(cur)
        self.refresh_combo()
        self.update_lora_label()
        self.save_config()
        self.refresh_queue_list()
        self._refresh_roles_panel()
        self.append_log("项目已改名：%s → %s" % (cur, name))

    def remove_prompt(self, index):
        if 0 <= self.pidx < len(self.projects) and _is_multi_project(self.projects[self.pidx]):
            return
        self.save_ui()
        if len(self.chars) <= 1:
            QMessageBox.information(self, "提示", "至少保留一个人物。")
            return
        del self.chars[index]
        self.load_char()
        self.save_config()
        self.refresh_queue_list()
        self._refresh_roles_panel()

    def add_char(self):
        # 「＋项目」：新建一个项目，项目内独立跑，不会串到别的项目
        if self.queue_running or (self.worker and self.worker.isRunning()):
            QMessageBox.information(self, "提示", "生成/队列运行中不能新增项目；可以先切换查看或编辑其他项目。")
            return
        name, ok = QInputDialog.getText(self, "新建项目", "项目名（也会作为文件名前缀）：")
        if not ok or not name.strip():
            return
        name = name.strip()
        if any(p["name"] == name for p in self.projects):
            QMessageBox.information(self, "提示", "已经有同名项目了，换个名字。")
            return
        self._store_current_project_lora()
        self.save_ui()
        self.projects.append({"name": name, "characters": [
            {"name": "人物1", "prompt": "", "negative": "", "count": 4, "enabled": True}]})
        self.pidx = len(self.projects) - 1
        self.cfg["project"] = self.pidx
        self.chars = self.projects[self.pidx]["characters"]
        self._save_current_project_run_settings()
        self._load_project_lora(int(self.model_combo.currentIndex()))
        self.refresh_combo()
        self.load_char()
        self.update_lora_label()
        self.save_config()
        self.refresh_queue_list()
        self._refresh_roles_panel()

    def add_multi_project(self):
        # 「＋双人」：新建双人项目（左右分区、共享场景/LoRA），可直接加入队列
        if self.queue_running or (self.worker and self.worker.isRunning()):
            QMessageBox.information(self, "提示", "生成/队列运行中不能新增项目；可以先切换查看或编辑其他项目。")
            return
        name, ok = QInputDialog.getText(self, "新建双人项目", "项目名（也会作为文件名前缀）：")
        if not ok or not name.strip():
            return
        name = name.strip()
        if any(p["name"] == name for p in self.projects):
            QMessageBox.information(self, "提示", "已经有同名项目了，换个名字。")
            return
        self._store_current_project_lora()
        self.save_ui()
        proj = {"name": name, "kind": "multi", "characters": []}
        proj["multi"] = {"groups": [_new_multi_group()], "active": 0}
        self.projects.append(proj)
        self._seed_default_project_loras(name)
        self.pidx = len(self.projects) - 1
        self._save_current_project_run_settings()
        self.cfg["project"] = self.pidx
        self.chars = []
        self._load_project_lora(int(self.model_combo.currentIndex()))
        self.refresh_combo()
        self.load_char()
        self.update_lora_label()
        self.save_config()
        self.refresh_queue_list()
        if self.roles_panel.isVisible():
            self.hide_roles_panel()
        self.append_log("已新建双人项目：%s（可在项目内 ＋人物 新建多组；默认合并提示词；可加入队列）" % name)

    def _confirm_delete_project(self, index):
        """Two-step confirmation for deleting a project (config only; images stay)."""
        try:
            index = int(index)
        except Exception:
            return False
        if not (0 <= index < len(self.projects)):
            return False
        name = str(self.projects[index].get("name") or "")
        if not name:
            return False
        ret1 = QMessageBox.question(
            self, "删除项目（1/2）",
            "确定删除项目「%s」？\n\n"
            "· 会移除项目配置、队列项、该项目在环境里的 LoRA 记忆\n"
            "· 已生成的图片文件不会删除\n"
            "· 删除后此操作不可撤销（可从配置备份恢复）" % name,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret1 != QMessageBox.Yes:
            return False
        ret2 = QMessageBox.question(
            self, "删除项目（2/2）",
            "二次确认：真的要删除项目「%s」吗？\n\n"
            "项目内角色/双人提示词、张数、启用状态与 LoRA 记忆都会从配置中移除；"
            "图片文件仍在出图目录中。" % name,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return ret2 == QMessageBox.Yes

    def _delete_project_at(self, index):
        """Remove one project after confirmation; shared by button, project dropdown and queue menu."""
        if not (0 <= index < len(self.projects)):
            return False
        if self.queue_running or (self.worker and self.worker.isRunning()):
            QMessageBox.information(self, "提示", "生成/队列运行中不能删除项目；可以先切换查看或编辑其他项目。")
            return False
        if len(self.projects) <= 1:
            QMessageBox.information(self, "提示", "至少保留一个项目。")
            return False
        if not self._confirm_delete_project(index):
            return False
        old_pidx = self.pidx
        name = self.projects[index]["name"]
        try:
            self.save_ui()
        except Exception:
            pass
        del self.projects[index]
        for prof in self.cfg["profiles"]:
            (prof.get("project_loras") or {}).pop(name, None)
        if index < old_pidx:
            self.pidx = old_pidx - 1
        elif index == old_pidx:
            self.pidx = min(index, len(self.projects) - 1)
        else:
            self.pidx = old_pidx
        self.pidx = max(0, min(self.pidx, len(self.projects) - 1))
        self.cfg["project"] = self.pidx
        self.chars = self.projects[self.pidx].get("characters", [])
        self._apply_project_run_settings(self.pidx)
        self.refresh_combo()
        self.load_char()
        self.update_lora_label()
        self.save_config()
        self.refresh_queue_list()
        if self.roles_panel.isVisible():
            if _is_multi_project(self.projects[self.pidx]):
                self.hide_roles_panel()
            else:
                try:
                    self.roles_panel.set_project(self.pidx)
                except Exception:
                    self.hide_roles_panel()
        self.append_log("已删除项目：%s（图片文件保留）" % name)
        return True

    def delete_project_by_index(self, index):
        return self._delete_project_at(index)

    def remove_char(self):
        self._delete_project_at(self.pidx)

    def _on_queue_delete_project(self, name):
        names = [str(p.get("name") or "") for p in self.projects]
        if name in names:
            self._delete_project_at(names.index(name))

    def clear_project_progress(self, prof_name, proj_name):
        try:
            path = auto_gen.STATE_PATH
            if not os.path.exists(path):
                return 0
            with open(path, "r", encoding="utf-8") as f:
                state = json.load(f)
            done = state.get("done", {})
            removed = 0
            for k in list(done.keys()):
                parts = k.split("|")
                if len(parts) == 4 and parts[0] == prof_name and parts[1] == proj_name:
                    del done[k]
                    removed += 1
            if removed:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(state, f, ensure_ascii=False, indent=2)
                os.replace(tmp, path)
            return removed
        except Exception as e:
            self.append_log("[警告] 清除断点失败：%s" % e)
            return 0

    def _remap_progress_for_reorder(self, project_name, mapping):
        try:
            path = auto_gen.STATE_PATH
            if not os.path.exists(path) or not mapping:
                return 0
            with open(path, "r", encoding="utf-8") as f:
                state = json.load(f)
            done = state.get("done", {})
            new_done = {}
            changed = 0
            for k, v in done.items():
                parts = k.split("|")
                if len(parts) == 4 and parts[1] == project_name:
                    try:
                        old_i = int(parts[2])
                    except Exception:
                        old_i = None
                    if old_i in mapping:
                        parts[2] = str(mapping[old_i])
                        k2 = "|".join(parts)
                        if k2 != k:
                            changed += 1
                        k = k2
                new_done[k] = v
            if changed:
                state["done"] = new_done
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(state, f, ensure_ascii=False, indent=2)
                os.replace(tmp, path)
            return changed
        except Exception as e:
            self.append_log("[警告] 调整人物进度映射失败：%s" % e)
            return 0

    def move_prompt_card(self, src, insert_index):
        if (self.worker and self.worker.isRunning()
                and self._current_project_name() == getattr(self, "_run_project", "")):
            QMessageBox.information(self, "提示", "当前正在运行的项目不能调整角色顺序；可以先切换去调整其他项目。")
            return
        if not (0 <= src < len(self.cards)):
            return
        self.save_ui()
        insert_index = max(0, min(int(insert_index), len(self.cards)))
        if insert_index > src:
            insert_index -= 1
        if insert_index == src:
            return
        old_order = list(self.chars)
        card = self.cards.pop(src)
        self.cards.insert(insert_index, card)
        self.cards_layout.removeWidget(card)
        self.cards_layout.insertWidget(insert_index, card)
        ch = self.chars.pop(src)
        self.chars.insert(insert_index, ch)
        for i, c in enumerate(self.cards):
            c.index = i
        new_pos = {id(c): i for i, c in enumerate(self.chars, 1)}
        mapping = {old_i: new_pos[id(c)] for old_i, c in enumerate(old_order, 1) if id(c) in new_pos}
        self.projects[self.pidx]["characters"] = self.chars
        self.save_config()
        moved = self._remap_progress_for_reorder(self.projects[self.pidx]["name"], mapping)
        self.append_log("人物顺序已调整：位置 %d → %d%s" % (
            src + 1, insert_index + 1, "，同步断点 %d 条" % moved if moved else ""))
        self._refresh_roles_panel()

    def open_library(self, image_path=None):
        if isinstance(image_path, bool):
            image_path = None
        try:
            win = self._ensure_lookup_page()
            win.refresh_filters()
            if isinstance(image_path, str) and image_path:
                win.inspect_path(image_path)
                win.tabs.setCurrentIndex(0)
            self.main_tabs.setCurrentWidget(self.lookup_page)
        except Exception as e:
            QMessageBox.warning(self, "查图", "打开查图页面失败：\n%s" % e)

    def jump_to_character(self, project_index, char_index):
        try:
            project_index = int(project_index)
            char_index = int(char_index)
        except Exception:
            return False
        if not (0 <= project_index < len(self.projects)):
            return False
        self._store_current_project_lora()
        self.save_ui()
        self._save_current_project_run_settings()
        self.pidx = project_index
        self.cfg["project"] = project_index
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(project_index)
        self.combo.blockSignals(False)
        self.chars = self.projects[project_index].get("characters", [])
        self._apply_project_run_settings(project_index)
        self.load_char()
        self.update_lora_label()
        self.save_config()
        if _is_multi_project(self.projects[project_index]) or _is_dual_project(self.projects[project_index]):
            if self.roles_panel.isVisible():
                self.hide_roles_panel()
            self.append_log("已跳转到%s项目 [%02d] %s" % (
                "双人" if _is_multi_project(self.projects[project_index]) else "双采样",
                project_index + 1, self.projects[project_index]["name"]))
            return True
        if 0 <= char_index < len(self.cards):
            card = self.cards[char_index]
            QTimer.singleShot(100, lambda c=card: self.scroll.ensureWidgetVisible(c, 60, 60))
        if self.roles_panel.isVisible():
            self.roles_panel.set_project(project_index)
        self.append_log("已跳转到项目 [%02d] %s / 人物 %d" % (
            project_index + 1, self.projects[project_index]["name"], char_index + 1))
        return True

    # ---------------- 项目角色（右侧栏） ----------------
    def _on_queue_item_clicked(self, item):
        if item is None:
            return
        name = item.data(Qt.UserRole)
        names = [str(p.get("name") or "") for p in self.projects]
        if name in names:
            self.show_project_roles(names.index(name))

    def show_project_roles(self, project_index):
        try:
            project_index = int(project_index)
        except Exception:
            return
        if not (0 <= project_index < len(self.projects)):
            return
        if _is_dual_project(self.projects[project_index]):
            self.hide_roles_panel()
            return
        try:
            self.save_ui()
        except Exception:
            pass
        self.roles_panel.set_project(project_index)
        if not self.roles_panel.isVisible():
            self.roles_panel.show()
            try:
                scr = self.screen().availableGeometry().width() if self.screen() else 1900
                target = min(int(scr), 1900)
                if self.width() < target:
                    self.resize(target, self.height())
                self.gen_split.setSizes([940, 390, 340])
            except Exception:
                pass

    def hide_roles_panel(self):
        try:
            self.roles_panel.hide()
            self.gen_split.setSizes([1000, 430, 0])
        except Exception:
            pass

    def _refresh_roles_panel(self):
        try:
            if getattr(self, "roles_panel", None) is not None and self.roles_panel.isVisible():
                if 0 <= self.pidx < len(self.projects) and _is_dual_project(self.projects[self.pidx]):
                    self.hide_roles_panel()
                    return
                self.roles_panel.refresh()
        except Exception:
            pass

    # ---------------- 双人项目：人物组 跑/不跑 + 张数（右侧面板） ----------------
    def set_multi_group_enabled(self, project_index, group_index, enabled, refresh_panel=True):
        try:
            proj = self.projects[int(project_index)]
            m = _multi_config(proj)
            g = m["groups"][int(group_index)]
            g["enabled"] = bool(enabled)
            _sync_multi_active(m)
        except Exception:
            return
        self.apply_multi_group_change(int(project_index), refresh_panel=refresh_panel)

    def set_multi_group_count(self, project_index, group_index, count, refresh_panel=True):
        try:
            proj = self.projects[int(project_index)]
            m = _multi_config(proj)
            g = m["groups"][int(group_index)]
            g["count"] = max(1, min(999, int(count)))
            _sync_multi_active(m)
        except Exception:
            return
        self.apply_multi_group_change(int(project_index), refresh_panel=refresh_panel)

    def apply_multi_group_change(self, project_index, refresh_panel=True):
        try:
            project_index = int(project_index)
        except Exception:
            return
        # Keep main multi editor in sync when the active group was changed from the side panel.
        if 0 <= project_index == self.pidx:
            try:
                m = _multi_config(self.projects[project_index])
                gi = max(0, min(int(m.get("active", 0) or 0), len(m["groups"]) - 1))
                g = m["groups"][gi]
                self._multi_loading = True
                try:
                    self.chk_multi_run.setChecked(bool(g.get("enabled", True)))
                    self.multi_count.setValue(max(1, int(g.get("count", 1) or 1)))
                finally:
                    self._multi_loading = False
                self._update_multi_group_label()
            except Exception:
                pass
        try:
            self.save_config()
        except Exception:
            pass
        self.refresh_queue_list()
        if refresh_panel:
            self._refresh_roles_panel()

    def set_character_enabled(self, project_index, char_index, enabled, refresh_panel=True):
        try:
            ch = self.projects[int(project_index)]["characters"][int(char_index)]
        except Exception:
            return
        ch["enabled"] = bool(enabled)
        self.apply_character_change(int(project_index), refresh_panel=refresh_panel)

    def set_character_count(self, project_index, char_index, count, refresh_panel=True):
        try:
            ch = self.projects[int(project_index)]["characters"][int(char_index)]
        except Exception:
            return
        ch["count"] = max(1, min(999, int(count)))
        self.apply_character_change(int(project_index), refresh_panel=refresh_panel)

    def apply_character_change(self, project_index, refresh_panel=True):
        try:
            project_index = int(project_index)
        except Exception:
            return
        # Keep the visible main-interface cards in sync when editing the current project.
        if project_index == self.pidx:
            chars = self.projects[project_index].get("characters", [])
            for i, ch in enumerate(chars):
                if i < len(self.cards):
                    self.cards[i].set_enabled(_char_enabled(ch))
                    self.cards[i].set_count(int(ch.get("count", 1) or 1))
                    self.cards[i].set_resolution(ch.get("width"), ch.get("height"))
        try:
            self.save_config()
        except Exception:
            pass
        self.refresh_queue_list()
        if refresh_panel:
            self._refresh_roles_panel()

    def on_card_enabled_changed(self, index, checked):
        if not (0 <= index < len(self.chars)):
            return
        self.chars[index]["enabled"] = bool(checked)
        if index < len(self.cards):
            self.cards[index]._apply_enabled_style()
        try:
            self.save_config()
        except Exception:
            pass
        self.refresh_queue_list()
        self._refresh_roles_panel()

    def on_card_count_changed(self, index, count):
        if not (0 <= index < len(self.chars)):
            return
        self.chars[index]["count"] = max(1, min(999, int(count)))
        try:
            self.save_config()
        except Exception:
            pass
        self.refresh_queue_list()
        self._refresh_roles_panel()

    def on_card_resolution_changed(self, index):
        if not (0 <= index < len(self.chars)) or not (0 <= index < len(self.cards)):
            return
        card = self.cards[index]
        self.chars[index]["width"] = _char_dimension(card.sp_w.value())
        self.chars[index]["height"] = _char_dimension(card.sp_h.value())
        try:
            self.save_config()
        except Exception:
            pass

    # ---------------- 项目队列 ----------------
    def _queue_lora_text(self, project_name):
        try:
            if self._project_name_is_dual(project_name):
                for p in self.projects:
                    if str(p.get("name") or "") == str(project_name or ""):
                        d = _dual_config(p)
                        names = []
                        for l in ((d.get("stage2") or {}).get("loras") or []):
                            n = str(l.get("name") or "")
                            if n.lower().endswith(".safetensors"):
                                n = n[:-len(".safetensors")]
                            names.append(n)
                        return "、".join(names) if names else "无"
            prof = self.cfg["profiles"][int(self.model_combo.currentIndex())]
            store = prof.get("project_loras") or {}
            if self._project_name_is_multi(project_name):
                loras = store.get(project_name)
                if loras is None and project_name == self._current_project_name():
                    loras = prof.get("loras") or []
            else:
                defaults = ensure_single_default_loras(prof)
                normal = store.get(project_name)
                if normal is None and project_name == self._current_project_name():
                    normal = split_single_defaults(prof.get("loras") or [], defaults)
                loras = merge_single_loras(defaults, normal or [])
            names = []
            for l in (loras or []):
                n = str(l.get("name") or "")
                if n.lower().endswith(".safetensors"):
                    n = n[:-len(".safetensors")]
                names.append(n)
            return "、".join(names) if names else "无"
        except Exception:
            return "无"

    def _project_job_count(self, proj):
        try:
            if _is_multi_project(proj):
                return _multi_job_count(proj)
            if _is_dual_project(proj):
                d = _dual_config(proj)
                st1 = d.get("stage1") or {}
                st2 = d.get("stage2") or {}
                if not str(st1.get("prompt") or "").strip():
                    return 0
                if not str(st2.get("prompt") or "").strip() and not str(st1.get("prompt") or "").strip():
                    return 0
                return max(1, int(d.get("count", 1) or 1))
            return sum(max(1, int(c.get("count", 1)))
                       for c in proj.get("characters", [])
                       if _char_enabled(c) and (c.get("prompt") or "").strip())
        except Exception:
            return 0

    def _queue_remaining_job_count(self):
        """Queued jobs in projects after the currently running one (not yet started)."""
        total = 0
        for i in self._queue_indices[self._queue_pos:]:
            if 0 <= i < len(self.projects):
                total += self._project_job_count(self.projects[i])
        return total

    def _set_queue_progress(self, done, total, label=None):
        try:
            total = max(0, int(total or 0))
            done = max(0, min(int(done or 0), total))
            self._queue_last_done = done
            self._queue_last_total = total
            self.queue_progress.setRange(0, total if total else 1)
            self.queue_progress.setValue(done if total else 0)
            if label is not None:
                self.lbl_queue_progress.setText(label)
        except Exception:
            pass

    def refresh_queue_list(self):
        old_order = []
        old_checked = set()
        for i in range(self.queue_list.count()):
            it = self.queue_list.item(i)
            name = it.data(Qt.UserRole)
            if name:
                old_order.append(name)
                if it.checkState() == Qt.Checked:
                    old_checked.add(name)
        first = not old_order
        names = [str(p.get("name") or "") for p in self.projects]
        order = [n for n in old_order if n in names]
        for n in names:
            if n not in order:
                order.append(n)
        if first:
            old_checked = {self._current_project_name()}
        self._queue_loading = True
        self.queue_list.blockSignals(True)
        self.queue_list.clear()
        for name in order:
            try:
                idx = names.index(name)
            except ValueError:
                continue
            proj = self.projects[idx]
            jobs = self._project_job_count(proj)
            lora = self._queue_lora_text(name)
            if _is_multi_project(proj):
                try:
                    ng = len(_multi_config(proj).get("groups") or [])
                except Exception:
                    ng = 0
                text = "[%02d] %s  ·  双人%d组/%d张  ·  LoRA: %s" % (idx + 1, name, ng, jobs, lora)
            elif _is_dual_project(proj):
                d = _dual_config(proj)
                try:
                    p1 = (self.cfg["profiles"][int((d.get("stage1") or {}).get("profile", 0))].get("name") or "?")
                except Exception:
                    p1 = "?"
                try:
                    p2 = (self.cfg["profiles"][int((d.get("stage2") or {}).get("profile", 0))].get("name") or "?")
                except Exception:
                    p2 = "?"
                text = "[%02d] %s  ·  双采样%d张  ·  %s→%s" % (idx + 1, name, jobs, p1, p2)
            else:
                active = sum(1 for c in proj.get("characters", [])
                             if _char_enabled(c) and (c.get("prompt") or "").strip())
                text = "[%02d] %s  ·  %d人/%d张  ·  LoRA: %s" % (idx + 1, name, active, jobs, lora)
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled)
            it.setCheckState(Qt.Checked if name in old_checked else Qt.Unchecked)
            it.setToolTip(text + "\n按住条目拖动可调整顺序；勾选后点“开始队列”")
            self.queue_list.addItem(it)
        self.queue_list.blockSignals(False)
        self._queue_loading = False
        self._update_queue_summary()

    def _on_queue_item_changed(self, item):
        if getattr(self, "_queue_loading", False) or getattr(self, "queue_running", False):
            return
        self._update_queue_summary()

    def _selected_queue_projects(self):
        names = [str(p.get("name") or "") for p in self.projects]
        out = []
        for i in range(self.queue_list.count()):
            it = self.queue_list.item(i)
            if it.checkState() != Qt.Checked:
                continue
            name = it.data(Qt.UserRole)
            if name in names:
                out.append(names.index(name))
        return out

    def _update_queue_summary(self):
        if getattr(self, "queue_running", False):
            return
        sel = self._selected_queue_projects()
        jobs = sum(self._project_job_count(self.projects[i]) for i in sel)
        if sel:
            self.lbl_queue_status.setText("已选 %d 个项目 / %d 张" % (len(sel), jobs))
            self._set_queue_progress(0, jobs, "全队列：0/%d（未开始）" % jobs)
        else:
            self.lbl_queue_status.setText("未选择项目")
            self._set_queue_progress(0, 0, "全队列：未选择")
        self.btn_queue_start.setEnabled(bool(sel))

    def queue_select_all(self):
        if getattr(self, "queue_running", False):
            return
        self.queue_list.blockSignals(True)
        for i in range(self.queue_list.count()):
            self.queue_list.item(i).setCheckState(Qt.Checked)
        self.queue_list.blockSignals(False)
        self._update_queue_summary()

    def queue_select_none(self):
        if getattr(self, "queue_running", False):
            return
        self.queue_list.blockSignals(True)
        for i in range(self.queue_list.count()):
            self.queue_list.item(i).setCheckState(Qt.Unchecked)
        self.queue_list.blockSignals(False)
        self._update_queue_summary()

    def _queue_plan(self, show_messages=True):
        """Validate current queue selection; returns (valid_indices, skipped_names) or None."""
        indices = self._selected_queue_projects()
        if not indices:
            if show_messages:
                QMessageBox.information(self, "项目队列", "请先勾选至少一个项目。")
            return None
        valid = []
        skipped = []
        for idx in indices:
            proj = self.projects[idx]
            if self._project_job_count(proj) > 0:
                valid.append(idx)
            else:
                skipped.append(proj.get("name") or "?")
        if not valid:
            if show_messages:
                QMessageBox.information(self, "项目队列", "选中的项目里没有可生成的提示词。")
            return None
        return valid, skipped

    def _update_queue_after_button(self):
        try:
            pending = bool(getattr(self, "_queue_after_current", False))
            if pending:
                self.btn_queue_after.setText("已安排·点击取消")
                self.btn_queue_after.setToolTip("已安排：当前生成结束后自动开始项目队列；点击取消")
            else:
                self.btn_queue_after.setText("结束后进行")
                self.btn_queue_after.setToolTip(
                    "当前生成结束后，自动开始跑已勾选的项目队列。\n"
                    "正在生成时点击 = 安排（再点一次取消）；当前没在生成时点击 = 立即开始队列；\n"
                    "按队列当前的勾选和顺序执行；切到每个项目时会自动用该项目自己的模型/预设分辨率/宽高/步数/CFG。")
        except Exception:
            pass

    def _cancel_queue_after(self, why=""):
        if not getattr(self, "_queue_after_current", False):
            return
        self._queue_after_current = False
        self._update_queue_after_button()
        if why:
            self.append_log("[结束后进行] 已取消：%s" % why)

    def start_queue_after_current(self):
        """Arm the queue to auto-start after the current generation; start now if idle."""
        if getattr(self, "queue_running", False):
            return
        if getattr(self, "_queue_after_current", False):
            self._cancel_queue_after("用户取消")
            return
        plan = self._queue_plan(show_messages=True)
        if plan is None:
            return
        valid, skipped = plan
        if self.worker and self.worker.isRunning():
            self._queue_after_current = True
            self._update_queue_after_button()
            self.append_log("—— 已安排：当前生成结束后自动开始项目队列（%d 个项目%s）；再点“已安排·点击取消”可取消 ——" % (
                len(valid), ("；将跳过空项目：" + "、".join(skipped)) if skipped else ""))
            return
        # Nothing running: "after current" is already now.
        self.start_queue()

    def _start_queue_after_current_now(self):
        """Auto-start path: wait for the previous worker thread to fully exit, then start queue."""
        if getattr(self, "queue_running", False):
            return
        if self.worker and self.worker.isRunning():
            QTimer.singleShot(100, self._start_queue_after_current_now)
            return
        self.start_queue(after_current=True)

    def start_queue(self, after_current=False):
        if self.queue_running:
            return
        if not after_current and self.worker and self.worker.isRunning():
            QMessageBox.information(self, "提示", "当前正在生成，先停止再开队列。")
            return
        plan = self._queue_plan(show_messages=True)
        if plan is None:
            return
        valid, skipped = plan
        self._cancel_queue_after("")
        self._store_current_project_lora()
        self.save_ui()
        self._save_current_project_run_settings()
        self._queue_indices = valid
        self._queue_pos = 0
        self._queue_base_done = 0
        self._queue_current_total = 0
        self._queue_current_done = 0
        total_jobs = sum(self._project_job_count(self.projects[i]) for i in valid)
        self._set_queue_progress(0, total_jobs, "全队列：0/%d（准备中）" % total_jobs)
        self.queue_running = True
        self._queue_abort = False
        self.btn_queue_start.setEnabled(False)
        self.btn_queue_after.setEnabled(False)
        self.btn_queue_stop.setEnabled(True)
        self.btn_queue_all.setEnabled(False)
        self.btn_queue_clear.setEnabled(False)
        self.queue_list.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.btn_add_project.setEnabled(False)
        self.btn_add_multi.setEnabled(False)
        self.btn_add_dual.setEnabled(False)
        self.btn_add_img2img.setEnabled(False)
        self.btn_add_local.setEnabled(False)
        self.btn_del_project.setEnabled(False)
        self.append_log("—— 项目队列开始：%d 个项目%s ——" % (
            len(valid), ("；跳过空项目：" + "、".join(skipped)) if skipped else ""))
        self.append_log("队列运行中：可以切换项目查看/编辑其他项目；队列顺序和增删项目已锁定。")
        self._start_next_queue_project()

    def _start_next_queue_project(self):
        if not self.queue_running:
            return
        if self._queue_pos >= len(self._queue_indices):
            self._finish_queue(True)
            return
        idx = self._queue_indices[self._queue_pos]
        self._queue_pos += 1
        if not (0 <= idx < len(self.projects)):
            self._finish_queue(False)
            return
        try:
            self._store_current_project_lora()
            self.save_ui()
            self._save_current_project_run_settings()
            self.pidx = idx
            self.cfg["project"] = idx
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(idx)
            self.combo.blockSignals(False)
            self.chars = self.projects[idx]["characters"]
            self._apply_project_run_settings(idx)
            self.load_char()
            self.update_lora_label()
            self.save_config()
        except Exception as e:
            self.append_log("[队列] 切换项目失败：%s" % e)
            self._finish_queue(False)
            return
        pname = self.projects[idx]["name"]
        if self.roles_panel.isVisible():
            if _is_multi_project(self.projects[idx]):
                self.hide_roles_panel()
            else:
                self.roles_panel.set_project(idx)
        self.lbl_queue_status.setText("队列运行中 %d/%d" % (self._queue_pos, len(self._queue_indices)))
        self._queue_current_total = self._project_job_count(self.projects[idx])
        self._queue_current_done = 0
        qtotal = self._queue_base_done + self._queue_current_total + self._queue_remaining_job_count()
        self._set_queue_progress(
            self._queue_base_done, qtotal,
            "全队列：%d/%d（第 %d/%d 个项目）" % (
                self._queue_base_done, qtotal, self._queue_pos, len(self._queue_indices)))
        self.append_log("—— 队列 %d/%d：项目 [%02d] %s ——" % (
            self._queue_pos, len(self._queue_indices), idx + 1, pname))
        try:
            prof = self.cfg["profiles"][int(self.model_combo.currentIndex())]
            self.append_log("项目预设：模型=%s / 预设分辨率=%s / 宽高=%d×%d / 步数=%d / CFG=%.2f" % (
                prof.get("name") or "?", self.cfg.get("preset_resolution") or "无",
                int(self.sp_w.value()), int(self.sp_h.value()),
                int(self.sp_steps.value()), float(self.sp_cfg.value())))
        except Exception:
            pass
        if not self.start_run():
            self._finish_queue(False)

    def _finish_queue(self, ok):
        final_done = self._queue_last_done
        final_total = self._queue_last_total
        if ok:
            final_done = final_total
        self.queue_running = False
        self._queue_abort = False
        self._queue_indices = []
        self._queue_pos = 0
        self._queue_base_done = 0
        self._queue_current_total = 0
        self._queue_current_done = 0
        self.btn_queue_start.setEnabled(True)
        self.btn_queue_after.setEnabled(True)
        self.btn_queue_stop.setEnabled(False)
        self.btn_queue_all.setEnabled(True)
        self.btn_queue_clear.setEnabled(True)
        self.queue_list.setEnabled(True)
        self._cancel_queue_after("")
        self._update_queue_after_button()
        self.btn_add_project.setEnabled(True)
        self.btn_add_multi.setEnabled(True)
        self.btn_add_dual.setEnabled(True)
        self.btn_add_img2img.setEnabled(True)
        self.btn_add_local.setEnabled(True)
        self.btn_del_project.setEnabled(True)
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.btn_force_stop.setEnabled(False)
        self.refresh_queue_list()
        self.lbl_queue_status.setText("队列完成" if ok else "队列已停止")
        self._set_queue_progress(
            final_done, final_total,
            ("全队列：完成 %d/%d" % (final_done, final_total)) if ok
            else ("全队列：已停止 %d/%d" % (final_done, final_total)))
        self.append_log("—— 项目队列%s ——" % ("完成" if ok else "已停止"))

    def stop_queue(self):
        if not self.queue_running:
            return
        self._queue_abort = True
        if self.worker and self.worker.isRunning():
            self.stop_run()
        else:
            self.queue_running = False
            self._finish_queue(False)

    # ---------------- 运行 ----------------
    def append_log(self, text):
        self.log_edit.appendPlainText(text)

    def collect_config(self):
        self.save_ui()
        cfg = copy.deepcopy(self.cfg)
        cfg["profile"] = int(self.model_combo.currentIndex())
        cfg["custom_output_dir"] = self.cfg.get("custom_output_dir", "")
        cfg["width"] = int(self.sp_w.value())
        cfg["height"] = int(self.sp_h.value())
        cfg["steps"] = int(self.sp_steps.value())
        cfg["cfg"] = float(self.sp_cfg.value())
        cur_prof = cfg["profiles"][cfg["profile"]]
        cur_prof["ui_width"] = cfg["width"]
        cur_prof["ui_height"] = cfg["height"]
        cur_prof["ui_steps"] = cfg["steps"]
        cur_prof["ui_cfg"] = cfg["cfg"]
        cur_prof.setdefault("engine", "sdxl")
        cfg["engine"] = profile_engine(cur_prof)
        cfg["resume"] = bool(self.chk_resume.isChecked())
        cfg["low_vram_launch"] = bool(self.chk_low_vram.isChecked())
        cfg["preset_resolution"] = str(self.combo_preset_res.currentText() or "无").strip()
        cfg["projects"] = copy.deepcopy(self.projects)
        cfg["project"] = int(self.pidx)
        # 兼容旧字段（给命令行脚本兜底）：只镜像当前项目
        cur = self.projects[self.pidx]
        cfg["characters"] = [{
            "name": cur["name"], "negative": "",
            "prompts": [{"prompt": c["prompt"], "negative": c["negative"],
                         "count": c["count"], "enabled": _char_enabled(c)}
                        for c in cur["characters"]],
        }]
        if 0 <= self.pidx < len(self.projects) and not getattr(self, "_project_settings_loading", False):
            pr = self.projects[self.pidx]
            pr["profile"] = int(cfg["profile"])
            pr["preset_resolution"] = str(cfg.get("preset_resolution") or "无").strip() or "无"
            pr["width"] = int(cfg["width"])
            pr["height"] = int(cfg["height"])
            pr["steps"] = int(cfg["steps"])
            pr["cfg"] = float(cfg["cfg"])
        return cfg

    def _img2img_defaults(self):
        """Default prompt/LoRA/source for the standalone Krea2 img2img dialog."""
        out = {"source": "", "prompt": "", "negative": "", "loras": [], "profiles": [],
               "profile": 0, "width": 1024, "height": 1024, "denoise": 0.30,
               "count": 1, "seed": "", "project_name": "", "out_dir": ""}
        try:
            self._store_current_project_lora()
            cfg = self.collect_config()
            profs = cfg.get("profiles") or []
            proj = cfg["projects"][int(cfg.get("project", 0))]
            pname = str(proj.get("name") or "")
            out["project_name"] = pname
            krea_opts = [(i, str(p.get("name") or "")) for i, p in enumerate(profs)
                         if profile_engine(p) == "krea2"]
            out["profiles"] = krea_opts
            if not krea_opts:
                return out
            cur_pi = max(0, min(int(cfg.get("profile", 0)), max(0, len(profs) - 1)))
            cur_prof = profs[cur_pi] if profs else {}
            krea_i = cur_pi if profile_engine(cur_prof) == "krea2" else krea_opts[0][0]
            out["profile"] = int(krea_i)
            kprof = profs[krea_i]
            prompt, negative, loras = "", "", []
            if _is_dual_project(proj):
                d = _dual_config(proj)
                s1 = d.get("stage1") or {}
                s2 = d.get("stage2") or {}
                prompt = str(s2.get("prompt") or s1.get("prompt") or "")
                negative = str(s2.get("negative") or s1.get("negative") or "")
                loras = copy.deepcopy(s2.get("loras") or s1.get("loras") or [])
            else:
                chars = [c for c in (proj.get("characters") or []) if isinstance(c, dict)]
                pick = None
                for c in chars:
                    if c.get("enabled", True) and str(c.get("prompt") or "").strip():
                        pick = c
                        break
                if pick is None and chars:
                    pick = chars[0]
                if pick:
                    prompt = str(pick.get("prompt") or "")
                    negative = str(pick.get("negative") or "")
                try:
                    if profile_engine(cur_prof) == "krea2" and pname:
                        defaults = ensure_single_default_loras(cur_prof)
                        normal = (cur_prof.get("project_loras") or {}).get(pname, [])
                        loras = merge_single_loras(defaults, normal)
                    else:
                        loras = _dual_default_loras(kprof, pname)
                except Exception:
                    loras = _dual_default_loras(kprof, pname)
            loras = filter_lora_entries(loras, kprof)
            try:
                avail = set(available_loras(kprof))
                loras = [l for l in loras if str(l.get("name") or "") in avail]
            except Exception:
                pass
            out["prompt"] = prompt
            out["negative"] = negative
            out["loras"] = copy.deepcopy(loras)
            out["width"] = max(64, min(8192, int(cfg.get("width", 1024) or 1024)))
            out["height"] = max(64, min(8192, int(cfg.get("height", 1024) or 1024)))
            comfy_out, target_out = effective_paths(cfg)
            out["out_dir"] = target_out
            # default source: newest full image in the output dir, skipping preview/thumb JPGs
            try:
                imgs = []
                fallback = []
                for fn in os.listdir(target_out):
                    if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                        p = os.path.join(target_out, fn)
                        if not os.path.isfile(p):
                            continue
                        item = (os.path.getmtime(p), p)
                        if ("预览" in fn) or ("preview" in fn.lower()) or ("_thumb" in fn.lower()):
                            fallback.append(item)
                        else:
                            imgs.append(item)
                if imgs:
                    out["source"] = sorted(imgs)[-1][1]
                elif fallback:
                    out["source"] = sorted(fallback)[-1][1]
            except Exception:
                pass
        except Exception as e:
            try:
                self.append_log("[图生图] 读取当前项目设置失败：%s" % e)
            except Exception:
                pass
        return out

    def open_img2img_dialog(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "图生图", "当前正在生成，先等它结束或停止后再开图生图。")
            return
        try:
            defaults = self._img2img_defaults()
            if not defaults.get("profiles"):
                QMessageBox.warning(self, "图生图", "当前配置里没有 Krea 2 环境，无法做 Krea 2 二采。")
                return
            dlg = Img2ImgDialog(self, self.cfg, defaults)
            if dlg.exec() != QDialog.Accepted or not dlg.result_data:
                return
            self.start_img2img_run(dlg.result_data)
        except Exception as e:
            QMessageBox.warning(self, "图生图", "打开图生图失败：%s" % e)

    def start_img2img_run(self, params):
        """Run standalone Krea2 img2img / 二采 for one source image."""
        if not isinstance(params, dict):
            return False
        try:
            self._store_current_project_lora()
            cfg = self.collect_config()
            proj = cfg["projects"][int(cfg.get("project", 0))]
            pname = str(proj.get("name") or "图生图")
            profs = cfg.get("profiles") or []
            pi = int(params.get("profile", cfg.get("profile", 0)))
            if not (0 <= pi < len(profs)):
                QMessageBox.warning(self, "图生图", "Krea 2 环境无效，请重新选择。")
                return False
            prof = profs[pi]
            if profile_engine(prof) != "krea2":
                QMessageBox.warning(self, "图生图", "图生图/二采只能使用 Krea 2 环境，请重新选择。")
                return False
            source = str(params.get("source") or "").strip()
            if not source or not os.path.isfile(source):
                QMessageBox.warning(self, "图生图", "原图不存在：\n%s" % source)
                return False
            prompt = str(params.get("prompt") or "").strip()
            negative = str(params.get("negative") or "").strip()
            try:
                denoise = max(0.0, min(1.0, float(params.get("denoise", 0.30))))
            except (TypeError, ValueError):
                denoise = 0.30
            w = max(64, min(8192, int(params.get("width", 1024) or 1024)))
            h = max(64, min(8192, int(params.get("height", 1024) or 1024)))
            cnt = max(1, min(20, int(params.get("count", 1) or 1)))
            seed_text = str(params.get("seed") or "").strip()
            seed_base = parse_seed_input(seed_text)
            if seed_text and seed_base is None:
                QMessageBox.warning(self, "种子", "种子必须是 0–2147483647 的整数；留空随机。")
                return False

            # Krea 2 graph config: same engine wiring as dual stage 2.
            scfg = copy.deepcopy(cfg)
            scfg["profile"] = pi
            scfg["server"] = prof.get("server", cfg.get("server", ""))
            scfg["engine"] = "krea2"
            scfg["krea_unet"] = str(prof.get("krea_unet") or prof.get("checkpoint") or "krea2_turbo_fp8.safetensors").strip()
            scfg["krea_clip"] = str(prof.get("krea_clip") or "qwen3vl_4b_fp8_scaled.safetensors").strip()
            scfg["krea_vae"] = str(prof.get("krea_vae") or "qwen_image_vae.safetensors").strip()
            scfg["krea_sampler"] = str(prof.get("krea_sampler") or "euler").strip() or "euler"
            scfg["krea_scheduler"] = str(prof.get("krea_scheduler") or "simple").strip() or "simple"
            scfg["sampler_name"] = scfg["krea_sampler"]
            scfg["scheduler"] = scfg["krea_scheduler"]
            scfg["checkpoint"] = str(prof.get("checkpoint") or scfg["krea_unet"])
            scfg["width"] = w
            scfg["height"] = h
            try:
                scfg["steps"] = max(1, min(150, int(prof.get("ui_steps") or 8)))
            except (TypeError, ValueError):
                scfg["steps"] = 8
            try:
                scfg["cfg"] = max(0.5, min(20.0, float(prof.get("ui_cfg") or 1.0)))
            except (TypeError, ValueError):
                scfg["cfg"] = 1.0
            scfg["denoise"] = denoise
            loras = []
            for l in filter_lora_entries(params.get("loras") or [], prof):
                nm = str(l.get("name") or "").strip()
                if not nm:
                    continue
                try:
                    st = float(l.get("strength", 0.8))
                except (TypeError, ValueError):
                    st = 0.8
                loras.append({"name": nm, "strength": st, "note": str(l.get("note") or "")})
            if loras:
                try:
                    avail = set(available_loras(prof))
                except Exception:
                    avail = set()
                miss = [x["name"] for x in loras if x["name"] not in avail]
                if miss:
                    self.append_log("[警告] Krea 2 环境找不到 LoRA，已跳过：%s" % ", ".join(miss))
                    loras = [x for x in loras if x["name"] not in miss]
            scfg["loras"] = loras

            if not self.ensure_comfyui(scfg, prof):
                QMessageBox.warning(self, "连不上 ComfyUI",
                                    "Krea 2（C盘 8188）连不上或启动失败；请检查启动脚本/端口。")
                return False
            # Avoid two model families fighting for the 8GB GPU (e.g. WAI on E:8189).
            target_server = str(scfg.get("server") or "").rstrip("/")
            for p in profs:
                srv = str(p.get("server") or "").rstrip("/")
                if srv and srv != target_server:
                    try:
                        auto_gen.free_server(srv)
                    except Exception:
                        pass

            comfy_out, target_out = effective_paths(cfg)
            try:
                os.makedirs(target_out, exist_ok=True)
            except Exception:
                pass
            stem = auto_gen.safe_name(os.path.splitext(os.path.basename(source))[0]) or "img"
            charname = ("二采_" + stem)[:32]
            prefix = "i2i_" + auto_gen.safe_name(pname)
            jobs = []
            for k in range(1, cnt + 1):
                jseed = pick_job_seed(seed_base, k)
                jobs.append({
                    "key": "img2img|%s|%s|%d" % (source, seed_base if seed_base is not None else "", k),
                    "char": pname, "pi": 1, "k": k, "count": cnt,
                    "charname": charname, "prefix": prefix, "source": source,
                    "prompt": prompt, "negative": negative, "loras": loras,
                    "profile_name": str(prof.get("name") or "Krea 2"),
                    "server": scfg["server"], "graph_cfg": scfg,
                    "denoise": denoise, "seed": jseed,
                })

            state = {"done": {}}
            self._run_mode = "img2img"
            self._run_profile = "图生图"
            self._run_project = pname
            self._force_clear = None
            self.stop_event = threading.Event()
            self.btn_start.setEnabled(False)
            self.btn_stop.setEnabled(True)
            self.btn_force_stop.setEnabled(True)
            self.btn_queue_start.setEnabled(False)
            self.btn_queue_after.setEnabled(not bool(getattr(self, "queue_running", False)))
            self.btn_add_project.setEnabled(False)
            self.btn_add_multi.setEnabled(False)
            self.btn_add_dual.setEnabled(False)
            self.btn_add_img2img.setEnabled(False)
            self.btn_add_local.setEnabled(False)
            self.btn_del_project.setEnabled(False)
            self.progress.setRange(0, len(jobs))
            self.progress.setValue(0)
            self.lbl_status.setText("生成中 0/%d" % len(jobs))
            self.append_log("—— 开始：图生图 / 二采（Krea 2 img2img）× %d 张 ——" % len(jobs))
            self.append_log("原图：%s" % source)
            self.append_log("Krea 2：%s | %d×%d | %d步 / CFG %.2f | denoise %.2f | LoRA %d个" % (
                prof.get("name", ""), w, h, scfg["steps"], scfg["cfg"], denoise, len(loras)))
            if prompt:
                self.append_log("提示词：%s" % prompt[:160].replace("\n", " "))
            self.append_log("出图目录：%s（不新建项目，不进项目队列）" % target_out)
            self.worker = Img2ImgWorker(cfg, state, jobs, self.stop_event, comfy_out, target_out)
            self.worker.sig_log.connect(self.append_log)
            self.worker.sig_job_seconds.connect(self._on_job_seconds)
            self.worker.sig_step_eta.connect(self._on_step_eta)
            self.worker.sig_progress.connect(self.on_progress)
            self.worker.sig_done.connect(self.on_generated)
            self._reset_run_eta(len(jobs))
            self.worker.start()
            return True
        except Exception as e:
            QMessageBox.warning(self, "图生图", "启动图生图失败：%s" % e)
            return False

    def open_local_redraw_dialog(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "局部重绘", "当前正在生成，先等它结束或停止后再开局部重绘。")
            return
        try:
            defaults = self._img2img_defaults()
            if not defaults.get("profiles"):
                QMessageBox.warning(self, "局部重绘", "当前配置里没有 Krea 2 环境，无法做局部重绘。")
                return
            dlg = LocalRedrawDialog(self, self.cfg, defaults)
            if dlg.exec() != QDialog.Accepted or not dlg.result_data:
                return
            self.start_local_redraw_run(dlg.result_data)
        except Exception as e:
            QMessageBox.warning(self, "局部重绘", "打开局部重绘失败：%s" % e)

    def start_local_redraw_run(self, params):
        """Run one 框选局部重绘 (crop -> Krea2 img2img -> feather paste back)."""
        if not isinstance(params, dict):
            return False
        try:
            self._store_current_project_lora()
            cfg = self.collect_config()
            proj = cfg["projects"][int(cfg.get("project", 0))]
            pname = str(proj.get("name") or "局部重绘")
            profs = cfg.get("profiles") or []
            pi = int(params.get("profile", cfg.get("profile", 0)))
            if not (0 <= pi < len(profs)):
                QMessageBox.warning(self, "局部重绘", "Krea 2 环境无效，请重新选择。")
                return False
            prof = profs[pi]
            if profile_engine(prof) != "krea2":
                QMessageBox.warning(self, "局部重绘", "局部重绘只能使用 Krea 2 环境，请重新选择。")
                return False
            source = str(params.get("source") or "").strip()
            if not source or not os.path.isfile(source):
                QMessageBox.warning(self, "局部重绘", "原图不存在：\n%s" % source)
                return False
            box = params.get("box") or []
            if not (isinstance(box, (list, tuple)) and len(box) >= 4):
                QMessageBox.warning(self, "局部重绘", "请先在图上框选要重绘的区域。")
                return False
            try:
                x, y, w, h = [int(v) for v in box[:4]]
            except (TypeError, ValueError):
                QMessageBox.warning(self, "局部重绘", "框选区域无效，请重新框选。")
                return False
            try:
                from PIL import Image as _Image
                with _Image.open(source) as _im:
                    ow, oh = _im.size
                x = max(0, min(ow - 1, x))
                y = max(0, min(oh - 1, y))
                w = max(16, min(w, ow - x))
                h = max(16, min(h, oh - y))
            except Exception:
                pass
            if w < 16 or h < 16:
                QMessageBox.warning(self, "局部重绘", "框选区域太小；请框大一点（至少 16×16）。")
                return False
            prompt = str(params.get("prompt") or "").strip()
            negative = str(params.get("negative") or "").strip()
            try:
                denoise = max(0.10, min(1.0, float(params.get("denoise", 0.60))))
            except (TypeError, ValueError):
                denoise = 0.60
            work = max(256, min(2048, int(params.get("working", 1024) or 1024)))
            cnt = max(1, min(10, int(params.get("count", 1) or 1)))
            try:
                run_steps = max(1, min(30, int(params.get("steps") or 8)))
            except (TypeError, ValueError):
                run_steps = 8
            seed_text = str(params.get("seed") or "").strip()
            seed_base = parse_seed_input(seed_text)
            if seed_text and seed_base is None:
                QMessageBox.warning(self, "种子", "种子必须是 0–2147483647 的整数；留空随机。")
                return False

            scfg = copy.deepcopy(cfg)
            scfg["profile"] = pi
            scfg["server"] = prof.get("server", cfg.get("server", ""))
            scfg["engine"] = "krea2"
            scfg["krea_unet"] = str(prof.get("krea_unet") or prof.get("checkpoint") or "krea2_turbo_fp8.safetensors").strip()
            scfg["krea_clip"] = str(prof.get("krea_clip") or "qwen3vl_4b_fp8_scaled.safetensors").strip()
            scfg["krea_vae"] = str(prof.get("krea_vae") or "qwen_image_vae.safetensors").strip()
            scfg["krea_sampler"] = str(prof.get("krea_sampler") or "euler").strip() or "euler"
            scfg["krea_scheduler"] = str(prof.get("krea_scheduler") or "simple").strip() or "simple"
            scfg["sampler_name"] = scfg["krea_sampler"]
            scfg["scheduler"] = scfg["krea_scheduler"]
            scfg["checkpoint"] = str(prof.get("checkpoint") or scfg["krea_unet"])
            scfg["width"] = w
            scfg["height"] = h
            try:
                scfg["steps"] = max(1, min(150, int(prof.get("ui_steps") or 8)))
            except (TypeError, ValueError):
                scfg["steps"] = 8
            try:
                scfg["cfg"] = max(0.5, min(20.0, float(prof.get("ui_cfg") or 1.0)))
            except (TypeError, ValueError):
                scfg["cfg"] = 1.0
            scfg["steps"] = run_steps
            scfg["denoise"] = denoise
            loras = []
            for l in filter_lora_entries(params.get("loras") or [], prof):
                nm = str(l.get("name") or "").strip()
                if not nm:
                    continue
                try:
                    st = float(l.get("strength", 0.8))
                except (TypeError, ValueError):
                    st = 0.8
                loras.append({"name": nm, "strength": st, "note": str(l.get("note") or "")})
            if loras:
                try:
                    avail = set(available_loras(prof))
                except Exception:
                    avail = set()
                miss = [x["name"] for x in loras if x["name"] not in avail]
                if miss:
                    self.append_log("[警告] Krea 2 环境找不到 LoRA，已跳过：%s" % ", ".join(miss))
                    loras = [x for x in loras if x["name"] not in miss]
            scfg["loras"] = loras

            if not self.ensure_comfyui(scfg, prof):
                QMessageBox.warning(self, "连不上 ComfyUI",
                                    "Krea 2（C盘 8188）连不上或启动失败；请检查启动脚本/端口。")
                return False
            target_server = str(scfg.get("server") or "").rstrip("/")
            for p in profs:
                srv = str(p.get("server") or "").rstrip("/")
                if srv and srv != target_server:
                    try:
                        auto_gen.free_server(srv)
                    except Exception:
                        pass

            comfy_out, target_out = effective_paths(cfg)
            try:
                os.makedirs(target_out, exist_ok=True)
            except Exception:
                pass
            stem = auto_gen.safe_name(os.path.splitext(os.path.basename(source))[0]) or "img"
            charname = ("局部重绘_" + stem)[:32]
            prefix = "local_" + auto_gen.safe_name(pname)
            jobs = []
            for k in range(1, cnt + 1):
                jseed = pick_job_seed(seed_base, k)
                jobs.append({
                    "key": "local|%s|%s|%d" % (source, seed_base if seed_base is not None else "", k),
                    "char": pname, "pi": 1, "k": k, "count": cnt,
                    "charname": charname, "prefix": prefix, "source": source,
                    "box": [x, y, w, h], "working": work,
                    "prompt": prompt, "negative": negative, "loras": loras,
                    "profile_name": str(prof.get("name") or "Krea 2"),
                    "server": scfg["server"], "graph_cfg": scfg,
                    "denoise": denoise, "seed": jseed,
                })

            state = {"done": {}}
            self._run_mode = "local_redraw"
            self._run_profile = "局部重绘"
            self._run_project = pname
            self._force_clear = None
            self.stop_event = threading.Event()
            self.btn_start.setEnabled(False)
            self.btn_stop.setEnabled(True)
            self.btn_force_stop.setEnabled(True)
            self.btn_queue_start.setEnabled(False)
            self.btn_queue_after.setEnabled(not bool(getattr(self, "queue_running", False)))
            self.btn_add_project.setEnabled(False)
            self.btn_add_multi.setEnabled(False)
            self.btn_add_dual.setEnabled(False)
            self.btn_add_img2img.setEnabled(False)
            self.btn_add_local.setEnabled(False)
            self.btn_del_project.setEnabled(False)
            self.progress.setRange(0, len(jobs))
            self.progress.setValue(0)
            self.lbl_status.setText("生成中 0/%d" % len(jobs))
            self.append_log("—— 开始：局部重绘（框选 Krea 2） × %d 张 ——" % len(jobs))
            try:
                _sc = float(work) / float(max(w, h))
                _tw = max(64, (max(64, int(round(w * _sc))) // 8) * 8)
                _th = max(64, (max(64, int(round(h * _sc))) // 8) * 8)
            except Exception:
                _tw, _th = w, h
            self.append_log("原图：%s | 框选：(%d,%d) %d×%d | 框内→%d×%d | denoise %.2f | LoRA %d个" % (
                source, x, y, w, h, _tw, _th, denoise, len(loras)))
            self.append_log("Krea 2：%s | %d步 / CFG %.2f | 框外像素保持原样" % (
                prof.get("name", ""), scfg["steps"], scfg["cfg"]))
            if prompt:
                self.append_log("框内提示词：%s" % prompt[:160].replace("\n", " "))
            self.append_log("出图目录：%s（不新建项目，不进项目队列）" % target_out)
            self.worker = LocalRedrawWorker(cfg, state, jobs, self.stop_event, comfy_out, target_out)
            self.worker.sig_log.connect(self.append_log)
            self.worker.sig_job_seconds.connect(self._on_job_seconds)
            self.worker.sig_step_eta.connect(self._on_step_eta)
            self.worker.sig_progress.connect(self.on_progress)
            self.worker.sig_done.connect(self.on_generated)
            self._reset_run_eta(len(jobs))
            self.worker.start()
            return True
        except Exception as e:
            QMessageBox.warning(self, "局部重绘", "启动局部重绘失败：%s" % e)
            return False

    def start_dual_run(self):
        """Run a dual-sampling project: stage1 t2i -> stage2 img2img, each with own profile."""
        cfg = self.collect_config()
        proj = cfg["projects"][int(cfg.get("project", 0))]
        pname = str(proj.get("name") or "双采样")
        d = _dual_config(proj)
        profs = cfg.get("profiles") or []
        comfy_out, target_out = effective_paths(cfg)
        stages = []
        stage1_prompt = ""
        stage1_negative = ""
        for key in ("stage1", "stage2"):
            sd = d.get(key) or {}
            try:
                pi = max(0, min(int(sd.get("profile", cfg.get("profile", 0))), max(0, len(profs) - 1)))
            except (TypeError, ValueError):
                pi = int(cfg.get("profile", 0))
            prof = profs[pi]
            engine = profile_engine(prof)
            scfg = copy.deepcopy(cfg)
            scfg["profile"] = pi
            scfg["server"] = prof.get("server", cfg.get("server", ""))
            scfg["engine"] = engine
            if engine == "anima":
                scfg["anima_unet"] = str(prof.get("anima_unet") or "anima-base-v1.0.safetensors").strip()
                scfg["anima_clip"] = str(prof.get("anima_clip") or "qwen_3_06b_base.safetensors").strip()
                scfg["anima_vae"] = str(prof.get("anima_vae") or "qwen_image_vae.safetensors").strip()
                scfg["checkpoint"] = str(prof.get("checkpoint") or scfg["anima_unet"])
                scfg["sampler_name"] = "er_sde"
                scfg["scheduler"] = "simple"
            elif engine == "krea2":
                scfg["krea_unet"] = str(prof.get("krea_unet") or prof.get("checkpoint") or "krea2_turbo_fp8.safetensors").strip()
                scfg["krea_clip"] = str(prof.get("krea_clip") or "qwen3vl_4b_fp8_scaled.safetensors").strip()
                scfg["krea_vae"] = str(prof.get("krea_vae") or "qwen_image_vae.safetensors").strip()
                scfg["krea_sampler"] = str(prof.get("krea_sampler") or "euler").strip() or "euler"
                scfg["krea_scheduler"] = str(prof.get("krea_scheduler") or "simple").strip() or "simple"
                scfg["sampler_name"] = scfg["krea_sampler"]
                scfg["scheduler"] = scfg["krea_scheduler"]
                scfg["checkpoint"] = str(prof.get("checkpoint") or scfg["krea_unet"])
            else:
                scfg["checkpoint"] = prof.get("checkpoint", scfg.get("checkpoint", ""))
                scfg["sampler_name"] = str(prof.get("sampler_name") or cfg.get("sampler_name") or "euler")
                scfg["scheduler"] = str(prof.get("scheduler") or cfg.get("scheduler") or "normal")
            # stage LoRAs, filtered to this environment's family; missing skipped
            loras = []
            for l in filter_lora_entries(sd.get("loras") or [], prof):
                nm = str(l.get("name") or "").strip()
                if not nm:
                    continue
                try:
                    st = float(l.get("strength", 0.8))
                except (TypeError, ValueError):
                    st = 0.8
                loras.append({"name": nm, "strength": st, "note": str(l.get("note") or "")})
            if loras:
                try:
                    avail = set(available_loras(prof))
                except Exception:
                    avail = set()
                miss = [x["name"] for x in loras if x["name"] not in avail]
                if miss:
                    self.append_log("[警告] %s 环境找不到 LoRA，已跳过：%s" % (prof.get("name", ""), ", ".join(miss)))
                    loras = [x for x in loras if x["name"] not in miss]
            scfg["loras"] = loras
            preset = str(sd.get("preset_resolution") or "无").strip() or "无"
            try:
                w = int(sd.get("width", cfg.get("width", 1024)) or 1024)
                h = int(sd.get("height", cfg.get("height", 1024)) or 1024)
            except (TypeError, ValueError):
                w, h = 1024, 1024
            if preset != "无":
                m = re.match(r"^\s*(\d+)\s*[×xX*]\s*(\d+)\s*$", preset)
                if m:
                    w, h = int(m.group(1)), int(m.group(2))
                else:
                    self.append_log("[提示] %s 预设分辨率无法识别，用自定义宽高：%s" % (key, preset))
            scfg["width"] = max(64, min(8192, w))
            scfg["height"] = max(64, min(8192, h))
            try:
                scfg["steps"] = max(1, min(150, int(sd.get("steps", cfg.get("steps", 20)) or 20)))
            except (TypeError, ValueError):
                scfg["steps"] = int(cfg.get("steps", 20) or 20)
            try:
                scfg["cfg"] = max(0.5, min(20.0, float(sd.get("cfg", 1.0) or 1.0)))
            except (TypeError, ValueError):
                scfg["cfg"] = 1.0
            try:
                scfg["denoise"] = max(0.0, min(1.0, float(sd.get("denoise", 1.0 if key == "stage1" else 0.45))))
            except (TypeError, ValueError):
                scfg["denoise"] = 1.0 if key == "stage1" else 0.45
            prom = str(sd.get("prompt") or "").strip()
            neg = str(sd.get("negative") or "").strip()
            if key == "stage1":
                stage1_prompt, stage1_negative = prom, neg
            else:
                if not prom:
                    prom = stage1_prompt
                if not neg:
                    neg = stage1_negative
            stages.append({"profile": pi, "profile_name": str(prof.get("name") or ""),
                           "server": scfg["server"], "graph_cfg": scfg,
                           "prompt": prom, "negative": neg, "loras": loras,
                           "width": scfg["width"], "height": scfg["height"],
                           "steps": scfg["steps"], "cfg": scfg["cfg"],
                           "denoise": scfg["denoise"], "preset_resolution": preset})
        if not stages[0]["prompt"]:
            QMessageBox.warning(self, "双采样", "① 首采的正面提示词不能为空，请点“双采样设置…”填写。")
            return False
        # Ensure both ComfyUI endpoints (may be C:8188 and E:8189).
        for i, s in enumerate(stages):
            if not self.ensure_comfyui(s["graph_cfg"], profs[s["profile"]]):
                QMessageBox.warning(self, "连不上 ComfyUI",
                                    "①/②阶段 %d 的 ComfyUI 连不上或启动失败（%s）。\n"
                                    "请检查对应环境的启动脚本/端口。" % (i + 1, s["profile_name"]))
                return False
        cnt = max(1, min(99, int(d.get("count", 1) or 1)))
        seed_text = str(d.get("seed") or "").strip()
        seed_base = parse_seed_input(seed_text)
        if seed_text and seed_base is None:
            QMessageBox.warning(self, "种子", "双采样种子必须是 0–2147483647 的整数；留空随机。")
            return False
        jobs = []
        for k in range(1, cnt + 1):
            jseed = pick_job_seed(seed_base, k)
            key = "dual|%s|%s|%d" % (pname, seed_base if seed_base is not None else "", k)
            jobs.append({"key": key, "char": pname, "pi": 1, "k": k, "count": cnt,
                         "charname": "双采样", "prefix": "%s_dual" % auto_gen.safe_name(pname),
                         "dual": True, "stages": stages, "seed": jseed,
                         "prompt": stages[1]["prompt"], "negative": stages[1]["negative"],
                         "loras": stages[1]["loras"]})
        for dd in (target_out,):
            try:
                os.makedirs(dd, exist_ok=True)
            except Exception:
                pass
        try:
            backup_config_file()
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.append_log("[警告] 保存配置失败：%s" % e)
        state = auto_gen.load_state(cfg) if cfg.get("resume", True) else {"done": {}}
        self._run_profile = "双采样"
        self._run_project = pname
        self._force_clear = None
        self.stop_event = threading.Event()
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_force_stop.setEnabled(True)
        self.btn_queue_start.setEnabled(False)
        self.btn_queue_after.setEnabled(not bool(getattr(self, "queue_running", False)))
        self.btn_add_project.setEnabled(False)
        self.btn_add_multi.setEnabled(False)
        self.btn_add_dual.setEnabled(False)
        self.btn_add_img2img.setEnabled(False)
        self.btn_add_local.setEnabled(False)
        self.btn_del_project.setEnabled(False)
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self.lbl_status.setText("生成中 0/%d" % len(jobs))
        self.append_log("—— 开始：%d 张双采样任务 ——" % len(jobs))
        self.append_log("项目：%s（双采样）" % pname)
        for i, s in enumerate(stages):
            self.append_log("%s：%s | %dx%d | %d步 / CFG %.2f | denoise %.2f | LoRA %d个" % (
                "①首采" if i == 0 else "②二采", s["profile_name"], s["width"], s["height"],
                s["steps"], s["cfg"], s["denoise"], len(s["loras"])))
        self.append_log("出图目录：%s" % target_out)
        self.worker = DualWorker(cfg, state, jobs, self.stop_event, comfy_out, target_out)
        self.worker.sig_log.connect(self.append_log)
        self.worker.sig_job_seconds.connect(self._on_job_seconds)
        self.worker.sig_step_eta.connect(self._on_step_eta)
        self.worker.sig_progress.connect(self.on_progress)
        self.worker.sig_done.connect(self.on_generated)
        self._reset_run_eta(len(jobs))
        self.worker.start()
        return True

    def start_run(self):
        proj0 = self.cfg["projects"][int(self.cfg.get("project", 0))]
        if _is_dual_project(proj0):
            return self.start_dual_run()
        self._store_current_project_lora()
        self._save_current_project_run_settings()
        cfg = self.collect_config()
        prof = pick_profile(cfg)
        cfg["server"] = prof.get("server", cfg["server"])
        engine = profile_engine(prof)
        cfg["engine"] = engine
        if engine == "anima":
            cfg["anima_unet"] = str(prof.get("anima_unet") or "anima-base-v1.0.safetensors").strip()
            cfg["anima_clip"] = str(prof.get("anima_clip") or "qwen_3_06b_base.safetensors").strip()
            cfg["anima_vae"] = str(prof.get("anima_vae") or "qwen_image_vae.safetensors").strip()
            cfg["checkpoint"] = str(prof.get("checkpoint") or cfg["anima_unet"])
        elif engine == "krea2":
            cfg["krea_unet"] = str(prof.get("krea_unet") or prof.get("checkpoint") or "krea2_turbo_fp8.safetensors").strip()
            cfg["krea_clip"] = str(prof.get("krea_clip") or "qwen3vl_4b_fp8_scaled.safetensors").strip()
            cfg["krea_vae"] = str(prof.get("krea_vae") or "qwen_image_vae.safetensors").strip()
            cfg["krea_sampler"] = str(prof.get("krea_sampler") or "euler").strip() or "euler"
            cfg["krea_scheduler"] = str(prof.get("krea_scheduler") or "simple").strip() or "simple"
            cfg["sampler_name"] = cfg["krea_sampler"]
            cfg["scheduler"] = cfg["krea_scheduler"]
            cfg["checkpoint"] = str(prof.get("checkpoint") or cfg["krea_unet"])
        else:
            cfg["checkpoint"] = prof.get("checkpoint", cfg["checkpoint"])
        # 预设分辨率优先于上方宽/高；选“无”则完全使用上方值。
        preset = str(cfg.get("preset_resolution") or "无").strip()
        if preset != "无":
            m = re.match(r"^\s*(\d+)\s*[×xX*]\s*(\d+)\s*$", preset)
            if m:
                cfg["width"] = int(m.group(1))
                cfg["height"] = int(m.group(2))
                self.append_log("预设分辨率：%s（优先于上方宽高）" % preset)
            else:
                self.append_log("[提示] 预设分辨率格式无法识别，使用上方宽高：%s" % preset)
        comfy_out, target_out = effective_paths(cfg)
        self._server = cfg["server"]

        # 只跑当前选中的项目（不同项目互不干扰）
        proj = cfg["projects"][int(cfg["project"])]
        pname = proj["name"]
        self._run_profile = prof.get("name", "")
        self._run_project = pname
        self._force_clear = None
        jobs = []
        is_multi = _is_multi_project(proj)
        if is_multi:
            m = _multi_config(proj)
            groups = m.get("groups") or []
            for gi, g in enumerate(groups, 1):
                if not g.get("enabled", True):
                    continue
                left = g.get("left") or {}
                right = g.get("right") or {}
                lp = str(left.get("prompt") or "").strip()
                rp = str(right.get("prompt") or "").strip()
                if not lp or not rp:
                    continue
                cnt = max(1, min(99, int(g.get("count", 1) or 1)))
                neg = str(g.get("negative") or "").strip() or str(cfg.get("negative") or "")
                lname = str(left.get("name") or "角色A").strip() or "角色A"
                rname = str(right.get("name") or "角色B").strip() or "角色B"
                charname = "%s×%s" % (lname, rname)
                scene = str(g.get("scene") or "").strip()
                full_prompt = ", ".join(p for p in (scene, lp, rp) if p)
                snap = copy.deepcopy(g)
                snap["group_index"] = gi
                snap["group_name"] = charname
                gseed_text = str(g.get("seed") or "").strip()
                gseed_base = parse_seed_input(gseed_text)
                if gseed_text and gseed_base is None:
                    QMessageBox.warning(self, "种子", "「%s」的种子必须是 0–2147483647 的整数；留空随机。" % charname)
                    return False
                for k in range(1, cnt + 1):
                    job_key = "%s|%s|m%d|%d" % (prof.get("name", ""), pname, gi, k)
                    if gseed_base is not None:
                        job_key += "|seed=%d" % gseed_base
                    jobs.append({
                        "key": job_key,
                        "char": pname, "pi": gi, "k": k, "count": cnt,
                        "charname": charname,
                        "prompt": full_prompt, "negative": neg,
                        "prefix": "%s_multi_%02d" % (auto_gen.safe_name(pname), gi),
                        "multi": snap,
                        "seed": pick_job_seed(gseed_base, k),
                    })
            if not jobs:
                QMessageBox.warning(
                    self, "双人项目",
                    "没有可生成的双人人物：请至少给一组勾选“跑”的人物填写左角色和右角色正面提示词；"
                    "共享场景可以只写 2girls, yuri, 互动。")
                return False
        else:
            for i, ch in enumerate(proj["characters"], 1):
                if not _char_enabled(ch):
                    continue
                if not ch["prompt"].strip():
                    continue
                cnt = max(1, int(ch["count"]))
                neg = ch["negative"].strip() or cfg["negative"]
                cname = ch.get("name") or ("人物%d" % i)
                cseed_text = str(ch.get("seed") or "").strip()
                cseed_base = parse_seed_input(cseed_text)
                if cseed_text and cseed_base is None:
                    QMessageBox.warning(self, "种子", "「%s」的种子必须是 0–2147483647 的整数；留空随机。" % cname)
                    return False
                cw = _char_dimension(ch.get("width"))
                chh = _char_dimension(ch.get("height"))
                job_w = cw if cw > 0 else int(cfg.get("width") or 0)
                job_h = chh if chh > 0 else int(cfg.get("height") or 0)
                for k in range(1, cnt + 1):
                    job_key = "%s|%s|%d|%d" % (prof.get("name", ""), pname, i, k)
                    if cseed_base is not None:
                        job_key += "|seed=%d" % cseed_base
                    jobs.append({
                        "key": job_key,
                        "char": pname, "pi": i, "k": k, "count": cnt,
                        "charname": cname,
                        "prompt": ch["prompt"].strip(), "negative": neg,
                        "prefix": "%s_%02d" % (auto_gen.safe_name(pname), i),
                        "seed": pick_job_seed(cseed_base, k),
                        "width": job_w, "height": job_h,
                    })

        if not jobs:
            QMessageBox.warning(self, "提示", "没有可生成的内容：请至少填一条正面提示词。")
            return False

        # Anima / Krea2 目前走单体 / 合并双人图；RS 采样器尚未验证兼容。
        if engine in ("anima", "krea2") and is_multi:
            modes = []
            for g in (_multi_config(proj).get("groups") or []):
                if not g.get("enabled", True):
                    continue
                if not (str((g.get("left") or {}).get("prompt") or "").strip()
                        and str((g.get("right") or {}).get("prompt") or "").strip()):
                    continue
                modes.append(str(g.get("mode") or "merged").strip().lower())
            if "rs" in modes:
                label = engine_display_name(engine)
                QMessageBox.warning(
                    self, label + " 模式",
                    "%s 当前只支持单人项目和双人“合并提示词”。\n\n"
                    "RS 区域采样/左右角色 LoRA 尚未验证与 %s 兼容。请把双人布局改成“合并提示词”，"
                    "或切回 SDXL / Illustrious 环境使用 RS 模式。" % (label, label))
                return False
            if "regional" in modes:
                self.append_log("[%s] 双人“左右分区（实验）”暂不支持，按合并提示词生成。" % engine_display_name(engine))

        # 先确认 ComfyUI 在不在；不在就自动启动
        if not self.ensure_comfyui(cfg, prof):
            QMessageBox.warning(self, "连不上 ComfyUI",
                                "自动启动 ComfyUI 失败。\n"
                                "请手动启动：C盘版双击 启动ComfyUI.lnk（8188），\n"
                                "E盘版双击 E:\\createpicture 里的 启动ComfyUI.lnk（8189）。")
            return False

        # LoRA：按当前环境校验，缺失的跳过（模型家族不匹配的条目不进入图）
        loras_sel = []
        for l in filter_lora_entries(prof.get("loras") or [], prof):
            name = str(l.get("name") or "").strip()
            if name:
                try:
                    st = float(l.get("strength", 0.8))
                except (TypeError, ValueError):
                    st = 0.8
                loras_sel.append({"name": name, "strength": st, "note": str(l.get("note") or "")})
        if loras_sel:
            avail = set(available_loras(prof))
            missing = [l["name"] for l in loras_sel if l["name"] not in avail]
            if missing:
                self.append_log("[警告] 当前环境找不到 LoRA，已跳过：%s" % ", ".join(missing))
                loras_sel = [l for l in loras_sel if l["name"] not in missing]
        cfg["loras"] = loras_sel

        # RS 区域采样：确认节点存在，并校验左右角色 LoRA（缺失时直接提示，避免提交后才报错）
        rs_groups = []
        if is_multi:
            for g in (_multi_config(proj).get("groups") or []):
                if not g.get("enabled", True):
                    continue
                if not (str((g.get("left") or {}).get("prompt") or "").strip()
                        and str((g.get("right") or {}).get("prompt") or "").strip()):
                    continue
                if str(g.get("mode") or "").strip().lower() == "rs":
                    rs_groups.append(g)
        if rs_groups:
            server = str(cfg.get("server") or "").rstrip("/")
            rs_ok = False
            try:
                rs_info = auto_gen.get_json(server + "/object_info/RSMultiCharacterSampler")
                rs_ok = bool(rs_info)
            except Exception:
                rs_ok = False
            if not rs_ok:
                QMessageBox.warning(
                    self, "RS 节点缺失",
                    "当前环境没有 RS MultiCharacter Sampler 节点。\n\n"
                    "E 盘 ComfyUI 需要安装 ComfyUI_RS_MultiCharacter_Sampler 并重启 ComfyUI；"
                    "C 盘环境未安装时请切换到 E 盘模型配置，或把该组布局改回“合并提示词”。")
                return False
            avail = set(available_loras(prof))
            missing = []
            for g in rs_groups:
                for side in ("left", "right"):
                    sd = g.get(side) if isinstance(g.get(side), dict) else {}
                    lname = str(sd.get("lora") or "").strip()
                    if lname and lname.lower() != "none" and lname not in avail:
                        missing.append(lname)
            if missing:
                QMessageBox.warning(
                    self, "角色 LoRA 缺失",
                    "RS 模式左右角色 LoRA 在当前环境找不到：\n\n%s\n\n"
                    "请到双人编辑器的“角色 LoRA”里重新选择，或把 LoRA 文件放到当前环境的 LoRA 目录。"
                    % "\n".join(sorted(set(missing))))
                return False

        # 出图目录准备
        for d in (comfy_out, target_out):
            try:
                os.makedirs(d, exist_ok=True)
            except Exception:
                pass

        # 保存配置，方便下次打开（先自动备份旧文件）
        try:
            backup_config_file()
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.append_log("[警告] 保存配置失败：%s" % e)

        state = auto_gen.load_state(cfg) if cfg.get("resume", True) else {"done": {}}

        self.stop_event = threading.Event()
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_force_stop.setEnabled(True)
        self.btn_queue_start.setEnabled(False)
        self.btn_queue_after.setEnabled(not bool(getattr(self, "queue_running", False)))
        self.btn_add_project.setEnabled(False)
        self.btn_add_multi.setEnabled(False)
        self.btn_add_dual.setEnabled(False)
        self.btn_add_img2img.setEnabled(False)
        self.btn_add_local.setEnabled(False)
        self.btn_del_project.setEnabled(False)
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self.lbl_status.setText("生成中 0/%d" % len(jobs))
        self.append_log("—— 开始：%d 张任务 ——" % len(jobs))
        self.append_log("模型：%s" % prof.get("name", ""))
        self.append_log("引擎：%s" % engine_display_name(engine))
        self.append_log("项目：%s%s" % (pname, "（双人）" if is_multi else ""))
        self.append_log("出图目录：%s" % target_out)
        if is_multi and rs_groups:
            rw, rh = auto_gen.rs_dimensions(cfg.get("width"), cfg.get("height"))
            if (int(cfg.get("width") or 0), int(cfg.get("height") or 0)) != (rw, rh):
                self.append_log("[RS] 宽高需为 16 的倍数：%d×%d → 实际按 %d×%d 生成" % (
                    int(cfg.get("width") or 0), int(cfg.get("height") or 0), rw, rh))
        if is_multi:
            mlog = _multi_config(proj)
            for gi, g in enumerate(mlog.get("groups") or [], 1):
                if not g.get("enabled", True):
                    continue
                if not (str((g.get("left") or {}).get("prompt") or "").strip()
                        and str((g.get("right") or {}).get("prompt") or "").strip()):
                    continue
                gmode = str(g.get("mode") or "merged").strip().lower()
                mode_txt = {"regional": "左右分区（实验）", "rs": "RS 区域采样"}.get(gmode, "合并提示词")
                compose_txt = {"side": "左右并排", "stack": "上下叠放"}.get(str(g.get("compose") or "auto"), "自动")
                self.append_log("双人人物%d：左 %s / 右 %s；布局 %s；构图 %s；左区 %d%%；场景权重 %.2f；张数 %d" % (
                    gi,
                    (g.get("left") or {}).get("name") or "角色A",
                    (g.get("right") or {}).get("name") or "角色B",
                    mode_txt, compose_txt,
                    int(round(float(g.get("split", 0.5)) * 100)),
                    float(g.get("global_strength", 0.8)),
                    int(g.get("count", 1) or 1)))
                if gmode == "rs":
                    gs_l = g.get("left") or {}
                    gs_r = g.get("right") or {}
                    self.append_log("  RS 角色 LoRA：左 %s ×%.2f；右 %s ×%.2f" % (
                        gs_l.get("lora") or "（无）", float(gs_l.get("lora_strength", 0.8) or 0),
                        gs_r.get("lora") or "（无）", float(gs_r.get("lora_strength", 0.8) or 0)))
            self.append_log("项目 LoRA 共享；RS 模式左右角色 LoRA 各自生效")
        if loras_sel:
            self.append_log("LoRA：%s" % "、".join("%s ×%.2f" % (l["name"], l["strength"]) for l in loras_sel))

        self.worker = GenerateWorker(cfg, state, jobs, self.stop_event, comfy_out, target_out)
        self.worker.sig_log.connect(self.append_log)
        self.worker.sig_job_seconds.connect(self._on_job_seconds)
        self.worker.sig_step_eta.connect(self._on_step_eta)
        self.worker.sig_progress.connect(self.on_progress)
        self.worker.sig_done.connect(self.on_generated)
        self._reset_run_eta(len(jobs))
        self.worker.start()
        return True

    @staticmethod
    def _fmt_eta_duration(seconds):
        secs = max(0, int(round(float(seconds or 0))))
        if secs < 3600:
            return "%02d:%02d" % (secs // 60, secs % 60)
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins, rest = divmod(rem, 60)
        return "%d天 %d小时 %d分钟 %d秒" % (days, hours, mins, rest)

    def _set_step_eta_text(self, text):
        try:
            self.progress.setFormat("%p% · 本图还要多久：" + str(text))
        except Exception:
            pass

    def _on_step_eta(self, remaining, value, max_value):
        try:
            rem = float(remaining)
            if rem <= -4:
                txt = "不可用"
            elif rem <= -3:
                txt = "已完成"
            elif rem <= -2:
                txt = "收尾中…"
            elif rem < 0:
                txt = "计算中…"
            else:
                txt = self._fmt_eta_duration(rem)
                if max_value and value:
                    txt += "（%d/%d 步）" % (int(value), int(max_value))
        except Exception:
            txt = "计算中…"
        self._set_step_eta_text(txt)

    def _reset_run_eta(self, total_jobs):
        self._run_started_at = time.time()
        self._run_finished_at = None
        self._run_total_jobs = int(total_jobs or 0)
        self._run_done_jobs = 0
        self._run_job_times = []
        self._set_step_eta_text("计算中…")
        self._eta_timer.start()
        self._update_eta_label()

    def _on_job_seconds(self, seconds):
        try:
            sec = float(seconds)
            if sec > 0:
                self._run_job_times.append(sec)
        except (TypeError, ValueError):
            pass
        self._update_eta_label()

    def _update_eta_label(self):
        try:
            if self._run_started_at is None:
                self.lbl_eta.setText("")
                return
            now = self._run_finished_at if self._run_finished_at is not None else time.time()
            elapsed = max(0.0, now - self._run_started_at)
            total = max(0, int(self._run_total_jobs or 0))
            done = max(0, min(total, int(self._run_done_jobs or 0)))
            remaining = max(0, total - done)
            avg = (sum(self._run_job_times) / len(self._run_job_times)) if self._run_job_times else None
            elapsed_txt = self._fmt_eta_duration(elapsed)
            if self._run_finished_at is not None:
                if remaining <= 0:
                    remain_txt = self._fmt_eta_duration(0)
                else:
                    remain_txt = "已停止"
            elif avg is None:
                remain_txt = "计算中…"
            else:
                remain_txt = self._fmt_eta_duration(remaining * avg)
            self.lbl_eta.setText("已进行 %s / 还剩 %s" % (elapsed_txt, remain_txt))
        except Exception:
            pass

    def _finish_run_eta(self):
        if self._run_started_at is None:
            return
        self._run_finished_at = time.time()
        self._eta_timer.stop()
        self._set_step_eta_text("—")
        self._update_eta_label()

    def on_progress(self, idx, total):
        self.progress.setValue(idx)
        self._run_done_jobs = int(idx)
        self._update_eta_label()
        self.lbl_status.setText("生成中 %d/%d" % (idx, total))
        self.update_stats_label()
        if getattr(self, "queue_running", False):
            self._queue_current_done = idx
            self._queue_current_total = total
            qdone = self._queue_base_done + idx
            qtotal = self._queue_base_done + total + self._queue_remaining_job_count()
            self._set_queue_progress(
                qdone, qtotal,
                "全队列：%d/%d（第 %d/%d 个项目）" % (
                    qdone, qtotal, self._queue_pos, len(self._queue_indices)))

    def on_generated(self, completed, files):
        force_clear = getattr(self, "_force_clear", None)
        self._force_clear = None
        if force_clear:
            prof_name, proj_name = force_clear
            removed = self.clear_project_progress(prof_name, proj_name)
            self.append_log("—— 已清除本项目断点 %d 条；下次将按当前提示词/LoRA 从头跑 ——" % removed)
            completed = False
        self._finish_run_eta()
        self.lbl_status.setText("生成完成" if completed else "已停止")
        self.append_log("—— 生成结束，新生成 %d 张 ——" % len(files))
        self.btn_stop.setEnabled(False)
        self.btn_force_stop.setEnabled(False)
        if getattr(self, "_queue_abort", False):
            self._finish_queue(False)
            return
        if getattr(self, "queue_running", False) and not completed:
            self._finish_queue(False)
            return

        if getattr(self, "queue_running", False):
            self._queue_base_done += max(0, int(self._queue_current_total or self.progress.value() or 0))
            self._queue_current_total = 0
            self._queue_current_done = 0
            QTimer.singleShot(80, self._start_next_queue_project)
        else:
            self.btn_start.setEnabled(True)
            self.btn_queue_start.setEnabled(True)
            self.btn_queue_after.setEnabled(True)
            self.btn_add_project.setEnabled(True)
            self.btn_add_multi.setEnabled(True)
            self.btn_add_dual.setEnabled(True)
            self.btn_add_img2img.setEnabled(True)
            self.btn_add_local.setEnabled(True)
            self.btn_del_project.setEnabled(True)
            self._run_mode = ""
            if getattr(self, "_queue_after_current", False):
                if completed and not force_clear:
                    self._queue_after_current = False
                    self._update_queue_after_button()
                    self.append_log("—— 当前生成结束，按“结束后进行”开始项目队列 ——")
                    QTimer.singleShot(80, self._start_queue_after_current_now)
                else:
                    self._cancel_queue_after("当前生成未正常完成")

    def _abort_comfy(self, server):
        try:
            auto_gen.post_json(server + "/interrupt", {})
        except Exception:
            pass
        try:
            auto_gen.post_json(server + "/queue", {"clear": True})
        except Exception:
            pass

    def stop_run(self):
        if not getattr(self, "queue_running", False):
            self._cancel_queue_after("用户停止当前生成")
            try:
                self.btn_queue_after.setEnabled(False)
            except Exception:
                pass
        if getattr(self, "queue_running", False):
            self.queue_running = False
            self._queue_abort = True
            self.btn_queue_stop.setEnabled(False)
            self.btn_queue_start.setEnabled(False)
            self.append_log("项目队列停止中（当前任务一并中断，完成后恢复按钮）...")
        self.stop_event.set()
        self.append_log("请求停止：中断当前任务并清空队列（保留断点进度）...")
        server = getattr(self, "_server", self.cfg["server"]).rstrip("/")
        self._abort_comfy(server)

    def force_stop_run(self):
        worker = getattr(self, "worker", None)
        if not (worker and worker.isRunning()):
            return
        ret = QMessageBox.question(
            self, "彻底停止",
            "将立即中断当前生成、清空 ComfyUI 队列，并清除当前项目（当前环境）的断点进度（不删除已经生成的图片）。\n\n"
            "下次点「开始生成」会重新读取当前最新的提示词和 LoRA，从头跑。\n\n确定彻底停止？")
        if ret != QMessageBox.Yes:
            return
        if not (worker and worker.isRunning()):
            return
        if not getattr(self, "queue_running", False):
            self._cancel_queue_after("用户彻底停止当前生成")
            try:
                self.btn_queue_after.setEnabled(False)
            except Exception:
                pass
        if getattr(self, "queue_running", False):
            self.queue_running = False
            self._queue_abort = True
            self.btn_queue_stop.setEnabled(False)
            self.btn_queue_start.setEnabled(False)
            self.append_log("项目队列停止中（当前项目任务中断，完成后恢复按钮）...")
        if getattr(self, "_run_mode", "") in ("img2img", "local_redraw"):
            self._force_clear = None
        else:
            self._force_clear = (getattr(self, "_run_profile", ""), getattr(self, "_run_project", ""))
        self.stop_event.set()
        self.append_log("彻底停止：中断当前任务、清空队列；完成后清除本项目断点...")
        server = getattr(self, "_server", self.cfg["server"]).rstrip("/")
        self._abort_comfy(server)
        self.btn_stop.setEnabled(False)
        self.btn_force_stop.setEnabled(False)
        self.lbl_status.setText("正在彻底停止...")

    def closeEvent(self, event):
        self.save_config()
        post = getattr(self, "post_win", None)
        if post is not None and post.is_busy():
            ret = QMessageBox.question(self, "退出", "后处理窗口还在运行，确定停止并退出？")
            if ret != QMessageBox.Yes:
                event.ignore()
                return
        if self.worker and self.worker.isRunning():
            ret = QMessageBox.question(self, "退出", "还在生成中，确定退出？已完成的图会保留。")
            if ret != QMessageBox.Yes:
                event.ignore()
                return
            self.stop_event.set()
            server = getattr(self, "_server", self.cfg["server"]).rstrip("/")
            self._abort_comfy(server)
            self.worker.wait(8000)
        self.shutdown_post()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    smoke = "--smoke" in sys.argv
    lock = _acquire_single_instance()
    if lock is False:
        QMessageBox.warning(
            None, "批量生图",
            "已经有一个「批量生图」窗口在运行。\n\n"
            "请先关闭旧窗口（包括旧版 exe），再打开这个窗口。\n"
            "同一时间只开一个窗口，避免配置被互相覆盖。")
        return 0
    app._instance_lock = lock
    if not smoke:
        try:
            backup_config_file()
        except Exception:
            pass
    win = MainWindow()
    win.show()
    if smoke:
        QTimer.singleShot(1500, app.quit)
    rc = app.exec()
    try:
        if lock:
            lock.unlock()
    except Exception:
        pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
