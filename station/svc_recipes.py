# -*- coding: utf-8 -*-
"""配方存储/反推/PNG 解析、底图与蒙版预处理、对称质检。"""
import json
import os
import re
import shutil
import time

from fastapi import HTTPException

import store
from svc_obs import warn
from svc_state import comfy_in, load_tokens
from svc_paths import IMAGE_EXTS, image_ok


def _prepare_reference(path):
    """把底图拷进 ComfyUI/input，返回文件名。"""
    inp = comfy_in()
    src = path
    if not os.path.isabs(src):
        cand = os.path.join(inp, src)
        src = cand if os.path.exists(cand) else src
    if not os.path.isfile(src):
        raise HTTPException(400, "找不到底图: " + path)
    if os.path.splitext(src)[1].lower() not in IMAGE_EXTS or not image_ok(src):
        raise HTTPException(400, "底图必须是有效图片")
    os.makedirs(inp, exist_ok=True)
    base = "ref_" + re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(src))
    dst = os.path.join(inp, base)
    if not os.path.exists(dst) or os.path.getmtime(src) > os.path.getmtime(dst):
        shutil.copy2(src, dst)
    return base


def _normalize_mask(path, feather=0):
    """把蒙版统一成「白=重绘」的二值图（取红通道，兼容画笔红笔迹与矩形白块）。"""
    from PIL import Image, ImageFilter
    im = Image.open(path)
    if im.mode == "RGBA":
        bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
        im = Image.alpha_composite(bg, im)
    m = im.convert("RGB").getchannel("R")
    m = m.point(lambda v: 255 if v >= 24 else 0)
    if feather and feather > 0:
        m = m.filter(ImageFilter.GaussianBlur(radius=feather / 2.0))
    Image.merge("RGB", (m, m, m)).save(path)
    return path


def _make_mask(image_path, box, out_name=None):
    """用矩形框生成黑底白块蒙版，写进 ComfyUI/input。"""
    from PIL import Image, ImageDraw
    im = Image.open(image_path)
    w, h = im.size
    parts = [int(float(x.strip())) for x in box.replace("，", ",").split(",")]
    if len(parts) != 4:
        raise HTTPException(400, "box 需要 x,y,w,h")
    x, y, bw, bh = parts
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.rectangle([max(0, x), max(0, y), min(w - 1, x + bw), min(h - 1, y + bh)], fill=255)
    inp = comfy_in()
    name = out_name or ("mask_" + time.strftime("%H%M%S") + ".png")
    mask.save(os.path.join(inp, name))
    return name


def _fit_mask_to_reference(ref_name, mask_name):
    """蒙版尺寸与底图不一致时，等比缩放到图尺寸。"""
    try:
        from PIL import Image
        base = comfy_in()
        rp = os.path.join(base, ref_name)
        mp = os.path.join(base, mask_name)
        if not (os.path.isfile(rp) and os.path.isfile(mp)):
            return mask_name
        ref = Image.open(rp)
        m = Image.open(mp)
        if m.size == ref.size:
            return mask_name
        if m.mode not in ("L", "RGB", "RGBA"):
            m = m.convert("L")
        m = m.resize(ref.size, Image.LANCZOS)
        out = "mask_fit_%s.png" % time.strftime("%H%M%S")
        m.save(os.path.join(base, out))
        print("[mask-fit] %s -> %s (%s)" % (mask_name, out, ref.size), flush=True)
        return out
    except Exception as e:
        print("[mask-fit] failed:", e, flush=True)
        return mask_name


def add_recipe(path, data):
    """增量写入一条配方并裁剪旧记录，避免每次整表清空重写。"""
    if not path:
        return False
    try:
        store.upsert_recipe(path, data)
        store.trim_recipes(400)
        return True
    except Exception as e:
        warn("add_recipe", e, path)
        return False


def _match_blocks(text, tokens):
    """把展开后的提示词按「积木原文」从长到短匹配回去，得到近似积木列表。"""
    blocks, rest = [], text or ""
    for tok, txt in sorted(tokens.items(), key=lambda kv: -len(kv[1] or "")):
        frag = (txt or "")[:60]
        if not frag or frag not in rest:
            continue
        rest = rest.replace(frag, "\u0000", 1)
        blocks.append({"token": tok, "weight": 1, "enabled": True})
    return blocks


