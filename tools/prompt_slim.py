# -*- coding: utf-8 -*-
"""合作重映 L2：提示词分阶段瘦身（纯文本，不认 @宏）。

上游把积木展开成英文提示词后，这里只保留该阶段用得上的词：
  01_plate  场景全量 + 人物轮廓摘要（发色 / 服装主色 / 动作 / 景别）
  02_body   人物全文（场景词由前端泳道分流挡掉）
  03_face   @ID 的脸/眼/发饰 + @MOOD + @GAZE（face 后缀由 reproj_provenance 追加）
负向：出板不带手部词；人物与修脸不带家具/穿模词。

输入都是 expand_blocks() 展开后的英文串。未展开的画师触发词（如 @style_lora_b）
原样保留，避免瘦身把 LoRA 触发词一起吃掉。
"""
import re

# 服装词后仍然属于「主色 + 主件」的描述词，用来向前找颜色
_GARMENT_MODIFIERS = {
    "long", "short", "mini", "thin", "wide", "loose", "fitted", "oversized", "washed", "knit", "knitted",
    "wool", "woolen", "tailored", "pleated", "flared", "layered", "tiered", "ruffled", "sequined", "ribbed", "striped",
    "satin", "silk", "silken", "cotton", "linen", "leather", "denim", "velvet", "fur",
    "sheer", "high", "low", "knee", "ankle", "midi", "maxi", "thigh", "thigh-high", "knee-high", "chiffon", "lace",
    "sailor", "detached", "sleeved", "sleeveless", "open", "crop", "cropped", "padded",
    "three-piece", "two-piece", "straight-leg", "bike", "athletic", "idol", "heeled", "trimmed",
    "pullover", "hooded", "low-top", "high-top", "platform", "strappy", "lace-up", "crisp", "sparkling",
    "matte", "glossy", "technical", "windbreaker", "compression", "mock-neck", "cargo", "tunic",
    "high-slit", "form-fitting", "sleek", "structured", "bolero", "pointed-toe", "military", "combat",
    "clerical", "nun", "sculpted", "futuristic", "chunky", "flowing", "draped", "embroidered",
    "off-shoulder", "halter", "belted", "corset", "wrap", "plaid", "floral", "checkered", "utility",
    "mid-thigh", "knee-length", "floor-length", "high-waisted", "modern", "reimagined", "anime",
    # 发型词：让 "black undercut hair" 这类也能向前找到颜色
    "undercut", "bob", "bun", "ponytail", "twintail", "twintails", "pigtail", "pigtails",
    "braid", "braids", "curly", "wavy", "messy", "bangs", "fringe", "tied", "slicked",
    "shaved", "crew", "pompadour", "mullet", "hime",
}
_LENGTH_KEEP = {"mini", "thigh-high", "knee-high"}

_COLOR_RE = re.compile(
    r"\b(?:ivory|white|snow|silver|grey|gray|ash|blonde|blond|golden|yellow|brown|"
    r"chestnut|auburn|red|vermilion|crimson|scarlet|pink|blue|green|purple|violet|black|platinum|raven|navy|"
    r"cream|camel|charcoal|beige|tan|khaki|maroon|teal|orange|lilac|mint|peach|coral|"
    r"lavender|pastel|honey|dark|deep|pale|light|bright|soft)\b",
    re.I,
)
_HAIR_WORD_RE = re.compile(r"\b(?:hair|twintails?|twin\s+tails?|ponytails?|pigtails?)\b", re.I)
_ORNAMENT_RE = re.compile(
    r"\b(?:hair\s*ornament|hairpin|barrette|hair\s*clip|hair\s*ribbon|hairbow|"
    r"hair\s*bow|hairband|hair\s*band|hair\s*tie|flower\s*crown|headpiece)\b",
    re.I,
)

_GARMENT_WORDS = (
    "sailor blouse", "sailor uniform", "school uniform", "evening gown", "slip dress",
    "dress shirt", "pencil skirt", "trench coat", "overcoat", "sundress", "blazer", "cardigan", "sweater", "hoodie",
    "turtleneck", "camisole", "blouse", "shirt", "t-shirt", "bodice", "dress", "gown",
    "kimono", "yukata", "hakama", "hanfu", "cheongsam", "qipao", "leotard", "swimsuit", "bikini",
    "jumpsuit", "romper", "skirt", "trousers", "pants", "jeans", "shorts", "overalls",
    "coat", "jacket", "vest", "suit", "uniform", "robe", "cape", "cloak", "apron",
    "socks", "stockings", "tights", "boots", "loafers", "sneakers", "sandals", "geta",
    "shoes", "heels", "pumps", "mittens", "gloves", "scarf", "crop top", "top",
)
_GARMENT_RE = re.compile(
    r"\b(%s)\b" % "|".join(sorted((re.escape(g) for g in _GARMENT_WORDS), key=len, reverse=True)),
    re.I,
)

