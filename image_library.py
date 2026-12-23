# -*- coding: utf-8 -*-
"""SQLite index + search for generated images (disposable cache built from PNG/sidecar)."""
import hashlib
import io
import json
import os
import sqlite3
import sys
import time

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

import image_meta

DEFAULT_DB_PATH = os.path.join(_APP_DIR, "图库索引.sqlite")
DEFAULT_CONFIG_PATH = os.path.join(_APP_DIR, "配置.json")
DEFAULT_ALIAS_PATH = os.path.join(_APP_DIR, "项目别名.json")
FAVORITES_PATH = os.path.join(_APP_DIR, "图片收藏.json")


def _fav_norm(path):
    try:
        return os.path.normcase(os.path.abspath(str(path)))
    except Exception:
        return ""


def favorite_key(path):
    """Normalized key used to compare favorite paths."""
    return _fav_norm(path)


def load_favorites():
    """Load favorite image paths (saved originals; see toggle_favorite)."""
    try:
        with open(FAVORITES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("items") or data.get("favorites") or []
    out = []
    if isinstance(data, list):
        for it in data:
            if isinstance(it, dict):
                p = str(it.get("path") or "").strip()
            else:
                p = str(it or "").strip()
            if p:
                out.append(p)
    return out


def save_favorites(paths):
    try:
        items = []
        for p in (paths or []):
            p = str(p or "").strip()
            if p:
                items.append({"path": p})
        tmp = FAVORITES_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, FAVORITES_PATH)
    except Exception:
        pass


def _favorite_root(path):
    """Follow derived_from sidecars back to the original (one-picture identity)."""
    cur = os.path.abspath(str(path))
    seen = set()
    while cur and os.path.normcase(cur) not in seen:
        seen.add(os.path.normcase(cur))
        d = ""
        try:
            meta = image_meta.read_image_meta(cur)
            d = str(meta.get("derived_from") or "")
        except Exception:
            d = ""
        if not d:
            break
        d = os.path.abspath(d)
        if not os.path.exists(d):
            break
        cur = d
    return cur


def _favorite_upscale_map(db_path=None):
    """derived_from (normalized) -> upscaled path (newest wins), for favorite grouping."""
    db_path = db_path or DEFAULT_DB_PATH
    up_map = {}
    if not os.path.exists(db_path):
        return up_map
    con = _connect(db_path)
    try:
        ensure_schema(con)
        for r in con.execute(
                "SELECT derived_from, path FROM images WHERE derived_from IS NOT NULL "
                "AND derived_from <> '' ORDER BY mtime DESC, id DESC"):
            dfrom = r["derived_from"]
            pth = r["path"]
            if not dfrom or not pth:
                continue
            key = _fav_norm(dfrom)
            if key not in up_map:
                up_map[key] = pth
    except Exception:
        up_map = {}
    finally:
        con.close()
    return up_map


def _favorite_group_keys(path, up_map):
    """A saved favorite + all its upscaled descendants (chain), normalized."""
    keys = {_fav_norm(path)}
    cur = path
    seen = set()
    while True:
        k = _fav_norm(cur)
        if k in seen:
            break
        seen.add(k)
        nxt = up_map.get(k)
        if not nxt:
            break
        keys.add(_fav_norm(nxt))
        cur = nxt
    return keys


def favorite_match_paths(paths=None, db_path=None):
    """Normalized keys considered favorited for display/filtering (saved + upscale chain)."""
    favs = list(paths if paths is not None else load_favorites())
    up_map = _favorite_upscale_map(db_path)
    out = set()
    for p in favs:
        out |= _favorite_group_keys(p, up_map)
    return out


def is_favorite(path, db_path=None):
    key = _fav_norm(path)
    if not key:
        return False
    up_map = _favorite_upscale_map(db_path)
    return any(key in _favorite_group_keys(p, up_map) for p in load_favorites())


def toggle_favorite(path, db_path=None):
    """Toggle favorite for the picture shown at path. Returns True when it is now favorited.

    Favorites are stored by the picture's original path when available, so an original
    and its upscaled derivatives count as the same picture.
    """
    key = _fav_norm(path)
    if not key:
        return False
    favs = load_favorites()
    up_map = _favorite_upscale_map(db_path)
    keep = []
    hit = False
    for p in favs:
        if key in _favorite_group_keys(p, up_map):
            hit = True
        else:
            keep.append(p)
    if hit:
        save_favorites(keep)
        return False
    root = _favorite_root(path)
    if _fav_norm(root) not in {_fav_norm(x) for x in keep}:
        keep.append(root)
    save_favorites(keep)
    return True


