# -*- coding: utf-8 -*-
"""低频光照匹配与地面切线：把人物卡并进场景，而不是整张套色。"""
import math
import numpy as np
from PIL import Image, ImageFilter


def _lum(rgb):
    return float(0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2])


def ring_stats(plate, box, pad=0.12):
    """人物框外扩环带（排除人物本体）的均值色。box 为像素坐标。"""
    W, H = plate.size
    x0, y0, x1, y1 = box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    ex0, ey0 = int(max(0, x0 - w * pad)), int(max(0, y0 - h * pad))
    ex1, ey1 = int(min(W, x1 + w * pad)), int(min(H, y1 + h * pad))
    crop = np.asarray(plate.crop((ex0, ey0, ex1, ey1)), dtype=np.float32)
    if crop.size == 0:
        return (128.0, 128.0, 128.0)
    # 中间挖掉人物框，避免把人物自己算进环境
    cx0, cy0 = x0 - ex0, y0 - ey0
    cx1, cy1 = min(crop.shape[1], x1 - ex0), min(crop.shape[0], y1 - ey0)
    m = np.ones(crop.shape[:2], bool)
    if cx1 > cx0 and cy1 > cy0:
        m[max(0, cy0):cy1, max(0, cx0):cx1] = False
    if not m.any():
        m[:] = True
    return tuple(float(v) for v in crop[m].mean(axis=0))


def lowfreq_match(card, plate, box, weight=0.55, radius=None):
    """只搬低频色偏，保留卡片高频细节。返回 (RGBA, 环带均值)。"""
    W, H = plate.size
    x0, y0, x1, y1 = [int(v) for v in box]
    cw, ch = max(1, x1 - x0), max(1, y1 - y0)
    ring = ring_stats(plate, (x0, y0, x1, y1))
    rgb = card.convert("RGB")
    r = max(4, int((radius or ch / 12.0)))
    low = np.asarray(rgb.filter(ImageFilter.GaussianBlur(r)), dtype=np.float32)
    base = np.asarray(rgb, dtype=np.float32)
    delta = np.array(ring, dtype=np.float32) - low.reshape(-1, 3).mean(axis=0)
    delta = np.clip(delta, -18, 18) * float(weight)
    out = np.clip(base + delta[None, None, :], 0, 255).astype(np.uint8)
    im = Image.fromarray(out, "RGB").convert("RGBA")
    im.putalpha(card.split()[3])
    return im, ring


