# -*- coding: utf-8 -*-
"""重映工作台全链路血缘：步骤清单（manifest.json）、PNG 元数据嵌入与配方入库。"""
import json
import os
import re
import time
import urllib.request

from PIL import Image, PngImagePlugin

BASE_NEG_CORE = ("text, watermark, lowres, blurry, bad anatomy, deformed, "
                 "long hair ornament, long hair ornament on head, sunflower in her hair, "
                 "yellow petals in her hair, ai artifacts, jpeg artifacts, oversharpened")
ANTI_FLAT_PLATE = "flat unshaded colors, unfinished background, simple blank background, posterized, photorealistic background"
PLATE_DETAIL_TAIL = "detailed background, atmospheric depth, delicate painterly brushwork"
PLATE_BOKEH_TAIL = "softly defocused background with creamy depth-of-field bokeh, atmospheric depth, delicate painterly brushwork"
_BOKEH_CAM_TOKS = {"@CAM_TELE", "@CAM_FOCAL_85MM", "@CAM_FOCAL_135MM"}


def pick_plate_tail(lens, want_flat=False):
    """按镜头是否浅景深散景选择出板细节尾缀，防止 detailed background 抵消 @BG_BOKEH。"""
    if want_flat:
        return False, ""
    cls = (lens or {}).get("classes") or {}
    want_bokeh = bool(cls.get("bokeh") or (set(cls.get("keep") or ()) & _BOKEH_CAM_TOKS))
    return want_bokeh, (PLATE_BOKEH_TAIL if want_bokeh else PLATE_DETAIL_TAIL)
BASE_NEG_PLATE = BASE_NEG_CORE + ", objects clipping into each other, furniture embedded in the wall, overlapping geometry"
BASE_NEG_CHAR = BASE_NEG_CORE + ", extra fingers, fused fingers, missing fingers, deformed hands, bad hand anatomy"
STYLE_LORA_RE = re.compile(r"(?:painterly|style_lora_a|style_lora_b|lucent)", re.I)


