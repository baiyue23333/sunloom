# -*- coding: utf-8 -*-
"""高重复场景温和灰模净化 + 按需空柜局部填物 + 50ms 条纹自检。

原则：
  1. 绝不二次清空场景里的书架、咖啡机、台灯、木梯、植物、桌椅等非重复生活叙事道具；
     只剔除极端无限堆叠词（wall-to-wall / endless / packed / rows of），保留丰满的前中远景层次；
  2. 仅当灰模底图中定位到的主木柜/展台区域明显偏空（纹理过低）时，才严格扣除膨胀人物+手部蒙版做局部填物，
     避免破坏已有精细家具或把桌侧板误画成风景插画；
  3. 50ms 纯 CPU 4x4 网格高频竖条自检：放行局部宽距竖放，拦截满墙细密条形码。
"""
import json
import os
import re
import shutil

import numpy as np
from PIL import Image, ImageFilter

import hand_precise as hp
import prompt_slim as slim
import scene_logic

# 只剔除会引发无限条形码堆叠的极端密集词，保留所有正常家具与生活叙事道具
_EXTREME_CLUTTER_RE = re.compile(
    r"\b(?:wall-to-wall|endless\s+repeating|packed\s+with|dense\s+rows?\s+of|infinite\s+rows?|"
    r"cloned\s+boxes|barcode\s+stripes|cluttered\s+grid\s+stacks)\b",
    re.I,
)
_RECORD_RE = re.compile(r"\b(?:record\s*shop|vinyl|turntable|flip-?bin|album\s*cover)\b", re.I)
_BOOK_RE = re.compile(r"\b(?:bookstore|bookshop|library|bookcase|bookshelf|reading\s*table|books)\b", re.I)


def should_use_regional(scene_text, meta=None):
    """判断是否属于高重复陈列场景：已识别到已知 @SET_* 时严格按白名单判定，避免厨房等非重复场景因 shelves 误触发。"""
    key = scene_logic.resolve_scene_key(scene_text, meta)
    tok = str((meta or {}).get("scene_token") or "").strip().upper()
    if key or tok.startswith("@SET_"):
        return bool(key in scene_logic._ANTI_REPEAT_SCENES or tok in scene_logic._ANTI_REPEAT_SCENES)
    return bool(scene_logic._ANTI_REPEAT_RE.search(str(scene_text or "")))


def build_greybox_prompt(scene_text, plate_prompt):
    """温和净化出板提示词：只去极端无限堆叠词，保留全部非重复生活道具与前景层次。"""
    segs = [s for s in slim.split_clauses(plate_prompt) if not _EXTREME_CLUTTER_RE.search(s)]
    if not segs:
        segs = slim.split_clauses(plate_prompt)
    return slim.dedup_join(
        ", ".join(segs),
        "layered foreground and midground lived-in interior props, natural visual depth",
    )


def build_furniture_fill_prompt(scene_text, lead_prefix=""):
    """构造仅用于明显偏空柜格的填充词（宽距稀疏竖放 + 正面大封面，不含 illustrated 防误画风景嵌板）。"""
    s = str(scene_text or "")
    light = scene_logic.body_light_cues(s, 3)
    if _RECORD_RE.search(s):
        core = (
            "wooden vinyl record cabinet with wide wooden dividers, "
            "5 to 8 wide-spaced chunky colorful vinyl record spines leaning with empty wooden gaps, "
            "two front-facing graphic square album sleeves upright inside the bin, compact vintage turntable on top, "
            "coherent perspective and natural shadows"
        )
    elif _BOOK_RE.search(s):
        core = (
            "wooden bookshelf cubbies with wide wooden dividers, "
            "5 to 8 thick clothbound hardcover books with wide-spaced leaning vertical spines and empty wooden gaps, "
            "one open book resting flat on top surface, coherent perspective and natural wood grain"
        )
    else:
        core = (
            "wooden display counter with sparse curated everyday items spaced widely apart, "
            "uncluttered natural arrangement, coherent perspective and natural shadows"
        )
    return slim.dedup_join(lead_prefix, core, light)


