# -*- coding: utf-8 -*-
"""纯 CPU(<5ms) 人体解剖比例、双腿拓扑（防莫比乌斯交叉腿/左右脚互换）、动作意图与画框门禁。

三层闭环：
  1. 源头避雷（kinematics_cue + leg_topology_negatives）：非显式交叉腿姿势下明确要求双腿与小腿清晰分离；
  2. 拓扑与比例门禁（audit_pose_anatomy）：SDPose 18 点 + WholeBody 足部 6 点检测长短腿、站坐违背、
     小腿/大腿 2D 线段相交、髋踝左右序倒挂及左右脚大脚趾拓扑互换，检出即触发 01_plate 换种重出；
  3. 高危近距腿 2D 轻骨早退锁位（legs_close_risk + render_crop_pose2d）：当 01_plate 双腿距离过近时，
     为 02_body 渲染裁切对齐的无脸点 2D DWPose 彩骨，前 32% 步轻锁左右膝踝拓扑不断层不互串。
"""
import json
import math
import os
import re

ANATOMY_NEG = (
    "mismatched leg lengths, elongated lower leg, twisted ankle, floating upturned foot, "
    "awkward backward twisted arm, unnatural joint angle, disproportionate limbs, hovering shoes, "
    "swapped left and right feet, tangled legs, impossible leg crossing, spiky flat fingers"
)
_NO_CROSS_NEG = "crossed ankles while standing, crossed shins, overlapping legs"

_STAND_INTENT_RE = re.compile(r"\b(?:standing|stand\b|upright)\b", re.I)
_SIT_INTENT_RE = re.compile(r"\b(?:sitting|seated|perched|crouching|kneeling|curled|squatting|lying|reclining)\b", re.I)
_DYNAMIC_LEG_RE = re.compile(r"\b(?:running|mid-?run|jumping|leaping|climbing|kicking|dancing|skipping)\b", re.I)
_WALK_INTENT_RE = re.compile(r"\b(?:walking|strolling|mid-stride)\b", re.I)
_LEAN_INTENT_RE = re.compile(r"\b(?:leaning|resting (?:her |his )?(?:back|shoulder|elbow|hip) against)\b", re.I)
_CROSS_INTENT_RE = re.compile(r"\bcrossed\s+(?:legs?|ankles?)\b|@POSE_[FM]_CROSS_LEGS", re.I)

_REAL_HELD_RE = re.compile(
    r"\b(?:holding|strumming|playing\s+(?:a|the)|guitar|violin|flute|paintbrush|sketchbook|"
    r"notebook|open\s+book|umbrella|paper\s+lantern|vintage\s+camera|film\s+camera|instant\s+camera|"
    r"painter'?s?\s+palette|teacup|coffee\s+cup|bouquet)\b",
    re.I,
)


def has_real_held_object(raw_char_text=""):
    """仅检测原始人物提示词里的真实手持物，绝不被 env_gaze('away from camera') 或后缀('palette') 误触发。"""
    return bool(_REAL_HELD_RE.search(str(raw_char_text or "")))


def leg_topology_negatives(char_text="", zone_text=""):
    """组合人体解剖负向 + 非显式交叉腿场景下的站立交叉小腿/重叠小腿抑制。"""
    comb = f"{char_text or ''} {zone_text or ''}"
    if _CROSS_INTENT_RE.search(comb) or _SIT_INTENT_RE.search(comb):
        return ANATOMY_NEG
    return ANATOMY_NEG + ", " + _NO_CROSS_NEG


def kinematics_cue(char_text="", zone_text="", compact_indoor=False):
    """按站/坐/靠/走与空间尺度注入均衡双腿、非交叉小腿分离、脚掌接地与自然臂摆线索。"""
    comb = f"{char_text or ''} {zone_text or ''}"
    allow_cross = bool(_CROSS_INTENT_RE.search(comb))
    sep = "" if allow_cross else "uncrossed "
    calf_gap = "" if allow_cross else " with clear separation between both calves"
    if _SIT_INTENT_RE.search(comb):
        return (
            "natural seated weight resting softly onto the surface, relaxed curved spine, "
            "balanced equal-length legs at a comfortable knee bend, both feet supported evenly, gravity-draped folds"
        )
    if _LEAN_INTENT_RE.search(comb):
        return (
            f"body weight resting naturally into the support, relaxed asymmetric shoulders, "
            f"{sep}balanced equal-length legs{calf_gap}, both feet planted naturally apart on the floor"
        )
    if _WALK_INTENT_RE.search(comb):
        if compact_indoor:
            return (
                f"gentle unhurried step along clear indoor floor space, {sep}balanced equal-length legs{calf_gap}, "
                "feet staying close to the floor with natural ankle flexion, relaxed natural arms"
            )
        return (
            f"natural mid-stride weight transfer along the open path, {sep}balanced equal-length legs, "
            "grounded foot contact, relaxed natural arm swing, gently flowing garment hem"
        )
    return (
        f"relaxed contrapposto weight shift on one hip, slight natural shoulder tilt, "
        f"{sep}balanced equal-length legs{calf_gap} and both feet planted firmly apart on level ground, softly relaxed hands"
    )


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _ccw(a, b, c):
    return (c[1] - a[1]) * (b[0] - a[0]) - (b[1] - a[1]) * (c[0] - a[0])


