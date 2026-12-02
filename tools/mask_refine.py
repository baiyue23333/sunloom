# -*- coding: utf-8 -*-
"""b_lens 遮罩精细修正：1) 轻量持物分割并入（防伞/乐器截断锯齿）；2) 背手外凸指尖裁剪与底板背景补全。"""
import json
import os
import re

import numpy as np
from PIL import Image, ImageFilter

_HIDDEN_HAND_RE = re.compile(
    r"\bhands?\s+behind\b|\bhands\s+(?:in|inside|pushed into)\s+(?:the\s+|her\s+|his\s+)?pockets?\b",
    re.I,
)
_EXT_PROP_RE = re.compile(
    r"\b(?:umbrella|parasol|guitar|acoustic\s+guitar|violin|flute|sword|katana|staff|cane|walking\s+stick|broom|fishing\s+rod|baton)\b",
    re.I,
)


def _load_pose_dict(pose_json):
    if not pose_json or not os.path.isfile(pose_json):
        return {}
    try:
        data = json.load(open(pose_json, encoding="utf-8"))
        if isinstance(data, list):
            data = data[0] if data else {}
        return ((data or {}).get("people") or [{}])[0] or {}
    except Exception:
        return {}


def _hand_wrist_points(person, W, H):
    """提取可能外探的腕部(4/7)与手部21点坐标列表，返回 (pts_all, wrist_ys)。"""
    pts, wrist_ys = [], []
    pose = person.get("pose_keypoints_2d") or []
    for wi in (4, 7):
        if 3 * wi + 2 < len(pose):
            x, y, s = float(pose[3 * wi]), float(pose[3 * wi + 1]), float(pose[3 * wi + 2])
            if s > 0.15 and 0 <= x <= W and 0 <= y <= H:
                pts.append((x, y))
                wrist_ys.append(y)
    for hk in ("hand_left_keypoints_2d", "hand_right_keypoints_2d"):
        arr = person.get(hk) or []
        for i in range(0, len(arr) - 2, 3):
            x, y, s = float(arr[i]), float(arr[i + 1]), float(arr[i + 2])
            if s > 0.15 and 0 <= x <= W and 0 <= y <= H:
                pts.append((x, y))
    return pts, wrist_ys


def _chord_edge_x(m_arr, y_lo, y_hi, bx, bw, side_left):
    vals = []
    H = m_arr.shape[0]
    for yy in range(max(0, y_lo), min(H, y_hi)):
        xs = np.where(m_arr[yy] > 128)[0]
        if xs.size:
            vals.append(int(xs[0] if side_left else xs[-1]))
    return float(np.median(vals)) if vals else None


def _sync_sr4x_wipe(steps_dir, wipe_patch, box, wiped_rgb):
    """若 01b_sr4x.png 存在，同步擦除其中被判为背手外凸指尖的像素，防 02_body 采回残指。"""
    sr_p = os.path.join(steps_dir, "01b_sr4x.png") if steps_dir else ""
    if not sr_p or not os.path.isfile(sr_p):
        return
    try:
        import cv2
        sr = Image.open(sr_p).convert("RGB")
        sw, sh = sr.size
        x0, y0, x1, y1, W, H = box
        sx0, sy0 = int(round(x0 * sw / float(W))), int(round(y0 * sh / float(H)))
        sx1, sy1 = int(round(x1 * sw / float(W))), int(round(y1 * sh / float(H)))
        rw, rh = max(1, sx1 - sx0), max(1, sy1 - sy0)
        up_rgb = cv2.resize(wiped_rgb, (rw, rh), interpolation=cv2.INTER_CUBIC)
        up_m = cv2.resize(wipe_patch, (rw, rh), interpolation=cv2.INTER_LINEAR)
        arr = np.asarray(sr, dtype=np.float32)
        a = (up_m.astype(np.float32) / 255.0)[..., None]
        arr[sy0:sy1, sx0:sx1] = arr[sy0:sy1, sx0:sx1] * (1.0 - a) + up_rgb.astype(np.float32) * a
        Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").save(sr_p)
    except Exception:
        pass