def _dedup_blocks(items):
    out, seen = [], set()
    for b in items or []:
        if not isinstance(b, dict):
            continue
        tok, txt = str(b.get("token") or "").strip(), str(b.get("text") or "").strip()
        if not tok and not txt:
            continue
        k = (tok, txt)
        if k in seen:
            continue
        seen.add(k)
        out.append({"token": tok, "text": txt, "weight": float(b.get("weight") or 1), "enabled": b.get("enabled", True) is not False})
    return out


def _coop_display_name(path, scene_token="", pipeline=""):
    base = os.path.basename(path)
    parent = os.path.basename(os.path.dirname(path))
    m = re.match(r"reproj_\d{8}_(\d{6})_(\d+)", parent)
    short = ("reproj_" + m.group(1)) if m else parent[:22]
    if base.lower() in ("comp.png", "final.png") and parent:
        return (short + " · " + scene_token) if scene_token else (short + (" · " + pipeline if pipeline else ""))
    return base


def _build_coop_blocks(cfg, mf, tokens):
    raw_cb = cfg.get("coop_blocks")
    if isinstance(raw_cb, dict) and any(raw_cb.get(k) for k in ("commonPos", "envPos", "chrPos", "commonNeg", "chrNeg")):
        return {k: _dedup_blocks(raw_cb.get(k) or []) for k in ("commonPos", "commonNeg", "envPos", "chrPos", "chrNeg")}, False
    cm = cfg.get("client_meta") or mf.get("client_meta") or {}
    env_pos = _dedup_blocks(
        ([{"token": cm["scene_token"]}] if cm.get("scene_token") else [])
        + [{"token": t} for t in (cm.get("prop_tokens") or []) if t]
        + _match_blocks(cfg.get("scene") or (mf.get("prompts") or {}).get("plate_positive") or "", tokens)
    )
    chr_pos = _dedup_blocks(
        [{"token": t} for t in (cm.get("char_tokens") or []) if t]
        + _match_blocks(cfg.get("char") or "", tokens)
    )
    # 公共层（机位/构图/光线/风格）从 env_pos/chr_pos 拆出，避免重复
    common_re = re.compile(r"^@(CAM|COMP|LIGHT|STYLE|TIME|ATMO|QUAL)_", re.I)
    common_pos = _dedup_blocks([b for b in env_pos + chr_pos if common_re.match(b.get("token") or "")])
    c_toks = {b["token"] for b in common_pos if b.get("token")}
    env_pos = [b for b in env_pos if b.get("token") not in c_toks]
    chr_pos = [b for b in chr_pos if b.get("token") not in c_toks]
    common_neg = _dedup_blocks(_match_blocks(cfg.get("neg_scene") or "", tokens))
    cn_toks = {b["token"] for b in common_neg if b.get("token")}
    chr_neg = [b for b in _dedup_blocks(_match_blocks(cfg.get("neg_char") or "", tokens)) if b.get("token") not in cn_toks]
    return {"commonPos": common_pos, "commonNeg": common_neg, "envPos": env_pos, "chrPos": chr_pos, "chrNeg": chr_neg}, True


