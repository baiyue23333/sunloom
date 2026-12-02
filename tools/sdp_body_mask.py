# -*- coding: utf-8 -*-
"""骨架蒙版：SDPose 的 18 个身体点 → 躯干多边形 + 四肢粗带 + 头部椭圆。

适用前提：画面里**已经有人**（素体法）。在空区域上没得用。
"""
import json
import math
import os

from PIL import Image, ImageDraw, ImageFilter
import numpy as np

# COCO-18 顺序
NOSE, NECK = 0, 1
RS, RE, RW = 2, 3, 4
LS, LE, LW = 5, 6, 7
RH, RK, RA = 8, 9, 10
LH, LK, LA = 11, 12, 13
REYE, LEYE, REAR, LEAR = 14, 15, 16, 17


def load_pose(json_path):
    d = json.load(open(json_path, encoding="utf-8"))
    if isinstance(d, dict):
        d = [d]
    p = (d[0].get("people") or [{}])[0]
    arr = p.get("pose_keypoints_2d") or []
    pts = [(arr[i], arr[i + 1], arr[i + 2]) for i in range(0, len(arr) - 2, 3)]
    return pts, int(d[0].get("canvas_width") or 0), int(d[0].get("canvas_height") or 0)


def _humanoid(M, box, W, H):
    """骨架塌缩时的兜底：按收腰自然人形比例画胶囊轮廓，不再画宽方块。"""
    x0, y0, x1, y1 = [int(v) for v in box]
    bw, bh = max(8, x1 - x0), max(20, y1 - y0)
    d = ImageDraw.Draw(M)
    cx = (x0 + x1) / 2
    hr = max(3.0, bh * 0.075)
    d.ellipse((cx - hr, y0, cx + hr, y0 + hr * 2.0), fill=255)
    sw, ww, hw = bw * 0.30, bw * 0.19, bw * 0.25
    d.polygon([(cx - sw, y0 + bh * 0.14), (cx + sw, y0 + bh * 0.14),
               (cx + ww, y0 + bh * 0.36), (cx + hw, y0 + bh * 0.54),
               (cx - hw, y0 + bh * 0.54), (cx - ww, y0 + bh * 0.36)], fill=255)
    lw = max(4, int(bw * 0.14))
    for sx in (-1, 1):
        lx = cx + sx * hw * 0.42
        d.line([(lx, y0 + bh * 0.52), (lx + sx * bw * 0.04, y1)], fill=255, width=lw)
    aw = max(4, int(bw * 0.10))
    for sx in (-1, 1):
        d.line([(cx + sx * sw * 0.82, y0 + bh * 0.15),
                (cx + sx * sw * 0.92, y0 + bh * 0.48)], fill=255, width=aw)
    return M


def head_scale_and_valid(pts, W, H, sx=1.0, sy=1.0, thr=0.18):
    """按颈/肩/髋躯干尺度剔除远离脖颈的背景幻觉五官点，返回 (anchor, torso_h, sw, body_h, face_dict)。"""
    def g(i):
        if i >= len(pts):
            return None
        x, y, s = float(pts[i][0]) * sx, float(pts[i][1]) * sy, float(pts[i][2])
        return (x, y) if s > thr and 0 <= x <= W and 0 <= y <= H else None

    rs, ls, rh, lh = g(RS), g(LS), g(RH), g(LH)
    neck = g(NECK) or (((rs[0] + ls[0]) * 0.5, (rs[1] + ls[1]) * 0.5) if (rs and ls) else None)
    hips = (((rh[0] + lh[0]) * 0.5, (rh[1] + lh[1]) * 0.5) if (rh and lh) else (rh or lh))
    sw = math.hypot(rs[0] - ls[0], rs[1] - ls[1]) if (rs and ls) else 0.0
    torso_h = abs(hips[1] - neck[1]) if (hips and neck) else 0.0
    body_pts = [g(i) for i in (NECK, RS, RE, RW, LS, LE, LW, RH, RK, RA, LH, LK, LA)]
    body_ys = [p[1] for p in body_pts if p]
    body_h = (max(body_ys) - min(body_ys)) if len(body_ys) >= 2 else 0.0
    anchor = neck
    if anchor is None and body_ys:
        anchor = (float(np.median([p[0] for p in body_pts if p])), min(body_ys))
    head_lim = max(56.0, torso_h * 0.90 if torso_h > 12 else body_h * 0.30, sw * 1.45, min(W, H) * 0.06)
    face = {}
    for idx in (NOSE, REYE, LEYE, REAR, LEAR):
        p = g(idx)
        if p and (anchor is None or (math.hypot(p[0] - anchor[0], p[1] - anchor[1]) <= head_lim and p[1] <= anchor[1] + head_lim * 0.35)):
            face[idx] = p
    return anchor, torso_h, sw, body_h, face


