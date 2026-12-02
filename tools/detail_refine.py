# -*- coding: utf-8 -*-
"""场景精细度与人物肢体自然度增强模块（可复现、零降级、按需门控）。

包含：
  S1-1 blend_sr_background : 0.65 Lanczos + 0.35 AnimeSharp 背景柔锐基底（+0s）
  S1-2 refine_bg_tiled_hd  : bg_detail="tile_hd" 时 2×2 低噪(0.24)背景切片精绘，严守人物蒙版不动
  S2   micro_texture_cue   : 按场景材质类别注入 1 句微观材质质感词（不增物体、不诱发堆叠）
  P1   body_kinematics_cue : 按站/坐/靠/走注入人体自然重心偏移与布料重力随动词
  P2   smart_hand_gate     : 纯 CPU(<20ms) SDPose 21 点评估手部清晰度，好手零触碰、糊手才低噪修指
"""
import json
import math
import os
import re
import shutil

import numpy as np
from PIL import Image, ImageFilter

import hand_precise as hp
import light_draft
import prompt_slim as slim

_WOOD_RE = re.compile(r"\b(?:library|bookstore|record\s*shop|cafe|oak|walnut|timber|parquet|wood(?:en)?|tatami|veranda|tea\s*room)\b", re.I)
_STONE_RE = re.compile(r"\b(?:shrine|castle|ruins|granite|limestone|flagstones?|stone|cathedral|temple|abbey|cliff)\b", re.I)
_GLASS_RE = re.compile(r"\b(?:station|airport|mall|greenhouse|glasshouse|concourse|skylight|aquarium|convenience|window|conservatory)\b", re.I)
_NATURE_RE = re.compile(r"\b(?:forest|bamboo|garden|peony|park|flower\s*shop|snowfield|beach|river|mountain|jungle|onsen)\b", re.I)
_URBAN_RE = re.compile(r"\b(?:alley|street|crossing|market|arcade|harbor|bridge|rooftop|overpass|underpass|laundromat)\b", re.I)

_SIT_K_RE = re.compile(r"\b(?:sitting|seated|perched)\b", re.I)
_LEAN_K_RE = re.compile(r"\b(?:leaning|resting (?:her |his )?(?:back|shoulder|elbow|hip) against)\b", re.I)
_WALK_K_RE = re.compile(r"\b(?:walking|strolling|mid-run|running|ascending)\b", re.I)


def blend_sr_background(im, sr, nw, nh, alpha=0.35):
    """背景柔锐基底：0.65×Lanczos + 0.35×AnimeSharp，兼顾空气柔润感与纹理清晰度（+0s）。"""
    lan = im.resize((nw, nh), Image.LANCZOS)
    if sr is None or alpha <= 0.0:
        return lan
    sr_r = sr.resize((nw, nh), Image.LANCZOS)
    return Image.blend(lan, sr_r, max(0.0, min(0.6, float(alpha))))


def upscale_plate_safe(plate_path, steps_dir, scale=1.5, max_side=2560, bg_detail="sr_blend"):
    """出板后等比安全扩充画幅（bg_detail='sr_blend' 用 0.65 Lanczos + 0.35 AnimeSharp 柔锐基底）。"""
    im = Image.open(plate_path).convert("RGB")
    W, H = im.size
    if scale <= 1.01 or max(W, H) >= max_side:
        return plate_path, W, H
    long0 = max(W, H)
    target_long = min(int(max_side), max(512, int(round(long0 * scale))))
    r = target_long / float(max(1, long0))
    _a8 = lambda v, lo, hi: max(lo, int(round(max(lo, min(hi, v)))) - (int(round(max(lo, min(hi, v)))) % 8))
    nw = _a8(W * r, min(512, W), int(max_side))
    nh = _a8(H * r, min(512, H), int(max_side))
    sr = hp.sr_upscale(im)
    if sr is not None and steps_dir:
        sr.save(os.path.join(steps_dir, "01b_sr4x.png"))
    if sr is not None:
        use_blend = str(bg_detail or "sr_blend").lower() != "off"
        up = blend_sr_background(im, sr, nw, nh, alpha=0.35) if use_blend else im.resize((nw, nh), Image.LANCZOS)
        bg_tag = "SR-Blend" if use_blend else "Lanczos"
    else:
        up = im.resize((nw, nh), Image.LANCZOS).filter(ImageFilter.UnsharpMask(radius=1.1, percent=30, threshold=2))
        bg_tag = "Lanczos"
    dst = os.path.join(steps_dir, "01b_upscaled.png")
    up.save(dst)
    print("[upscale] %dx%d -> %dx%d (bg=%s%s)" % (W, H, nw, nh, bg_tag, ", char=AnimeSharp" if sr is not None else ""), flush=True)
    return dst, nw, nh