def merge_loras(*groups):
    """合并多组 LoRA 规格并保留同名较高权重。"""
    out, seen = [], {}
    for grp in groups:
        for item in (grp or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            try:
                w = round(float(item.get("weight", 1.0)), 3)
            except (TypeError, ValueError):
                w = 1.0
            if w <= 0:
                continue
            if name in seen:
                idx = seen[name]
                if w > out[idx]["weight"]:
                    out[idx]["weight"] = w
            else:
                seen[name] = len(out)
                out.append({"name": name, "weight": w})
    return out


def build_stage_loras(c, cap_loras_fn):
    """分配出板/人体/精修三阶段 LoRA：出板保障 scene_lora 主导，避免角色 LoRA 压塌背景。"""
    skip_names = {c["scene_lora"], c["char_lora"]} - {""}
    plate_extra = [
        {"name": x["name"], "weight": min(0.40, round(float(x.get("weight", 1.0)) * 0.50, 2))}
        for x in (c["extra_loras"] or [])
        if isinstance(x, dict) and str(x.get("name") or "").strip() not in skip_names
    ]
    is_b_like = (c["pipeline"] in ("b", "b_lens") and bool(c["char"].strip()))
    if c["scene_lora"]:
        cw_lim = 0.55 if STYLE_LORA_RE.search(c["char_lora"] or "") else min(0.48, round(c["env_weight"] * 0.65, 2))
        plate_cw = min(cw_lim, round(c["char_weight"] * (0.65 if is_b_like else 0.60), 2))
    else:
        plate_cw = (min(0.68 if is_b_like else 0.65, round(c["char_weight"] * 0.75, 2))
                    if plate_extra else min(0.85, c["char_weight"]))
    plate_loras = cap_loras_fn(merge_loras(
        [{"name": c["scene_lora"], "weight": c["env_weight"]}] if c["scene_lora"] else [],
        plate_extra,
        [{"name": c["char_lora"], "weight": plate_cw}] if (c["char_lora"] and plate_cw > 0) else [],
    ), 1.80)
    char_loras = cap_loras_fn(merge_loras(
        c["extra_loras"],
        [{"name": c["char_lora"], "weight": c["char_weight"]}] if c["char_lora"] else [],
        [{"name": c["scene_lora"], "weight": round(c["env_weight"] * 0.15, 2)}] if c["scene_lora"] else [],
    ), 1.65)
    detail_loras = cap_loras_fn(merge_loras(
        c["extra_loras"],
        [{"name": c["char_lora"], "weight": c["char_weight"]}] if c["char_lora"] else [],
    ), 1.65)
    return plate_loras, char_loras, detail_loras

DEFAULT_STYLE_SUFFIX = ", same lighting and palette"
DEFAULT_FACE_SUFFIX = ", clean eyes, clear detailed irises, delicate eyelashes, soft facial linework, same art style"
DEFAULT_HAND_SUFFIX = "five natural fingers, clean hand anatomy, same art style"


def resolve_suffixes(cfg):
    cfg = cfg or {}
    return {
        "style": DEFAULT_STYLE_SUFFIX if cfg.get("style_suffix") is None else str(cfg.get("style_suffix")),
        "face": DEFAULT_FACE_SUFFIX if cfg.get("face_suffix") is None else str(cfg.get("face_suffix")),
        "hand": DEFAULT_HAND_SUFFIX if cfg.get("hand_suffix") is None else str(cfg.get("hand_suffix")),
    }


def append_suffix(base, suffix):
    b = (base or "").strip()
    s = (suffix or "").strip()
    if not s:
        return b
    if not b:
        return s.lstrip(", ").strip()
    if s.startswith(","):
        return b + s
    return b + ", " + s


def new_manifest(cfg, out_dir, plate_prompt, plate_neg, char_neg, plate_loras, char_loras, detail_loras, suffixes):
    return {
        "version": 1,
        "mode": "reproject",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "out_dir": out_dir,
        "manifest_path": os.path.join(out_dir, "manifest.json"),
        "effective_params": dict(cfg or {}),
        "prompts": {
            "plate_positive": plate_prompt,
            "plate_negative": plate_neg,
            "char_negative": char_neg,
        },
        "loras": {
            "plate": plate_loras,
            "char": char_loras,
            "detail": detail_loras,
        },
        "suffixes": suffixes,
        "expand_notes": list((cfg or {}).get("expand_notes") or []),
        "client_meta": (cfg or {}).get("client_meta") or {},
        "mask": {},
        "hand_boxes": [],
        "steps": [],
        "final_image": "",
    }


def embed_hand_boxes(png_path, hand_boxes, hand_prompt=""):
    """把手部坐标元数据无损写入 PNG PngInfo（sunloom_hands），保留已有 ComfyUI/重映元数据。"""
    if not png_path or not os.path.isfile(png_path):
        return False
    boxes = list(hand_boxes or [])
    payload = json.dumps({"boxes": boxes, "hand_prompt": str(hand_prompt or "")}, ensure_ascii=False)
    with Image.open(png_path) as im:
        meta = PngImagePlugin.PngInfo()
        for k, v in (im.info or {}).items():
            if k == "sunloom_hands":
                continue
            if isinstance(v, str):
                meta.add_text(k, v)
        meta.add_text("sunloom_hands", payload)
        tmp = png_path + ".tmp.png"
        im.save(tmp, format="PNG", pnginfo=meta)
    os.replace(tmp, png_path)
    return True


def read_hand_boxes_png(png_path):
    """从 PNG 的 sunloom_hands（或 sunloom_manifest）读取已存手部坐标，没有则返回 None。"""
    if not png_path or not os.path.isfile(png_path):
        return None
    try:
        with Image.open(png_path) as im:
            raw_h = (im.info or {}).get("sunloom_hands")
            if raw_h:
                d = json.loads(raw_h)
                if isinstance(d, list):
                    return {"boxes": d, "hand_prompt": ""}
                if isinstance(d, dict):
                    return {"boxes": list(d.get("boxes") or []), "hand_prompt": str(d.get("hand_prompt") or "")}
            raw_m = (im.info or {}).get("sunloom_manifest")
            if raw_m:
                mf = json.loads(raw_m)
                if isinstance(mf, dict) and "hand_boxes" in mf:
                    return {"boxes": list(mf.get("hand_boxes") or []), "hand_prompt": str(mf.get("hand_prompt") or "")}
    except Exception:
        return None
    return None


def record_step(mf, name, **fields):
    entry = {"step": name, "ts": round(time.time(), 3)}
    for k, v in fields.items():
        if v is not None:
            entry[k] = v
    mf.setdefault("steps", []).append(entry)


def write_manifest(mf):
    path = mf.get("manifest_path") or os.path.join(mf.get("out_dir") or ".", "manifest.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(mf, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def save_comp_with_provenance(img, final_path, mf):
    mf["final_image"] = final_path
    mf["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    mpath = write_manifest(mf)
    cfg = mf.get("effective_params") or {}
    prompts = mf.get("prompts") or {}
    compact = {
        "manifest_path": mpath,
        "plate_prompt": prompts.get("plate_positive", ""),
        "plate_neg": prompts.get("plate_negative", ""),
        "effective_params": {k: cfg.get(k) for k in ("width", "height", "steps", "cfg", "seed", "ratio", "ground_y", "x")},
        "loras": {"plate": (mf.get("loras") or {}).get("plate") or []},
        "hand_boxes": mf.get("hand_boxes") or [],
    }
    meta = PngImagePlugin.PngInfo()
    meta.add_text("sunloom_mode", "reproject")
    meta.add_text("sunloom_manifest", json.dumps(compact, ensure_ascii=False))
    meta.add_text("sunloom_hands", json.dumps({
        "boxes": mf.get("hand_boxes") or [],
        "hand_prompt": prompts.get("hand_prompt") or "",
    }, ensure_ascii=False))
    meta.add_text(
        "parameters",
        "%s\nNegative prompt: %s\nSteps: %s, CFG scale: %s, Seed: %s, Size: %sx%s, Mode: reproject"
        % (prompts.get("plate_positive", ""), prompts.get("plate_negative", ""),
           cfg.get("steps"), cfg.get("cfg"), cfg.get("seed"), cfg.get("width"), cfg.get("height")),
    )
    img.save(final_path, pnginfo=meta)
    return mpath


def register_recipe(api_url, final_path, mf):
    cfg = mf.get("effective_params") or {}
    prompts = mf.get("prompts") or {}
    payload = {
        "path": final_path,
        "data": {
            "ts": time.time(),
            "mode": "reproject",
            "workflow": "coop_reproject",
            "positive": prompts.get("plate_positive", ""),
            "negative": prompts.get("plate_negative", ""),
            "size": [cfg.get("width"), cfg.get("height")],
            "steps": cfg.get("steps"),
            "cfg": cfg.get("cfg"),
            "seed": cfg.get("seed"),
            "denoise": 1.0,
            "loras": (mf.get("loras") or {}).get("plate") or [],
            "detail_loras": (mf.get("loras") or {}).get("detail") or [],
            "model": cfg.get("model") or "",
            "hand_boxes": mf.get("hand_boxes") or [],
            "hand_prompt": prompts.get("hand_prompt") or "",
            "manifest_path": mf.get("manifest_path", ""),
            "rewrite_notes": mf.get("expand_notes") or [],
            "client_meta": mf.get("client_meta") or {},
            "exact": True,
        },
    }
    try:
        req = urllib.request.Request(
            api_url.rstrip("/") + "/api/recipe/register",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        print("[provenance] 注册配方失败:", str(e)[:120], flush=True)
