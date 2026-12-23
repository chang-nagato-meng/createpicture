# -*- coding: utf-8 -*-
"""Read/write per-image generation metadata (PNG prompt graph + sidecar JSON)."""
import hashlib
import io
import json
import os
import re
import time

from PIL import Image

SCHEMA_VERSION = 1
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def normalize_text(text):
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text).strip()).casefold()


def sidecar_path(image_path):
    return os.path.splitext(image_path)[0] + ".json"


def _load_json(path):
    with io.open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def _num(value, default=None):
    if value is None:
        return default
    try:
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    except Exception:
        return default


def _link_target(value):
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return str(value[0])
    return None


def _get_node(nodes, node_id):
    if node_id is None:
        return None
    return nodes.get(str(node_id))


def _text_of_node(node):
    if not isinstance(node, dict):
        return ""
    ins = node.get("inputs") or {}
    if "text" in ins and ins.get("text") is not None:
        return str(ins.get("text"))
    if "text_g" in ins or "text_l" in ins:
        return ", ".join(str(ins.get(k) or "") for k in ("text_g", "text_l")).strip(", ")
    return ""


def _text_from_link(nodes, link):
    target = _link_target(link)
    node = _get_node(nodes, target)
    if node is None:
        return ""
    # CLIPTextEncode commonly; also follow conditioning nodes if needed.
    if str(node.get("class_type", "")).startswith("CLIPTextEncode"):
        return _text_of_node(node)
    ins = node.get("inputs") or {}
    for key in ("conditioning", "conditioning_1", "conditioning_2", "positive", "negative"):
        if key in ins:
            text = _text_from_link(nodes, ins.get(key))
            if text:
                return text
    return _text_of_node(node)


def parse_comfy_graph(graph):
    """Extract prompt/negative/seed/model/loras/params from a ComfyUI API prompt graph."""
    result = {
        "prompt": "", "negative": "", "seed": None, "model": "",
        "loras": [],
        "params": {"width": None, "height": None, "steps": None, "cfg": None,
                   "sampler_name": "", "scheduler": "", "denoise": None},
        "checkpoint": "",
    }
    if not isinstance(graph, dict):
        return result
    nodes = {str(k): v for k, v in graph.items() if isinstance(v, dict)}
    if not nodes:
        return result

    sampler_ids = [nid for nid, n in nodes.items()
                   if str(n.get("class_type", "")) in ("KSampler", "KSamplerAdvanced")]
    sampler_ids.sort(key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x))
    sampler = nodes[sampler_ids[0]] if sampler_ids else None

    if sampler is not None:
        ins = sampler.get("inputs") or {}
        result["seed"] = _num(ins.get("seed", ins.get("noise_seed")))
        p = result["params"]
        p["steps"] = _num(ins.get("steps"))
        p["cfg"] = _num(ins.get("cfg"))
        p["sampler_name"] = str(ins.get("sampler_name") or "")
        p["scheduler"] = str(ins.get("scheduler") or "")
        p["denoise"] = _num(ins.get("denoise"), 1.0)
        result["prompt"] = _text_from_link(nodes, ins.get("positive"))
        result["negative"] = _text_from_link(nodes, ins.get("negative"))

        # latent size
        latent_node = _get_node(nodes, _link_target(ins.get("latent_image")))
        if latent_node is not None:
            li = latent_node.get("inputs") or {}
            p["width"] = _num(li.get("width"))
            p["height"] = _num(li.get("height"))

        # follow model chain: KSampler -> LoraLoader* -> Checkpoint
        loras_chain = []
        cur = _link_target(ins.get("model"))
        seen = set()
        while cur and cur in nodes and cur not in seen:
            seen.add(cur)
            node = nodes[cur]
            ct = str(node.get("class_type", ""))
            ni = node.get("inputs") or {}
            if ct in ("LoraLoader", "LoraLoaderModelOnly"):
                loras_chain.append(_lora_entry(ni))
                cur = _link_target(ni.get("model"))
            elif ct.startswith("CheckpointLoader"):
                result["model"] = str(ni.get("ckpt_name") or "")
                cur = None
                break
            elif ct in ("UNETLoader", "UnetLoaderGGUF"):
                result["model"] = str(ni.get("unet_name") or "")
                cur = None
                break
            else:
                cur = _link_target(ni.get("model"))
        if loras_chain:
            result["loras"] = list(reversed(loras_chain))

    # fallbacks for unusual graphs
    if not result["prompt"] or not result["negative"]:
        texts = []
        for nid in sorted(nodes, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x)):
            node = nodes[nid]
            if str(node.get("class_type", "")).startswith("CLIPTextEncode"):
                texts.append(_text_of_node(node))
        if not result["prompt"] and texts:
            result["prompt"] = texts[0]
        if not result["negative"] and len(texts) > 1:
            result["negative"] = texts[1]

    if not result["loras"]:
        found = []
        for nid in sorted(nodes, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x)):
            node = nodes[nid]
            if str(node.get("class_type", "")) in ("LoraLoader", "LoraLoaderModelOnly"):
                found.append(_lora_entry(node.get("inputs") or {}))
        result["loras"] = found

    if not result["model"]:
        for nid in sorted(nodes, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x)):
            node = nodes[nid]
            if str(node.get("class_type", "")).startswith("CheckpointLoader"):
                result["model"] = str((node.get("inputs") or {}).get("ckpt_name") or "")
                break
            if str(node.get("class_type", "")) in ("UNETLoader", "UnetLoaderGGUF"):
                result["model"] = str((node.get("inputs") or {}).get("unet_name") or "")
                break

    if result["params"]["width"] is None or result["params"]["height"] is None:
        for node in nodes.values():
            if str(node.get("class_type", "")) == "EmptyLatentImage":
                li = node.get("inputs") or {}
                result["params"]["width"] = _num(li.get("width"))
                result["params"]["height"] = _num(li.get("height"))
                break

    result["checkpoint"] = result["model"]
    return result


