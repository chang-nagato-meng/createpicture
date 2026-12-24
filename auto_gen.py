# -*- coding: utf-8 -*-
"""
批量生图（命令行版）
================================

用法：
  1. 先启动 ComfyUI（黑色窗口开着）
  2. 编辑 同目录的「配置.json」：人物、提示词、张数
  3. 双击「双击-批量生图.bat」

命令行的特殊开关：
  python auto_gen.py --test      快速自测（每组只出1张、512x512、8步，不写进度）

说明：
  - 进度记录在「批量进度.json」，中断后重跑会自动跳过已完成的图
  - 生成完的图都在 ComfyUI\\ComfyUI\\output
"""

import base64
import json
import os
import random
import re
import shutil
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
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
    cfg.setdefault("loras", [])   # [{"name": "...safetensors", "strength": 0.8}, ...]
    cfg.setdefault("characters", [])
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


def post_no_content(url, payload, timeout=60):
    """POST JSON and ignore the response body (ComfyUI /free returns empty 200)."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()
    return True


def upload_image(server, path, upload_name=None):
    """Upload a local image to ComfyUI's input directory; returns the input name.

    Used by the dual-sampling pipeline to hand stage-1 output to a possibly
    different ComfyUI (C:8188 Krea2 / E:8189 WAI) as stage-2 LoadImage input.
    """
    server = str(server or "").rstrip("/")
    name = upload_name or ("dual_%s%s" % (uuid.uuid4().hex[:12], os.path.splitext(path)[1] or ".png"))
    boundary = "----cp" + uuid.uuid4().hex
    with open(path, "rb") as f:
        data = f.read()
    head = (
        "--%s\r\nContent-Disposition: form-data; name=\"image\"; filename=\"%s\"\r\n"
        "Content-Type: image/png\r\n\r\n" % (boundary, name)
    ).encode("utf-8")
    tail = (
        "\r\n--%s\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n"
        "--%s--\r\n" % (boundary, boundary)
    ).encode("utf-8")
    req = urllib.request.Request(
        server + "/upload/image", data=head + data + tail,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=120) as r:
        resp = json.loads(r.read().decode("utf-8"))
    return str(resp.get("name") or name)


def fetch_image_bytes(server, filename, subfolder="", folder_type="output"):
    """Fetch an output image from a ComfyUI server via /view."""
    server = str(server or "").rstrip("/")
    q = urllib.parse.urlencode({
        "filename": filename, "subfolder": subfolder or "", "type": folder_type or "output",
    })
    with urllib.request.urlopen(server + "/view?" + q, timeout=120) as r:
        return r.read()


def free_server(server):
    """Ask a ComfyUI server to unload models/free VRAM; never raises."""
    try:
        post_no_content(str(server or "").rstrip("/") + "/free",
                        {"unload_models": True, "free_memory": True}, timeout=30)
        return True
    except Exception:
        return False


class ComfyProgressWS:
    """Small stdlib-only WebSocket client for ComfyUI progress events.

    ComfyUI sends JSON text frames on /ws?clientId=...; this reads just enough
    of RFC6455 to surface {"type":"progress","data":{...}} without adding a
    third-party dependency. It ignores binary preview frames.
    """

    def __init__(self, server, client_id):
        u = urllib.parse.urlparse(str(server or "").strip())
        self.host = u.hostname or "127.0.0.1"
        self.port = u.port or (443 if u.scheme == "https" else 80)
        self.secure = (u.scheme == "https")
        self.client_id = str(client_id or "")
        self.sock = None
        self.buf = bytearray()
        self.closed = True
        self._frag_opcode = None
        self._frag_data = bytearray()

    def connect(self):
        sock = socket.create_connection((self.host, self.port), timeout=3)
        if self.secure:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = "/ws?clientId=" + urllib.parse.quote(self.client_id, safe="")
        req = (
            "GET %s HTTP/1.1\r\n"
            "Host: %s:%d\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        ) % (path, self.host, self.port, key)
        sock.sendall(req.encode("ascii"))
        sock.settimeout(3)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed")
            data += chunk
        head, rest = data.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status and not status.endswith(b" 101"):
            sock.close()
            raise RuntimeError("WebSocket handshake failed: %r" % status[:120])
        self.sock = sock
        self.buf = bytearray(rest)
        self.closed = False
        return True

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
        self.sock = None
        self.closed = True

    def _ensure(self, n, deadline):
        while len(self.buf) < n:
            if self.closed or self.sock is None:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                self.sock.settimeout(max(0.01, remaining))
                chunk = self.sock.recv(4096)
            except socket.timeout:
                return False
            except OSError:
                self.closed = True
                return False
            if not chunk:
                self.closed = True
                return False
            self.buf.extend(chunk)
        return True

    def _send_control(self, opcode, payload=b""):
        if self.closed or self.sock is None:
            return
        data = bytes(payload or b"")
        mask = os.urandom(4)
        header = bytes([0x80 | opcode, 0x80 | len(data)]) + mask
        masked = bytes(data[i] ^ mask[i % 4] for i in range(len(data)))
        try:
            self.sock.sendall(header + masked)
        except OSError:
            self.closed = True

    def recv_json(self, timeout=0.2):
        if self.closed or self.sock is None:
            return None
        deadline = time.monotonic() + max(0.0, float(timeout or 0.0))
        while True:
            if not self._ensure(2, deadline):
                return None
            b1, b2 = self.buf[0], self.buf[1]
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            off = 2
            if length == 126:
                if not self._ensure(4, deadline):
                    return None
                length = int.from_bytes(self.buf[2:4], "big")
                off = 4
            elif length == 127:
                if not self._ensure(10, deadline):
                    return None
                length = int.from_bytes(self.buf[2:10], "big")
                off = 10
            mask = None
            if masked:
                if not self._ensure(off + 4, deadline):
                    return None
                mask = bytes(self.buf[off:off + 4])
                off += 4
            total = off + length
            if not self._ensure(total, deadline):
                return None
            payload = bytes(self.buf[off:total])
            del self.buf[:total]
            if masked and mask:
                payload = bytes(payload[i] ^ mask[i % 4] for i in range(len(payload)))
            if opcode == 8:
                self.close()
                return None
            if opcode == 9:
                self._send_control(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 2:
                # Binary messages are preview images, not step progress.
                continue
            if opcode == 1:
                if not fin:
                    self._frag_opcode = 1
                    self._frag_data.extend(payload)
                    continue
                data = payload
                if self._frag_data:
                    self._frag_data.extend(payload)
                    data = bytes(self._frag_data)
                    self._frag_data.clear()
                    self._frag_opcode = None
                try:
                    return json.loads(data.decode("utf-8"))
                except Exception:
                    continue
            if opcode == 0:
                if not fin:
                    self._frag_data.extend(payload)
                    continue
                self._frag_data.extend(payload)
                data = bytes(self._frag_data)
                self._frag_data.clear()
                op = self._frag_opcode
                self._frag_opcode = None
                if op == 1:
                    try:
                        return json.loads(data.decode("utf-8"))
                    except Exception:
                        continue
                continue


def apply_img2img_nodes(graph, cfg, init_image, vae_ref, latent_ref):
    """Add LoadImage -> ImageScale -> VAEEncode and return the new latent ref.

    If init_image is falsy, keep the existing empty-latent reference. Stage 2
    of the dual workflow uses this so its output resolution can differ from
    stage 1 (the stage-1 image is scaled to stage-2 width/height first).
    """
    if not init_image:
        return latent_ref
    graph["20"] = {"class_type": "LoadImage",
                   "inputs": {"image": init_image}}
    graph["21"] = {"class_type": "ImageScale",
                   "inputs": {"image": ["20", 0], "upscale_method": "lanczos",
                              "width": int(cfg.get("width") or 1024),
                              "height": int(cfg.get("height") or 1024),
                              "crop": "center"}}
    graph["22"] = {"class_type": "VAEEncode",
                   "inputs": {"pixels": ["21", 0], "vae": vae_ref}}
    return ["22", 0]


def _run_denoise(cfg, init_image):
    if not init_image:
        return 1.0
    try:
        return max(0.0, min(1.0, float(cfg.get("denoise", 1.0))))
    except (TypeError, ValueError):
        return 1.0


def build_graph(cfg, prompt, negative, seed, prefix, init_image=None):
    engine = str(cfg.get("engine") or "sdxl").strip().lower()
    if engine == "anima":
        return build_anima_graph(cfg, prompt, negative, seed, prefix, init_image=init_image)
    if engine == "krea2":
        return build_krea2_graph(cfg, prompt, negative, seed, prefix, init_image=init_image)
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

    latent_ref = apply_img2img_nodes(graph, cfg, init_image, ["1", 2], ["4", 0])
    graph["5"]["inputs"]["latent_image"] = latent_ref
    graph["5"]["inputs"]["denoise"] = _run_denoise(cfg, init_image)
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


def build_anima_graph(cfg, prompt, negative, seed, prefix, init_image=None):
    """Anima Base v1.0 graph (SDXL-incompatible; uses UNET + Qwen CLIP + Qwen VAE)."""
    unet = str(cfg.get("anima_unet") or "anima-base-v1.0.safetensors").strip() or "anima-base-v1.0.safetensors"
    clip = str(cfg.get("anima_clip") or "qwen_3_06b_base.safetensors").strip() or "qwen_3_06b_base.safetensors"
    vae = str(cfg.get("anima_vae") or "qwen_image_vae.safetensors").strip() or "qwen_image_vae.safetensors"
    graph = {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": clip, "type": "stable_diffusion", "device": "default"}},
        "3": {"class_type": "VAELoader",
              "inputs": {"vae_name": vae}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"text": negative, "clip": ["2", 0]}},
        "6": {"class_type": "EmptyLatentImage",
              "inputs": {"width": cfg["width"], "height": cfg["height"], "batch_size": 1}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": cfg["steps"],
                         "cfg": cfg["cfg"], "sampler_name": "er_sde",
                         "scheduler": "simple", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode",
              "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage",
              "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }
    latent_ref = apply_img2img_nodes(graph, cfg, init_image, ["3", 0], ["6", 0])
    graph["7"]["inputs"]["latent_image"] = latent_ref
    graph["7"]["inputs"]["denoise"] = _run_denoise(cfg, init_image)
    # Anima LoRA is model-only in ComfyUI. Chain before KSampler; CLIP stays
    # connected to CLIPLoader directly because these LoRAs carry UNet weights.
    model_ref = ["1", 0]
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
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": [model_ref[0], model_ref[1]],
                "lora_name": name,
                "strength_model": strength,
            },
        }
        model_ref = [nid, 0]
    if len(graph) > 9:
        graph["7"]["inputs"]["model"] = [model_ref[0], model_ref[1]]
    return graph


def build_krea2_graph(cfg, prompt, negative, seed, prefix, init_image=None):
    """Krea 2 (Turbo / Cat Tower) graph: UNET + Qwen3-VL text encoder + Qwen VAE."""
    engine = "krea2"
    unet = str(cfg.get("krea_unet") or cfg.get("checkpoint") or "krea2_turbo_fp8.safetensors").strip() or "krea2_turbo_fp8.safetensors"
    clip = str(cfg.get("krea_clip") or "qwen3vl_4b_fp8_scaled.safetensors").strip() or "qwen3vl_4b_fp8_scaled.safetensors"
    vae = str(cfg.get("krea_vae") or "qwen_image_vae.safetensors").strip() or "qwen_image_vae.safetensors"
    sampler = str(cfg.get("sampler_name") or cfg.get("krea_sampler") or "er_sde").strip() or "er_sde"
    scheduler = str(cfg.get("scheduler") or cfg.get("krea_scheduler") or "simple").strip() or "simple"
    graph = {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": clip, "type": "krea2", "device": "default"}},
        "3": {"class_type": "VAELoader",
              "inputs": {"vae_name": vae}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"text": negative, "clip": ["2", 0]}},
        "6": {"class_type": "EmptyLatentImage",
              "inputs": {"width": cfg["width"], "height": cfg["height"], "batch_size": 1}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": cfg["steps"],
                         "cfg": cfg["cfg"], "sampler_name": sampler,
                         "scheduler": scheduler, "denoise": 1.0}},
        "8": {"class_type": "VAEDecode",
              "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage",
              "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }
    latent_ref = apply_img2img_nodes(graph, cfg, init_image, ["3", 0], ["6", 0])
    graph["7"]["inputs"]["latent_image"] = latent_ref
    graph["7"]["inputs"]["denoise"] = _run_denoise(cfg, init_image)
    # Krea 2 LoRAs are model-only (DiT blocks); do not chain a CLIP LoRA.
    model_ref = ["1", 0]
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
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": [model_ref[0], model_ref[1]],
                "lora_name": name,
                "strength_model": strength,
            },
        }
        model_ref = [nid, 0]
    if len(graph) > 9:
        graph["7"]["inputs"]["model"] = [model_ref[0], model_ref[1]]
    return graph


def rs_dimensions(width, height):
    """RS MultiCharacter Sampler requires dimensions divisible by 16 (64–4096)."""
    def one(v):
        try:
            iv = int(v)
        except (TypeError, ValueError):
            iv = 1024
        iv = ((iv + 8) // 16) * 16
        return max(64, min(4096, iv))
    return one(width), one(height)


def build_rs_multi_graph(cfg, multi, seed, prefix):
    """Two-person graph using RS MultiCharacter Sampler.

    Shared scene prompt goes to the sampler; left/right character prompts and
    optional per-side LoRAs go into RSMultiCharacterPrompts.  Boxes are derived
    from the existing left/top fraction (split) and compose (side/stack).
    """
    if str(cfg.get("engine") or "sdxl").strip().lower() in ("anima", "krea2"):
        raise RuntimeError("当前模型引擎暂不支持 RS 双人取样；请使用合并提示词或切回 SDXL 环境。")
    m = multi or {}
    left = m.get("left") or {}
    right = m.get("right") or {}
    scene = str(m.get("scene") or "").strip()
    lprompt = str(left.get("prompt") or "").strip()
    rprompt = str(right.get("prompt") or "").strip()
    negative = str(m.get("negative") or cfg.get("negative") or "").strip()
    split = float(m.get("split", 0.5) or 0.5)
    split = max(0.2, min(0.8, split))
    compose = str(m.get("compose") or "auto").strip().lower()

    def lora_name(side):
        name = str((side or {}).get("lora") or "").strip()
        return name if name and name.lower() != "none" else "None"

    def lora_strength(side):
        try:
            return max(0.0, min(2.0, float((side or {}).get("lora_strength", 0.8))))
        except (TypeError, ValueError):
            return 0.8

    rs_width, rs_height = rs_dimensions(cfg.get("width"), cfg.get("height"))
    prompts = {"character_count": 2}
    for i in range(1, 11):
        prompts["character%d_enable" % i] = True
        prompts["character%d" % i] = ""
        prompts["character%d_uc" % i] = ""
        prompts["character%d_x" % i] = 0.5
        prompts["character%d_y" % i] = 0.5
    prompts.update({
        "layout_mode": "boxes",
        "character1": lprompt,
        "character2": rprompt,
        "character1_lora": lora_name(left),
        "character1_lora_strength": lora_strength(left),
        "character1_lora_clip_strength": 0.0,
        "character2_lora": lora_name(right),
        "character2_lora_strength": lora_strength(right),
        "character2_lora_clip_strength": 0.0,
    })
    for i in (1, 2):
        prompts["character%d_kind" % i] = "character"
        prompts["character%d_text" % i] = ""
        prompts["character%d_geometry" % i] = "box"
    if compose == "stack":
        prompts.update({
            "character1_x": 0.5, "character1_y": round(split / 2.0, 4),
            "character1_width": 0.94, "character1_height": round(split, 4),
            "character2_x": 0.5, "character2_y": round((1.0 + split) / 2.0, 4),
            "character2_width": 0.94, "character2_height": round(1.0 - split, 4),
        })
    else:
        prompts.update({
            "character1_x": round(split / 2.0, 4), "character1_y": 0.5,
            "character1_width": round(split, 4), "character1_height": 0.92,
            "character2_x": round((1.0 + split) / 2.0, 4), "character2_y": 0.5,
            "character2_width": round(1.0 - split, 4), "character2_height": 0.92,
        })

    graph = {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": cfg["checkpoint"]}},
        "2": {"class_type": "RSMultiCharacterPrompts",
              "inputs": prompts},
        "3": {"class_type": "RSMultiCharacterSampler",
              "inputs": {
                  "model": ["1", 0], "clip": ["1", 1], "vae": ["1", 2],
                  "character_pipe": ["2", 0],
                  "prompt": scene,
                  "negative_prompt": negative,
                  "width": rs_width, "height": rs_height,
                  "seed": seed, "steps": cfg["steps"], "cfg": cfg["cfg"],
                  "sampler_name": cfg["sampler_name"], "scheduler": cfg["scheduler"],
                  "autosave": False, "save_format": "PNG", "webp_quality": 90,
                  "prompt_syntax": "ComfyUI", "use_image_settings": False,
                  "region_feather": 0.04, "initial_common_prior": 0.05,
                  "common_after_step3_boost": 0.1, "initial_character_gain": 1.7,
                  "initial_spatial_separation": 0.9, "boundary_hold_steps": 3,
                  "boundary_decrement": 0.2,
              }},
        "4": {"class_type": "SaveImage",
              "inputs": {"images": ["3", 0], "filename_prefix": prefix}},
    }

    # Shared project LoRAs still load as a normal global chain.
    model_ref = ["1", 0]
    clip_ref = ["1", 1]
    has_loras = False
    for i, l in enumerate(cfg.get("loras") or []):
        name = str(l.get("name") or "").strip()
        if not name:
            continue
        has_loras = True
        try:
            strength = float(l.get("strength", 0.8))
        except (TypeError, ValueError):
            strength = 0.8
        nid = str(30 + i)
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
    if has_loras:
        graph["3"]["inputs"]["model"] = [model_ref[0], model_ref[1]]
        graph["3"]["inputs"]["clip"] = [clip_ref[0], clip_ref[1]]
    return graph


def build_multi_graph(cfg, multi, seed, prefix):
    """Two-person project graph.

    mode=merged (default): scene + left + right prompts are merged into one global
    prompt. SFW A/B tests showed this keeps the full two-person composition far
    better than native per-region conditioning.
    mode=rs: RS MultiCharacter Sampler with independent per-character prompts,
    per-side character LoRA and box regions (E ComfyUI custom node).
    mode=regional: experimental native area conditioning (ConditioningSetAreaPercentage);
    kept for testing, not recommended as the default (can crop into close-ups).
    Anima environment currently supports merged/regional as a merged prompt; RS is
    intentionally not accepted until its sampler is verified against Anima.
    """
    m = multi or {}
    mode = str(m.get("mode") or "merged").strip().lower()
    engine = str(cfg.get("engine") or "sdxl").strip().lower()
    if mode == "rs":
        if engine in ("anima", "krea2"):
            raise RuntimeError("当前模型引擎暂不支持 RS 双人取样；请使用合并提示词或切回 SDXL 环境。")
        return build_rs_multi_graph(cfg, m, seed, prefix)
    left = m.get("left") or {}
    right = m.get("right") or {}
    scene = str(m.get("scene") or "").strip()
    lprompt = str(left.get("prompt") or "").strip()
    rprompt = str(right.get("prompt") or "").strip()
    negative = str(m.get("negative") or cfg.get("negative") or "").strip()
    merged_prompt = ", ".join(p for p in (scene, lprompt, rprompt) if p)
    compose = str(m.get("compose") or "auto").strip().lower()
    # Anima has no verified per-side/RS sampler path: merged (and regional
    # requests) go through its standard graph with prompt-level composition.
    if engine in ("anima", "krea2"):
        hint = ""
        if compose == "side":
            hint = "side-by-side"
        elif compose == "stack":
            hint = "one on top of the other, stacked, top and bottom"
        if hint:
            merged_prompt = (merged_prompt + ", " + hint) if merged_prompt else hint
        return build_graph(cfg, merged_prompt, negative, seed, prefix)
    if mode != "regional":
        # Composition hint for merged mode (never a hard region; just prompt guidance).
        hint = ""
        if compose == "side":
            hint = "side-by-side"
        elif compose == "stack":
            hint = "one on top of the other, stacked, top and bottom"
        if hint:
            merged_prompt = (merged_prompt + ", " + hint) if merged_prompt else hint
        return build_graph(cfg, merged_prompt, negative, seed, prefix)
    stack = (compose == "stack")
    split = float(m.get("split", 0.5) or 0.5)
    split = max(0.2, min(0.8, split))
    g_strength = float(m.get("global_strength", 0.8) if m.get("global_strength") is not None else 0.8)
    r_strength = float(m.get("region_strength", 1.0) if m.get("region_strength") is not None else 1.0)
    graph = {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": cfg["checkpoint"]}},
        "2": {"class_type": "CLIPTextEncode",
              "inputs": {"text": scene, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode",
              "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": str(left.get("prompt") or "").strip(), "clip": ["1", 1]}},
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"text": str(right.get("prompt") or "").strip(), "clip": ["1", 1]}},
        "6": {"class_type": "EmptyLatentImage",
              "inputs": {"width": cfg["width"], "height": cfg["height"], "batch_size": 1}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["24", 0], "negative": ["3", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": cfg["steps"],
                         "cfg": cfg["cfg"], "sampler_name": cfg["sampler_name"],
                         "scheduler": cfg["scheduler"], "denoise": 1.0}},
        "8": {"class_type": "VAEDecode",
              "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage",
              "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
        # Global scene: full canvas with tunable strength.
        "20": {"class_type": "ConditioningSetAreaPercentage",
               "inputs": {"conditioning": ["2", 0], "width": 1.0, "height": 1.0,
                          "x": 0.0, "y": 0.0, "strength": g_strength}},
        # Left/top character; right/bottom character (axis follows compose=side|stack).
        "21": {"class_type": "ConditioningSetAreaPercentage",
               "inputs": ({"conditioning": ["4", 0], "width": 1.0, "height": split,
                           "x": 0.0, "y": 0.0, "strength": r_strength} if stack else
                          {"conditioning": ["4", 0], "width": split, "height": 1.0,
                           "x": 0.0, "y": 0.0, "strength": r_strength})},
        "22": {"class_type": "ConditioningSetAreaPercentage",
               "inputs": ({"conditioning": ["5", 0], "width": 1.0, "height": round(1.0 - split, 4),
                           "x": 0.0, "y": split, "strength": r_strength} if stack else
                          {"conditioning": ["5", 0], "width": round(1.0 - split, 4),
                           "height": 1.0, "x": split, "y": 0.0, "strength": r_strength})},
        "23": {"class_type": "ConditioningCombine",
               "inputs": {"conditioning_1": ["20", 0], "conditioning_2": ["21", 0]}},
        "24": {"class_type": "ConditioningCombine",
               "inputs": {"conditioning_1": ["23", 0], "conditioning_2": ["22", 0]}},
    }

    # Shared LoRA chain: Checkpoint -> LoraLoader* -> CLIP encoders + KSampler.
    model_ref = ["1", 0]
    clip_ref = ["1", 1]
    has_loras = False
    for i, l in enumerate(cfg.get("loras") or []):
        name = str(l.get("name") or "").strip()
        if not name:
            continue
        has_loras = True
        try:
            strength = float(l.get("strength", 0.8))
        except (TypeError, ValueError):
            strength = 0.8
        nid = str(30 + i)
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
    if has_loras:
        for nid in ("2", "3", "4", "5"):
            graph[nid]["inputs"]["clip"] = [clip_ref[0], clip_ref[1]]
        graph["7"]["inputs"]["model"] = [model_ref[0], model_ref[1]]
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



def main():
    quick = "--test" in sys.argv

    cfg = load_config()
    global OUTPUT_DIR
    OUTPUT_DIR = resolve_output_dir(cfg)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if quick:
        cfg.update({"width": 512, "height": 512, "steps": 8})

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

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已手动中断。已完成的图都保存在 output，重跑会自动跳过。")

