# -*- coding: utf-8 -*-
"""场景空间常识与分区锚点（单源读取 ref/scene_knowledge.json）。"""
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "ref", "scene_knowledge.json")
_CACHE = None

_ALREADY_ZONED_RE = re.compile(
    r"\b(?:on the stage|on the raised|behind the lowered|behind the yellow|at a (?:desk|table)|"
    r"seated (?:at|on|in)|standing (?:along|behind|beside|on the (?:sidewalk|platform|stage|aisle|deck)))\b",
    re.I,
)
_INSTR_STAGE_RE = re.compile(r"\b(?:acoustic guitar|guitar|violin|flute)\b|@INSTR_(?:GUITAR|FLUTE)|@PROP_VIOLIN", re.I)
_PIANO_RE = re.compile(r"\bgrand piano\b|@INSTR_PIANO", re.I)
_PAINT_RE = re.compile(r"\b(?:easel|palette|paintbrush)\b|@(?:HOLD_R_BRUSH|HOLD_L_PALETTE|PROP_BRUSH|PROP_PALETTE|PROP_CANVAS|ROLE_PAINTER)", re.I)
_SIT_RE = re.compile(r"\b(?:sitting|seated|perched)\b|@POSE_[FM]_(?:SIT|CROSS_LEGS|BENCH_KNEES|LAP_HANDS|SLEEP_SIT)", re.I)
_RAIL_RE = re.compile(r"\bleaning on (?:a |the )?railing\b|@POSE_[FM]_LEAN_RAIL", re.I)
_LEAN_RE = re.compile(r"\b(?:leaning|resting (?:her |his )?(?:back|shoulder|elbow|hip) against)\b|@POSE_[FM]_LEAN", re.I)
_BROWSE_RE = re.compile(r"\b(?:reading|examining|browsing|flipping through|holding (?:an? )?(?:open )?(?:book|vinyl|record|magazine))\b|@POSE_[FM]_READ", re.I)
_WALK_RE = re.compile(r"\b(?:walking|mid-run|running)\b|@POSE_[FM]_(?:WALK|RUN)", re.I)
_GENERIC_CHAIR_RE = re.compile(r"\bsitting\s+on\s+(?:a|the)\s+(?:chair|stool)\b", re.I)


def load(force=False):
    global _CACHE
    if _CACHE is None or force:
        with open(PATH, encoding="utf-8") as f:
            _CACHE = json.load(f)
    return _CACHE


def resolve_scene_key(scene_text="", meta=None):
    """按 client_meta.scene_token 或最长关键词优先识别规范 @SET_* 键；明确携带未登记 @SET_* 时不越权串配。"""
    tok = str((meta or {}).get("scene_token") or "").strip().upper()
    scenes = (load().get("scenes") or {})
    if tok in scenes:
        return tok
    if tok.startswith("@SET_"):
        return ""
    low = str(scene_text or "").lower()
    if not low:
        return ""
    best_key, best_len = "", 0
    for key, cfg in scenes.items():
        if key.lower() in low:
            return key
        for kw in cfg.get("keywords") or ():
            if kw in low and len(kw) > best_len:
                best_key, best_len = key, len(kw)
    return best_key


def adapt_pose_for_scene(char_text="", scene_text="", meta=None):
    """在室外/非椅子场景中剥离泛化的 'sitting on a chair'，交由该场景专属 seated 支撑物接管（防雪地/海滩长木椅）。"""
    if not char_text or not _GENERIC_CHAIR_RE.search(char_text):
        return char_text or ""
    key = resolve_scene_key(scene_text, meta)
    if not key:
        return char_text
    cfg = (load().get("scenes") or {}).get(key) or {}
    if cfg.get("no_chair") and (cfg.get("zones") or {}).get("seated"):
        cleaned = _GENERIC_CHAIR_RE.sub("", char_text)
        return re.sub(r"\s*,\s*,+", ", ", cleaned).strip(" ,")
    return char_text


_COMPACT_SAFETY = {"indoor_shop", "narrow_aisle", "small_room", "narrow_transit"}