_POSE_RE = re.compile(
    r"\b(?:standing|sitting|seated|perched|walking|mid-?run|running|jog|braking|leaning|kneeling|crouching|curled|squatting|"
    r"lying|reclining|turning|pivoting|salute|looking (?:back|up|down|sideways|away)|glancing back|tilting (?:her |his |the )?head|"
    r"head lowered|eyes? lowered(?: softly)?(?: to (?:the )?page)?|gaze lowered|focused on (?:the )?page|"
    r"reaching|stretching|jumping|danc(?:e|ing)|skipping|clapping|winking|pouting|blowing a kiss|cheer(?:ing)?|"
    r"floating|holding|carrying|raising|lifting|waving|pointing|resting|hugging|"
    r"playing|strumming|reading|adjusting|sketching|painting|embracing|cradling|pinching|"
    r"palms? pressed|forming a heart|clasped|fist|"
    r"arms? (?:crossed|akimbo|raised|outstretched)|hands? (?:behind|on|in|held|raised|pushed into)|pockets?)\b",
    re.I,
)
_HELD_RE = re.compile(
    r"\b(?:holding|carrying|playing|strumming|reading|cradling|pinching|hugging|drawing|"
    r"sketching|painting|guitar|violin|flute|piano|music stand|book|notebook|sketchbook|brush|palette|canvas|"
    r"umbrella|lantern|film camera|instant camera|camera|cup|teacup|bouquet|flower|sword|katana|staff|bag|ticket|"
    r"bow|arrow|scythe|shield|chain|grimoire|balloons?|headphones|blanket)\b",
    re.I,
)
_CAM_LIGHT_SKIP_RE = re.compile(
    r"\b(?:very low camera|camera angle|camera above|camera placed|camera resting|camera at|camera as|"
    r"into the camera|from the camera|"
    r"lens|angle|telephoto|fisheye|tilt-shift|depth|bokeh|backlight|rim light|"
    r"shadow side|bounce|sunlight|daylight|window glow|footlights|spotlights)\b",
    re.I,
)
_SHOT_RE = re.compile(
    r"\b(?:full[- ]body|medium shot|long shot|wide shot|very wide shot|close[- ]?up|"
    r"upper body|bust shot|cowboy shot|three[- ]quarter|knee[- ]up|head[- ]and[- ]shoulders|"
    r"establishing shot|from behind|from above|from below|profile view|portrait)\b",
    re.I,
)
_COUNT_RE = re.compile(
    r"^(?:1girl|1boy|2girls|2boys|3girls|multiple girls|multiple boys|solo|female|male)$",
    re.I,
)
_PERSON_M_RE = re.compile(r"\b(?:he|him|his|boy|man|male|gentleman)\b", re.I)
_PERSON_F_RE = re.compile(r"\b(?:she|her|hers|girl|woman|female|lady)\b", re.I)

_FACE_WORD_RE = re.compile(
    r"\b(?:face|facial|eyes?|eyelash(?:es)?|eyelid|iris(?:es)?|pupils?|two-tone eyes|"
    r"eyebrows?|brow|lips?|mouth|nose|cheeks?|cheekbones?|blush|skin|complexion|jawline|scar|"
    r"glasses|spectacles|eyewear|goggles|monocle|freckles|dimples|fang|"
    r"expression|smile|smirk|frown|gaze|looking|staring|stare|glance|ornament|hairpin|barrette|hair\s*clip|"
    r"headpiece|flower\s*crown|makeup|eyeshadow|eyeliner|mascara)(?![-a-z])",
    re.I,
)
_BODY_WORD_RE = re.compile(
    r"\b(?:breasts?|waist|hips?|thighs?|legs?|arms?|shoulders?|collarbone|torso|body|"
    r"feet|foot|toes|hands?|fingers?|navel|belly)\b",
    re.I,
)

