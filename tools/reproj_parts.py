# -*- coding: utf-8 -*-
"""重映工作台几何/骨架解析与遮罩辅助（从 coop_reproject.py 拆出）。"""
import json
import math
import os
import tempfile

import numpy as np
from PIL import Image, ImageChops, ImageFilter

import cutout
import hand_precise as hp
import plate_detail as pd
import sdp_body_mask as sbm


def align8(v, lo=256, hi=2048):
    v = max(lo, min(hi, int(round(v))))
    return max(lo, v - (v % 8))


def detect_safe(img_path):
    try:
        return hp.detect_raw(img_path)
    except Exception as e:  # noqa: BLE001
        print("[pose] 检测跳过:", str(e)[:80], flush=True)
        return {}


def _dilate_alpha(a, W, H, bh=None):
    """按人物身高微扩并轻羽化，避免过宽外扩把高光背景拖进 02_body 重绘区产生白晕。"""
    core = a.point(lambda v: 255 if v >= 112 else (0 if v <= 20 else v))
    ref_h = float(bh or min(W, H))
    core = core.filter(ImageFilter.MaxFilter(3 if ref_h < 1300 else 5))
    return core.filter(ImageFilter.GaussianBlur(max(1, min(3, int(ref_h * 0.002)))))


def _roi_birefnet_union(plate_path, sdp_m, W, H):
    """按 SDPose 人体框裁剪局部做 BiRefNet 轮廓合并，包住礼服裙摆与垂落外套而不误抓远处背景。"""
    bb = sdp_m.getbbox()
    if not bb:
        return None
    bx0, by0, bx1, by1 = bb
    bw, bh = bx1 - bx0, by1 - by0
    px, pt, pb = max(48, int(bw * 0.45)), max(32, int(bh * 0.16)), max(24, int(bh * 0.12))
    rx0, ry0 = max(0, bx0 - px), max(0, by0 - pt)
    rx1, ry1 = min(W, bx1 + px), min(H, by1 + pb)
    rw, rh = rx1 - rx0, ry1 - ry0
    if rw < 64 or rh < 64:
        return None
    fd, tmp_roi = tempfile.mkstemp(suffix=".png", prefix="reproj_roi_")
    os.close(fd)
    try:
        Image.open(plate_path).convert("RGB").crop((rx0, ry0, rx1, ry1)).save(tmp_roi)
        matte = cutout.make_matte(tmp_roi, backend="birefnet", crop=False)
        if isinstance(matte, str):
            matte = Image.open(matte)
        a = matte.convert("RGBA").split()[3]
        if a.size != (rw, rh):
            a = a.resize((rw, rh), Image.LANCZOS)
        fg_pct = float((np.asarray(a) >= 96).mean()) * 100.0
        if not (2.5 <= fg_pct <= 82.0):
            return None
        a = _dilate_alpha(a, W, H, bh=bh)
        canvas = Image.new("L", (W, H), 0)
        canvas.paste(a, (rx0, ry0))
        if (getattr(sdp_m, "info", None) or {}).get("humanoid_fallback"):
            return canvas
        sdp_core = sdp_m.filter(ImageFilter.MinFilter(7)) if min(bw, bh) >= 60 else sdp_m
        sdp_core = ImageChops.darker(sdp_core, canvas.filter(ImageFilter.MaxFilter(11)))
        return ImageChops.lighter(sdp_core, canvas)
    except Exception:
        return None
    finally:
        try:
            os.remove(tmp_roi)
        except OSError:
            pass