def is_compact_indoor(scene_text="", meta=None):
    """判断是否属于窄过道/家具紧凑的室内小空间（防大步迈开直撞墙面或花盆）。"""
    key = resolve_scene_key(scene_text, meta)
    cfg = (load().get("scenes") or {}).get(key) or {} if key else {}
    return bool(set(cfg.get("safety") or ()) & _COMPACT_SAFETY) or key in ("@SET_KITCHEN", "@SET_BEDROOM", "@SET_CAFE", "@SET_BOOK_CAFE", "@SET_LAUNDRY")


def zone_anchor(scene_text="", char_text="", meta=None):
    """为 01_plate 选择物理合理站位锚点（支持 piano/perform/paint/seated/rail/lean/browse/walk/default）。"""
    if _ALREADY_ZONED_RE.search(str(char_text or "")):
        return ""
    key = resolve_scene_key(scene_text, meta)
    if not key:
        return ""
    cfg = (load().get("scenes") or {}).get(key) or {}
    zones = cfg.get("zones") or {}
    if not zones:
        return ""
    combined = " ".join([
        str(char_text or ""),
        " ".join(str(x) for x in ((meta or {}).get("char_tokens") or ())),
        " ".join(str(x) for x in ((meta or {}).get("prop_tokens") or ())),
    ])
    if "piano" in zones and _PIANO_RE.search(combined):
        return zones["piano"]
    if "perform" in zones and _INSTR_STAGE_RE.search(combined):
        return zones["perform"]
    if "paint" in zones and _PAINT_RE.search(combined):
        return zones["paint"]
    if "seated" in zones and _SIT_RE.search(combined):
        return zones["seated"]
    if "rail" in zones and _RAIL_RE.search(combined):
        return zones["rail"]
    if "lean" in zones and _LEAN_RE.search(combined):
        return zones["lean"]
    if "browse" in zones and _BROWSE_RE.search(combined):
        return zones["browse"]
    if "walk" in zones and _WALK_RE.search(combined):
        return zones["walk"]
    default_z = zones.get("default") or ""
    if default_z and _SIT_RE.search(combined) and re.match(r"^\s*(?:standing|pausing)\b", default_z, re.I):
        return re.sub(r"^\s*(?:standing|pausing)\b", "seated naturally", default_z, count=1, flags=re.I)
    if default_z and _WALK_RE.search(combined) and re.match(r"^\s*(?:standing|pausing)\b", default_z, re.I):
        # 窄小室内不强塞大步走，改为在开阔地砖处缓步轻移，避免一步跨进花盆/玻璃窗
        rep = "taking a gentle unhurried step in the clear floor space" if (set(cfg.get("safety") or ()) & _COMPACT_SAFETY or key in ("@SET_LAUNDRY", "@SET_KITCHEN", "@SET_CAFE")) else "strolling naturally"
        return re.sub(r"^\s*(?:standing|pausing)\b", rep, default_z, count=1, flags=re.I)
    if default_z and re.search(r"\bstanding\b", combined, re.I) and not _SIT_RE.search(combined) and re.match(r"^\s*pausing\b", default_z, re.I):
        return re.sub(r"^\s*pausing\b", "standing steadily on level footing", default_z, count=1, flags=re.I)
    return default_z


_BODY_POSE_CONFLICT_RE = re.compile(
    r"\b(?:standing\s+straight|arms\s+relaxed\s+at\s+(?:her|his)\s+sides|"
    r"leaning\s+against\s+a\s+wall|walking\s+toward\s+the\s+viewer|"
    r"one\s+leg\s+clearly\s+in\s+front\s+of\s+the\s+other|motion\s+blur\s+on\s+the\s+hem)\b",
    re.I,
)
_ZONE_INTERACT_RE = re.compile(
    r"\b(?:rail(?:ing)?|countertop|counter|table|desk|bench|seated|perched|pausing|leaning|ledge|post|balustrade)\b",
    re.I,
)