def _lora_entry(inputs):
    strength = inputs.get("strength_model", inputs.get("strength"))
    strength_clip = inputs.get("strength_clip")
    entry = {"name": str(inputs.get("lora_name") or ""), "strength": _num(strength)}
    if strength_clip is not None:
        entry["strength_clip"] = _num(strength_clip)
    return entry


def read_png_prompt(image_path):
    try:
        with Image.open(image_path) as im:
            raw = (im.info or {}).get("prompt")
            if raw is None:
                return None
            if isinstance(raw, (dict, list)):
                return raw
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", "ignore")
            return json.loads(raw)
    except Exception:
        return None


def _filename_hints(image_path, projects=None):
    """Best-effort project/character hints from the filename."""
    base = os.path.basename(image_path)
    out = {}
    m = re.match(r"^(\d{2,})_(.+)_(\d{3,})\.[A-Za-z0-9]+$", base)
    if m:
        pno = int(m.group(1))
        out["project"] = {"index": pno, "name": ""}
        out["character"] = {"name": m.group(2), "index": None, "k": int(m.group(3))}
        if projects and 1 <= pno <= len(projects):
            out["project"]["name"] = str(projects[pno - 1].get("name") or "")
    else:
        m = re.match(r"^(.+?)_(\d{2})_(\d{5,})(?:__\d+)?\.[A-Za-z0-9]+$", base)
        if m:
            out["project"] = {"index": None, "name": m.group(1)}
            out["character"] = {"index": int(m.group(2)), "name": "", "k": None}
            if projects:
                for proj in projects:
                    if str(proj.get("name") or "") == m.group(1):
                        chars = proj.get("characters") or []
                        ci = int(m.group(2))
                        if 0 < ci <= len(chars):
                            out["character"]["name"] = str(chars[ci - 1].get("name") or "")
                        break
    return out


def _empty_meta(image_path):
    return {
        "schema": SCHEMA_VERSION,
        "image": os.path.basename(image_path),
        "prompt": "", "negative": "", "seed": None, "model": "",
        "profile": "", "loras": [],
        "params": {"width": None, "height": None, "steps": None, "cfg": None,
                   "sampler_name": "", "scheduler": "", "denoise": None},
        "project": None, "character": None,
        "created_at": "", "comfy_prompt_id": "", "source": "none",
        "_source": "none",
    }


def _normalize_meta(meta, image_path, source, projects=None):
    base = _empty_meta(image_path)
    if isinstance(meta, dict):
        for k, v in meta.items():
            if not k.startswith("_"):
                base[k] = v
        base["_source"] = source
        base["source"] = meta.get("source") or source
        if not isinstance(base.get("params"), dict):
            base["params"] = {}
        if not isinstance(base.get("loras"), list):
            base["loras"] = []
        if not base.get("image"):
            base["image"] = os.path.basename(image_path)
    if not base.get("project") or not base.get("character"):
        hints = _filename_hints(image_path, projects)
        if not base.get("project") and hints.get("project"):
            base["project"] = hints["project"]
        if not base.get("character") and hints.get("character"):
            base["character"] = hints["character"]
    return base


def read_image_meta(image_path, projects=None):
    """Read sidecar if present, otherwise parse ComfyUI PNG metadata. Never raises."""
    if not image_path or not os.path.exists(image_path):
        return _empty_meta(image_path or "")
    sp = sidecar_path(image_path)
    if os.path.exists(sp):
        try:
            meta = _load_json(sp)
            if isinstance(meta, dict):
                return _normalize_meta(meta, image_path, "sidecar", projects)
        except Exception:
            pass
    if image_path.lower().endswith(".png"):
        graph = read_png_prompt(image_path)
        if graph is not None:
            parsed = parse_comfy_graph(graph)
            parsed["source"] = "png"
            parsed["_source"] = "png"
            parsed["image"] = os.path.basename(image_path)
            return _normalize_meta(parsed, image_path, "png", projects)
    return _normalize_meta({}, image_path, "none", projects)


