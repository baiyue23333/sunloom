# -*- coding: utf-8 -*-
"""手部精修上下文调度：可见手过滤、持物/袖口/光影提示词生成与修前修后姿态验收回滚。"""
import os
import re
import shutil

_BEHIND_BACK_RE = re.compile(r"\bhands?\s+behind\b", re.I)
_BOTH_POCKETS_RE = re.compile(r"\bhands\s+(?:in|inside|pushed into)\s+(?:the\s+|her\s+|his\s+)?pockets?\b", re.I)
_ONE_POCKET_RE = re.compile(r"\b(?:one\s+hand|hand)\s+(?:casually\s+)?(?:hooked\s+)?(?:near|in|inside|tucked\s+in)\s+(?:a\s+|her\s+|his\s+)?pocket\b", re.I)

_HOLD_CASES = (
    (re.compile(r"\bumbrella\b", re.I),
     "hand gently gripping the curved handle of a folded umbrella, five clean separated fingers wrapped naturally around the handle", 0.50),
    (re.compile(r"\b(?:teacup|tea\s*cup|ceramic\s*cup|coffee\s*cup|mug)\b", re.I),
     "delicate fingers cradling a small ceramic cup smoothly around its handle and body, five clean separated fingers", 0.50),
    (re.compile(r"\blantern\b", re.I),
     "delicate fingers gently holding a softly glowing paper lantern, five crisp separated fingers and natural thumb placement", 0.50),
    (re.compile(r"\b(?:acoustic\s+guitar|guitar|violin|flute)\b", re.I),
     "natural fingers with clean joint articulation holding the instrument smoothly without extra digits", 0.50),
    (re.compile(r"\b(?:paperback\s+book|open\s+book|book|notebook|sketchbook)\b", re.I),
     "delicate fingers supporting the edges of an open book cleanly, natural thumb and finger spacing", 0.50),
)

_CUFF_CASES = (
    (re.compile(r"\bleather\s+jacket\b", re.I), "black leather jacket sleeve cuff"),
    (re.compile(r"\bcardigan\b", re.I), "knitted cardigan sleeve cuff"),
    (re.compile(r"\bkimono\b", re.I), "flowing kimono sleeve cuff"),
    (re.compile(r"\bovercoat|trench\s+coat\b", re.I), "wool overcoat sleeve cuff"),
    (re.compile(r"\bhoodie\b", re.I), "soft hoodie sleeve cuff"),
    (re.compile(r"\bblouse|sailor\b", re.I), "crisp blouse sleeve cuff"),
)

_HAND_NEG_EXTRA = (
    "extra fingers, six fingers, fused fingers, webbed fingers, missing fingers, "
    "deformed hand, claw hand, broken wrist, swollen knuckles, distorted prop, severed hand"
)


def body_hand_hygiene(char_text=""):
    """02_body 用手部常识提示：遮蔽手严防乱冒指尖，外露手补齐清晰解剖约束。"""
    txt = str(char_text or "")
    if _BEHIND_BACK_RE.search(txt):
        return (
            "arms neatly folded behind back, wrists and hands completely concealed behind torso and coat, clean garment silhouette along waist",
            "floating fingers behind back, fingers poking out behind hip, disembodied fingertips, protruding fingertips beside skirt",
        )
    if _BOTH_POCKETS_RE.search(txt):
        return ("hands tucked cleanly inside pockets", "floating fingers outside pocket")
    if _ONE_POCKET_RE.search(txt):
        return ("visible hand sculpted with five distinct natural fingers, pocketed hand tucked cleanly inside coat", "")
    return ("clean hand anatomy, five distinct naturally articulated fingers and knuckles", "")


def filter_visible_hands(boxes, char_text=""):
    """过滤被背后/口袋遮挡的假手框，只对真实外露需要精修的手放行。"""
    if not boxes:
        return []
    txt = str(char_text or "")
    if _BEHIND_BACK_RE.search(txt) or _BOTH_POCKETS_RE.search(txt):
        return []
    out = list(boxes)
    if _ONE_POCKET_RE.search(txt) and len(out) >= 2:
        out = [b for b in out if float(b.get("score") or 0) >= 0.85] or out[:1]
    return out


def build_hand_prompt(char_text="", scene_text="", base_hand_prompt="", hand_suffix="", scene_logic_mod=None, dedup_join_fn=None):
    """为 04_hands 生成保留持物、袖口与现场光影色温的上下文提示词，并返回推荐 (prompt, denoise)。"""
    combined = " ".join([str(char_text or ""), str(base_hand_prompt or "")])
    grip_cue = "delicate anime hand with five clean separate natural fingers, crisp knuckle joints and realistic thumb placement"
    denoise = 0.56
    for pat, desc, dn in _HOLD_CASES:
        if pat.search(combined):
            grip_cue, denoise = desc, dn
            break
    cuff = next((label for pat, label in _CUFF_CASES if pat.search(combined)), "")
    light_cue = scene_logic_mod.body_light_cues(scene_text or "", 2) if scene_logic_mod else ""
    parts = [p for p in ("masterpiece, best quality", str(base_hand_prompt or "").strip(), grip_cue, cuff, light_cue) if p]
    core = dedup_join_fn(*parts) if dedup_join_fn else ", ".join(parts)
    if hand_suffix:
        sfx = hand_suffix.strip()
        if sfx.lower() not in core.lower():
            core = (core + sfx) if sfx.startswith(",") else (core + ", " + sfx)
    return core, denoise