def harmonize_body_pose(body_txt="", zone=""):
    """02_body 姿势去冲突：当 01_plate 已落定扶栏/靠台/停步等场景互动时，剥离与之打架的原位泛化姿势词。"""
    if not body_txt or not zone or not _ZONE_INTERACT_RE.search(zone):
        return body_txt or ""
    segs = [s.strip() for s in str(body_txt).split(",") if s.strip()]
    out = [s for s in segs if not _BODY_POSE_CONFLICT_RE.search(s)]
    return ", ".join(out) if out else body_txt


_THEATER_AUDITORIUM_RE = re.compile(
    r"inside a classic velvet theater auditorium[^.]*?(?:two side balconies overhead|three overhead spotlight rigs)",
    re.I,
)
_LIGHT_CUE_RE = re.compile(
    r"\b(?:night|dusk|twilight|dawn|early morning|morning|afternoon|sunset|candle|neon|backlight|rim light|"
    r"spotlight|footlight|golden hour|blue hour|dimly lit|warm glow|cool bounce|shadow(?:s|ed)?|caustics?|rippling|"
    r"komorebi|dappled|sunlight|moonlight|daylight|drizzle|mist|fog|breeze|rain|low key|magenta|cyan|"
    r"dark surroundings|wet reflective highlights|wet reflections|bright window glow|sun filtering|"
    r"spots of light|low sun|clear light-to-shadow)\b",
    re.I,
)
_SET_NOUN_RE = re.compile(
    r"\b(?:tunnel|aquarium|alley|cafe|shrine|deck|crossing|street|road|room|balcony|houses|shelves|tank|walkway|benches?|guardrail|vending|awning|railing|torii|ferry|walls?|portholes?|bulkheads?|rockwork|tiles)\b",
    re.I,
)


def light_cues(scene_text="", limit=3):
    """提取场景短句里的简短光影/时段线索供局部精修同步色温。"""
    segs = [s.strip() for s in str(scene_text or "").split(",") if s.strip() and _LIGHT_CUE_RE.search(s)]
    return ", ".join(segs[:limit])


_QUALITY_LEAD_RE = re.compile(r"^(?:masterpiece|best quality|highres|absurdres|ultra[- ]detailed)$", re.I)
_QUALITY_TAIL_RE = re.compile(r"^(?:detailed background|atmospheric depth|cinematic composition|intricate details)$", re.I)


_SPATIAL_START_RE = re.compile(
    r"^(?:in|inside|along|on|at|under|outside|across|behind|beside|between|over|near|through|deep|from|one|two|three|four|five|six|a|an|the)\b",
    re.I,
)
_COUNT_PLURAL_RE = re.compile(r"\b(?:two|three|four|five|six|seven|eight)\s+", re.I)
_COUNT_ONE_RE = re.compile(r"\bone\s+(?!side\b|of\b|way\b|another\b|by\b)", re.I)
_GENERIC_LIGHT_FILL_RE = re.compile(r"^(?:unified environmental lighting and shadows|no harsh shadows)$", re.I)


def split_plate_layers(scene_text=""):
    """把 01_plate 场景串拆成 (画质光影引导, @SET 空间背景, 尾缀)，防前光把跨逗号列举撕成残句。"""
    lead, backdrop, tail = [], [], []
    last_target = None
    for seg in [s.strip() for s in str(scene_text or "").split(",") if s.strip()]:
        if _QUALITY_TAIL_RE.match(seg):
            tail.append(seg)
            last_target = "tail"
        elif seg.startswith("@") or _QUALITY_LEAD_RE.match(seg) or (_LIGHT_CUE_RE.search(seg) and len(seg) < 130 and not _SET_NOUN_RE.search(seg)):
            lead.append(seg)
            last_target = "lead"
        elif last_target == "lead" and lead and not _SPATIAL_START_RE.match(seg) and re.search(r"\b(?:across|over|around|shoulders|chest|chin|hair|face)\b", lead[-1] + " " + seg, re.I):
            lead[-1] = lead[-1] + ", " + seg
        else:
            backdrop.append(seg)
            last_target = "backdrop"
    return ", ".join(lead), ", ".join(backdrop), ", ".join(tail)