def apply_foot_ao(img, visible_feet):
    """逐脚独立贴合鞋底接触暗部（Ambient Occlusion），消除坐石阶或跨步时的鞋底微悬感。"""
    if not visible_feet:
        return img
    from PIL import ImageDraw
    W, H = img.size
    ao = Image.new("L", (W, H), 0)
    da = ImageDraw.Draw(ao)
    rx, ry = max(12, int(W * 0.022)), max(4, int(H * 0.006))
    for fx_i, fy_i, _ in visible_feet:
        da.ellipse((int(fx_i) - rx, int(fy_i) - ry, int(fx_i) + rx, int(fy_i) + ry * 2), fill=115)
    ao = ao.filter(ImageFilter.GaussianBlur(max(4, int(ry * 1.4))))
    arr = np.asarray(img, dtype=np.float32) * (1.0 - np.asarray(ao, dtype=np.float32)[..., None] / 255.0 * 0.26)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


_SHRINE_R_RE = re.compile(r"\b(?:shrine|torii|temple|ruins|abbey|lanterns)\b", re.I)
_SHOP_R_RE = re.compile(r"\b(?:cafe|coffee|tea\s*room|tatami|bookstore|library|record\s*shop|vinyl|flower\s*shop|convenience|laundromat|bedroom|living\s*room|study|atelier|kitchen)\b", re.I)
_STREET_R_RE = re.compile(r"\b(?:alley|street|crossing|market|arcade|shotengai|festival|night\s*street|bus\s*stop|shopping\s*arcade)\b", re.I)
_SCHOOL_R_RE = re.compile(r"\b(?:school|classroom|corridor|schoolyard|gymnasium|rooftop|stairwell|courtyard|veranda|balcony)\b", re.I)
_GRAND_R_RE = re.compile(r"\b(?:station|airport|hotel\s*lobby|castle|mall|museum|gallery|theater|auditorium|observatory|metro|subway|train\s*car|glass\s*corridor|observation\s*deck|aquarium|music\s*studio|parking)\b", re.I)
_GARDEN_R_RE = re.compile(r"\b(?:park|forest|bamboo|garden|peony|greenhouse|conservatory|palm\s*house|botanical|jungle|onsen)\b", re.I)
_VISTA_R_RE = re.compile(r"\b(?:beach|ocean|harbor|lighthouse|ferry|river|bridge|snowfield|desert|skyline|overpass|underpass|construction)\b", re.I)