# 出板阶段去掉的手部负向（小人物只有轮廓，手部词只会干扰场景）
_HAND_TERMS = (
    "extra fingers", "fused fingers", "missing fingers", "deformed hand", "deformed hands",
    "bad hand anatomy", "bad hand", "bad hands", "bad hand pose", "floating fingers",
    "poorly drawn hands", "mutated hands", "six fingers", "hand proportions",
    "delicate hands", "slender fingers", "small hands", "disembodied hand", "third hand",
    "floating hand", "extra hands", "fused hand",
)
# 人物/修脸阶段去掉的家具与穿模负向（局部重绘画不出家具，压着反而伤背景）
_SCENE_TERMS = (
    "clipping into each other", "embedded in the wall", "passing through the shelf",
    "sunk into the floor", "overlapping geometry", "parts merging",
    "floating disconnected props", "hovering furniture", "pasted sticker cutout edges",
    "unattached shadows", "desk clutter", "pen holder", "table setting", "bed lamp",
    "lamp base", "clutter on the bed", "pillow stack", "blanket pile", "cutlery",
    "laptop", "papers", "phone", "plate", "bowl",
)


def _terms_re(terms):
    parts = [r"\s+".join(re.escape(w) for w in t.split()) for t in terms]
    return re.compile(r"(?<![a-z])(?:%s)(?![a-z])" % "|".join(parts), re.I)


_HAND_RE = _terms_re(_HAND_TERMS)
_SCENE_RE = _terms_re(_SCENE_TERMS)


def split_clauses(text):
    """按顶层逗号切分；括号权重组 (xxx:1.2) 整体保留。"""
    out, buf, depth = [], [], 0
    for ch in text or "":
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()]


def merge_neg(*parts):
    """合并多段提示词：按顶层逗号切分、大小写归一后去重，保留首次顺序。"""
    seen, out = set(), []
    for part in parts:
        for seg in split_clauses(part):
            key = seg.lower()
            if key not in seen:
                seen.add(key)
                out.append(seg)
    return ", ".join(out)


dedup_join = merge_neg


def _is_color_tok(w):
    if _COLOR_RE.fullmatch(w):
        return True
    parts = [p for p in w.split("-") if p and p not in ("and", "with")]
    return len(parts) >= 2 and any(_COLOR_RE.fullmatch(p) for p in parts) and all(_COLOR_RE.fullmatch(p) or p in _GARMENT_MODIFIERS for p in parts)


def _colors_before(text, end):
    """从 end 往前找紧邻的颜色词；越过服装/发型描述词与复合连字符修饰词，遇到其它词就停。"""
    words = list(re.finditer(r"[a-z][a-z'-]*", (text or "")[:end], re.I))
    colors = []
    for m in reversed(words):
        w = m.group(0).lower()
        if _is_color_tok(w):
            colors.append(w)
        elif w in _GARMENT_MODIFIERS or ("-" in w and all(p in _GARMENT_MODIFIERS or _COLOR_RE.fullmatch(p) for p in w.split("-") if p)):
            continue
        else:
            break
    return " ".join(reversed(colors))


def _garment_hint(low):
    m = _GARMENT_RE.search(low)
    if not m:
        return ""
    colors = _colors_before(low, m.start())
    if not colors:
        # 就近向句首回溯找主色（停在并列/领属边界），避免 "matte black cropped technical windbreaker jacket" 丢色
        pre = re.split(r"\b(?:with|and|wearing|over|under|underneath|below|above|beside|near|in|on)\b", low[:m.start()])[-1]
        cm = list(_COLOR_RE.finditer(pre))
        if cm:
            colors = cm[-1].group(0).lower()
    if not colors:
        return ""
    mods = [w.group(0).lower() for w in re.finditer(r"[a-z][a-z'-]*", low[:m.start()]) if w.group(0).lower() in _LENGTH_KEEP]
    mid = (" " + mods[-1]) if mods else ""
    return colors + mid + " " + m.group(1)


def _garment_phrase(low, m):
    """没有颜色时的主件兜底：服装词 + 紧邻最多两个描述词（long wool coat）。"""
    mods = []
    for w in reversed(list(re.finditer(r"[a-z][a-z'-]*", low[:m.start()]))):
        if w.group(0).lower() in _GARMENT_MODIFIERS and len(mods) < 2:
            mods.append(w.group(0).lower())
        else:
            break
    return " ".join(list(reversed(mods)) + [m.group(1)])


_WEIGHT_OUTER_RE = re.compile(r"^\(\s*(.+)\s*:\s*[+-]?[\d.]+\s*\)$", re.S)


def _unwrap_clauses(text):
    """递归解包外层 (text:weight) 括号并展开为原子子句，防止单句发饰连累丢发色。"""
    out = []
    for seg in split_clauses(text):
        s = seg.strip()
        m = _WEIGHT_OUTER_RE.match(s)
        if m:
            out.extend(_unwrap_clauses(m.group(1)))
        elif s:
            out.append(s)
    return out