def compact_plate_layers(lead="", backdrop="", tail="", max_backdrop=5, max_lights=4):
    """出板去堆叠：剥除数数清单量词、裁剪冗余空间子句，并限制重复光影补丁数量。"""
    def _clean_bg_seg(seg):
        s = _COUNT_PLURAL_RE.sub("", seg)
        s = _COUNT_ONE_RE.sub(lambda m: "an " if len(seg) > m.end() and seg[m.end()].lower() in "aeiou" else "a ", s)
        return re.sub(r"\s{2,}", " ", s).strip()

    qual, lights = [], []
    for seg in [x.strip() for x in str(lead or "").split(",") if x.strip()]:
        if seg.startswith("@") or _QUALITY_LEAD_RE.match(seg):
            qual.append(seg)
        elif _GENERIC_LIGHT_FILL_RE.match(seg):
            continue
        elif len(lights) < max_lights and seg.lower() not in {x.lower() for x in lights}:
            lights.append(seg)

    bg_out = []
    for seg in [x.strip() for x in str(backdrop or "").split(",") if x.strip()]:
        if _LIGHT_CUE_RE.search(seg) and not _SET_NOUN_RE.search(seg) and not _SPATIAL_START_RE.match(seg):
            if len(lights) < max_lights and seg.lower() not in {x.lower() for x in lights}:
                lights.append(seg)
            continue
        if len(bg_out) < max_backdrop:
            bg_out.append(_clean_bg_seg(seg))

    for seg in [x.strip() for x in str(tail or "").split(",") if x.strip()]:
        if _QUALITY_TAIL_RE.match(seg) or _GENERIC_LIGHT_FILL_RE.match(seg):
            continue
        if _LIGHT_CUE_RE.search(seg) and len(lights) < max_lights and seg.lower() not in {x.lower() for x in lights}:
            lights.append(seg)
    return ", ".join(qual + lights[:2]), ", ".join(bg_out), ", ".join(lights[2:])


_VIVID_LIGHT_RE = re.compile(
    r"\b(?:neon|magenta|cyan|caustics?|golden|backlight|rim light|spotlight|footlight|candle|sunlight|moonlight|glow|komorebi|dappled)\b",
    re.I,
)


def body_light_cues(scene_text="", limit=5):
    """02_body / 03_face 专用安全光影线索：优先保留彩色/方向主光（霓虹/水波/金光），再把强逆光改写成内收明暗描述防涂白边。"""
    raw = [s.strip() for s in str(scene_text or "").split(",") if s.strip() and _LIGHT_CUE_RE.search(s)]
    raw.sort(key=lambda s: 0 if _VIVID_LIGHT_RE.search(s) else 1)
    out = []
    for s in raw:
        low = s.lower()
        if ("backlight" in low or "rim light" in low) and not any(k in low for k in ("neon", "magenta", "cyan")):
            rep = "soft backlit ambient shadow on front surfaces, matte un-bloomed silhouette edges"
        elif "spotlight" in low or "footlight" in low:
            rep = "lit by warm stage spotlight with soft downward facial shading"
        else:
            rep = s
        if rep not in out:
            out.append(rep)
        if len(out) >= limit:
            break
    return ", ".join(out)


_FACE_SPOT_LIGHT_RE = re.compile(
    r"\b(?:neon\s+light|magenta\s+and\s+cyan|cyan\s+rim|dappled|spots?\s+of\s+light|komorebi|caustics?|spotlight|footlight)\b",
    re.I,
)


def face_light_cues(scene_text="", limit=2):
    """03_face 专用温和光影线索：保留整体冷暖与时辰氛围，剔除霓虹/斑驳光斑，防鼻尖青块与瞳色漂移。"""
    out = []
    for s in [x.strip() for x in str(scene_text or "").split(",") if x.strip() and _LIGHT_CUE_RE.search(x)]:
        if _FACE_SPOT_LIGHT_RE.search(s):
            continue
        low = s.lower()
        if "backlight" in low or "rim light" in low:
            rep = "soft ambient facial shading"
        else:
            rep = s
        if rep not in out:
            out.append(rep)
        if len(out) >= limit:
            break
    return ", ".join(out)