_RICHNESS_PACKS = {
    "shrine": (
        "wooden ema wish plaques rack nearby, scattered fallen leaves along the stone steps, sunlit dust motes and drifting leaves in warm shafts of light, distant tiled sanctuary eaves peeking through dense canopy",
        "high overhanging maple boughs extending softly across the upper sky far above her head, mossy weathered stonework with tiny ferns in crevices, fluttering paper streamers in gentle breeze, distant hillside pagoda silhouette in soft haze",
    ),
    "shop": (
        "sunbeams catching faint dust motes across the room, trailing potted ivy tucked neatly on the distant sunlit windowsill, handwritten small chalkboard sign and ceramic cup on a side surface, rich lived-in corners and warm layered shadows",
        "subtle wooden doorframe edge along one far border clear of the character, small potted herb on the distant windowsill, vintage wall clock and tucked small everyday trinkets, soft bounced window light across surfaces, glimpse of sunlit greenery outside",
    ),
    "street": (
        "hand-painted storefront signboards and fluttering noren cloth curtains, overhead utility wires crisscrossing a glowing sky, potted plants and weathered shutters beside doorways, layered distant rooftops and warm window lights",
        "foreground corner awning or street mirror adding depth, damp pavement reflections and small roadside planters, bicycles parked neatly along walls, distant silhouettes and glowing signage fading down the lane",
    ),
    "school": (
        "breeze gently lifting sheer window curtains with bright sunbeams across the floor, pinned handwritten notices and small potted plants on the sill, distant town rooftops and layered clouds beyond leafy courtyard trees",
        "foreground doorway or window mullion framing depth, stray chalk box or tote bag tucked naturally near the edge, dappled tree shadows dancing across walls, warm afternoon atmospheric haze outside",
    ),
    "grand": (
        "soaring layered architectural depth with distant sunlit archways and hanging signage, warm light beams cutting diagonally through the high space, subtle lived-in details like potted palms, carved moldings, and distant silhouettes",
        "foreground column edge or balustrade creating depth framing, intricate ironwork and warm wall sconces receding into perspective, polished floor reflections mirroring high clerestory windows and distant atrium levels",
    ),
    "garden": (
        "high overhanging leafy boughs extending across the upper sky well above eye level, dappled komorebi light patches across the path, scattered wildflowers and drifting petals on a gentle breeze, mossy stones and distant wooden pavilion in soft light",
        "layered botanical depth with varied fern fronds along the path edges and climbing vines, warm shafts of sunlight filtering through dense canopy leaves, tiny fluttering butterflies or sunlit pollen motes in airy distance",
    ),
    "vista": (
        "open-air outdoor coastal sky overhead, foreground wild coastal grass or weathered timber edge, distant seabirds gliding beneath towering layered clouds, shimmering water reflections fading into misty horizon",
        "open-air outdoor landscape under broad natural sky, textured foreground ground leading out to distant landmarks, wind-swept grass or drifting snow wisps catching bright rim light, dramatic sunlit cloud layers",
    ),
}


def scene_richness_cue(scene_text="", meta=None, seed=0):
    """按场景族注入三层非重复叙事丰度包（前景框架 + 中景生活小物 + 远景纵深微粒），绝不诱发条形码堆叠。"""
    s = f"{scene_text or ''} {(meta or {}).get('scene_token') or ''}"
    if _SHRINE_R_RE.search(s):
        fam = "shrine"
    elif _SHOP_R_RE.search(s):
        fam = "shop"
    elif _STREET_R_RE.search(s):
        fam = "street"
    elif _SCHOOL_R_RE.search(s):
        fam = "school"
    elif _GARDEN_R_RE.search(s):
        fam = "garden"
    elif _GRAND_R_RE.search(s):
        fam = "grand"
    else:
        fam = "vista"
    packs = _RICHNESS_PACKS[fam]
    return packs[abs(int(seed or 0)) % len(packs)]


_OPEN_OUTDOOR_RE = re.compile(
    r"\b(?:lighthouse|beach|snowfield|desert|riverbank|harbor|forest|bamboo\s+grove|park\s+path|"
    r"schoolyard|rooftop|ferry\s+deck|garden\s+peony|garden\s+cottage|cliff\s+boardwalk)\b",
    re.I,
)


def scene_hygiene_negatives(scene_text="", meta=None):
    """通用防家具穿模/前景遮挡/电影黑边负向 + 纯户外场景防串入欧式宫殿石廊/室内长廊。"""
    base = (
        "table leg passing through leg, furniture intersecting body, clipped limbs, "
        "plant leaves cutting across body or face, foliage overlapping torso, foreground clutter blocking character, "
        "black bars, letterbox, widescreen bars, pillarbox, cinema bars, black margin, picture frame"
    )
    s = f"{scene_text or ''} {(meta or {}).get('scene_token') or ''}"
    if _OPEN_OUTDOOR_RE.search(s):
        return base + ", indoor stone colonnade, palace archway, baroque stone balcony, indoor veranda, window corridor, indoor ceiling"
    return base


def scene_ambient_bounce_cue(scene_text=""):
    """为 02_body 生成场景同源环境漫反射与笔触统一词，消除人物贴纸感。"""
    s = str(scene_text or "")
    if _WOOD_RE.search(s) or re.search(r"\bkitchen\b", s, re.I):
        return "warm wood ambient bounce light across skin and fabric, matching background painterly brushwork and warm interior color temperature"
    if _GLASS_RE.search(s) or re.search(r"\blaundromat\b", s, re.I):
        return "natural directional window light and cool architectural bounce across clothing folds, matching background brushwork and ambient color temperature"
    if _NATURE_RE.search(s) or _STONE_RE.search(s):
        return "natural open-air sky bounce and soft foliage-filtered ambient shading, matching background painterly brushwork and atmosphere"
    return "coherent environmental bounce light and shared painterly brushwork matching the background color temperature"