def recipe_from_coop_dir(path, mf_fallback=None):
    """从合作目录的 reproj_cfg.json + manifest.json（或 PNG 内嵌 manifest）构建完整合作配方。"""
    if not path or not os.path.isfile(path):
        return None
    d = os.path.dirname(path)
    cfg_p, mf_p = os.path.join(d, "reproj_cfg.json"), os.path.join(d, "manifest.json")
    cfg, mf = {}, dict(mf_fallback or {})
    if os.path.isfile(cfg_p):
        try:
            cfg = json.load(open(cfg_p, encoding="utf-8")) or {}
        except Exception as e:
            warn("coop_cfg_read", e, cfg_p)
    if os.path.isfile(mf_p):
        try:
            mf = json.load(open(mf_p, encoding="utf-8")) or mf
        except Exception as e:
            warn("coop_mf_read", e, mf_p)
    if not cfg and not mf:
        return None
    ep = mf.get("effective_params") or {}
    pr = mf.get("prompts") or {}
    pipeline = str(cfg.get("pipeline") or ep.get("pipeline") or mf.get("pipeline") or "reproject")
    tokens, _, _ = load_tokens()
    coop_blocks, guessed = _build_coop_blocks(cfg, mf, tokens)
    scene_lora = str(cfg.get("scene_lora") or "")
    char_lora = str(cfg.get("char_lora") or "")
    env_w = cfg.get("env_weight")
    char_w = cfg.get("char_weight")
    extra_loras = [x for x in (cfg.get("extra_loras") or []) if isinstance(x, dict) and x.get("name")]
    if not scene_lora and not char_lora:
        mf_l = mf.get("loras") or {}
        if mf_l.get("plate"):
            scene_lora = str(mf_l["plate"][0].get("name") or "")
            env_w = mf_l["plate"][0].get("weight", 1.0)
        if mf_l.get("char"):
            for x in mf_l["char"]:
                nm = str(x.get("name") or "")
                if nm and nm != scene_lora and not char_lora:
                    char_lora, char_w = nm, x.get("weight", 0.65)
                elif nm and nm != scene_lora:
                    extra_loras.append({"name": nm, "weight": x.get("weight", 0.65)})
    loras, seen_l = [], set()
    for nm, wt in [(scene_lora, env_w), (char_lora, char_w)] + [(x.get("name"), x.get("weight")) for x in extra_loras]:
        if nm and nm not in seen_l:
            seen_l.add(nm)
            loras.append({"name": nm, "weight": float(1.0 if wt is None else wt)})
    p_scene = str(cfg.get("scene") or pr.get("plate_positive") or mf.get("plate_prompt") or "")
    p_char = str(cfg.get("char") or "")
    n_scene = str(cfg.get("neg_scene") or pr.get("plate_negative") or mf.get("plate_neg") or "")
    n_char = str(cfg.get("neg_char") or pr.get("char_negative") or "")
    cm = cfg.get("client_meta") or mf.get("client_meta") or {}
    scene_tok = str(cm.get("scene_token") or next((b["token"] for b in coop_blocks["envPos"] if (b.get("token") or "").startswith("@SET_")), ""))
    w = int(cfg.get("width") or ep.get("width") or 1024)
    h = int(cfg.get("height") or ep.get("height") or 1536)
    steps_dir = os.path.join(d, "steps")
    steps_files = [os.path.join(steps_dir, fn) for fn in ("01_plate.png", "02_body.png", "03_face.png")
                   if os.path.isfile(os.path.join(steps_dir, fn))]
    flat_pos = _dedup_blocks(coop_blocks["commonPos"] + coop_blocks["envPos"] + coop_blocks["chrPos"])
    flat_neg = _dedup_blocks(coop_blocks["commonNeg"] + coop_blocks["chrNeg"])
    return {
        "ts": os.path.getmtime(path),
        "mode": "reproject",
        "pipeline": pipeline,
        "workflow": "coop_" + pipeline,
        "exact": True,
        "inferred": False,
        "source_template": "合作模式 · " + pipeline,
        "display_name": _coop_display_name(path, scene_tok, pipeline),
        "scene_token": scene_tok,
        "positive": (p_scene + ("\n" + p_char if p_char else "")).strip(),
        "negative": (n_scene or n_char),
        "prompt_scene": p_scene,
        "prompt_char": p_char,
        "neg_scene": n_scene,
        "neg_char": n_char,
        "face_prompt": str(cfg.get("face_prompt") or ""),
        "hand_prompt": str(cfg.get("hand_prompt") or ""),
        "blocks_pos": flat_pos,
        "blocks_neg": flat_neg,
        "coop_blocks": coop_blocks,
        "blocks_guess": guessed,
        "size": [w, h],
        "steps": cfg.get("steps") or ep.get("steps") or 26,
        "env_steps": cfg.get("env_steps") or ep.get("env_steps") or 24,
        "char_steps": cfg.get("char_steps") or ep.get("char_steps") or 30,
        "cfg": cfg.get("cfg") if cfg.get("cfg") is not None else ep.get("cfg", 5.0),
        "seed": cfg.get("seed") if cfg.get("seed") is not None else ep.get("seed", 0),
        "model": str(cfg.get("model") or ep.get("model") or ""),
        "bg_detail": str(cfg.get("bg_detail") or ep.get("bg_detail") or "sr_blend"),
        "denoise": 1.0,
        "loras": loras,
        "scene_lora": scene_lora,
        "env_weight": float(1.0 if env_w is None else env_w),
        "char_lora": char_lora,
        "char_weight": float(0.65 if char_w is None else char_w),
        "extra_loras": extra_loras,
        "char_blend": mf.get("final_blend") or None,
        "timings": mf.get("timings") or None,
        "lens_spec": cfg.get("lens_spec") or {},
        "reference": "",
        "manifest_path": mf_p if os.path.isfile(mf_p) else str(mf.get("manifest_path") or ""),
        "steps_files": steps_files,
        "client_meta": cm,
    }