def body_light_negatives(scene_text="", char_text=""):
    """当场景含逆光/轮廓光或持书时补充反光晕/反发光书负向，阻断局部重绘产生轮廓白雾和发光书页。"""
    neg = []
    if _LIGHT_CUE_RE.search(str(scene_text or "")):
        neg.append("white halo around body, glowing silhouette aura, rim bloom, glowing outline")
    if re.search(r"\b(?:book|notebook|sketchbook|page|reading)\b", str(char_text or ""), re.I):
        neg.append("glowing book, glowing pages, emissive paper")
    return ", ".join(neg)


_INDOOR_WIN_REWRITES = (
    (re.compile(r"rain\s+streaks\s+on\s+the\s+window", re.I), "fine diagonal rain streaks through humid air"),
    (re.compile(r"warm\s+sunbeams\s+through\s+the\s+window", re.I), "warm slanting golden afternoon sunbeams across the open air"),
    (re.compile(r"daylight\s+from\s+a\s+window", re.I), "clear natural open-air daylight"),
    (re.compile(r"from\s+one\s+wide\s+window", re.I), "from the broad open overcast sky"),
    (re.compile(r"bright\s+window\s+glow\s+in\s+front\s+of\s+her", re.I), "bright open sky glow ahead of her"),
    (re.compile(r"window\s+frame\s+shadows\s+across\s+the\s+wall", re.I), "crisp natural shadows slanting across the ground"),
)
_INDOOR_WIN_TOKS = {
    "@SET_CAFE", "@SET_BOOK_CAFE", "@SET_CLASSROOM", "@SET_BEDROOM", "@SET_KITCHEN",
    "@SET_LAUNDRY", "@SET_CORRIDOR", "@SET_BUS", "@SET_TRAM", "@SET_TRAIN", "@SET_SUBWAY",
}


def adapt_plate_scene(scene_text="", char_text="", meta=None):
    """舞台表演切台前主体叙事，同时把无窗/户外场景里的“窗面雨痕/穿窗阳光”改写成自然露天光影，防户外长出室内走廊。"""
    txt = str(scene_text or "")
    tok = str((meta or {}).get("scene_token") or "").strip().upper()
    if "window" in txt.lower() and tok not in _INDOOR_WIN_TOKS:
        probe = txt
        for pat, _ in _INDOOR_WIN_REWRITES:
            probe = pat.sub("", probe)
        if not re.search(r"\b(?:window(?:s|pane|sill)?|casement|skylight|greenhouse|conservatory)\b", probe, re.I):
            for pat, rep in _INDOOR_WIN_REWRITES:
                txt = pat.sub(rep, txt)
    key = resolve_scene_key(txt, meta)
    if key != "@SET_THEATER":
        return txt
    combined = " ".join([
        str(char_text or ""),
        " ".join(str(x) for x in ((meta or {}).get("prop_tokens") or ())),
        " ".join(str(x) for x in ((meta or {}).get("char_tokens") or ())),
    ])
    if not (_INSTR_STAGE_RE.search(combined) or _PIANO_RE.search(combined)):
        return txt
    stage_rep = ((load().get("scenes") or {}).get("@SET_THEATER") or {}).get("stage_scene") or ""
    if not stage_rep:
        return txt
    if _THEATER_AUDITORIUM_RE.search(txt):
        return _THEATER_AUDITORIUM_RE.sub(stage_rep, txt, count=1)
    return stage_rep + ", " + txt if txt else stage_rep