def polish_final_grade(img, strength=0.09):
    """30ms 极克制胶片通透润色：温和 Filmic S-Curve + 极轻暖高光/冷暗微差，统一全图通透度而不改画风。"""
    if img is None or strength <= 0.0:
        return img
    arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    # 柔和 S 曲线（围绕 0.5 拉出极轻通透度，保留暗部与高光层次）
    s_curve = arr - 0.045 * np.sin(2.0 * math.pi * arr)
    out = arr * (1.0 - strength) + s_curve * strength
    # 极轻暖高光 / 凉暗部微调（<= 1.2%，统一人物与背景氛围）
    lum = 0.299 * out[:, :, 0] + 0.587 * out[:, :, 1] + 0.114 * out[:, :, 2]
    hi = np.clip((lum - 0.55) / 0.45, 0.0, 1.0)
    lo = np.clip((0.35 - lum) / 0.35, 0.0, 1.0)
    out[:, :, 0] += hi * 0.012 - lo * 0.006
    out[:, :, 2] += lo * 0.010 - hi * 0.008
    return Image.fromarray(np.clip(out * 255.0, 0, 255).astype(np.uint8), "RGB")


def micro_texture_cue(scene_text=""):
    """按场景主材质返回 1 句微观材质光影质感词，不增加物体数量、不触发重复堆叠。"""
    s = str(scene_text or "")
    if _STONE_RE.search(s):
        return "fine weathered stone masonry grain and subtle moss crevices in natural light"
    if _WOOD_RE.search(s):
        return "subtle natural wood grain and soft warm bounced light across surfaces"
    if _GLASS_RE.search(s):
        return "subtle glass reflections and clean architectural metalwork textures"
    if _NATURE_RE.search(s):
        return "delicate foliage texture and crisp natural light filtering through air"
    if _URBAN_RE.search(s):
        return "authentic weathered surface patina and subtle ground light reflections"
    return "rich natural material texture and soft atmospheric depth"


def body_kinematics_cue(char_text="", zone_text=""):
    """按站/坐/靠/走注入自然人体重心偏移与重力垂坠线索，消除广播体操式对称僵直。"""
    comb = f"{char_text or ''} {zone_text or ''}"
    if _SIT_K_RE.search(comb):
        return "natural seated weight resting softly onto the surface, relaxed curved spine, gravity-draped skirt folds"
    if _LEAN_K_RE.search(comb):
        return "body weight resting naturally into the support, relaxed asymmetric shoulders, casual unbalanced leg stance"
    if _WALK_K_RE.search(comb):
        return "natural mid-stride weight transfer, relaxed counter-swinging shoulders, gently flowing garment hem"
    return "relaxed contrapposto weight shift on one hip, slight natural shoulder tilt, softly bent resting wrists"


BODY_DRAPE_CUE = "natural gravity-draped clothing folds following body posture, organic wrist and ankle articulation"


def refine_bg_tiled_hd(img_path, person_mask, c, scene_text, neg_scene, steps_dir, seed, run_job, has_bokeh=False):
    """bg_detail='tile_hd' 时 2×2 低噪(0.24)背景切片精绘：单挂环境 LoRA，人物遮罩区一像素不动。"""
    if has_bokeh:
        return img_path, {"status": "skipped", "note": "bokeh_preserve"}
    if not c.get("scene_lora"):
        return img_path, {"status": "skipped", "note": "no_scene_lora"}
    W, H = Image.open(img_path).size
    # 膨胀人物遮罩保护边界（防背景切片渗入发丝或衣缘）
    pm = person_mask.convert("L")
    if pm.size != (W, H):
        pm = pm.resize((W, H), Image.BILINEAR)
    k_prot = max(13, min(33, int(min(W, H) * 0.022) | 1))
    pm_keep = pm.filter(ImageFilter.MaxFilter(k_prot)).filter(ImageFilter.GaussianBlur(6))
    scene_loras = [{"name": c["scene_lora"], "weight": float(c.get("env_weight") or 1.0)}]
    sc_prompt = slim.dedup_join(scene_text, micro_texture_cue(scene_text))
    refined = light_draft.tiled_scene_refine(
        img_path, steps_dir, sc_prompt, neg_scene, scene_loras, pm_keep,
        seed_base=int(seed) + 41, run_job=run_job,
        cfg=float(c.get("cfg") or 5.0), model=c.get("model") or "",
        steps=15, denoise=0.24,
    )
    dst = os.path.join(steps_dir, "01e_bg_tile_hd.png")
    shutil.copy2(refined, dst)
    shutil.copy2(dst, img_path)
    return img_path, {"status": "applied", "denoise": 0.24, "steps": 15}