def prune_hidden_hand_protrusions(plate_path, mask, pose_json, char_text="", steps_dir=""):
    """背手/双插兜场景：裁掉腕手在躯干外侧探出的小凸块并闭合衣摆，再用 TELEA 擦除底板残指。"""
    if not _HIDDEN_HAND_RE.search(str(char_text or "")):
        return plate_path, mask, {"status": "skipped", "note": "not_hidden_intent"}
    try:
        import cv2
    except Exception:
        return plate_path, mask, {"status": "skipped", "note": "no_cv2"}

    im_pil = Image.open(plate_path).convert("RGB")
    W, H = im_pil.size
    m_pil = mask.convert("L").resize((W, H), Image.LANCZOS) if mask.size != (W, H) else mask.convert("L")
    m = np.asarray(m_pil, dtype=np.uint8)
    nz = cv2.findNonZero((m > 128).astype(np.uint8))
    if nz is None:
        return plate_path, mask, {"status": "skipped", "note": "empty_mask"}
    bx, by, bw, bh = cv2.boundingRect(nz)
    body_px = int((m > 128).sum())
    if body_px < 200 or bh < 64:
        return plate_path, mask, {"status": "skipped", "note": "mask_too_small"}

    person = _load_pose_dict(pose_json)
    pts, wrist_ys = _hand_wrist_points(person, W, H)
    if not pts:
        return plate_path, mask, {"status": "skipped", "note": "no_pose_pts"}

    hx0, hx1 = int(min(p[0] for p in pts)) - 12, int(max(p[0] for p in pts)) + 12
    hy0, hy1 = int(min(p[1] for p in pts)) - 8, int(max(p[1] for p in pts)) + 14
    feet_guard = by + bh - max(16, int(bh * 0.04))
    if hy0 <= by + bh * 0.25 or hy1 >= feet_guard:
        return plate_path, mask, {"status": "skipped", "note": "outside_trunk_band"}

    cx_body = bx + bw * 0.5
    side_left = ((hx0 + hx1) * 0.5 < cx_body)
    y_wrist = float(np.median(wrist_ys)) if wrist_ys else float(hy0)
    # 从袖口/腕线起裁，避免切到上臂衣袖主体
    y_a = max(by + int(bh * 0.28), int(round(y_wrist)) - 4)
    y_b = min(feet_guard, hy1 + 14)
    if y_b <= y_a + 6:
        return plate_path, mask, {"status": "skipped", "note": "thin_band"}

    span_s = max(24, int(bh * 0.065))
    x_top = _chord_edge_x(m, y_a - span_s, y_a - 4, bx, bw, side_left)
    x_bot = _chord_edge_x(m, y_b + 4, min(feet_guard, y_b + span_s), bx, bw, side_left)
    if x_top is None or x_bot is None:
        return plate_path, mask, {"status": "skipped", "note": "no_chord_anchor"}

    cut = np.zeros_like(m)
    for yy in range(y_a, y_b + 1):
        t = (yy - y_a) / float(max(1, y_b - y_a))
        xl = int(round(x_top * (1.0 - t) + x_bot * t))
        if side_left:
            cut[yy, :max(0, xl)] = np.where(m[yy, :max(0, xl)] > 24, 255, 0)
        else:
            cut[yy, min(W, xl):] = np.where(m[yy, min(W, xl):] > 24, 255, 0)

    hwin = np.zeros_like(m)
    hwin[y_a:y_b + 1, max(0, hx0 - 24):min(W, hx1 + 24)] = 255
    cut = cv2.bitwise_and(cut, hwin)
    pruned_px = int(((m > 96) & (cut > 0)).sum())
    if pruned_px < 20 or pruned_px > body_px * 0.06:
        return plate_path, mask, {"status": "reverted", "pruned_pct": round(pruned_px / float(body_px) * 100, 2), "note": "gate_out_of_range"}

    new_m = m.copy()
    new_m[cut > 0] = 0
    # 局部顺滑闭合裁切口
    py0, py1 = max(0, y_a - 14), min(H, y_b + 14)
    px0, px1 = max(0, hx0 - 48), min(W, hx1 + 48)
    new_m[py0:py1, px0:px1] = cv2.morphologyEx(new_m[py0:py1, px0:px1], cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))

    # 用周边纯背景色替换衣内区域再跑 TELEA，严防深色袖口糊进走道背景
    rgb = np.asarray(im_pil, dtype=np.uint8)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    wipe = cv2.dilate(cut, np.ones((15, 15), np.uint8))
    wipe = np.where(new_m > 128, 0, wipe).astype(np.uint8)
    sub_bgr = bgr[py0:py1, px0:px1].copy()
    sub_wipe = wipe[py0:py1, px0:px1]
    sub_fg = (new_m[py0:py1, px0:px1] > 24)
    sub_bg = (m[py0:py1, px0:px1] < 8) & (sub_wipe == 0)
    if int(sub_bg.sum()) < 32:
        return plate_path, Image.fromarray(new_m, "L"), {"status": "mask_only", "pruned_pct": round(pruned_px / float(body_px) * 100, 2)}

    clean_in = sub_bgr.copy()
    try:
        from scipy import ndimage
        idx = ndimage.distance_transform_edt(~sub_bg, return_distances=False, return_indices=True)
        nearest_bg = sub_bgr[tuple(idx)]
        clean_in[sub_fg] = nearest_bg[sub_fg]
    except Exception:
        clean_in[sub_fg] = np.median(sub_bgr[sub_bg], axis=0).astype(np.uint8)
    inpainted = cv2.inpaint(clean_in, sub_wipe, 5, cv2.INPAINT_TELEA)
    soft_w = cv2.GaussianBlur(sub_wipe, (5, 5), 1.2).astype(np.float32) / 255.0
    soft_w[new_m[py0:py1, px0:px1] > 128] = 0.0
    sw3 = soft_w[..., None]
    blended_bgr = np.clip(sub_bgr.astype(np.float32) * (1.0 - sw3) + inpainted.astype(np.float32) * sw3, 0, 255).astype(np.uint8)
    blended_rgb = cv2.cvtColor(blended_bgr, cv2.COLOR_BGR2RGB)
    out_rgb = rgb.copy()
    out_rgb[py0:py1, px0:px1] = blended_rgb

    dst = os.path.join(steps_dir, "01c_pruned_bg.png") if steps_dir else plate_path
    Image.fromarray(out_rgb, "RGB").save(dst)
    _sync_sr4x_wipe(steps_dir, (soft_w * 255.0).astype(np.uint8), (px0, py0, px1, py1, W, H), blended_rgb)
    return dst, Image.fromarray(new_m, "L"), {
        "status": "applied",
        "pruned_pct": round(pruned_px / float(body_px) * 100, 2),
        "note": "ok",
    }