_FOOTWEAR_RE = re.compile(r"\b(?:boots|loafers|sneakers|sandals|geta|shoes|heels|pumps)\b", re.I)
_BODY_CONTOUR_RE = re.compile(
    r"\b(?:petite|slender|slim|tall|short|athletic|muscular|curvy|lean|youthful\s+anime\s+body\s+proportions|"
    r"narrow\s+shoulders|broad\s+shoulders|body\s+proportions|realistic\s+leg\s+length)\b",
    re.I,
)
_BODY_SENSITIVE_SKIP_RE = re.compile(r"\b(?:breasts?|bust|chest\s+curve|cleavage|hips?|thighs?|butt|navel)\b", re.I)
_FACE_SHAPE_SKIP_RE = re.compile(r"\b(?:almond\s+eyes|eyelash|oval\s+youthful|blush|freckles|makeup)\b", re.I)
_EYE_COLOR_RE = re.compile(
    r"\b(?:two-tone eyes|(?:dark\s+|light\s+|pale\s+|bright\s+|warm\s+|deep\s+)?(?:crimson[- ]red|red|grey|gray|blue|amber|hazel|green|brown|violet|crimson|golden|aqua|cyan)\s+(?:(?:left|right)\s+)?eyes?)\b",
    re.I,
)
_GENERIC_EXPR_RE = re.compile(
    r"\b(?:gentle\s+closed-lip\s+smile|closed-lip\s+smile|calm\s+eyes|gentle\s+smile|soft\s+smile|"
    r"serene\s+(?:tranquil\s+)?expression|neutral\s+lips|tranquil\s+expression)\b",
    re.I,
)


def contour_summary(text):
    """出板用人物轮廓：人数 + 体型头身比 + 发色 + 单侧发饰 + 简短瞳色 + 服装主色/鞋履 + 持物互动 + 动作 + 景别。"""
    if not (text or "").strip():
        return ""
    picks = {"count": [], "body": [], "hair": [], "ornament": [], "eyes": [], "garment": [], "footwear": [], "held": [], "pose": [], "shot": [], "macro": []}
    segs = _unwrap_clauses(text)
    if not any(_COUNT_RE.match(seg) for seg in segs):
        # 身份块本身不一定带 1girl/1boy；出板必须明确画一个人，否则可能只剩一个空场景
        male = _PERSON_M_RE.search(text or "")
        female = _PERSON_F_RE.search(text or "")
        if male and not female:
            picks["count"].append("1boy")
        elif female and not male:
            picks["count"].append("1girl")
        else:
            picks["count"].append("solo")
    for seg in segs:
        if seg.startswith("@"):
            picks["macro"].append(seg)
            continue
        low = seg.lower()
        if _COUNT_RE.match(seg):
            picks["count"].append(seg)
            continue
        if _BODY_CONTOUR_RE.search(low) and not _BODY_SENSITIVE_SKIP_RE.search(low) and not _GARMENT_RE.search(low):
            picks["body"].append(seg)
            continue
        if _EYE_COLOR_RE.search(low) and not _FACE_SHAPE_SKIP_RE.search(low):
            picks["eyes"].append(seg)
            continue
        if _ORNAMENT_RE.search(low):
            orn = re.sub(
                r"\bwearing\s+a\s+sunflower\s+hair\s+ornament\s+on\s+her\s+head\b",
                "wearing an asymmetric single long hairpin tucked above one ear",
                seg,
                flags=re.I,
            )
            picks["ornament"].append(orn)
            continue
        hair = _HAIR_WORD_RE.search(low)
        if hair:
            colors = _colors_before(low, hair.start())
            if colors:
                picks["hair"].append(colors + " " + hair.group(0).lower())
        hint = _garment_hint(low)
        if not hint and len(picks["garment"]) < 3:
            gm = _GARMENT_RE.search(low)
            hint = _garment_phrase(low, gm) if gm else ""
        if hint:
            if _FOOTWEAR_RE.search(hint):
                picks["footwear"].append(hint)
            else:
                # 避免同一件无色主件（如 bodice / top）重复挤占 3 个主件槽位，优先留给不同色/件（上衣+下装+外套）
                gm_w = (_GARMENT_RE.search(hint).group(1).lower() if _GARMENT_RE.search(hint) else hint)
                has_c = bool(_COLOR_RE.search(hint))
                same_top = gm_w in ("top", "bodice", "blouse", "shirt") and any(
                    re.search(r"\b(?:top|bodice|blouse|shirt)\b", g, re.I) for g in picks["garment"]
                )
                if not same_top and (has_c or len(picks["garment"]) < 3):
                    picks["garment"].append(hint)
        if not _CAM_LIGHT_SKIP_RE.search(low):
            if _HELD_RE.search(low):
                picks["held"].append(seg)
            elif _POSE_RE.search(low):
                picks["pose"].append(seg)
        if _SHOT_RE.search(low) and not _CAM_LIGHT_SKIP_RE.search(low):
            picks["shot"].append(seg)
    out, seen = [], set()
    for key, cap in (("count", 2), ("body", 2), ("hair", 1), ("ornament", 1), ("eyes", 3), ("garment", 3), ("footwear", 1), ("held", 3), ("pose", 2), ("shot", 2), ("macro", 3)):
        for item in picks[key][:cap]:
            k = item.lower()
            if k not in seen:
                seen.add(k)
                out.append(item)
    return ", ".join(out)