def locate_furniture_region(img_path, person_mask=None):
    """定位中下半区偏空的木质家具连通块，并严格扣除膨胀人物+手部区域。"""
    im = Image.open(img_path).convert("RGB")
    W, H = im.size
    arr = np.asarray(im, dtype=np.float32)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = (mx - mn) / (mx + 1e-5)

    yy = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    wood_like = (
        (yy >= 0.36) & (yy <= 0.92)
        & (lum >= 28.0) & (lum <= 178.0)
        & (r >= g - 4.0) & (r >= b + 10.0)
        & (sat >= 0.16)
    )
    gx = np.abs(np.diff(lum, axis=1, prepend=lum[:, :1]))
    gy = np.abs(np.diff(lum, axis=0, prepend=lum[:1, :]))
    edge_im = Image.fromarray((((gx + gy) > 10.0).astype(np.uint8) * 255), "L").filter(ImageFilter.MaxFilter(21))
    cand = wood_like & (np.asarray(edge_im) > 64)

    if person_mask is not None:
        pm = person_mask.convert("L")
        if pm.size != (W, H):
            pm = pm.resize((W, H), Image.BILINEAR)
        k_safe = max(15, min(41, int(min(W, H) * 0.032) | 1))
        pm_safe = pm.filter(ImageFilter.MaxFilter(k_safe))
        cand = cand & (np.asarray(pm_safe) < 32)

    sw = 128
    sh = max(32, int(round(H * (sw / float(W)))))
    small = np.asarray(
        Image.fromarray((cand.astype(np.uint8) * 255), "L").resize((sw, sh), Image.NEAREST)
    ) > 127
    visited = np.zeros_like(small, dtype=bool)
    best_pts = []
    for sy in range(sh):
        for sx in range(sw):
            if not small[sy, sx] or visited[sy, sx]:
                continue
            stack = [(sy, sx)]
            visited[sy, sx] = True
            comp = []
            while stack:
                cy, cx = stack.pop()
                comp.append((cy, cx))
                for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < sh and 0 <= nx < sw and small[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
            if len(comp) > len(best_pts):
                best_pts = comp

    area_pct = (len(best_pts) / float(sw * sh)) * 100.0
    if area_pct < 4.0:
        return None

    ys = [p[0] for p in best_pts]
    xs = [p[1] for p in best_pts]
    x0 = max(0, int(round(min(xs) * (W / float(sw)))))
    y0 = max(0, int(round(min(ys) * (H / float(sh)))))
    x1 = min(W, int(round((max(xs) + 1) * (W / float(sw)))))
    y1 = min(H, int(round((max(ys) + 1) * (H / float(sh)))))
    bw, bh = x1 - x0, y1 - y0
    if bw < 64 or bh < 64 or (bw * bh) > 0.36 * (W * H):
        return None

    # 若该家具区域本身已具备足够陈列细节（中高频梯度 >= 2.2），说明底图已自然画实，不再二次覆盖
    roi_grad = float((gx[y0:y1, x0:x1] + gy[y0:y1, x0:x1]).mean())
    if roi_grad >= 2.2:
        return {"already_detailed": True, "roi_grad": round(roi_grad, 2), "area_pct": round(area_pct, 2)}

    comp_small = np.zeros((sh, sw), dtype=np.uint8)
    for cy, cx in best_pts:
        comp_small[cy, cx] = 255
    fmask = Image.fromarray(comp_small, "L").resize((W, H), Image.BILINEAR)
    fmask = fmask.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(8))
    if person_mask is not None:
        pm = person_mask.convert("L")
        if pm.size != (W, H):
            pm = pm.resize((W, H), Image.BILINEAR)
        k_safe = max(15, min(41, int(min(W, H) * 0.032) | 1))
        pm_safe = pm.filter(ImageFilter.MaxFilter(k_safe)).filter(ImageFilter.GaussianBlur(6))
        f_arr = np.asarray(fmask, dtype=np.float32) * (1.0 - np.asarray(pm_safe, dtype=np.float32) / 255.0)
        fmask = Image.fromarray(np.clip(f_arr, 0, 255).astype(np.uint8), "L")

    return {
        "box": {"x": x0, "y": y0, "w": bw, "h": bh},
        "mask": fmask,
        "area_pct": round(area_pct, 2),
        "roi_grad": round(roi_grad, 2),
    }


_FILL_CABINET_SCENES = {
    "@SET_RECORD_SHOP", "@SET_BOOKSTORE", "@SET_BOOK_CAFE", "@SET_LIBRARY", "@SET_LIBRARY_HALL",
}


