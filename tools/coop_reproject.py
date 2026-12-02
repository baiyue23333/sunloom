# -*- coding: utf-8 -*-
"""重映工作台：一次打底 → 人物高分重绘 → 脸/手局部精修 → 接触阴影。

全链路吃进工作台前端的真实正/负向、构图比例、尺寸与自选画师 LoRA，
不写死特定角色或画风。站台 /api/coop mode=reproject 调用。
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from functools import partial

from PIL import Image, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fusion
import hand_context
import hand_precise as hp
import lens_policy
import mem_plan
import prompt_slim as slim
import reproj_body
import reproj_parts as parts
import reproj_provenance as rp
import scale_probe
import scene_logic

API = os.environ.get("SUNLOOM_API", "http://127.0.0.1:8770")
CI = hp.CI

# L2 分阶段瘦身（纯文本规则在 tools/prompt_slim.py）
_merge_neg = slim.merge_neg
_dedup_join = slim.dedup_join
_split_clauses_safe = slim.split_clauses
_align8 = parts.align8

# 基础负向与分阶段 LoRA 分配委托给 reproj_provenance（保留模块常量兼容测试）
_merge_loras = rp.merge_loras
_ANTI_FLAT_PLATE = rp.ANTI_FLAT_PLATE
_BASE_NEG_PLATE = rp.BASE_NEG_PLATE
_BASE_NEG_CHAR = rp.BASE_NEG_CHAR


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=120).read())


def _get(url):
    return json.loads(urllib.request.urlopen(url, timeout=60).read())


def _run_job(body, tag, timeout=900):
    jid = _post(API + "/api/run", body)["job_id"]
    t0 = time.time()
    last_p = -1.0
    while time.time() - t0 < timeout:
        time.sleep(1.5)
        st = _get(API + "/api/job/" + jid)
        p = float(st.get("progress") or 0.0)
        if p - last_p >= 0.05:
            last_p = p
            print("PROGRESS %.2f" % min(0.99, p), flush=True)
        status = st.get("status")
        if status == "done":
            imgs = (st.get("result") or {}).get("images") or []
            if not imgs:
                raise RuntimeError("%s: 输出为空" % tag)
            print("PROGRESS 1.00", flush=True)
            return imgs[0]
        if status == "error":
            raise RuntimeError("%s: %s" % (tag, str(st.get("result"))[:300]))
    raise TimeoutError("%s 超时" % tag)


_repaint_body = partial(reproj_body.repaint_body, run_job=_run_job)


def _load_cfg(a):
    cfg = {}
    if a.config and os.path.isfile(a.config):
        cfg = json.load(open(a.config, encoding="utf-8")) or {}
    number = lambda key, default: default if cfg.get(key) in (None, "") else cfg[key]
    pipe = (lambda p: "b_char" if p in ("b_char", "char_first") else
            ("the_final" if p in ("the_final", "final") else
             ("b_lens" if p in ("b_lens", "lens") else
              ("b" if p in ("b", "m1", "b_legacy") else "a"))))(str(cfg.get("pipeline") or "a").strip().lower())
    raw_r = cfg.get("ratio")
    r_auto = (str(raw_r or "").strip().lower() == "auto" or str(cfg.get("ratio_mode") or "").strip().lower() == "auto"
              or raw_r in (0, 0.0, "0", "0.0") or (raw_r in (None, "") and pipe in ("b_lens", "the_final")))
    result = {
        "scene": cfg.get("scene") or a.scene,
        "char": cfg.get("char") if cfg.get("char") is not None else a.char,
        "neg_scene": cfg.get("neg_scene") or "",
        "neg_char": cfg.get("neg_char") or "",
        "face_prompt": cfg.get("face_prompt") or "",
        "hand_prompt": cfg.get("hand_prompt") or "",
        "char_plate": cfg.get("char_plate") or "",
        "neg_face": cfg.get("neg_face") or "",
        "width": _align8(cfg.get("width") or a.width or 1216, 512, 2048),
        "height": _align8(cfg.get("height") or a.height or 832, 512, 2048),
        "steps": min(50, max(12, int(cfg.get("steps") or 26))),
        "env_steps": min(50, max(12, int(cfg.get("env_steps") or cfg.get("steps") or 24))),
        "char_steps": min(50, max(12, int(cfg.get("char_steps") or cfg.get("steps") or 30))),
        "cfg": float(number("cfg", 5.5)),
        "seed": int(cfg.get("seed") or a.seed or 2026),
        "model": str(cfg.get("model") or "").strip(),
        "scene_lora": str(cfg.get("scene_lora") or "").strip(),
        "env_weight": float(number("env_weight", 0.70)),
        "char_lora": str(cfg.get("char_lora") or "").strip(),
        "char_weight": float(number("char_weight", 0.85)),
        "extra_loras": cfg.get("extra_loras") or [],
        "ratio": 0.0 if r_auto else float(raw_r if raw_r not in (None, "") else 0.34),
        "ratio_mode": "auto" if r_auto else str(cfg.get("ratio_mode") or "fixed").strip().lower(),
        "x_locked": bool(cfg.get("x_locked", False)),
        "probe_posture": bool(cfg.get("probe_posture", True)),
        "ground_y": float(number("ground_y", 0.88)),
        "x": float(number("x", 0.34)),
        "expand_notes": cfg.get("expand_notes") or [],
        "client_meta": cfg.get("client_meta") or {},
        "style_suffix": cfg.get("style_suffix"),
        "face_suffix": cfg.get("face_suffix"),
        "hand_suffix": cfg.get("hand_suffix"),
        "keep_intermediates": bool(cfg.get("keep_intermediates")),
        "tile_bg": bool(cfg.get("tile_bg", False)),
        "bg_detail": str(cfg.get("bg_detail") or "sr_blend").strip().lower(),
        "auto_handfix": bool(cfg.get("auto_handfix")),
        "smart_hand_gate": bool(cfg.get("smart_hand_gate", True)),
        "light": str(cfg.get("light") or "left").strip().lower(),
        "pipeline": pipe,
        "lens_spec": cfg.get("lens_spec") if isinstance(cfg.get("lens_spec"), dict) else {},
        "layer_mode": str(cfg.get("layer_mode") or "auto").strip().lower(),
        "upscale_mode": str(cfg.get("upscale_mode") or "auto").strip().lower(),
        "pose": cfg.get("pose") if isinstance(cfg.get("pose"), dict) else {},
    }
    # 零权重禁用该侧主 LoRA，后续阶段不能通过最小权重兜底重新挂回。
    if result["env_weight"] == 0:
        result["scene_lora"] = ""
    if result["char_weight"] == 0:
        result["char_lora"] = ""
    return result


_proportion_cue = parts.proportion_cue


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="")
    ap.add_argument("--scene", default="detailed anime illustration background")
    ap.add_argument("--char", default="")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--width", type=int, default=1216)
    ap.add_argument("--height", type=int, default=832)
    ap.add_argument("--out", default="")
    ap.add_argument("--keep-intermediates", action="store_true")
    a, _unknown = ap.parse_known_args()

    c = _load_cfg(a)
    if a.keep_intermediates:
        c["keep_intermediates"] = True
    # b_lens / the_final：镜头计划先行
    lens = lens_policy.build_lens_plan(c) if c["pipeline"] in ("b_lens", "the_final") else None
    if lens is not None:
        c["ratio_mode"] = "fixed" if (c["ratio"] or 0) > 0 else lens["ratio_mode"]
        c["env_weight"] = min(1.0, float(c["env_weight"]))
    out = os.path.abspath(a.out or os.path.join(ROOT, "SD-Picture", "reproject", str(c["seed"])))
    steps_dir = os.path.join(out, "steps")
    os.makedirs(steps_dir, exist_ok=True)
    with open(os.path.join(out, "plan.json"), "w", encoding="utf-8") as pf:
        json.dump(c, pf, ensure_ascii=False, indent=2)

    is_b = (c["pipeline"] == "b" and bool(c["char"].strip()))
    plate_loras, char_loras, detail_loras = rp.build_stage_loras(c, parts.cap_loras)

    # L2：出板先稳主光影与紧凑人物轮廓，随后立即接全量 @SET 材质场景（避免长区域/比例锚点把背景挤到队尾）
    plate_char = c["char_plate"].strip() or c["char"]
    pc = slim.contour_summary(plate_char) or plate_char
    plate_scene = scene_logic.adapt_plate_scene(c["scene"], pc + ", " + c["char"], c.get("client_meta")) if c["char"].strip() else c["scene"]
    zone = scene_logic.zone_anchor(plate_scene, pc + ", " + c["char"], c.get("client_meta")) if c["char"].strip() else ""
    if c["char"].strip():
        pc = scene_logic.adapt_pose_for_scene(pc, plate_scene, c.get("client_meta"))
    subj_cue = lens_policy.subject_anchor(lens, c["ratio"]) if lens is not None else ""
    prop_cue = "" if c["ratio_mode"] == "auto" else _proportion_cue(plate_scene, pc, c["ratio"])
    want_flat = bool(re.search(r"cel shading|flat color|artist_lora_c", (c["scene"] + " " + c["char"] + " " + c["scene_lora"] + " " + c["char_lora"]).lower()))
    want_bokeh, detail_tail = rp.pick_plate_tail(lens, want_flat)
    if c["char"].strip():
        sc_clean = lens_policy.strip_phrases(plate_scene, (lens or {}).get("plate_drop") or ()) if lens is not None else plate_scene
        lead, backdrop, tail = scene_logic.split_plate_layers(sc_clean)
        lead, backdrop, tail = scene_logic.compact_plate_layers(lead, backdrop, tail)
        style_anchor = "" if (want_flat or re.search(r"\banime\b", lead + " " + pc, re.I)) else "anime illustration"
        plate_prompt = _dedup_join(lead, style_anchor, pc, backdrop, zone, subj_cue, prop_cue, tail, detail_tail)
    else:
        plate_prompt = plate_scene
    if lens is not None:
        plate_prompt = lens_policy.plate_prompt(plate_prompt, lens)
    # 出板负向不带手部词，且非刻意平涂/赛璐珞风时主动压住矢量色块与平面上色；人物/修脸负向不带家具与穿模词
    plate_neg = slim.drop_hand_negatives(_merge_neg(c["neg_scene"], c["neg_char"])) or _BASE_NEG_PLATE
    plate_neg = _merge_neg(
        plate_neg,
        scene_logic.anti_repeat_negatives(plate_scene, c.get("client_meta")),
        lens_policy.natural_orient_negatives(lens) if lens is not None else "",
    )
    if not want_flat:
        plate_neg = _merge_neg(plate_neg, _ANTI_FLAT_PLATE)
    plate_neg = slim.drop_flower_negatives_if_present(plate_neg, c["char"])
    char_neg = slim.drop_scene_structure_negatives(c["neg_char"] or _merge_neg(c["neg_scene"])) or _BASE_NEG_CHAR
    char_neg = slim.drop_flower_negatives_if_present(char_neg, c["char"])
    suffixes = rp.resolve_suffixes(c)
    mf = rp.new_manifest(c, out, plate_prompt, plate_neg, char_neg, plate_loras, char_loras, detail_loras, suffixes)
    mp = mem_plan.Plan(context="coop")

    is_bchar = (c["pipeline"] == "b_char" and bool(c["char"].strip()))
    is_final = (c["pipeline"] == "the_final" and bool(c["char"].strip()))
    is_blens = (c["pipeline"] in ("b_lens", "the_final") and bool(c["char"].strip()))
    t_pipe0 = time.time()
    if is_bchar:
        import coop_char_first
        sloras = [{"name": c["scene_lora"], "weight": c["env_weight"]}] if c["scene_lora"] else []
        cur, pose2 = coop_char_first.run_char_first_pipeline(
            c, steps_dir, sloras, char_loras, detail_loras, char_neg, suffixes, mf, mp,
            _run_job, _dedup_join, _merge_neg, _repaint_body)
        print("[3/3] 脸部/手部精修与合成", flush=True)
    elif is_final:
        import coop_final
        print("[the_final] 热插拔解耦主线", flush=True)
        cur, pose2 = coop_final.run_final_pipeline(
            c, steps_dir, lens, plate_prompt, plate_neg, char_loras, detail_loras,
            char_neg, suffixes, mf, mp, _run_job, _dedup_join, _merge_neg, _repaint_body)
        print("[3/3] 脸部/手部精修与合成", flush=True)
    elif is_blens:
        import coop_lens_first
        print("[b_lens] 镜头优先主线", flush=True)
        cur, pose2 = coop_lens_first.run_lens_first_pipeline(
            c, steps_dir, lens, plate_prompt, plate_neg, plate_loras, char_loras, detail_loras,
            char_neg, suffixes, mf, mp, _run_job, _dedup_join, _merge_neg, _repaint_body)
        print("[3/3] 脸部/手部精修与合成", flush=True)
    else:
        import light_draft
        cur, pose2 = light_draft.run_ab_stage(
            c, is_b, steps_dir, plate_prompt, plate_neg, plate_loras, char_loras, detail_loras,
            char_neg, suffixes, mf, mp, _run_job, _dedup_join, _repaint_body)

    if c["char"].strip():
        cur_w, cur_h = Image.open(cur).size

        face_box = parts.face_box_from_pose(pose2, cur_w, cur_h)
        f_step2 = (mf.get("lens") or {}).get("facing_step2") or ""
        keep_side = bool(is_blens and not ((lens or {}).get("classes") or {}).get("look")
                         and f_step2 in ("three_quarter_left", "three_quarter_right", "profile_left", "profile_right", "back"))
        facing = f_step2 if keep_side else ((scale_probe.infer_head_facing(pose2, cur_w, cur_h) if pose2 else "") or f_step2)
        if is_blens:
            mf["lens"] = dict(mf.get("lens") or {}, facing=facing)
        if facing == "back" or (keep_side and f_step2 in ("profile_left", "profile_right")):
            print("[face] 保真底图侧/背朝向(%s)，03_face 跳过（防扭正脸）" % facing, flush=True)
            rp.record_step(mf, "03_face", status="skipped", note="preserve_%s" % facing)
            face_box = None
        if face_box:
            import artist_blend as _ab
            t_face0 = time.time()
            face_p, f_neg, f_dn, f_steps, face_loras = _ab.build_face_stage(
                c, plate_scene, face_box, cur_h, facing, keep_side, is_bchar, is_blens, is_final,
                lens, detail_loras, char_neg, suffixes,
            )
            print("[face] box=%s denoise=%.2f steps=%d" % (face_box, f_dn, f_steps), flush=True)
            try:
                cur, _ = hp.repaint(cur, face_box, face_p, f_neg, denoise=f_dn,
                                    scale=3.0, pad=0.45, steps=f_steps, cfg=5.0,
                                    seed=c["seed"] + 2, loras=face_loras,
                                    tag="face", max_side=832, shape="ellipse", model=c["model"],
                                    match_weight=0.35 if is_blens else 0.22)
                f_dst = os.path.join(steps_dir, "03_face.png")
                shutil.copy2(cur, f_dst)
                mf.setdefault("timings", {})["03_face"] = round(time.time() - t_face0, 2)
                rp.record_step(mf, "03_face", status="ok", prompt=face_p, negative=f_neg,
                               denoise=f_dn, steps=f_steps, cfg=5.0, seed=c["seed"] + 2,
                               loras=face_loras, crop_box=face_box, output=f_dst)
                print("PROGRESS 0.45", flush=True)
            except Exception as e:  # noqa: BLE001
                rp.record_step(mf, "03_face", status="skipped", note=str(e)[:120], crop_box=face_box)
                print("[face] 跳过:", str(e)[:90], flush=True)

        hand_boxes = parts.hand_boxes_from_pose(pose2, cur_w, cur_h, face_box=face_box)
        hand_p, _ = hand_context.build_hand_prompt(
            c["char"], c["scene"], c["hand_prompt"], suffixes["hand"],
            scene_logic_mod=scene_logic, dedup_join_fn=_dedup_join,
        )
        mf["prompts"]["hand_prompt"] = hand_p
        mf["hand_boxes"] = hand_boxes
        if c.get("auto_handfix"):
            cur = hand_context.refine_hands(
                cur, hand_boxes, c, detail_loras, char_neg, suffixes, mf, steps_dir,
                rp, hp, scene_logic, parts, _merge_neg,
            )
        else:
            import detail_refine
            cur, sh_info = detail_refine.smart_hand_gate(
                cur, pose2, hand_boxes, hand_p, char_neg, detail_loras, c["seed"], c["model"],
                enabled=bool(c.get("smart_hand_gate", True)),
            )
            mf["smart_hand"] = sh_info
            rp.record_step(mf, "04_hands", status="ok" if sh_info.get("fixed") else "deferred", count=len(hand_boxes), boxes=hand_boxes, smart=sh_info)
            print("[hands] 检出 %d 处手部坐标（智能门控修复=%d）" % (len(hand_boxes), sh_info.get("fixed", 0)), flush=True)
            print("PROGRESS 0.90", flush=True)

        img = Image.open(cur).convert("RGB")
        sh_light = "" if (is_b or is_bchar or is_blens) else c["light"]
        sh_str = 65 if is_b else (45 if (is_bchar or is_blens) else 150)
        img, fn = parts.apply_feet_shadow(img, pose2, light=sh_light, strength=sh_str)
        rp.record_step(mf, "05_shadow", status="ok", feet_count=fn)
        if fn:
            print("[shadow] %d 只脚落地阴影" % fn, flush=True)
    else:
        print("[2/3] 无人物提示词，跳过重绘", flush=True)
        print("[3/3] 完成合成", flush=True)
        img = Image.open(cur).convert("RGB")

    import detail_refine as _dr
    img = _dr.polish_final_grade(img)
    mf.setdefault("timings", {})["total"] = round(time.time() - t_pipe0, 2)
    final = os.path.join(out, "comp.png")
    rp.save_comp_with_provenance(img, final, mf)
    rp.register_recipe(API, final, mf)
    if not c.get("keep_intermediates"):
        sr4x_p = os.path.join(steps_dir, "01b_sr4x.png")
        if os.path.isfile(sr4x_p):
            try:
                os.remove(sr4x_p)
            except OSError:
                pass
    mp.trim_py("finish")
    mem_plan.release(context="coop", reason="reproj_done")
    mp.save(out)
    print("PROGRESS 1.00", flush=True)
    print("done: " + final, flush=True)


if __name__ == "__main__":
    main()