def register_coop_recipe(final_path):
    """合作出图完成后自动写入配方库，保证配方页即时可见。"""
    rec = recipe_from_coop_dir(final_path)
    if rec:
        return add_recipe(final_path, rec)
    return False


def backfill_coop_recipes(db, coop_root, max_scan=0, persist=True):
    """扫描 SD-Picture/coop 子目录，回填/补齐历史合作配方（persist=False 时仅内存合并，不写库）。"""
    recovered, skipped = 0, 0
    if not coop_root or not os.path.isdir(coop_root):
        return 0, 0
    names = sorted(os.listdir(coop_root), reverse=True)
    if max_scan > 0:
        names = names[:max_scan]
    for name in names:
        sub = os.path.join(coop_root, name)
        if not os.path.isdir(sub):
            continue
        final_p = next((os.path.join(sub, fn) for fn in ("comp.png", "final.png") if os.path.isfile(os.path.join(sub, fn))), "")
        if not final_p:
            continue
        old = db.get(final_p) or {}
        if old.get("exact") and old.get("pipeline") and old.get("coop_blocks"):
            skipped += 1
            continue
        rec = recipe_from_coop_dir(final_p)
        if not rec:
            skipped += 1
            continue
        if persist:
            store.upsert_recipe(final_p, rec)
        db[final_p] = rec
        recovered += 1
    return recovered, skipped


def list_recipes_payload(limit=60, kind="all", coop_root=""):
    """返回配方列表（只读合并最近合作成图，支持 all/coop/single 筛选与可读命名）。"""
    db = store.load_recipes()
    if coop_root:
        backfill_coop_recipes(db, coop_root, max_scan=40, persist=False)
    items, missing, coop_n, single_n = [], 0, 0, 0
    for path, r in db.items():
        if not os.path.isfile(path):
            missing += 1
            continue
        is_coop = bool(r.get("mode") in ("reproject", "paper", "regional", "b2", "classic") or r.get("pipeline") or r.get("manifest_path"))
        if is_coop:
            coop_n += 1
        else:
            single_n += 1
        if kind == "coop" and not is_coop:
            continue
        if kind == "single" and is_coop:
            continue
        blend = r.get("char_blend") or {}
        timings = r.get("timings") or {}
        items.append({
            "path": path,
            "name": r.get("display_name") or (_coop_display_name(path, r.get("scene_token") or "", r.get("pipeline") or "") if is_coop else os.path.basename(path)),
            "ts": r.get("ts", 0),
            "mode": r.get("mode", ""),
            "pipeline": r.get("pipeline", ""),
            "is_coop": is_coop,
            "scene_token": r.get("scene_token", ""),
            "char_blend": blend.get("style", "") if isinstance(blend, dict) else "",
            "total_sec": timings.get("total") if isinstance(timings, dict) else None,
            "lora_n": len(r.get("loras") or []),
            "has_manifest": bool(r.get("manifest_path")),
        })
    items.sort(key=lambda x: -x["ts"])
    return {"total": len(items), "coop_total": coop_n, "single_total": single_n, "missing": missing, "items": items[:limit]}