def fill_furniture_on_greybox(img_path, person_mask, c, scene_text, plate_neg, plate_loras, steps_dir, seed):
    """仅对书架/唱片翻阅柜类场景且定位到的木柜明显偏空时做局部填物，避免误涂洗衣房折叠桌或咖啡桌。"""
    key = scene_logic.resolve_scene_key(scene_text, (c or {}).get("client_meta"))
    tok = str(((c or {}).get("client_meta") or {}).get("scene_token") or "").strip().upper()
    if not (key in _FILL_CABINET_SCENES or tok in _FILL_CABINET_SCENES or _RECORD_RE.search(str(scene_text or "")) or _BOOK_RE.search(str(scene_text or ""))):
        return img_path, {"status": "skipped", "note": "non_shelf_scene"}
    loc = locate_furniture_region(img_path, person_mask)
    if not loc:
        return img_path, {"status": "skipped", "note": "no_furniture_region"}
    if loc.get("already_detailed"):
        return img_path, {"status": "skipped", "note": "already_detailed", "roi_grad": loc["roi_grad"]}
    box = loc["box"]
    fmask = loc["mask"]
    lead = "@style_lora_b" if "@style_lora_b" in str(scene_text or "").lower() else ""
    fill_p = build_furniture_fill_prompt(scene_text, lead_prefix=lead)
    fill_neg = slim.merge_neg(
        plate_neg,
        "person, girl, hand, fingers, arm, face, painting on cabinet panel, landscape picture, wall-to-wall shelves, dense barcode stripes",
    )
    env_loras = [{"name": c["scene_lora"], "weight": float(c.get("env_weight") or 1.0)}] if c.get("scene_lora") else list(plate_loras or [])[:1]
    fmask.save(os.path.join(steps_dir, "01c_furniture_mask.png"))
    rep_path, _ = hp.repaint(
        img_path, box, fill_p, fill_neg,
        denoise=0.58, scale=1.5, pad=0.25,
        steps=max(18, min(22, int(c.get("env_steps") or 20))),
        cfg=float(c.get("cfg") or 5.0),
        seed=int(seed) + 77, loras=env_loras,
        tag="furn", max_side=896, shape="rect", model=c.get("model") or "",
        match_weight=0.35,
    )
    base_im = Image.open(img_path).convert("RGB")
    rep_im = Image.open(rep_path).convert("RGB")
    if rep_im.size != base_im.size:
        rep_im = rep_im.resize(base_im.size, Image.LANCZOS)
    merged = Image.composite(rep_im, base_im, fmask)
    out_p = os.path.join(steps_dir, "01_plate_filled.png")
    merged.save(out_p)
    shutil.copy2(out_p, img_path)
    return img_path, {"status": "applied", "box": box, "area_pct": loc["area_pct"]}


def check_barcode_stripes(img_path, pose_json=None, threshold_ratio=0.45):
    """50ms 纯 CPU 背景高频竖条/条形码自检：放行局部宽距竖放，拦截满墙细密重复条纹。"""
    im = Image.open(img_path).convert("L")
    tw = 384
    th = max(64, int(round(im.height * (tw / float(max(1, im.width))))))
    arr = np.asarray(im.resize((tw, th), Image.BILINEAR), dtype=np.float32)

    gx = np.abs(np.diff(arr, axis=1))
    gy = np.abs(np.diff(arr, axis=0))

    fg_box = None
    if pose_json and os.path.isfile(pose_json):
        try:
            d = json.load(open(pose_json, encoding="utf-8"))
            if isinstance(d, dict):
                d = [d]
            pw = float(d[0].get("canvas_width") or im.width)
            ph = float(d[0].get("canvas_height") or im.height)
            pts = (d[0].get("people") or [{}])[0].get("pose_keypoints_2d") or []
            xs = [pts[i] * (tw / pw) for i in range(0, len(pts) - 2, 3) if pts[i + 2] > 0.2]
            ys = [pts[i + 1] * (th / ph) for i in range(0, len(pts) - 2, 3) if pts[i + 2] > 0.2]
            if len(xs) >= 5:
                fg_box = (max(0, int(min(xs) - 18)), max(0, int(min(ys) - 24)),
                          min(tw, int(max(xs) + 18)), min(th, int(max(ys) + 12)))
        except Exception:
            fg_box = None

    grid = 4
    bh, bw = th // grid, tw // grid
    checked, barcode_cells = 0, 0
    for r in range(grid):
        for col in range(grid):
            y0, y1 = r * bh, (r + 1) * bh
            x0, x1 = col * bw, (col + 1) * bw
            if fg_box:
                ix0, iy0 = max(x0, fg_box[0]), max(y0, fg_box[1])
                ix1, iy1 = min(x1, fg_box[2]), min(y1, fg_box[3])
                if ix1 > ix0 and iy1 > iy0 and ((ix1 - ix0) * (iy1 - iy0)) > 0.55 * (bw * bh):
                    continue
            checked += 1
            sub_x = gx[y0:min(y1, gx.shape[0]), x0:min(x1, gx.shape[1])]
            sub_y = gy[y0:min(y1, gy.shape[0]), x0:min(x1, gy.shape[1])]
            vx = float(sub_x.mean()) if sub_x.size else 0.0
            vy = float(sub_y.mean()) if sub_y.size else 1e-5
            prof = arr[y0:y1, x0:x1].mean(axis=0)
            prof = prof - prof.mean()
            spec = np.abs(np.fft.rfft(prof))
            total_e = float(spec[1:].sum()) + 1e-5
            hi_lo = max(3, int(len(spec) * 0.22))
            hi_hi = max(hi_lo + 1, int(len(spec) * 0.85))
            hi_ratio = float(spec[hi_lo:hi_hi].sum()) / total_e
            if vx > 11.5 and (vx / (vy + 1.0)) > 1.35 and hi_ratio > 0.58:
                barcode_cells += 1

    ratio = (barcode_cells / float(checked)) if checked else 0.0
    return {
        "ok": ratio < threshold_ratio,
        "barcode_ratio": round(ratio, 3),
        "barcode_cells": barcode_cells,
        "checked_cells": checked,
    }