def _rs_dim(v):
    try:
        iv = int(v)
    except (TypeError, ValueError):
        return None
    return max(64, min(4096, ((iv + 8) // 16) * 16))


def build_run_meta(cfg, job, seed, prompt_id, image_path, profile_name=None):
    """Metadata from the actual run/job snapshot, written by GenerateWorker."""
    project = {
        "index": int(cfg.get("project", 0)) + 1,
        "name": str(job.get("char") or ""),
    }
    character = {
        "index": int(job.get("pi") or 0),
        "name": str(job.get("charname") or ""),
        "k": job.get("k"),
        "count": job.get("count"),
    }
    multi = job.get("multi") if isinstance(job.get("multi"), dict) else None
    if multi:
        participants = []
        for side in ("left", "right"):
            sd = multi.get(side) if isinstance(multi.get(side), dict) else {}
            participants.append(str(sd.get("name") or ""))
        character["participants"] = participants
        character["mode"] = "multi"
    if not profile_name:
        try:
            profs = cfg.get("profiles") or []
            pi = int(cfg.get("profile", 0))
            if 0 <= pi < len(profs):
                profile_name = str(profs[pi].get("name") or "")
        except Exception:
            profile_name = ""
    loras = []
    for l in (cfg.get("loras") or []):
        loras.append({"name": str(l.get("name") or ""),
                      "strength": _num(l.get("strength"), 0.0)})
    # RS 模式下左右角色 LoRA 也实际生效，写入顶层 loras 以便图库按 LoRA 搜索。
    if multi and str(multi.get("mode") or "").strip().lower() == "rs":
        seen_lora = {(str(x.get("name") or ""), _num(x.get("strength"), 0.0)) for x in loras}
        for side in ("left", "right"):
            sd = multi.get(side) if isinstance(multi.get(side), dict) else {}
            lname = str(sd.get("lora") or "").strip()
            if not lname or lname.lower() == "none":
                continue
            lst = _num(sd.get("lora_strength"), 0.8)
            if (lname, lst) in seen_lora:
                continue
            loras.append({"name": lname, "strength": lst, "role": side})
            seen_lora.add((lname, lst))
    meta_width = cfg.get("width")
    meta_height = cfg.get("height")
    if multi and str(multi.get("mode") or "").strip().lower() == "rs":
        meta_width = _rs_dim(meta_width)
        meta_height = _rs_dim(meta_height)
    sampler_name = str(cfg.get("sampler_name") or "euler_ancestral")
    scheduler = str(cfg.get("scheduler") or "normal")
    if str(cfg.get("engine") or "sdxl").strip().lower() == "anima":
        # Anima graph always uses ER-SDE + simple, independent of the UI's
        # SDXL defaults; avoid recording SDXL sampler values in sidecars.
        sampler_name = "er_sde"
        scheduler = "simple"
    params = {
        "width": _num(meta_width),
        "height": _num(meta_height),
        "steps": _num(cfg.get("steps")),
        "cfg": _num(cfg.get("cfg")),
        "sampler_name": sampler_name,
        "scheduler": scheduler,
        "denoise": 1.0,
    }
    return {
        "schema": SCHEMA_VERSION,
        "created_at": now_str(),
        "image": os.path.basename(image_path),
        "project": project,
        "character": character,
        "prompt": str(job.get("prompt") or ""),
        "negative": str(job.get("negative") or ""),
        "seed": _num(seed),
        "model": str(cfg.get("checkpoint") or ""),
        "checkpoint": str(cfg.get("checkpoint") or ""),
        "profile": profile_name or "",
        "loras": loras,
        "params": params,
        "comfy_prompt_id": str(prompt_id or ""),
        "source": "createpicture",
        "multi": multi or None,
    }


def write_sidecar(image_path, meta, overwrite=True):
    """Atomically write <image-stem>.json next to the image."""
    sp = sidecar_path(image_path)
    if not overwrite and os.path.exists(sp):
        return sp
    clean = {k: v for k, v in (meta or {}).items() if not k.startswith("_")}
    clean.setdefault("schema", SCHEMA_VERSION)
    clean["image"] = os.path.basename(image_path)
    clean["updated_at"] = now_str()
    tmp = sp + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    os.replace(tmp, sp)
    return sp


def sha256_file(path, chunk=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def project_char_labels(meta):
    proj = meta.get("project") or {}
    ch = meta.get("character") or {}
    pno = proj.get("index")
    pname = proj.get("name") or ""
    cname = ch.get("name") or ""
    cidx = ch.get("index")
    parts = []
    if pname or pno:
        parts.append("项目 " + (("[%02d] " % pno) if pno else "") + pname)
    if cname or cidx:
        parts.append("人物 " + cname + (("（#%s）" % cidx) if cidx else ""))
    return " / ".join(parts)