def _hand_health(pose_json, hand_label):
    """纯 CPU 评估 SDPose 21 点手部健康度：返回 (is_blurry_or_fused, stats)。"""
    try:
        d = json.load(open(pose_json, encoding="utf-8"))
        if isinstance(d, dict):
            d = [d]
        person = (d[0].get("people") or [{}])[0]
        arr = person.get(f"hand_{hand_label}_keypoints_2d") or []
        pts = [(float(arr[i]), float(arr[i + 1]), float(arr[i + 2])) for i in range(0, len(arr) - 2, 3)]
        if len(pts) < 21:
            return False, {"reason": "incomplete_21"}
        valid = [p for p in pts if p[2] > 0.15 and p[0] >= 0 and p[1] >= 0]
        if len(valid) < 8:
            return False, {"reason": "too_few_pts"}
        avg_conf = sum(p[2] for p in valid) / float(len(valid))
        # 计算指尖(4,8,12,16,20)分布展度与手掌跨度比值，识别指缝黏连塌缩成一团的手
        xs, ys = [p[0] for p in valid], [p[1] for p in valid]
        span = max(1.0, math.hypot(max(xs) - min(xs), max(ys) - min(ys)))
        tips = [pts[i] for i in (4, 8, 12, 16, 20) if pts[i][2] > 0.15]
        tip_spread = 0.0
        if len(tips) >= 3:
            txs, tys = [p[0] for p in tips], [p[1] for p in tips]
            tip_spread = math.hypot(max(txs) - min(txs), max(tys) - min(tys)) / span
        needs_fix = (avg_conf < 0.56) or (len(tips) >= 3 and tip_spread < 0.28)
        return needs_fix, {"avg_conf": round(avg_conf, 3), "tip_spread": round(tip_spread, 3), "valid": len(valid)}
    except Exception as e:  # noqa: BLE001
        return False, {"error": str(e)[:60]}


def smart_hand_gate(img_path, pose_json, hand_boxes, hand_prompt, neg_char, loras, seed, model="", enabled=True):
    """智能门控修手：好手 100% 跳过零误伤，仅对检出的糊手/黏连手执行低噪(0.42)精准拆指。"""
    if not enabled or not hand_boxes or not pose_json or not os.path.isfile(pose_json):
        return img_path, {"status": "skipped", "fixed": 0, "hands": []}
    cur = img_path
    fixed = 0
    report = []
    for idx, hb in enumerate(hand_boxes[:2]):
        side = hb.get("hand") or ("left" if idx == 0 else "right")
        # 跳过过小远景手（<28px）防放大出怪指
        if min(int(hb.get("w") or 0), int(hb.get("h") or 0)) < 28:
            report.append({"hand": side, "action": "skip_tiny"})
            continue
        bad, stats = _hand_health(pose_json, side)
        if not bad:
            report.append({"hand": side, "action": "keep_good", **stats})
            continue
        try:
            cur, _ = hp.repaint(
                cur, hb, hand_prompt, neg_char,
                denoise=0.42, scale=3.0, pad=0.45, steps=22, cfg=5.0,
                seed=int(seed) + 31 + idx, loras=loras,
                tag=f"shand_{side}", max_side=768, shape="ellipse",
                model=model or "", match_weight=0.35,
            )
            fixed += 1
            report.append({"hand": side, "action": "fixed", "denoise": 0.42, **stats})
            print("[smart_hand] 修复黏连/模糊手(%s): %s" % (side, stats), flush=True)
        except Exception as e:  # noqa: BLE001
            report.append({"hand": side, "action": "error", "err": str(e)[:60]})
    return cur, {"status": "applied" if fixed else "all_good", "fixed": fixed, "hands": report}