def _env_field(orig_arr, bg_mask, radius, fallback):
    """按掩码外背景像素做归一化高斯扩散，为身体不同高度提供局部方位环境光色。"""
    if int(bg_mask.sum()) < 32:
        return np.broadcast_to(np.asarray(fallback, dtype=np.float32), orig_arr.shape)
    m = bg_mask.astype(np.float32)[..., None]
    num_im = Image.fromarray(np.clip(orig_arr * m, 0, 255).astype(np.uint8), "RGB").filter(ImageFilter.GaussianBlur(radius))
    den_im = Image.fromarray(np.clip(bg_mask.astype(np.float32) * 255.0, 0, 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(radius))
    num = np.asarray(num_im, dtype=np.float32)
    den = np.maximum(np.asarray(den_im, dtype=np.float32)[..., None] / 255.0, 1e-3)
    field = np.clip(num / den, 0.0, 255.0)
    low_cov = (den[..., 0] < 0.05)[..., None]
    if low_cov.any():
        field = np.where(low_cov, np.broadcast_to(np.asarray(fallback, dtype=np.float32), orig_arr.shape), field)
    return field


def _fg_low_lum(rgb_im, fg_mask, radius):
    """前景掩码内归一化低频亮度场：严防亮背景跨边界渗入暗发/暗衣产生白晕。"""
    lum = np.asarray(rgb_im.convert("L"), dtype=np.float32)
    m = fg_mask.astype(np.float32)
    num = np.asarray(Image.fromarray(np.clip(lum * m, 0, 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32)
    den = np.maximum(np.asarray(Image.fromarray((m * 255.0).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.0, 1e-3)
    return np.clip(num / den, 0.0, 255.0)


def adapt_body_tone(back_rgb, crop_img_rgb, crop_mask_l, plate, box, plate_strength=0.45, ring_strength=0.28):
    """把 02_body 重绘拉回 01_plate 原有明暗并按局部方位吃进环境光，收紧边界羽化防亮背景黑发白晕。"""
    m = np.asarray(crop_mask_l, dtype=np.float32)
    fg = m > 128.0
    if int(fg.sum()) < 32:
        return back_rgb
    new_arr = np.asarray(back_rgb.convert("RGB"), dtype=np.float32)
    orig_arr = np.asarray(crop_img_rgb.convert("RGB"), dtype=np.float32)
    orig_fg = orig_arr[fg].mean(axis=0)
    new_fg = new_arr[fg].mean(axis=0)
    near_ring = np.asarray(crop_mask_l.filter(ImageFilter.MaxFilter(15)), dtype=np.float32) > 32.0
    bg_any = m < 16.0
    bg = near_ring & bg_any
    if int(bg.sum()) < 32:
        bg = bg_any
    ring = orig_arr[bg].mean(axis=0) if int(bg.sum()) >= 32 else np.array(ring_stats(plate, box), dtype=np.float32)
    rad = max(12, min(64, int(max(orig_arr.shape[:2]) * 0.08)))
    env_arr = _env_field(orig_arr, bg_any, rad, ring)
    plate_d = np.clip((orig_fg - new_fg) * float(plate_strength), -32.0, 32.0)
    # 零均值前景内空间低频亮度梯度继承：不与全局 plate_d 叠加、不渗入背景亮边，纯粹锁住 01_plate 原生方向性光斑与明暗梯度
    l_rad = max(10, min(48, int(max(orig_arr.shape[:2]) * 0.05)))
    orig_l = _fg_low_lum(crop_img_rgb, fg, l_rad)
    new_l = _fg_low_lum(back_rgb, fg, l_rad)
    diff_l = orig_l - new_l
    spatial_l = np.clip((diff_l - float(diff_l[fg].mean())) * 0.42, -22.0, 22.0)[..., None]
    raw_b = (env_arr - new_arr) * float(ring_strength)
    lum_b = raw_b.mean(axis=-1, keepdims=True)
    chroma_b = np.clip(raw_b - lum_b, -18.0, 18.0)
    rim = (1.0 + 0.45 * (1.0 - np.clip((m - 64.0) / 140.0, 0.0, 1.0)))[..., None]
    # 暗室向亮衣压暗允许外缘吃进阴影，亮天对暗衣只给微弱色偏、正提亮封顶 +6 防白边光环
    safe_lum_b = np.where(lum_b < 0.0, np.clip(lum_b, -24.0, 0.0) * rim, np.clip(lum_b, 0.0, 6.0))
    bounce_d = chroma_b * rim + safe_lum_b
    delta = np.clip(plate_d[None, None, :] + spatial_l + bounce_d, -58.0, 58.0)
    lum = (0.2126 * new_arr[..., 0] + 0.7152 * new_arr[..., 1] + 0.0722 * new_arr[..., 2]) / 255.0
    edge = np.clip((m - 8.0) / 48.0, 0.0, 1.0)
    w = (edge * (1.0 - 0.25 * np.clip(lum, 0.0, 1.0)))[..., None]
    out = np.clip(new_arr + delta * w, 0.0, 255.0)
    # 外缘半透区对亮背景下的暗发/暗衣防过亮白边：若新图比原图明度明显溢出，向原图外缘收敛
    orig_lum = (0.2126 * orig_arr[..., 0] + 0.7152 * orig_arr[..., 1] + 0.0722 * orig_arr[..., 2]) / 255.0
    rim_band = ((m > 8.0) & (m < 210.0) & (orig_lum < 0.48) & (lum > orig_lum + 0.06))[..., None]
    if rim_band.any():
        out = np.where(rim_band, out * 0.45 + orig_arr * 0.55, out)
    return Image.fromarray(out.astype(np.uint8), "RGB")


def ground_tangent(points, x):
    """地面折线在 x 处的切线角（像素坐标，y 向下）。"""
    pts = sorted([(float(p[0]), float(p[1])) for p in (points or [])])
    for i in range(len(pts) - 1):
        if pts[i][0] <= x <= pts[i + 1][0]:
            dx = pts[i + 1][0] - pts[i][0]
            dy = pts[i + 1][1] - pts[i][1]
            return math.atan2(dy, max(1e-6, dx))
    return 0.0


def local_lum(plate, cx, cy, r=18):
    W, H = plate.size
    crop = plate.crop((max(0, cx - r), max(0, cy - r), min(W, cx + r), min(H, cy + r)))
    if crop.size[0] == 0:
        return 128.0
    return float(np.asarray(crop.convert("L"), dtype=np.float32).mean())


def ellipse_points(cx, cy, a, b, ang, n=48):
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    ca, sa = math.cos(ang), math.sin(ang)
    x = cx + a * np.cos(t) * ca - b * np.sin(t) * sa
    y = cy + a * np.cos(t) * sa + b * np.sin(t) * ca
    return list(zip(x.tolist(), y.tolist()))