def remove_favorite(path, db_path=None):
    """Called after a file is deleted: drop favorites whose whole picture group is gone.

    An original and its upscaled derivatives count as one picture, so deleting only one
    member keeps the favorite while another member still exists.
    """
    key = _fav_norm(path)
    if not key:
        return
    favs = load_favorites()
    up_map = _favorite_upscale_map(db_path)
    keep = []
    for p in favs:
        keys = _favorite_group_keys(p, up_map)
        if key not in keys:
            keep.append(p)
            continue
        if any(os.path.exists(k) for k in keys):
            keep.append(p)
    if len(keep) != len(favs):
        save_favorites(keep)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT UNIQUE,
    path TEXT NOT NULL,
    filename TEXT NOT NULL,
    size INTEGER,
    mtime REAL,
    project_index INTEGER,
    project_name TEXT,
    char_index INTEGER,
    char_name TEXT,
    k INTEGER,
    prompt TEXT,
    negative TEXT,
    seed INTEGER,
    model TEXT,
    profile TEXT,
    loras_json TEXT,
    params_json TEXT,
    created_at TEXT,
    metadata_source TEXT,
    comfy_prompt_id TEXT,
    prompt_norm TEXT,
    indexed_at TEXT,
    derived_from TEXT,
    derived_from_name TEXT,
    is_upscale INTEGER DEFAULT 0,
    upscale_json TEXT
);
CREATE TABLE IF NOT EXISTS image_loras (
    image_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    strength REAL,
    FOREIGN KEY(image_id) REFERENCES images(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_images_prompt ON images(prompt_norm);
CREATE INDEX IF NOT EXISTS idx_images_seed ON images(seed);
CREATE INDEX IF NOT EXISTS idx_images_project ON images(project_name);
CREATE INDEX IF NOT EXISTS idx_images_char ON images(char_name);
CREATE INDEX IF NOT EXISTS idx_images_model ON images(model);
CREATE INDEX IF NOT EXISTS idx_loras_name ON image_loras(name);
"""


def _connect(db_path):
    db_path = db_path or DEFAULT_DB_PATH
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    con = sqlite3.connect(db_path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def ensure_schema(con):
    con.executescript(SCHEMA_SQL)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(images)")}
        for name, decl in (("derived_from", "TEXT"), ("derived_from_name", "TEXT"),
                           ("is_upscale", "INTEGER DEFAULT 0"), ("upscale_json", "TEXT")):
            if name not in cols:
                con.execute("ALTER TABLE images ADD COLUMN %s %s" % (name, decl))
    except Exception:
        pass


def load_config(config_path=None):
    path = config_path or DEFAULT_CONFIG_PATH
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


def _add_root(dirs, p, parent=False):
    if not p:
        return
    try:
        p = os.path.abspath(os.path.expanduser(str(p)))
    except Exception:
        return
    if os.path.isdir(p):
        dirs.append(p)
    if parent:
        par = os.path.dirname(p)
        if par and par != p and os.path.isdir(par):
            if os.path.basename(par).lower() not in ("desktop", "documents", "users", "windows", "program files"):
                dirs.append(par)


def default_roots(cfg=None):
    """Auto-discover output dirs from config, including parent folders for older images."""
    if cfg is None:
        cfg = load_config()
    dirs = []
    # Extra user-managed galleries (e.g. 02_图片 after desktop cleanup).
    for d in (cfg.get("library_extra_dirs") or []):
        _add_root(dirs, d)
    _add_root(dirs, cfg.get("custom_output_dir"), parent=True)
    _add_root(dirs, cfg.get("output_dir"), parent=True)
    for prof in (cfg.get("profiles") or []):
        _add_root(dirs, prof.get("output_dir"), parent=True)
        _add_root(dirs, prof.get("synced_dir"), parent=True)
        _add_root(dirs, prof.get("comfy_output"))
    # Generic fallbacks derived from the app location (no personal absolute paths).
    _add_root(dirs, os.path.join(_APP_DIR, "ComfyUI", "ComfyUI", "output"))
    _add_root(dirs, os.path.join(_APP_DIR, "待上传"))
    _add_root(dirs, os.path.join(os.path.dirname(_APP_DIR), "待上传"))
    for d in list(dirs):
        _add_root(dirs, os.path.join(os.path.dirname(d), "待上传"))
        _add_root(dirs, os.path.join(os.path.dirname(os.path.dirname(d)), "待上传"))
        _add_root(dirs, os.path.join(d, "待上传"))
        _add_root(dirs, os.path.join(os.path.dirname(d), "ComfyUI", "ComfyUI", "output"))
        _add_root(dirs, os.path.join(d, "ComfyUI", "ComfyUI", "output"))
        # 超分输出常见旁路目录（如 ComfyUI/ComfyUI/output_2x）；否则重建/增量会把手动超分图漏掉。
        _add_root(dirs, os.path.join(os.path.dirname(d), "output_2x"))
    # de-dupe and drop nested duplicates
    clean = []
    for d in sorted(set(dirs), key=lambda x: len(x)):
        nd = os.path.normcase(d)
        if any(nd.startswith(os.path.normcase(c) + os.sep) for c in clean):
            continue
        clean.append(d)
    return clean


def iter_image_files(roots):
    seen = set()
    out = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            for fn in filenames:
                if not fn.lower().endswith(image_meta.IMAGE_EXTS):
                    continue
                p = os.path.abspath(os.path.join(dirpath, fn))
                key = os.path.normcase(p)
                if key in seen:
                    continue
                seen.add(key)
                out.append(p)
    return out


def load_project_aliases(alias_path=None):
    path = alias_path or DEFAULT_ALIAS_PATH
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        return {}


def apply_project_aliases(meta, projects=None, aliases=None):
    """Normalize old project names/indices to the current config's project naming."""
    if not isinstance(meta, dict):
        return meta
    if aliases is None:
        aliases = load_project_aliases()
    projects = projects or []
    proj = meta.get("project") if isinstance(meta.get("project"), dict) else {}
    ch = meta.get("character") if isinstance(meta.get("character"), dict) else {}
    name = str(proj.get("name") or "")
    idx = proj.get("index")
    new_name = aliases.get(name, name)
    cur_proj = None
    if projects:
        if isinstance(idx, int) and 1 <= idx <= len(projects):
            cur_proj = projects[idx - 1]
            new_name = str(cur_proj.get("name") or new_name)
        else:
            for i, p in enumerate(projects, 1):
                if str(p.get("name") or "") == new_name:
                    cur_proj = p
                    idx = i
                    break
            if cur_proj is None and isinstance(idx, int) and 1 <= idx <= len(projects):
                cur_proj = projects[idx - 1]
    proj["name"] = new_name
    if idx is not None:
        proj["index"] = idx
    if cur_proj is not None:
        chars = cur_proj.get("characters") or []
        ci = ch.get("index")
        if isinstance(ci, int) and 1 <= ci <= len(chars) and not ch.get("name"):
            ch["name"] = str(chars[ci - 1].get("name") or "")
    meta["project"] = proj
    meta["character"] = ch
    return meta


def _score(rec):
    s = 0
    if rec.get("metadata_source") == "sidecar":
        s += 100
    if rec.get("project_name") or rec.get("project_index"):
        s += 30
    if rec.get("char_name") or rec.get("char_index"):
        s += 20
    if "comfyui" not in rec.get("path", "").lower():
        s += 10
    return s


def record_from_path(path, projects=None, sha=None):
    meta = image_meta.read_image_meta(path, projects)
    meta = apply_project_aliases(meta, projects)
    try:
        st = os.stat(path)
        size, mtime = st.st_size, st.st_mtime
    except OSError:
        size, mtime = None, None
    if not sha:
        try:
            sha = image_meta.sha256_file(path)
        except Exception:
            sha = None
    proj = meta.get("project") or {}
    ch = meta.get("character") or {}
    loras = meta.get("loras") or []
    params = meta.get("params") or {}
    up = meta.get("upscale") if isinstance(meta.get("upscale"), dict) else None
    return {
        "sha256": sha,
        "path": os.path.abspath(path),
        "filename": os.path.basename(path),
        "size": size,
        "mtime": mtime,
        "project_index": proj.get("index"),
        "project_name": proj.get("name") or "",
        "char_index": ch.get("index"),
        "char_name": ch.get("name") or "",
        "k": ch.get("k"),
        "prompt": meta.get("prompt") or "",
        "negative": meta.get("negative") or "",
        "seed": meta.get("seed"),
        "model": meta.get("model") or "",
        "profile": meta.get("profile") or "",
        "loras": loras,
        "params": params,
        "created_at": meta.get("created_at") or "",
        "metadata_source": meta.get("_source") or "none",
        "comfy_prompt_id": meta.get("comfy_prompt_id") or "",
        "prompt_norm": image_meta.normalize_text(meta.get("prompt") or ""),
        "derived_from": meta.get("derived_from") or "",
        "derived_from_name": meta.get("derived_from_name") or "",
        "is_upscale": 1 if (meta.get("source") == "upscale" or meta.get("derived_from")) else 0,
        "upscale": up,
        "_meta": meta,
    }


def _insert_record(con, rec, now):
    cur = con.execute(
        """INSERT INTO images(sha256,path,filename,size,mtime,project_index,project_name,
             char_index,char_name,k,prompt,negative,seed,model,profile,loras_json,params_json,
             created_at,metadata_source,comfy_prompt_id,prompt_norm,indexed_at,
             derived_from,derived_from_name,is_upscale,upscale_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rec.get("sha256"), rec["path"], rec["filename"], rec.get("size"), rec.get("mtime"),
         rec.get("project_index"), rec.get("project_name"), rec.get("char_index"),
         rec.get("char_name"), rec.get("k"), rec.get("prompt"), rec.get("negative"),
         rec.get("seed"), rec.get("model"), rec.get("profile"),
         json.dumps(rec.get("loras") or [], ensure_ascii=False),
         json.dumps(rec.get("params") or {}, ensure_ascii=False),
         rec.get("created_at"), rec.get("metadata_source"), rec.get("comfy_prompt_id"),
         rec.get("prompt_norm"), now,
         rec.get("derived_from") or "", rec.get("derived_from_name") or "",
         int(rec.get("is_upscale") or 0),
         json.dumps(rec.get("upscale") or {}, ensure_ascii=False) if rec.get("upscale") else ""))
    iid = cur.lastrowid
    for l in (rec.get("loras") or []):
        con.execute("INSERT INTO image_loras(image_id,name,strength) VALUES(?,?,?)",
                    (iid, str(l.get("name") or ""), l.get("strength")))
    return iid


def _structure_signature(cfg):
    """Fingerprint config project/character names + aliases (not prompts/counts/LoRA)."""
    projects = []
    for p in cfg.get("projects") or []:
        projects.append({
            "name": str(p.get("name") or ""),
            "characters": [str(c.get("name") or "") for c in (p.get("characters") or [])],
        })
    payload = {"projects": projects, "aliases": load_project_aliases()}
    return hashlib.sha1(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _parse_time_epoch(text):
    try:
        return time.mktime(time.strptime(str(text), "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return 0.0


def _row_to_record(row, loras):
    """Reconstruct a scan record from an existing DB row (no disk read / no hashing)."""
    def _loads(s, default):
        try:
            v = json.loads(s or "")
            return v if isinstance(v, type(default)) else default
        except Exception:
            return default
    return {
        "sha256": row["sha256"],
        "path": row["path"],
        "filename": row["filename"],
        "size": row["size"],
        "mtime": row["mtime"],
        "project_index": row["project_index"],
        "project_name": row["project_name"] or "",
        "char_index": row["char_index"],
        "char_name": row["char_name"] or "",
        "k": row["k"],
        "prompt": row["prompt"] or "",
        "negative": row["negative"] or "",
        "seed": row["seed"],
        "model": row["model"] or "",
        "profile": row["profile"] or "",
        "loras": loras or [],
        "params": _loads(row["params_json"], {}),
        "created_at": row["created_at"] or "",
        "metadata_source": row["metadata_source"] or "none",
        "comfy_prompt_id": row["comfy_prompt_id"] or "",
        "prompt_norm": row["prompt_norm"] or "",
        "derived_from": row["derived_from"] or "",
        "derived_from_name": row["derived_from_name"] or "",
        "is_upscale": int(row["is_upscale"] or 0),
        "upscale": _loads(row["upscale_json"], {}) if row["upscale_json"] else None,
    }


def _build_index(db_path=None, roots=None, config_path=None, progress=None, incremental=False):
    """Build the index. incremental=True reuses unchanged rows (stat + metadata check)."""
    db_path = db_path or DEFAULT_DB_PATH
    t0 = time.time()
    cfg = load_config(config_path)
    roots = list(roots) if roots is not None else default_roots(cfg)
    projects = cfg.get("projects") or []
    cur_sig = _structure_signature(cfg)
    old_rows = {}
    old_meta = {}
    if incremental and os.path.exists(db_path):
        try:
            con0 = _connect(db_path)
            try:
                ensure_schema(con0)
                old_meta = {r["key"]: r["value"] for r in con0.execute("SELECT key,value FROM meta")}
                lmap = {}
                for lr in con0.execute("SELECT image_id,name,strength FROM image_loras ORDER BY rowid"):
                    lmap.setdefault(lr["image_id"], []).append(
                        {"name": lr["name"], "strength": lr["strength"]})
                for r in con0.execute("SELECT * FROM images"):
                    old_rows[os.path.normcase(r["path"])] = (r, lmap.get(r["id"], []))
            finally:
                con0.close()
        except Exception:
            old_rows = {}
            old_meta = {}
    old_sig = ""
    try:
        old_sig = json.loads(old_meta.get("structure_hash", '""'))
    except Exception:
        old_sig = ""
    structure_changed = bool(old_rows and old_sig != cur_sig)
    force_meta = bool((not incremental) or (not old_rows) or structure_changed)

    files = iter_image_files(roots)
    total = len(files)
    groups = {}
    errors = 0
    reused = 0
    refreshed = 0
    for n, path in enumerate(files, 1):
        try:
            old_pack = old_rows.get(os.path.normcase(path)) if incremental else None
            old_row = old_pack[0] if old_pack else None
            reuse = False
            cached_sha = None
            if old_row is not None:
                try:
                    st = os.stat(path)
                    same_file = (old_row["size"] == st.st_size
                                 and abs((old_row["mtime"] or 0) - st.st_mtime) < 0.01)
                except OSError:
                    same_file = False
                if same_file:
                    sp = image_meta.sidecar_path(path)
                    side_exists = os.path.isfile(sp)
                    old_source = old_row["metadata_source"] or "none"
                    side_ok = False
                    if side_exists:
                        if old_source == "sidecar":
                            try:
                                idx_epoch = _parse_time_epoch(old_row["indexed_at"])
                                side_ok = idx_epoch > 0 and os.path.getmtime(sp) <= idx_epoch + 0.5
                            except Exception:
                                side_ok = False
                    else:
                        side_ok = old_source != "sidecar"
                    reuse = bool(side_ok and not force_meta)
                    if not reuse and old_row["sha256"]:
                        cached_sha = old_row["sha256"]
                if reuse:
                    rec = _row_to_record(old_row, old_pack[1])
                    reused += 1
                else:
                    rec = record_from_path(path, projects, sha=cached_sha)
                    refreshed += 1
            else:
                rec = record_from_path(path, projects)
                refreshed += 1
            key = rec["sha256"] if rec.get("sha256") else "path:" + os.path.normcase(rec["path"])
            groups.setdefault(key, []).append(rec)
        except Exception:
            errors += 1
        if progress and (n % 50 == 0 or n == total):
            try:
                progress(n, total)
            except Exception:
                pass

    unique = []
    duplicates = 0
    for key, recs in groups.items():
        duplicates += max(0, len(recs) - 1)
        recs.sort(key=lambda r: (_score(r), r.get("mtime") or 0), reverse=True)
        unique.append(recs[0])
    unique.sort(key=lambda r: (r.get("mtime") or 0), reverse=True)
    now = image_meta.now_str()
    con = _connect(db_path)
    try:
        ensure_schema(con)
        con.execute("BEGIN")
        con.execute("DELETE FROM image_loras")
        con.execute("DELETE FROM images")
        for rec in unique:
            _insert_record(con, rec, now)
        stats = {
            "total_files": total,
            "unique_images": len(unique),
            "duplicates": duplicates,
            "with_meta": sum(1 for r in unique if r.get("metadata_source") != "none"),
            "missing_meta": sum(1 for r in unique if r.get("metadata_source") == "none"),
            "errors": errors,
            "elapsed": round(time.time() - t0, 2),
            "last_scan": now,
            "roots": roots,
            "mode": "incremental" if incremental else "full",
            "reused": reused,
            "refreshed": refreshed,
            "structure_changed": structure_changed,
            "force_meta": force_meta,
        }
        meta_out = dict(stats)
        meta_out["structure_hash"] = cur_sig
        for k, v in meta_out.items():
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
                        (str(k), json.dumps(v, ensure_ascii=False)))
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    stats["db_path"] = db_path
    return stats


def rebuild_index(db_path=None, roots=None, config_path=None, progress=None):
    """Full rebuild: re-hash and re-read every image. Use for first build / repair."""
    return _build_index(db_path, roots, config_path, progress, incremental=False)


def refresh_index(db_path=None, roots=None, config_path=None, progress=None):
    """Incremental refresh: reuse unchanged images; only read new/changed files.

    Config project/character/alias changes trigger a metadata-only re-read (hashes reused).
    """
    return _build_index(db_path, roots, config_path, progress, incremental=True)


def upsert_generated(image_path, db_path=None):
    """Insert/update one freshly generated image (called by GenerateWorker after sidecar write)."""
    db_path = db_path or DEFAULT_DB_PATH
    if not image_path or not os.path.exists(image_path):
        return None
    rec = record_from_path(image_path)
    now = image_meta.now_str()
    con = _connect(db_path)
    try:
        ensure_schema(con)
        con.execute("BEGIN")
        row = None
        if rec.get("sha256"):
            row = con.execute("SELECT id, path, metadata_source FROM images WHERE sha256=?",
                              (rec["sha256"],)).fetchone()
        if row is not None:
            old = {"path": row["path"], "metadata_source": row["metadata_source"],
                   "project_name": "", "project_index": None, "char_name": "", "char_index": None,
                   "prompt": "", "seed": None, "model": ""}
            if _score(rec) > _score(old) and os.path.normcase(row["path"]) != os.path.normcase(rec["path"]):
                con.execute("DELETE FROM image_loras WHERE image_id=?", (row["id"],))
                con.execute("DELETE FROM images WHERE id=?", (row["id"],))
                _insert_record(con, rec, now)
        else:
            _insert_record(con, rec, now)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return rec["path"]


def _like_pattern(text):
    text = image_meta.normalize_text(text)
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _parse_lora_query(text):
    if not text:
        return []
    parts = []
    for raw in str(text).replace("，", ",").replace("、", ",").replace("\n", ",").split(","):
        raw = raw.strip()
        if raw:
            parts.append(raw)
    return parts


def _lora_set_matches(recorded_names, query_tokens, exact):
    """Case-insensitive matching; tokens are substrings of recorded LoRA names.

    exact=True also requires no extra LoRA in the record (bijection).
    """
    if not query_tokens:
        return True
    rec = [str(n or "").casefold() for n in recorded_names]
    q = [str(n or "").casefold() for n in query_tokens]
    if not exact:
        return all(any(tok in name for name in rec) for tok in q)
    if len(rec) != len(q):
        return False
    used = set()

    def bt(i):
        if i == len(q):
            return True
        for j, name in enumerate(rec):
            if j in used:
                continue
            if q[i] in name:
                used.add(j)
                if bt(i + 1):
                    return True
                used.remove(j)
        return False

    return bt(0)


def _actual_size_sql(col):
    """SQL expression for the displayed image's actual width/height.

    params_json stores the generation size. For upscaled derivatives, the sidecar also stores
    upscale.scale (2**rounds); actual size = generation size * scale. Rows without valid
    params_json return NULL (and only appear when no resolution filter is active).
    """
    if col not in ("width", "height"):
        col = "width"
    factor = ("CASE WHEN COALESCE(is_upscale,0)=1 AND json_valid(upscale_json) "
              "THEN COALESCE(CAST(json_extract(upscale_json,'$.scale') AS INTEGER),1) ELSE 1 END")
    return ("CASE WHEN json_valid(params_json) "
            "THEN CAST(json_extract(params_json,'$." + col + "') AS INTEGER) * (" + factor + ") "
            "ELSE NULL END")


def search_images(db_path=None, prompt="", exact_prompt=False, lora_text="", exact_loras=False,
                  seed="", project="", character="", model="", width=None, height=None,
                  limit=300, prefer_upscaled=True, sort="mtime_desc"):
    """Search indexed images. Prompt matching is case-insensitive/whitespace-normalized.

    width/height (optional pair) filter by the actual displayed image dimensions: generation
    width/height * upscale.scale for upscaled derivatives.
    prefer_upscaled=True hides an original row when a live upscaled derivative exists.
    """
    db_path = db_path or DEFAULT_DB_PATH
    lora_names = _parse_lora_query(lora_text)
    where = []
    params = []
    if str(prompt or "").strip():
        if exact_prompt:
            where.append("prompt_norm = ?")
            params.append(image_meta.normalize_text(prompt))
        else:
            where.append("prompt_norm LIKE ? ESCAPE '\\'")
            params.append(_like_pattern(prompt))
    if str(seed or "").strip():
        try:
            seed_val = int(str(seed).strip())
        except ValueError:
            return []
        where.append("seed = ?")
        params.append(seed_val)
    if str(project or "").strip():
        where.append("project_name LIKE ? ESCAPE '\\'")
        params.append(_like_pattern(project))
    if str(character or "").strip():
        where.append("char_name LIKE ? ESCAPE '\\'")
        params.append(_like_pattern(character))
    if str(model or "").strip():
        where.append("model LIKE ? ESCAPE '\\'")
        params.append(_like_pattern(model))
    if width is not None or height is not None:
        if width is None or height is None:
            return []
        try:
            w = int(width); h = int(height)
        except (TypeError, ValueError):
            return []
        where.append("%s = ?" % _actual_size_sql("width"))
        params.append(w)
        where.append("%s = ?" % _actual_size_sql("height"))
        params.append(h)
    for name in lora_names:
        where.append("EXISTS (SELECT 1 FROM image_loras il WHERE il.image_id = images.id AND il.name LIKE ? ESCAPE '\\')")
        params.append(_like_pattern(name))
    sql = "SELECT * FROM images"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if sort == "mtime_asc":
        sql += " ORDER BY mtime ASC, id ASC"
    elif sort == "filename_asc":
        sql += " ORDER BY filename COLLATE NOCASE ASC, id ASC"
    else:
        sql += " ORDER BY mtime DESC, id DESC"
    con = _connect(db_path)
    try:
        ensure_schema(con)
        rows = con.execute(sql, params).fetchall()
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        marks = ",".join("?" for _ in ids)
        lmap = {}
        for lr in con.execute(
                "SELECT image_id,name,strength FROM image_loras WHERE image_id IN (%s) ORDER BY rowid" % marks,
                ids):
            lmap.setdefault(lr["image_id"], []).append(
                {"name": lr["name"], "strength": lr["strength"]})
        # original path -> live upscaled derivative (newest wins)
        up_map = {}
        if prefer_upscaled:
            for ur in con.execute(
                    "SELECT derived_from, path FROM images WHERE derived_from IS NOT NULL "
                    "AND derived_from <> '' ORDER BY mtime DESC, id DESC"):
                key = os.path.normcase(os.path.abspath(ur["derived_from"]))
                if key not in up_map and ur["path"]:
                    up_map[key] = ur["path"]
        out = []
        for r in rows:
            if not os.path.exists(r["path"]):
                continue
            loras = lmap.get(r["id"], [])
            if exact_loras and lora_names:
                if not _lora_set_matches([l.get("name") for l in loras], lora_names, True):
                    continue
            if prefer_upscaled and not r["is_upscale"]:
                key = os.path.normcase(os.path.abspath(r["path"]))
                target = up_map.get(key)
                if target and os.path.exists(target):
                    continue
            try:
                params_obj = json.loads(r["params_json"] or "{}")
            except Exception:
                params_obj = {}
            try:
                up_obj = json.loads(r["upscale_json"] or "{}") if r["upscale_json"] else {}
            except Exception:
                up_obj = {}
            out.append({
                "id": r["id"], "path": r["path"], "filename": r["filename"],
                "sha256": r["sha256"], "size": r["size"], "mtime": r["mtime"],
                "project_index": r["project_index"], "project_name": r["project_name"] or "",
                "char_index": r["char_index"], "char_name": r["char_name"] or "",
                "k": r["k"], "prompt": r["prompt"] or "", "negative": r["negative"] or "",
                "seed": r["seed"], "model": r["model"] or "", "profile": r["profile"] or "",
                "loras": loras, "params": params_obj,
                "created_at": r["created_at"] or "",
                "metadata_source": r["metadata_source"] or "",
                "comfy_prompt_id": r["comfy_prompt_id"] or "",
                "derived_from": r["derived_from"] or "",
                "is_upscale": bool(r["is_upscale"]),
                "upscale": up_obj,
            })
            if limit is not None and int(limit) > 0 and len(out) >= int(limit):
                break
        return out
    finally:
        con.close()


def prune_missing(db_path=None):
    """Drop index rows whose image file no longer exists. Returns removed row count."""
    db_path = db_path or DEFAULT_DB_PATH
    if not os.path.exists(db_path):
        return 0
    con = _connect(db_path)
    try:
        ensure_schema(con)
        rows = con.execute("SELECT id, path FROM images").fetchall()
        missing = [r["id"] for r in rows if not os.path.exists(r["path"])]
        if not missing:
            return 0
        marks = ",".join("?" for _ in missing)
        con.execute("DELETE FROM image_loras WHERE image_id IN (%s)" % marks, missing)
        con.execute("DELETE FROM images WHERE id IN (%s)" % marks, missing)
        con.commit()
        return len(missing)
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        return 0
    finally:
        con.close()


def orphan_sidecars(roots=None, config_path=None):
    """Return sidecar-looking JSON files whose matching image file is gone.

    A lone JSON is never indexed; this is only for the optional cleanup button.
    """
    if roots is None:
        roots = default_roots(load_config(config_path))
    out = []
    seen = set()
    sidecar_keys = ("schema", "prompt", "project", "character", "image", "derived_from", "upscale")
    for root in roots or []:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            for fn in filenames:
                if not fn.lower().endswith(".json"):
                    continue
                p = os.path.abspath(os.path.join(dirpath, fn))
                key = os.path.normcase(p)
                if key in seen:
                    continue
                seen.add(key)
                stem = fn[:-5]
                if any(os.path.exists(os.path.join(dirpath, stem + ext)) for ext in image_meta.IMAGE_EXTS):
                    continue
                try:
                    with io.open(p, encoding="utf-8-sig") as f:
                        obj = json.load(f)
                except Exception:
                    continue
                if isinstance(obj, dict) and any(k in obj for k in sidecar_keys):
                    out.append(p)
    return out


def preferred_image_paths(paths, db_path=None):
    """Resolve originals to their live upscaled derivatives; dedupe, preserve order."""
    db_path = db_path or DEFAULT_DB_PATH
    up_map = {}
    if os.path.exists(db_path):
        con = _connect(db_path)
        try:
            ensure_schema(con)
            for r in con.execute(
                    "SELECT derived_from, path FROM images WHERE derived_from IS NOT NULL "
                    "AND derived_from <> '' ORDER BY mtime DESC, id DESC"):
                key = os.path.normcase(os.path.abspath(r["derived_from"]))
                if key not in up_map and r["path"]:
                    up_map[key] = r["path"]
        except Exception:
            up_map = {}
        finally:
            con.close()
    out = []
    seen = set()
    for p in (paths or []):
        if not p:
            continue
        key = os.path.normcase(os.path.abspath(p))
        target = up_map.get(key, p)
        if not os.path.exists(target) and os.path.exists(p):
            target = p
        if not os.path.exists(target):
            continue
        tkey = os.path.normcase(os.path.abspath(target))
        if tkey in seen:
            continue
        seen.add(tkey)
        out.append(target)
    return out


def index_stats(db_path=None):
    db_path = db_path or DEFAULT_DB_PATH
    if not os.path.exists(db_path):
        return {"exists": False, "db_path": db_path}
    con = _connect(db_path)
    try:
        ensure_schema(con)
        total = con.execute("SELECT COUNT(*) FROM images").fetchone()[0]
        with_meta = con.execute(
            "SELECT COUNT(*) FROM images WHERE prompt <> '' OR seed IS NOT NULL OR model <> ''").fetchone()[0]
        meta = {r["key"]: r["value"] for r in con.execute("SELECT key,value FROM meta")}
        out = {"exists": True, "db_path": db_path, "total": total, "with_meta": with_meta,
               "last_scan": "", "duplicates": 0}
        try:
            out["last_scan"] = json.loads(meta.get("last_scan", '""'))
            out["duplicates"] = json.loads(meta.get("duplicates", "0"))
        except Exception:
            pass
        return out
    finally:
        con.close()


def distinct_resolutions(db_path=None):
    """Distinct (width, height) values from indexed images' params_json; count = all indexed rows."""
    db_path = db_path or DEFAULT_DB_PATH
    out = []
    if not os.path.exists(db_path):
        return out
    con = _connect(db_path)
    try:
        ensure_schema(con)
        rows = con.execute(
            "SELECT %s AS w, %s AS h, COUNT(*) AS n "
            "FROM images WHERE params_json IS NOT NULL AND params_json <> '' AND json_valid(params_json) "
            "GROUP BY w, h HAVING w IS NOT NULL AND h IS NOT NULL AND w > 0 AND h > 0 "
            "ORDER BY n DESC, w DESC, h DESC" % (_actual_size_sql("width"), _actual_size_sql("height"))).fetchall()
        out = [{"width": int(r["w"]), "height": int(r["h"]), "count": int(r["n"])} for r in rows]
    except Exception:
        out = []
    finally:
        con.close()
    return out


def distinct_values(db_path=None):
    db_path = db_path or DEFAULT_DB_PATH
    out = {"projects": [], "chars": [], "models": [], "loras": [], "resolutions": []}
    if not os.path.exists(db_path):
        return out
    con = _connect(db_path)
    try:
        ensure_schema(con)
        out["projects"] = [{"index": r["pi"], "name": r["project_name"]} for r in con.execute(
            "SELECT COALESCE(project_index, 999) AS pi, project_name FROM images "
            "WHERE project_name<>'' GROUP BY project_name ORDER BY pi, project_name")]
        out["chars"] = [r[0] for r in con.execute(
            "SELECT DISTINCT char_name FROM images WHERE char_name<>'' ORDER BY char_name")]
        out["models"] = [r[0] for r in con.execute(
            "SELECT DISTINCT model FROM images WHERE model<>'' ORDER BY model")]
        out["loras"] = [r[0] for r in con.execute(
            "SELECT DISTINCT name FROM image_loras WHERE name<>'' ORDER BY name")]
        out["resolutions"] = distinct_resolutions(db_path)
        return out
    finally:
        con.close()


def get_image_row(image_id, db_path=None):
    db_path = db_path or DEFAULT_DB_PATH
    con = _connect(db_path)
    try:
        ensure_schema(con)
        r = con.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
        return dict(r) if r else None
    finally:
        con.close()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Build/search createpicture image index")
    ap.add_argument("--db", default=DEFAULT_DB_PATH)
    ap.add_argument("--config", default=DEFAULT_CONFIG_PATH)
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args()
    if a.stats:
        print(json.dumps(index_stats(a.db), ensure_ascii=False, indent=2))
    else:
        stats = rebuild_index(a.db, config_path=a.config)
        print(json.dumps(stats, ensure_ascii=False, indent=2))