def _segs_intersect(a, b, c, d):
    """纯 2D 严格线段相交判定（不含端点微碰），用于捕获小腿/大腿 X 形交叉。"""
    d1, d2 = _ccw(a, b, c), _ccw(a, b, d)
    d3, d4 = _ccw(c, d, a), _ccw(c, d, b)
    return (d1 * d2 < 0.0) and (d3 * d4 < 0.0)


def _load_person(pose_json):
    if not pose_json or not os.path.isfile(pose_json):
        return None, None
    try:
        d = json.load(open(pose_json, encoding="utf-8"))
        if isinstance(d, list):
            d = d[0] if d else {}
        people = d.get("people") or []
        if not people:
            return None, d
        return people[0], d
    except Exception:
        return None, None


def _parse_18(person):
    raw = (person or {}).get("pose_keypoints_2d") or []
    if len(raw) < 54:
        return []
    return [(float(raw[i]), float(raw[i + 1]), float(raw[i + 2])) for i in range(0, 54, 3)]


def audit_pose_anatomy(pose_json, char_text="", zone_text=""):
    """基于 01_plate 的 SDPose 18 点 + WholeBody 足部 6 点执行 <5ms 解剖与拓扑体检。"""
    person, _ = _load_person(pose_json)
    pts = _parse_18(person)
    if not pts:
        return {"ok": True, "issues": [], "metrics": {"note": "no_pose"}}

    ok = lambda idx, thr=0.25: pts[idx][2] > thr
    if not (ok(1) and ok(8) and ok(11)):
        return {"ok": True, "issues": [], "metrics": {"note": "no_torso"}}

    neck, rhip, lhip = pts[1], pts[8], pts[11]
    hip_mid = ((rhip[0] + lhip[0]) * 0.5, (rhip[1] + lhip[1]) * 0.5)
    torso = _dist(neck, hip_mid)
    if torso < 28.0:
        return {"ok": True, "issues": [], "metrics": {"note": "tiny_torso"}}

    r_th = _dist(pts[8], pts[9]) / torso if ok(9) else 0.0
    l_th = _dist(pts[11], pts[12]) / torso if ok(12) else 0.0
    r_sh = _dist(pts[9], pts[10]) / torso if (ok(9) and ok(10)) else 0.0
    l_sh = _dist(pts[12], pts[13]) / torso if (ok(12) and ok(13)) else 0.0
    r_ua = _dist(pts[2], pts[3]) / torso if (ok(2) and ok(3)) else 0.0
    r_fa = _dist(pts[3], pts[4]) / torso if (ok(3) and ok(4)) else 0.0
    l_ua = _dist(pts[5], pts[6]) / torso if (ok(5) and ok(6)) else 0.0
    l_fa = _dist(pts[6], pts[7]) / torso if (ok(6) and ok(7)) else 0.0

    dy_kr = (pts[9][1] - pts[8][1]) / torso if ok(9) else None
    dy_kl = (pts[12][1] - pts[11][1]) / torso if ok(12) else None
    dy_ar = (pts[10][1] - pts[8][1]) / torso if ok(10) else None
    dy_al = (pts[13][1] - pts[11][1]) / torso if ok(13) else None

    issues = []
    # 1. 双小腿 / 双大腿严重长短不一或单腿拉面畸形
    if r_sh > 0.20 and l_sh > 0.20:
        shin_ratio = max(r_sh, l_sh) / max(0.05, min(r_sh, l_sh))
        if shin_ratio > 1.48:
            issues.append("shin_asymmetry:%.2f" % shin_ratio)
    if r_th > 0.25 and l_th > 0.25:
        thigh_ratio = max(r_th, l_th) / max(0.05, min(r_th, l_th))
        if thigh_ratio > 1.52:
            issues.append("thigh_asymmetry:%.2f" % thigh_ratio)
    if max(r_sh, l_sh) > 1.48:
        issues.append("elongated_shin:%.2f" % max(r_sh, l_sh))

    # 2. 非剧烈奔跳时双脚踝高度极端落差
    comb = f"{char_text or ''} {zone_text or ''}"
    is_dyn = bool(_DYNAMIC_LEG_RE.search(comb))
    if (dy_ar is not None and dy_al is not None) and not is_dyn:
        ankle_drop = abs(dy_ar - dy_al)
        if ankle_drop > 0.55:
            issues.append("ankle_height_split:%.2f" % ankle_drop)

    # 3. 明确要求站姿却塌陷坐下
    want_stand = bool(_STAND_INTENT_RE.search(comb)) and not bool(_SIT_INTENT_RE.search(comb))
    if want_stand and dy_kr is not None and dy_kl is not None:
        if max(dy_kr, dy_kl) < 0.58 or (dy_ar is not None and dy_al is not None and max(dy_ar, dy_al) < 1.55):
            issues.append("pose_mismatch:want_stand_got_sit")

    # 4. 手臂异常拉长
    if max(r_ua, l_ua) > 0.92 or max(r_fa, l_fa) > 0.90:
        issues.append("elongated_arm:%.2f" % max(r_ua, l_ua, r_fa, l_fa))

    # 5. 双腿 2D 拓扑交叉 & 髋踝左右序倒挂 + WholeBody 左右脚大脚趾互换检测
    shins_x = bool(ok(9) and ok(10) and ok(12) and ok(13) and _segs_intersect(pts[9], pts[10], pts[12], pts[13]))
    thighs_x = bool(ok(9) and ok(12) and _segs_intersect(pts[8], pts[9], pts[11], pts[12]))
    hip_dx = pts[11][0] - pts[8][0]
    ank_dx = (pts[13][0] - pts[10][0]) if (ok(10) and ok(13)) else 0.0
    x_flipped = bool(ok(10) and ok(13) and abs(hip_dx) > torso * 0.08 and abs(ank_dx) > torso * 0.06 and (hip_dx * ank_dx < 0.0))
    allow_cross = bool(_CROSS_INTENT_RE.search(comb)) or bool(_SIT_INTENT_RE.search(comb))
    if (shins_x or thighs_x or x_flipped) and not allow_cross:
        issues.append("leg_crossing_swap")

    foot_raw = (person or {}).get("foot_keypoints_2d") or []
    if (shins_x or x_flipped) and len(foot_raw) >= 18 and abs(hip_dx) > torso * 0.08:
        fp = [(float(foot_raw[i]), float(foot_raw[i + 1]), float(foot_raw[i + 2])) for i in range(0, 18, 3)]
        # WholeBody 6点顺序: 0=L_big, 1=L_small, 2=L_heel, 3=R_big, 4=R_small, 5=R_heel
        if fp[0][2] > 0.35 and fp[1][2] > 0.35 and fp[3][2] > 0.35 and fp[4][2] > 0.35:
            l_toe_dx = fp[0][0] - fp[1][0]
            r_toe_dx = fp[3][0] - fp[4][0]
            if (l_toe_dx * hip_dx < 0.0) and (r_toe_dx * hip_dx > 0.0) and x_flipped:
                issues.append("swapped_left_right_feet")

    metrics = {
        "torso": round(torso, 1),
        "r_sh": round(r_sh, 2), "l_sh": round(l_sh, 2),
        "r_th": round(r_th, 2), "l_th": round(l_th, 2),
        "leg_cross": bool(shins_x or thighs_x or x_flipped),
    }
    return {"ok": len(issues) == 0, "issues": issues, "metrics": metrics}