def _canny_enclosed(gray_roi, sy0, sy1, sx0, sx1):
    """用轻量 Canny + 闭运算给出与样本区相连的无强边阻隔范围，避免跨物体溢出。"""
    import cv2
    edges = cv2.Canny(gray_roi, 45, 130)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    free = (edges == 0).astype(np.uint8)
    num, lbl = cv2.connectedComponents(free, connectivity=4)
    ids = set(np.unique(lbl[sy0:sy1, sx0:sx1])) - {0}
    if not ids:
        return np.ones_like(free, dtype=bool)
    reg = np.isin(lbl, list(ids))
    return cv2.dilate(reg.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0


def attach_held_prop_mask(plate_path, mask, pose_json, char_text="", steps_dir="", hand_boxes=None):
    """对雨伞/长柄器物等刚性外伸持物做轻量 GrabCut 单连通提取，并入 mask_body 防交界锯齿。"""
    if not _EXT_PROP_RE.search(str(char_text or "")):
        return mask, {"status": "skipped", "note": "no_ext_prop"}
    try:
        import cv2
    except Exception:
        return mask, {"status": "skipped", "note": "no_cv2"}

    im_pil = Image.open(plate_path).convert("RGB")
    W, H = im_pil.size
    m_pil = mask.convert("L").resize((W, H), Image.LANCZOS) if mask.size != (W, H) else mask.convert("L")
    m = np.asarray(m_pil, dtype=np.uint8)
    nz = cv2.findNonZero((m > 128).astype(np.uint8))
    if nz is None:
        return mask, {"status": "skipped", "note": "empty_mask"}
    bx, by, bw, bh = cv2.boundingRect(nz)
    body_px = int((m > 128).sum())

    if hand_boxes is None:
        try:
            import reproj_parts as rp
            fb = rp.face_box_from_pose(pose_json, W, H) if pose_json else None
            hand_boxes = rp.hand_boxes_from_pose(pose_json, W, H, face_box=fb) if pose_json else []
        except Exception:
            hand_boxes = []
    if not hand_boxes:
        return mask, {"status": "skipped", "note": "no_hand_box"}

    hb = max(hand_boxes, key=lambda b: float(b.get("score") or 0.0))
    hx, hy, hw, hh = int(hb["x"]), int(hb["y"]), max(12, int(hb["w"])), max(12, int(hb["h"]))
    rx0 = max(0, hx - int(bh * 0.16))
    rx1 = min(W, hx + hw + int(bh * 0.10))
    ry0 = max(0, hy - int(hh * 0.35))
    ry1 = min(H, min(by + bh + 6, hy + hh + int(bh * 0.56)))
    rw_s, rh_s = rx1 - rx0, ry1 - ry0
    if rw_s < 24 or rh_s < 24:
        return mask, {"status": "skipped", "note": "roi_too_small"}

    bgr = cv2.cvtColor(np.asarray(im_pil, dtype=np.uint8), cv2.COLOR_RGB2BGR)
    roi = bgr[ry0:ry1, rx0:rx1]
    roim = m[ry0:ry1, rx0:rx1]

    sy0 = min(rh_s - 2, max(0, hy + hh - ry0 + 2))
    sy1 = min(rh_s, max(sy0 + 4, hy + hh - ry0 + max(18, int(hh * 0.45))))
    sx0 = max(0, hx - rx0 - int(hw * 0.15))
    sx1 = min(rw_s, hx + int(hw * 0.85) - rx0)
    s_px, s_m = roi[sy0:sy1, sx0:sx1], roim[sy0:sy1, sx0:sx1]
    valid_s = s_px[s_m < 64]
    if len(valid_s) < 16:
        valid_s = s_px.reshape(-1, 3)
    if len(valid_s) == 0:
        return mask, {"status": "skipped", "note": "empty_sample"}

    u_bgr = np.median(valid_s.astype(np.float32), axis=0)
    lab_roi = cv2.cvtColor(roi, cv2.COLOR_BGR2LAB).astype(np.float32)
    u_lab = cv2.cvtColor(np.uint8([[u_bgr]]), cv2.COLOR_BGR2LAB).astype(np.float32)[0, 0]
    cdist = np.linalg.norm(lab_roi - u_lab, axis=-1)

    depth_ok = np.ones((rh_s, rw_s), dtype=bool)
    far_bg = np.zeros((rh_s, rw_s), dtype=bool)
    depth_p = os.path.join(steps_dir, "01d_da3_depth.png") if steps_dir else ""
    if depth_p and os.path.isfile(depth_p):
        d_full = np.asarray(Image.open(depth_p).convert("L").resize((W, H), Image.BILINEAR), dtype=np.float32)
        d_hand = float(np.median(d_full[max(0, hy):min(H, hy + hh), max(0, hx):min(W, hx + hw)]))
        roid = d_full[ry0:ry1, rx0:rx1]
        depth_ok = roid >= (d_hand - 18.0)
        far_bg = roid < (d_hand - 20.0)

    cand = ((cdist < 26.0) & depth_ok).astype(np.uint8)
    num, lbl, _, _ = cv2.connectedComponentsWithStats(cand, 8)
    s_ids = set(np.unique(lbl[sy0:sy1, sx0:sx1])) - {0}
    prop_seed = np.isin(lbl, list(s_ids))
    # 若颜色孤立块偏小但 Canny 有明确封闭边，补充封闭核心作为软种子
    if int(prop_seed.sum()) < max(48, int(hw * hh * 0.08)):
        enc = _canny_enclosed(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY), sy0, sy1, sx0, sx1)
        prop_seed = prop_seed | (enc & depth_ok & (cdist < 34.0))
    if int(prop_seed.sum()) < max(48, int(hw * hh * 0.08)):
        return mask, {"status": "skipped", "note": "empty_prop_seed"}

    gc = np.full((rh_s, rw_s), cv2.GC_PR_BGD, dtype=np.uint8)
    gc[:4, :] = cv2.GC_BGD; gc[-4:, :] = cv2.GC_BGD; gc[:, :4] = cv2.GC_BGD; gc[:, -4:] = cv2.GC_BGD
    core = cv2.erode((roim > 180).astype(np.uint8), np.ones((5, 5), np.uint8))
    gc[core > 0] = cv2.GC_FGD
    gc[prop_seed] = cv2.GC_PR_FGD
    gc[far_bg & (roim < 32)] = cv2.GC_BGD
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(roi, gc, None, bgd, fgd, 4, cv2.GC_INIT_WITH_MASK)
    except Exception as e:  # noqa: BLE001
        return mask, {"status": "skipped", "note": "grabcut_err:" + str(e)[:40]}

    fg = ((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)).astype(np.uint8)
    num2, lbl2, _, _ = cv2.connectedComponentsWithStats(fg, 8)
    hy_l0, hy_l1 = max(0, hy - ry0), min(rh_s, hy + hh - ry0)
    hx_l0, hx_l1 = max(0, hx - rx0), min(rw_s, hx + hw - rx0)
    h_ids = set(np.unique(lbl2[hy_l0:hy_l1, hx_l0:hx_l1])) - {0}
    kept = np.isin(lbl2, list(h_ids)).astype(np.uint8)
    added = kept & (roim < 128)
    add_px = int(added.sum())
    add_ratio = add_px / float(max(1, body_px))
    abx, aby, abw, abh = cv2.boundingRect(added)
    if add_ratio < 0.002 or add_ratio > 0.42 or abw > rw_s * 0.88:
        return mask, {"status": "reverted", "added_pct": round(add_ratio * 100, 2), "note": "gate_rejected"}

    add_canvas = np.zeros((H, W), dtype=np.uint8)
    add_canvas[ry0:ry1, rx0:rx1] = (added * 255).astype(np.uint8)
    add_pil = Image.fromarray(add_canvas, "L").filter(ImageFilter.GaussianBlur(1.5))
    merged = np.maximum(m, np.asarray(add_pil, dtype=np.uint8))
    return Image.fromarray(merged, "L"), {"status": "applied", "added_pct": round(add_ratio * 100, 2), "note": "ok"}