def body_mask(json_path, W, H, grow=1.12):
    """返回 (mask L 图, 覆盖率%)；点不够时返回 (None, 0)。"""
    pts, pw, ph = load_pose(json_path)
    if len(pts) < 14:
        return None, 0.0
    ok = [p for p in pts if p[2] > 0.2 and p[0] >= 0 and p[1] >= 0]
    if len(ok) < 8:
        return None, 0.0

    _, _, _, _, valid_face = head_scale_and_valid(pts, W, H, thr=0.2)
    core = [pts[i] for i in (NECK, RS, LS, RH, LH) if i < len(pts) and pts[i][2] > 0.2 and pts[i][0] >= 0 and pts[i][1] >= 0]
    ref_pts = core if len(core) >= 3 else ok
    tx = float(np.median([p[0] for p in ref_pts]))
    ty = float(np.median([p[1] for p in ref_pts]))
    core_ys = [p[1] for p in ref_pts]
    core_h = max(24.0, (max(core_ys) - min(core_ys)) * 2.2)
    max_r = max(core_h * 1.45, min(W, H) * 0.36)
    ok_filt = [p for p in ok if math.hypot(p[0] - tx, p[1] - ty) <= max_r]
    if len(ok_filt) >= 6:
        ok = ok_filt

    def pt(i):
        if i in (NOSE, REYE, LEYE, REAR, LEAR):
            return valid_face.get(i)
        x, y, s = pts[i]
        if s <= 0.2 or x < 0 or y < 0:
            return None
        if math.hypot(x - tx, y - ty) > max_r:
            return None
        return (x, y)

    # 用肩膀宽度做身体尺度（侧身/四分之三视角肩宽会收窄，用身高兜底避免细线条过细）
    ys_all = [p[1] for p in ok]
    body_h_est = max(20.0, max(ys_all) - min(ys_all))
    rs, ls = pt(RS), pt(LS)
    if rs and ls:
        sw = max(math.hypot(rs[0] - ls[0], rs[1] - ls[1]), body_h_est * 0.14)
    else:
        sw = max(40.0, body_h_est * 0.22)

    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)

    # 躯干：肩—髋多边形
    rh, lh = pt(RH), pt(LH)
    torso = [p for p in (rs, ls, lh, rh) if p]
    if len(torso) >= 3:
        d.polygon(torso, fill=255)
    elif pt(NECK):
        nx, ny = pt(NECK)
        d.ellipse((nx - sw * 0.45, ny, nx + sw * 0.45, ny + sw * 1.2), fill=255)

    # 头部：以鼻/颈为心，肩宽的 0.42 为半径
    head_c = pt(NOSE) or pt(NECK)
    if head_c:
        r = max(10, sw * 0.42)
        d.ellipse((head_c[0] - r, head_c[1] - r * 1.15, head_c[0] + r, head_c[1] + r * 1.15), fill=255)

    # 四肢：粗线（半径按肩宽比例）
    limb_w = max(6, int(sw * 0.34 * grow))
    for chain in ((RS, RE, RW), (LS, LE, LW), (RH, RK, RA), (LH, LK, LA)):
        seq = [pt(i) for i in chain]
        for a, b in zip(seq, seq[1:]):
            if a and b:
                d.line([a, b], fill=255, width=limb_w)
                for c in (a, b):
                    d.ellipse((c[0] - limb_w / 2, c[1] - limb_w / 2, c[0] + limb_w / 2, c[1] + limb_w / 2), fill=255)

    cov = float(np.asarray(m).mean()) / 255 * 100
    # 骨架若真塌缩（高度过矮 / 有效点不足 / 覆盖率极低），改用人形模板；避免高分辨率画布正常张腿姿势被误判
    ys = [p[1] for p in ok]
    top, bot = min(ys), max(ys)
    body_h = max(20, bot - top)
    is_fb = False
    if body_h < H * 0.08 or cov < 0.8 or (sw < body_h * 0.07 and len(ok) < 10):
        xs = [p[0] for p in ok]
        cx = float(np.median(xs))
        bw2 = max(body_h * 0.34, sw * 2.2)
        box = (cx - bw2 / 2, top - body_h * 0.06, cx + bw2 / 2, bot + body_h * 0.03)
        m2 = _humanoid(Image.new("L", (W, H), 0), box, W, H)
        m = m2
        is_fb = True
        cov = float(np.asarray(m).mean()) / 255 * 100
        print("[mask] 骨架塌缩(肩宽 %.0f / 身高 %.0f)，用人形模板 %.1f%%" % (sw, body_h, cov), flush=True)
    mf_k = 5 if body_h < 600 else 7
    m = m.filter(ImageFilter.MaxFilter(mf_k)).filter(ImageFilter.GaussianBlur(max(2, min(6, sw * 0.04))))
    if is_fb:
        m.info["humanoid_fallback"] = True
    cov = float(np.asarray(m).mean()) / 255 * 100
    return m, cov