def legs_close_risk(pose_json):
    """检测双腿是否靠拢/贴近（连体掩码高危区），决定 02_body 是否挂早退 2D 彩骨锁位。"""
    person, _ = _load_person(pose_json)
    pts = _parse_18(person)
    if not pts:
        return False, "no_pose"
    ok = lambda idx: pts[idx][2] > 0.25
    if not (ok(1) and ok(8) and ok(11)):
        return False, "no_torso"
    torso = _dist(pts[1], ((pts[8][0] + pts[11][0]) * 0.5, (pts[8][1] + pts[11][1]) * 0.5))
    if torso < 28.0:
        return False, "tiny"
    if ok(9) and ok(10) and ok(12) and ok(13):
        if _segs_intersect(pts[9], pts[10], pts[12], pts[13]):
            return True, "shins_intersect"
        ank_gap = abs(pts[10][0] - pts[13][0]) / torso
        knee_gap = abs(pts[9][0] - pts[12][0]) / torso
        if ank_gap < 0.42 or knee_gap < 0.34:
            return True, "close_legs:%.2f/%.2f" % (knee_gap, ank_gap)
    return False, "clear"


def render_crop_pose2d(pose_json, W, H, crop_box, target_size, out_path, draw_face_dots=False):
    """把 cur_up 的 SDPose 18 点映射进 02_body 裁切框并渲染 DWPose 彩骨图（the_final 开启头向 5 点锁朝向）。"""
    import pose2d
    if not pose2d.pose2d_lllite_name():
        return None
    person, meta = _load_person(pose_json)
    pts = _parse_18(person)
    if not pts:
        return None
    pw = float((meta or {}).get("canvas_width") or W or 1)
    ph = float((meta or {}).get("canvas_height") or H or 1)
    sx, sy = float(W) / max(1.0, pw), float(H) / max(1.0, ph)
    x0, y0, x1, y1 = crop_box
    cw, ch = max(1.0, float(x1 - x0)), max(1.0, float(y1 - y0))
    joints = {}
    for i, (px, py, sc) in enumerate(pts):
        if sc <= 0.18 or px < 0 or py < 0:
            continue
        nx = (px * sx - x0) / cw
        ny = (py * sy - y0) / ch
        if -0.08 <= nx <= 1.08 and -0.08 <= ny <= 1.08:
            joints[str(i)] = [round(nx, 4), round(ny, 4)]
    if len(joints) < 6:
        return None
    im = pose2d.render_dwpose(joints, size=target_size, preserve_coords=True, draw_face_dots=bool(draw_face_dots))
    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        im.save(out_path)
        return out_path
    return None