def strip_unmounted_triggers(text, keep_triggers=()):
    """剥离未挂载画师 LoRA 的 @触发词（如纯环境 01_plate 剥除 @painterly cine），仅保留 keep_triggers。"""
    keep = {str(t or "").strip().lower() for t in (keep_triggers or ()) if str(t or "").strip()}
    out = []
    for seg in split_clauses(text):
        s = seg.strip()
        if s.startswith("@") and s.lower() not in keep:
            continue
        out.append(s)
    return ", ".join(out)


def preserve_expression_face(text):
    """自然保真修脸：剥离泛化微笑/平静眼词，保留瞳色、睫毛、肤质与光影，防覆盖底图原生眼神或 wink。"""
    return ", ".join(seg for seg in split_clauses(text) if not _GENERIC_EXPR_RE.search(seg))


_CLOSED_MOUTH_RE = re.compile(
    r"\b(?:neutral\s+lips|closed[- ]lip|quiet\s+half-smile|serene\s+tranquil|tranquil\s+expression)\b", re.I)
_OPEN_GRIN_RE = re.compile(
    r"\b(?:playful\s+grin|grin|showing\s+(?:a\s+small\s+)?fang|open\s+mouth|bared\s+teeth)\b", re.I)


def reconcile_mouth_clauses(text):
    """若同一人设含静唇/闭唇微笑（@MOOD）与露齿笑/虎牙（@ID），剥除露齿笑冲突子句防止半张口方牙/糊条。"""
    segs = split_clauses(text)
    if not any(_CLOSED_MOUTH_RE.search(s) for s in segs):
        return text
    out = []
    for seg in segs:
        if _OPEN_GRIN_RE.search(seg.lower()) and "smile" not in seg.lower():
            seg = re.sub(
                r"\b(?:playful\s+grin\s+showing\s+a\s+small\s+fang|showing\s+a\s+small\s+fang|playful\s+grin)\b",
                "", seg, flags=re.I,
            ).strip(" ,")
            if not seg:
                continue
        out.append(seg)
    return ", ".join(out)


def face_summary(text):
    """修脸用摘要：只留脸/眼/睫毛/皮肤/表情/视线，剔除服装、体型与发饰/耳机（防局部框里乱长挂饰）。"""
    out, seen = [], set()
    for seg in split_clauses(reconcile_mouth_clauses(text)):
        low = seg.lower()
        if _ORNAMENT_RE.search(low) or "headphones" in low:
            continue
        keep = seg.startswith("@") or (_FACE_WORD_RE.search(low) and not _BODY_WORD_RE.search(low))
        if not keep or low in seen:
            continue
        seen.add(low)
        out.append(seg)
        if len(out) >= 12:
            break
    return ", ".join(out)


def _drop_clauses(text, pattern):
    return ", ".join(seg for seg in split_clauses(text) if not pattern.search(seg))


def drop_hand_negatives(text):
    """出板负向：去掉手部词。"""
    return _drop_clauses(text, _HAND_RE)


def drop_scene_structure_negatives(text):
    """人物/修脸负向：去掉家具、桌面/床边杂物与穿模词。"""
    return _drop_clauses(text, _SCENE_RE)


_FLOWER_NEG_RE = re.compile(r"\b(?:sunflower|yellow petals in her hair)\b", re.I)


def drop_flower_negatives_if_present(neg_text, pos_text):
    """正向明确含 sunflower 发饰时放行单朵花卉，同时压制左右对称双朵发饰（负向不带 sunflower 词根防误压）。"""
    if not pos_text or not re.search(r"\bsunflower\b", pos_text, re.I):
        return neg_text or ""
    cleaned = _drop_clauses(neg_text, _FLOWER_NEG_RE)
    return merge_neg(cleaned, "twin hair ornaments, duplicate hairpins, symmetrical hair flowers, hair ornaments on both sides")