def _parse_png_recipe(path):
    """从 ComfyUI 写进 PNG 的 prompt JSON（或合作目录 / 重映 manifest 元数据）里还原配方。"""
    coop_rec = recipe_from_coop_dir(path)
    if coop_rec:
        return coop_rec
    try:
        from PIL import Image
    except Exception:
        return None
    if not os.path.isfile(path):
        return None
    try:
        with Image.open(path) as im:
            raw = im.info.get("prompt")
            reproj_raw = im.info.get("sunloom_manifest")
            size = list(im.size)
    except Exception as e:
        warn("png_open", e, path)
        return None
    if not raw and reproj_raw:
        try:
            mf = json.loads(reproj_raw)
            rec = recipe_from_coop_dir(path, mf_fallback=mf)
            if rec:
                return rec
        except Exception as e:
            warn("png_manifest_parse", e, path)
    if not raw:
        return None
    try:
        g = json.loads(raw)
    except Exception as e:
        warn("png_prompt_json", e, path)
        return None
    texts, loras = [], []
    sampler, latent, ref = None, None, ""
    enc_pos, enc_neg = "", ""
    for n in g.values():
        ct = n.get("class_type")
        if ct == "CLIPTextEncode":
            texts.append(n.get("inputs", {}).get("text", ""))
        elif ct in ("KSampler", "KSamplerAdvanced"):
            sampler = n.get("inputs") or {}

            def _enc(link):
                if isinstance(link, list) and link:
                    node = g.get(str(link[0]))
                    if node and node.get("class_type") == "CLIPTextEncode":
                        return node.get("inputs", {}).get("text", "") or ""
                return ""

            enc_pos = _enc(sampler.get("positive"))
            enc_neg = _enc(sampler.get("negative"))
        elif ct == "EmptyLatentImage":
            latent = n.get("inputs") or {}
        elif ct == "LoraLoaderModelOnly":
            loras.append({"name": n["inputs"].get("lora_name"),
                          "weight": n["inputs"].get("strength_model")})
        elif ct == "LoadImage":
            ref = n.get("inputs", {}).get("image", "")
    if enc_pos or enc_neg:
        pos, neg = enc_pos, enc_neg
    else:
        pos = next((t for t in texts if "1girl" in t or ", solo" in t or t.strip().startswith("(1girl")), "")
        neg = next((t for t in texts if t is not pos), "")
    tokens, _, _ = load_tokens()
    blocks = _match_blocks(pos, tokens)
    blocks_neg = _match_blocks(neg, tokens)
    mode = "inpaint" if any(n.get("class_type") == "SetLatentNoiseMask" for n in g.values()) else (
        "i2i" if ref else "t2i")
    return {
        "positive": pos, "negative": neg,
        "blocks_pos": blocks, "blocks_neg": blocks_neg, "blocks_guess": True,
        "size": [latent.get("width", size[0]), latent.get("height", size[1])] if latent else size,
        "steps": sampler.get("steps") if sampler else None,
        "cfg": sampler.get("cfg") if sampler else None,
        "seed": sampler.get("seed") if sampler else None,
        "denoise": sampler.get("denoise") if sampler else None,
        "loras": loras, "reference": ref, "mode": mode,
    }


def recipe_from_png(path, upsert=True):
    """解析单张 PNG 的精确配方，可选写入 SQLite。"""
    r = _parse_png_recipe(path)
    if not r:
        return None
    r.update({"ts": os.path.getmtime(path), "workflow": "png_metadata",
              "exact": True, "inferred": False, "source_template": "PNG 元数据"})
    if upsert:
        add_recipe(path, r)
    return r


def mirror_score(path):
    """粗略判断是否左右镜像分屏：左右两半高度相似 -> 疑似分屏。"""
    try:
        import numpy as np
        from PIL import Image
        im = Image.open(path).convert("L").resize((256, 256))
        a = np.asarray(im).astype(np.float32) / 255.0
        left = a[:, :128]
        right = np.fliplr(a[:, 128:])
        diff = float(np.abs(left - right).mean())
        return round(1.0 - diff, 3)
    except Exception:
        return 0.0