def check_frame_border(img_path):
    """1ms 检测 01_plate 纯黑/纯白画框或电影黑边（支持 P90 抗暗景大黑边 + 单边硬黑条检测），返回 {ok, reason}。"""
    if not img_path or not os.path.isfile(img_path):
        return {"ok": True, "reason": ""}
    try:
        import numpy as np
        from PIL import Image
        arr = np.asarray(Image.open(img_path).convert("L"), dtype=np.float32)
        H, W = arr.shape
        if min(H, W) < 128:
            return {"ok": True, "reason": ""}
        bh, bw = max(8, int(H * 0.04)), max(8, int(W * 0.04))
        center = arr[bh * 2:H - bh * 2, bw * 2:W - bw * 2]
        if not center.size or float(center.std()) < 8.0:
            return {"ok": True, "reason": ""}
        c_p90 = float(np.percentile(center, 90))
        c_p10 = float(np.percentile(center, 10))
        strips = (arr[:bh, :], arr[H - bh:, :], arr[:, :bw], arr[:, W - bw:])
        black = sum(
            1 for s in strips
            if c_p90 > 45.0 and (
                (float(s.mean()) < 14.0 and float(s.std()) < 8.0)
                or (float((s < 8.0).mean()) > 0.58 and float(np.percentile(s, 55)) < 8.0)
            )
        )
        white = sum(
            1 for s in strips
            if c_p10 < 210.0 and float(s.mean()) > 242.0 and float(s.std()) < 8.0
        )
        if black >= 1:
            return {"ok": False, "reason": "black_border:%d" % black}
        if white >= 2:
            return {"ok": False, "reason": "white_border:%d" % white}
        return {"ok": True, "reason": ""}
    except Exception:
        return {"ok": True, "reason": ""}