_ANTI_REPEAT_SCENES = {
    "@SET_RECORD_SHOP", "@SET_BOOKSTORE", "@SET_BOOK_CAFE", "@SET_CONVENIENCE",
    "@SET_LIBRARY", "@SET_LIBRARY_HALL", "@SET_LAUNDRY", "@SET_ARCADE",
    "@SET_FLOWER_SHOP", "@SET_MALL", "@SET_CAFE", "@SET_MARKET", "@SET_FESTIVAL",
}
_ANTI_REPEAT_RE = re.compile(
    r"\b(?:flip-bin|bookcase|bookshelf|shelves|gondola|washer|dryer|record\s+cabinet|display\s+cabinet|arcade\s+cabinet|record\s+shop|convenience\s+store|bookstore|library|laundromat)\b",
    re.I,
)


def anti_repeat_negatives(scene_text="", meta=None):
    """限制高重复陈列场景铺满整墙等距竖线/格子堆叠的负向补丁。"""
    key = resolve_scene_key(scene_text, meta)
    tok = str((meta or {}).get("scene_token") or "").strip().upper()
    if key in _ANTI_REPEAT_SCENES or tok in _ANTI_REPEAT_SCENES or _ANTI_REPEAT_RE.search(str(scene_text or "")):
        return "wall-to-wall shelves, endless repeating racks, dense barcode stripes, cloned boxes, infinite rows of identical items, cluttered grid stacks"
    return ""


def validate_tokens(pos_tokens):
    """基于 scene_knowledge.json 检查眼神/行为/安全区常识冲突，返回 warnings 列表。"""
    toks = set(pos_tokens or ())
    if not toks:
        return []
    kn = load()
    cs = kn.get("commonsense") or {}
    scenes = kn.get("scenes") or {}
    warnings = []

    focus_hit = [t for t in (cs.get("focus_no_blink") or ()) if t in toks]
    blink_hit = [t for t in (cs.get("blink_gaze") or ()) if t in toks]
    if focus_hit and blink_hit:
        warnings.append({
            "code": "GAZE_ACTIVITY_CONFLICT",
            "msg": "%s 与闭眼/犯困（%s）常识冲突，看书/看屏/演奏不能闭着眼" % (focus_hit[0], blink_hit[0]),
            "fix": "去掉 %s，换成睁眼视线或去掉犯困词" % blink_hit[0],
        })

    down_hit = [t for t in (cs.get("down_gaze_poses") or ()) if t in toks]
    cam_gaze = [t for t in (cs.get("camera_gaze_conflict") or ()) if t in toks]
    if down_hit and cam_gaze:
        warnings.append({
            "code": "GAZE_POSE_CONFLICT",
            "msg": "%s 低头视线与 %s 直视镜头冲突" % (down_hit[0], cam_gaze[0]),
            "fix": "保留其一，或改用 @GAZE_DOWN / @POSE_F_STAND",
        })

    sc_key = next((t for t in toks if t in scenes), "")
    if sc_key:
        safety = set((scenes[sc_key] or {}).get("safety") or ())
        bans = cs.get("pose_bans_by_safety") or {}
        banned = set()
        for tag in safety:
            banned.update(bans.get(tag) or ())
        if sc_key in (cs.get("strict_transit_scenes") or ()):
            banned.update(bans.get("strict_transit") or ())
        bad_p = [t for t in toks if t in banned]
        if bad_p:
            warnings.append({
                "code": "SCENE_POSE_LOGIC",
                "msg": "%s 在 %s 的真实空间常识下不合常理（交通险区/窄过道/肃穆场馆）" % (bad_p[0], sc_key),
                "fix": "换成站姿、靠栏或适配该区域的自然坐姿",
            })
        has_perf = any(t in toks for t in (cs.get("perform_props") or ()))
        if sc_key == "@SET_THEATER" and has_perf and any(t in toks for t in ("@POSE_F_BACK", "@POSE_F_QUIET_TURN", "@POSE_F_LOOK_BACK")):
            warnings.append({
                "code": "THEATER_STAGE_FACING",
                "msg": "剧院舞台演奏持乐器时配背身/回眸容易把吉他压在身后或背对舞台",
                "fix": "改用正面或微侧站姿（配合舞台区锚点面向观众席）",
            })
    return warnings