def _match_hand_stat(boxes, label):
    for b in boxes or ():
        if b.get("hand") == label:
            return int(b.get("points") or 0), float(b.get("score") or 0.0)
    return (int(boxes[0].get("points") or 0), float(boxes[0].get("score") or 0.0)) if boxes else (0, 0.0)


def refine_hands(cur, hand_boxes, cfg, detail_loras, char_neg, suffixes, mf, steps_dir, rp, hp, scene_logic, parts, merge_neg):
    """按上下文提示词精修可见手，并以 SDPose 修前/修后复检兜底防修坏。"""
    visible = filter_visible_hands(hand_boxes, cfg.get("char", ""))
    if not visible:
        rp.record_step(mf, "04_hands", status="skipped", note="occluded_or_empty", count=0)
        print("[hands] 手部被背后/口袋遮挡或无可修手框，跳过 04_hands", flush=True)
        return cur
    is_blens = (cfg.get("pipeline") == "b_lens")
    sl_w = round(float(cfg.get("env_weight") or 0.70) * 0.22, 3) if (is_blens and cfg.get("scene_lora")) else 0.0
    hand_loras = parts.cap_loras(list(detail_loras) + ([{"name": cfg["scene_lora"], "weight": sl_w}] if sl_w > 0 else []), 1.65)
    hand_neg = merge_neg(_HAND_NEG_EXTRA, char_neg, scene_logic.body_light_negatives(cfg.get("scene", ""), cfg.get("char", "")) if is_blens else "")
    hand_p, dn = build_hand_prompt(
        cfg.get("char", ""), cfg.get("scene", ""), cfg.get("hand_prompt", ""),
        suffixes.get("hand", ""), scene_logic_mod=scene_logic, dedup_join_fn=merge_neg,
    )
    mf.setdefault("prompts", {})["hand_prompt"] = hand_p
    for idx, hb in enumerate(visible):
        lbl = hb.get("hand") or ("hand%d" % (idx + 1))
        pts0, sc0 = int(hb.get("points") or 0), float(hb.get("score") or 0.0)
        print("[hand%d] %s %dx%d dn=%.2f" % (idx + 1, lbl, hb["w"], hb["h"], dn), flush=True)
        try:
            cand, _ = hp.repaint(
                cur, hb, hand_p, hand_neg, denoise=dn,
                scale=4.0, pad=0.55, steps=28, cfg=5.2,
                seed=int(cfg["seed"]) + 10 + idx, loras=hand_loras,
                tag="hand%d" % (idx + 1), max_side=896, model=cfg.get("model", ""),
                match_weight=0.35 if is_blens else 0.25,
            )
            pts1, sc1, verified = pts0, sc0, True
            try:
                after_boxes = hp.verify(cand)
                pts1, sc1 = _match_hand_stat(after_boxes, lbl)
                if pts0 >= 8 and (pts1 < max(7, pts0 - 4) or sc1 < max(0.42, sc0 * 0.68)):
                    verified = False
            except Exception:
                pass
            if not verified:
                rp.record_step(mf, "hand_%d" % (idx + 1), status="reverted", hand=lbl,
                               before={"points": pts0, "score": round(sc0, 3)},
                               after={"points": pts1, "score": round(sc1, 3)}, crop_box=hb)
                print("[hand%d] 复检退化(%.2f/%d -> %.2f/%d)，回退原手" % (idx + 1, sc0, pts0, sc1, pts1), flush=True)
                continue
            cur = cand
            h_dst = os.path.join(steps_dir, "04_hands.png")
            shutil.copy2(cur, h_dst)
            rp.record_step(mf, "hand_%d" % (idx + 1), status="ok", hand=lbl, prompt=hand_p,
                           negative=hand_neg, denoise=dn, steps=28, cfg=5.2,
                           seed=int(cfg["seed"]) + 10 + idx, loras=hand_loras, crop_box=hb,
                           verify_before={"points": pts0, "score": round(sc0, 3)},
                           verify_after={"points": pts1, "score": round(sc1, 3)}, output=h_dst)
            print("PROGRESS %.2f" % (0.65 + 0.15 * (idx + 1)), flush=True)
        except Exception as e:  # noqa: BLE001
            rp.record_step(mf, "hand_%d" % (idx + 1), status="skipped", note=str(e)[:120], crop_box=hb)
            print("[hand%d] 跳过: %s" % (idx + 1, str(e)[:90]), flush=True)
    return cur