def trim_frame_border(img_path):
    """兜底去纯黑/纯白画框与单边黑条：从四边向内扫描至有效画面占比 >=72% 处，按原纵横比裁净并缩放回原尺寸。"""
    if not img_path or not os.path.isfile(img_path):
        return False
    try:
        import numpy as np
        from PIL import Image
        im = Image.open(img_path).convert("RGB")
        W, H = im.size
        arr = np.asarray(im.convert("L"), dtype=np.float32)
        c_p90 = float(np.percentile(arr[H // 6:H * 5 // 6, W // 6:W * 5 // 6], 90))
        bh, bw = max(8, int(H * 0.04)), max(8, int(W * 0.04))
        b_score = (
            float((arr[:bh, :] < 12.0).mean()) + float((arr[H - bh:, :] < 12.0).mean())
            + float((arr[:, :bw] < 12.0).mean()) + float((arr[:, W - bw:] < 12.0).mean())
        )
        is_black = c_p90 > 45.0 and b_score > 0.4
        fg = (arr > 16.0) if is_black else (arr < 238.0)
        row_cov, col_cov = fg.mean(axis=1), fg.mean(axis=0)
        y0, y1 = 0, H
        while y0 < H // 2 and row_cov[y0] < 0.72:
            y0 += 1
        while y1 > H // 2 and row_cov[y1 - 1] < 0.72:
            y1 -= 1
        x0, x1 = 0, W
        while x0 < W // 2 and col_cov[x0] < 0.72:
            x0 += 1
        while x1 > W // 2 and col_cov[x1 - 1] < 0.72:
            x1 -= 1
        if (y1 - y0) < H * 0.45 or (x1 - x0) < W * 0.45:
            return False
        if x0 == 0 and y0 == 0 and x1 == W and y1 == H:
            return False
        x0 = min(x1 - 32, x0 + (4 if x0 > 0 else 0))
        y0 = min(y1 - 32, y0 + (4 if y0 > 0 else 0))
        x1 = max(x0 + 32, x1 - (4 if x1 < W else 0))
        y1 = max(y0 + 32, y1 - (4 if y1 < H else 0))
        cw, ch = x1 - x0, y1 - y0
        target_ar, cur_ar = W / float(max(1, H)), cw / float(max(1, ch))
        if cur_ar > target_ar:
            nw = int(round(ch * target_ar))
            dx = (cw - nw) // 2
            x0, x1 = x0 + dx, x0 + dx + nw
        elif cur_ar < target_ar:
            nh = int(round(cw / target_ar))
            dy = (ch - nh) // 2
            y0, y1 = y0 + dy, y0 + dy + nh
        im.crop((max(0, x0), max(0, y0), min(W, x1), min(H, y1))).resize((W, H), Image.LANCZOS).save(img_path)
        return True
    except Exception:
        return False


def apply_head_lock_mask(mask, pose_up, W2, H2, facing):
    """未选看镜头时压低头部+发饰遮罩强度，保住 01_plate 原生头向/表情/发饰不被 02_body 拉回正脸。"""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    import reproj_parts as parts
    hb = parts.face_box_from_pose(pose_up, W2, H2)
    if not hb:
        return mask, 0.0
    pad_x, pad_top, pad_bot = int(hb["w"] * 0.42), int(hb["h"] * 0.55), int(hb["h"] * 0.18)
    h_ov = Image.new("L", (W2, H2), 0)
    ImageDraw.Draw(h_ov).ellipse(
        (max(0, hb["x"] - pad_x), max(0, hb["y"] - pad_top),
         min(W2, hb["x"] + hb["w"] + pad_x), min(H2, hb["y"] + hb["h"] + pad_bot)),
        fill=255,
    )
    h_ov = h_ov.filter(ImageFilter.GaussianBlur(max(8, int(hb["h"] * 0.14))))
    w_arr = np.asarray(h_ov, dtype=np.float32) / 255.0
    m_arr = np.asarray(mask, dtype=np.float32)
    cap_v = 36.0 if facing in ("profile_left", "profile_right", "back") else 48.0
    kept = np.minimum(m_arr, cap_v) * w_arr + m_arr * (1.0 - w_arr)
    return Image.fromarray(np.clip(kept, 0, 255).astype(np.uint8), "L"), cap_v


def retry_anatomy_prefix(issues, char_text=""):
    """针对检出的具体解剖/交叉腿/站坐/画框留边误差生成轻量正向纠偏提示。"""
    joined = " ".join(issues or ())
    if "border" in joined:
        return "(vertical full-canvas tall portrait composition, expansive continuous scenery extending seamlessly from top edge to bottom edge:1.15), "
    if "leg_crossing" in joined or "swapped_left_right_feet" in joined:
        return "(uncrossed legs standing cleanly apart with clear separation between both calves, anatomically accurate left and right feet planted squarely:1.15), "
    if "want_stand_got_sit" in joined:
        return "(full-body standing upright on level ground with balanced equal-length uncrossed legs and both feet planted firmly:1.14), "
    return "(natural well-proportioned human anatomy, balanced equal-length uncrossed legs, natural relaxed arms, both feet grounded naturally:1.12), "