def build_body_mask(plate_path, pose_json, W, H, cx_frac, gy_frac, ratio):
    sdp_fb = None
    if pose_json and os.path.isfile(pose_json):
        try:
            m, cov = sbm.body_mask(pose_json, W, H, grow=1.06)
            is_fb = bool((getattr(m, "info", None) or {}).get("humanoid_fallback"))
            if m is not None and 1.0 <= cov <= 78.0:
                merged = _roi_birefnet_union(plate_path, m, W, H)
                if merged is not None:
                    mcov = float(np.asarray(merged).mean()) / 255.0 * 100.0
                    strat_ok = "birefnet" if is_fb else "birefnet+sdpose"
                    print("[mask] %s %.1f%%" % ("BiRefNet替换塌缩模板" if is_fb else "BiRefNet+SDPose", mcov), flush=True)
                    return merged, strat_ok, round(mcov, 2)
                if not is_fb and cov >= 2.2:
                    print("[mask] SDPose 骨架 %.1f%%" % cov, flush=True)
                    return m, "sdpose", round(cov, 2)
                sdp_fb = (m, cov)
            if m is not None and 0.25 <= cov < 1.0:
                merged = _roi_birefnet_union(plate_path, m, W, H)
                if merged is not None:
                    mcov = float(np.asarray(merged).mean()) / 255.0 * 100.0
                    if mcov <= max(4.5, cov * 4.0):
                        strat_ok = "birefnet" if is_fb else "birefnet+sdpose"
                        print("[mask] %s %.2f%%" % ("BiRefNet替换塌缩小人" if is_fb else "BiRefNet+SDPose小人", mcov), flush=True)
                        return merged, strat_ok, round(mcov, 2)
                sdp_fb = (m, cov)
        except Exception as e:  # noqa: BLE001
            print("[mask] 骨架失败:", str(e)[:70], flush=True)

    try:
        matte = cutout.make_matte(plate_path, backend="birefnet", crop=False)
        if isinstance(matte, str):
            matte = Image.open(matte)
        a = matte.convert("RGBA").split()[3]
        if a.size != (W, H):
            a = a.resize((W, H), Image.LANCZOS)
        cov = float(np.asarray(a).mean()) / 255.0 * 100.0
        if sdp_fb is not None:
            fb_arr = np.asarray(sdp_fb[0]) > 64
            a_arr = np.asarray(a) > 64
            overlap = bool((fb_arr & a_arr).any())
            if not overlap or cov > max(4.5, sdp_fb[1] * 4.0):
                print("[mask] 全图BiRefNet抓偏(%.1f%% vs 骨架%.2f%%)，改用SDPose小人框" % (cov, sdp_fb[1]), flush=True)
                return sdp_fb[0], "sdpose_small", round(sdp_fb[1], 2)
        if (0.5 if sdp_fb is None else 1.8) <= cov <= 72.0:
            print("[mask] BiRefNet %.1f%%" % cov, flush=True)
            bb_a = a.getbbox()
            return _dilate_alpha(a, W, H, bh=(bb_a[3] - bb_a[1]) if bb_a else None), "birefnet", round(cov, 2)
    except Exception as e:  # noqa: BLE001
        print("[mask] BiRefNet 跳过:", str(e)[:70], flush=True)

    if sdp_fb is not None:
        print("[mask] SDPose 小人保留 %.2f%%" % sdp_fb[1], flush=True)
        return sdp_fb[0], "sdpose_small", round(sdp_fb[1], 2)

    fh = max(64, int(H * max(0.18, min(0.88, ratio or 0.30))))
    fw = int(fh * 0.48)
    cx = int(W * max(0.15, min(0.85, cx_frac or 0.34)))
    feet = int(H * max(0.45, min(0.96, gy_frac or 0.88)))
    box = (max(0, cx - fw // 2), max(0, feet - fh), min(W, cx + fw // 2), feet)
    m = sbm._humanoid(Image.new("L", (W, H), 0), box, W, H)
    m = m.filter(ImageFilter.GaussianBlur(max(6, int(min(W, H) * 0.01))))
    cov = float(np.asarray(m).mean()) / 255.0 * 100.0
    print("[mask] 回退人形站位框 cov=%.1f%%" % cov, flush=True)
    return m, "geometric_fallback", round(cov, 2)


def face_box_from_pose(pose_json, W, H):
    if not pose_json or not os.path.isfile(pose_json):
        return None
    pts, _, _ = sbm.load_pose(pose_json)
    if len(pts) < 18:
        return None
    anchor, torso_h, sw, _body_h, valid_face = sbm.head_scale_and_valid(pts, W, H, thr=0.18)
    face_pts = [valid_face[i] for i in (0, 14, 15, 16, 17) if i in valid_face]
    if len(face_pts) < 2 and 0 not in valid_face and anchor is None:
        return None
    ears = [valid_face.get(16), valid_face.get(17)]
    eyes = [valid_face.get(14), valid_face.get(15)]
    if ears[0] and ears[1]:
        r = math.hypot(ears[0][0] - ears[1][0], ears[0][1] - ears[1][1]) * 0.95
    elif eyes[0] and eyes[1]:
        r = math.hypot(eyes[0][0] - eyes[1][0], eyes[0][1] - eyes[1][1]) * 1.95
    elif sw > 0:
        r = sw * 0.42
    else:
        r = min(W, H) * 0.05
    r_floor = max(14.0, torso_h * 0.22 if torso_h > 12 else 0.0, sw * 0.36 if sw > 0 else 0.0)
    r_ceil = min(max(36.0, torso_h * 0.55 if torso_h > 12 else min(W, H) * 0.10), W * 0.14, H * 0.11)
    r = max(r_floor, min(r_ceil, r))

    if face_pts:
        cx = sum(p[0] for p in face_pts) / len(face_pts)
        cy = sum(p[1] for p in face_pts) / len(face_pts) - r * 0.08
    else:
        cx, cy = anchor[0], anchor[1] - r * 1.1

    x0, y0 = int(max(0, cx - r * 1.15)), int(max(0, cy - r * 1.20))
    x1, y1 = int(min(W, cx + r * 1.15)), int(min(H, cy + r * 0.78))
    bw, bh = x1 - x0, y1 - y0
    if bw < 14 or bh < 14:
        return None
    return {"x": x0, "y": y0, "w": bw, "h": bh}


def hand_boxes_from_pose(pose_json, W, H, face_box=None):
    if not pose_json or not os.path.isfile(pose_json):
        return []
    try:
        data = json.load(open(pose_json, encoding="utf-8"))
        if isinstance(data, dict):
            data = [data]
        person = (data[0].get("people") or [{}])[0]
    except Exception:
        return []

    fh = float(face_box["h"]) if face_box else min(W, H) * 0.14
    max_rad = max(42.0, fh * 1.45)
    out = []
    for key, label in (("hand_left_keypoints_2d", "left"), ("hand_right_keypoints_2d", "right")):
        arr = person.get(key) or []
        pts = [(arr[i], arr[i + 1], arr[i + 2]) for i in range(0, len(arr) - 2, 3)]
        valid = [p for p in pts if p[2] > 0.18 and 0 <= p[0] <= W and 0 <= p[1] <= H]
        if len(valid) < 6:
            continue
        mx = float(np.median([p[0] for p in valid]))
        my = float(np.median([p[1] for p in valid]))
        valid = [p for p in valid if math.hypot(p[0] - mx, p[1] - my) <= max_rad]
        if len(valid) < 6:
            continue
        xs, ys = [p[0] for p in valid], [p[1] for p in valid]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 10.0)
        pad = 0.24 * span + 10
        x0, y0 = int(max(0, min(xs) - pad)), int(max(0, min(ys) - pad))
        x1, y1 = int(min(W, max(xs) + pad)), int(min(H, max(ys) + pad))
        bw, bh = x1 - x0, y1 - y0
        area = (bw * bh) / float(W * H)
        if bw < 12 or bh < 12 or area < 0.00035 or area > 0.16 or max(bw, bh) > max(fh * 2.1, min(W, H) * 0.25):
            continue
        if x0 <= 2 or y0 <= 2 or x1 >= W - 2 or y1 >= H - 2:
            continue
        score = max(p[2] for p in valid)
        if score < 0.45 or len(valid) < 7 or span < 12.0:
            continue
        box = {"x": x0, "y": y0, "w": bw, "h": bh, "hand": label, "score": float(score), "points": len(valid)}
        poly = hp.hand_polygon(pose_json, label)
        if poly is not None:
            box["polygon"] = poly.reshape(-1, 2).tolist()
        out.append(box)
    out.sort(key=lambda b: -b["score"])
    if len(out) == 2:
        a, b = out[0], out[1]
        ix = max(0, min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"]))
        iy = max(0, min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"]))
        min_area = float(max(1, min(a["w"] * a["h"], b["w"] * b["h"])))
        if (ix * iy) / min_area >= 0.65 and a["score"] >= b["score"] * 1.25:
            out = [a]
    return out[:2]


def apply_feet_shadow(img, pose_json, light="", strength=150):
    if not pose_json or not os.path.isfile(pose_json):
        return img, 0
    W, H = img.size
    try:
        _, feet, _, _ = pd.load_pts(pose_json)
    except Exception:
        return img, 0
    visible_feet = [(x, y, s) for x, y, s in feet if s >= 0.2 and 4 <= x <= W - 4 and 4 <= y <= H - 4]
    if not visible_feet:
        return img, 0
    out, fn = pd.feet_shadow(img, visible_feet, strength=int(strength))
    import detail_refine
    out = detail_refine.apply_foot_ao(out, visible_feet)
    if light in ("left", "right") and visible_feet:
        from PIL import ImageDraw
        fx = sum(p[0] for p in visible_feet) / len(visible_feet)
        fy = max(p[1] for p in visible_feet)
        dx = int(H * 0.13) * (1 if light == "left" else -1)
        sh = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(sh)
        x0, x1 = sorted([fx - int(W * 0.025), fx + dx + int(W * 0.025)])
        d.polygon([(fx - int(W * 0.022), fy - 2), (fx + int(W * 0.022), fy - 2),
                   (fx + dx + int(W * 0.03), fy + int(H * 0.032)), (fx + dx - int(W * 0.015), fy + int(H * 0.032))], fill=140)
        sh = sh.filter(ImageFilter.GaussianBlur(max(10, int(H * 0.02))))
        a = np.asarray(out).astype(np.float32)
        a *= (1.0 - np.asarray(sh, dtype=np.float32)[..., None] / 255.0 * 0.36)
        out = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    return out, fn


def compose_char_on_scene(plate_path, char_path, steps_dir, x_frac, gy_frac, ratio, scale_canvas=1.5):
    """B 双画流水线：画布 1.5× 扩容留足人物像素 → 高分灰底人物抠图直贴 → 输出溶边遮罩。"""
    import fusion
    im = Image.open(plate_path).convert("RGB")
    W, H = im.size
    if scale_canvas > 1.01 and max(W, H) < 1600:
        nw = max(512, (int(round(W * scale_canvas)) // 8) * 8)
        nh = max(512, (int(round(H * scale_canvas)) // 8) * 8)
        im = im.resize((nw, nh), Image.LANCZOS)
        W, H = nw, nh
    matte = cutout.make_matte(char_path, backend="birefnet", crop=True)
    if isinstance(matte, str):
        matte = Image.open(matte)
    fg = matte.convert("RGBA")
    bb = fg.split()[3].getbbox()
    if bb:
        fg = fg.crop(bb)
    target_h = max(64, int(H * max(0.20, min(0.85, ratio or 0.40))))
    target_w = max(32, int(fg.width * (target_h / float(max(fg.height, 1)))))
    fg = fg.resize((target_w, target_h), Image.LANCZOS)
    cx = int(W * max(0.15, min(0.85, x_frac or 0.36)))
    feet_y = min(H, int(H * max(0.45, min(0.96, gy_frac or 0.88))))
    px = max(0, min(W - target_w, cx - target_w // 2))
    py = max(0, feet_y - target_h)
    try:
        fg, _ = fusion.lowfreq_match(fg, im, (px, py, px + target_w, py + target_h), weight=0.28)
    except Exception:
        pass
    alpha_soft = fg.split()[3].filter(ImageFilter.GaussianBlur(1.2))
    comp = im.copy()
    comp.paste(fg.convert("RGB"), (px, py), alpha_soft)
    pre_path = os.path.join(steps_dir, "02_pre_melt.png")
    comp.save(pre_path)
    mask = Image.new("L", (W, H), 0)
    mask.paste(fg.split()[3], (px, py))
    mask = mask.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.GaussianBlur(8))
    return pre_path, mask


def run_b_stage(c, cur, steps_dir, char_loras, char_neg, mf, run_job, dedup_join, merge_neg):
    """B 双画流水线人物阶段：灰底高分人物卡 → 1.5× 画布 BiRefNet 直贴 → 返回溶边输入与 0.52 重打光提示。"""
    p = dedup_join(c["char"], "full body standing, solid neutral mid-grey background, clean studio lighting")
    neg = merge_neg(char_neg, "complex background, scenery, outdoors, furniture, floor shadow, white background")
    job = {"prompt": p, "negative": neg, "width": 768, "height": 1152, "steps": min(28, c["steps"]),
           "cfg": c["cfg"], "seed": c["seed"] + 1, "loras": char_loras, "prefix": "REPROJ_bchar", "mode": "t2i", "save_to": "paper"}
    if c["model"]:
        job["model"] = c["model"]
    char_raw = run_job(job, "独立人物卡")
    pre, mask = compose_char_on_scene(cur, char_raw, steps_dir, c["x"], c["ground_y"], c["ratio"], scale_canvas=1.5)
    mf["mask"] = {"strategy": "standalone_birefnet_melt_1.5x", "cov_pct": 0.0, "pose_json": ""}
    ls = "warm key light from the left, " if c["light"] == "left" else ("warm key light from the right, " if c["light"] == "right" else "")
    btxt = dedup_join(c["char"], c["scene"], ls + "bright rim backlight wrapping hair and shoulders, ambient bounce shading, integrated into room lighting")
    return pre, mask, btxt, 0.52


def upscale_plate_safe(plate_path, steps_dir, scale=1.5, max_side=2560, bg_detail="sr_blend"):
    """薄转发至 detail_refine.upscale_plate_safe，保持向后兼容与单文件 <20KB。"""
    import detail_refine
    return detail_refine.upscale_plate_safe(plate_path, steps_dir, scale=scale, max_side=max_side, bg_detail=bg_detail)


def proportion_cue(scene_text, char_text, ratio):
    """根据默认/选定人物占比（ratio=人物占画高）为 01_plate 补充景别提示；auto / <=0 时由模型自定，不注入。"""
    if not str(char_text or "").strip() or ratio is None or str(ratio).strip().lower() == "auto":
        return ""
    r = float(ratio)
    if r <= 0:
        return ""
    joined = (str(scene_text or "") + " " + str(char_text or "")).lower()
    if any(k in joined for k in ("close-up", "portrait", "upper body", "cowboy shot", "wide shot", "very wide", "distant view",
                                 "telephoto", "low camera", "floor tilted", "worm's-eye", "camera placed on the ground",
                                 "knee-height", "overhead", "top-down", "high angle", "eye-level",
                                 "14mm", "85mm", "135mm", "fisheye", "tilt-shift", "macro", "framed by", "framed through")):
        return ""
    if r <= 0.22:
        cue = "very wide shot, full body standing, distant small figure, expansive scenery surrounding character"
    elif r <= 0.29:
        cue = "wide shot, full body standing, figure occupying a quarter of frame height, expansive background visible"
    elif r <= 0.38:
        cue = "wide medium-long shot, full body standing, figure occupying one third of frame height, spacious environmental surroundings"
    else:
        cue = "medium full shot, full body standing, clear environmental background"
    # 已有显式全身/中景景别词时只保留占比与留白描述，不再叠第二套景别词
    if any(k in joined for k in ("full body", "full-body", "medium shot", "medium full", "long shot", "head-to-toe",
                                 "waist-up", "knee-up", "three-quarter", "bust shot", "chest up")):
        cue = ", ".join(s for s in cue.split(", ") if "shot" not in s and "full body" not in s)
    return cue


def refine_hands_on_image(img_path, loras=None, seed=0, model=""):
    """对单图出图结果做 SDPose 检手 + AnimeSharp 放大局部精修，返回修复手部数量。"""
    if not os.path.isfile(img_path):
        return 0
    W, H = Image.open(img_path).size
    raw = detect_safe(img_path)
    pjson = raw.get("json")
    if not pjson:
        return 0
    fb = face_box_from_pose(pjson, W, H)
    hbs = hand_boxes_from_pose(pjson, W, H, face_box=fb)
    if not hbs:
        return 0
    neg = "extra fingers, fused fingers, missing fingers, deformed hand, six fingers, mutated hands, bad anatomy, text, watermark, blurry"
    prompt = "masterpiece, best quality, delicate anime hand, five separate slender fingers, clean finger joints, same art style"
    cur, fixed = img_path, 0
    with tempfile.TemporaryDirectory(prefix="t2i_hand_") as tmpd:
        cur = os.path.join(tmpd, "src.png")
        Image.open(img_path).convert("RGB").save(cur)
        for idx, hb in enumerate(hbs):
            try:
                cur, _ = hp.repaint(cur, hb, prompt, neg, denoise=0.56, scale=3.5, pad=0.55,
                                    steps=24, cfg=5.2, seed=(int(seed) or 1000) + 10 + idx,
                                    loras=(loras or [])[:2], tag="t2ihand%d" % (idx + 1), max_side=768, model=model or "")
                fixed += 1
            except Exception as e:  # noqa: BLE001
                print("[t2i_handfix] 跳过:", str(e)[:80], flush=True)
        if fixed and os.path.isfile(cur):
            Image.open(cur).convert("RGB").save(img_path)
    return fixed


def cap_loras(loras, max_total=1.55):
    """多枚 LoRA 串联时按总权重上限等比收口，防止 3D 化/高光畸变。"""
    items = [dict(x) for x in (loras or []) if isinstance(x, dict) and str(x.get("name") or "").strip()]
    total = sum(max(0.0, float(x.get("weight") or 0.0)) for x in items)
    if not items or max_total <= 0 or total <= max_total + 1e-6:
        return items
    scale = max_total / total
    for x in items:
        w = float(x.get("weight") or 0.0)
        x["weight"] = round(w * scale, 3) if w > 0 else round(w, 3)
    return items