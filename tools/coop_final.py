# -*- coding: utf-8 -*-
"""终极版（the_final）三槽热插拔解耦主线。

核心架构：
  Stage 1  01_plate : 纯挂环境画师（零 char_lora / 零 identity_lora，剥除未挂载人物触发词），
                      吃进 @BODY_* 体型头身比轮廓 + 81 场景逻辑 + 三层丰度 + 4 项 CPU 门禁（占比/条纹/解剖腿拓扑/黑边）。
  Stage 2  02_body  : 1.5× SR-Blend 扩幅 → BiRefNet+SDPose + 头部轻外扩满权(255)定型脸型与辨识度 →
                      常驻 2D DWPose 彩骨含头向 5 点早退锁位（strength=0.68, end=0.38）防扭正脸与莫比乌斯腿 →
                      按 ref/lora_roles.json 人物画师热插拔档（cel / anime / painterly）自适应融合去噪与环境光。
  Stage 3  03_face  : 由 coop_reproject 接管，按同一人物画师风格档做局部超分清瞳（纯侧/背跳过）。
"""
import os
import time

import numpy as np

import artist_blend as ab
import coop_lens_first as clf
import depth_occlude
import detail_refine
import hand_context
import lens_policy
import mask_refine
import mem_plan
import pose2d
import pose_anatomy
import prompt_slim as slim
import regional_plate
import reproj_parts as parts
import reproj_provenance as rp
import scale_probe
import scene_logic


def face_stage_params(c, facing, f_ratio, keep_side, want_env_gaze, detail_loras):
    """the_final 阶段 3 修脸参数：按人物画师风格档统一 scene_lora 比例，聚焦清瞳与微表情精描。"""
    blend = ab.resolve_char_blend(c.get("char_lora") or "", c.get("char") or "")
    f_dn = 0.22 if f_ratio >= 0.08 else 0.32
    if keep_side:
        f_dn = min(f_dn, 0.20)
    env_w = float(c.get("env_weight") or 0.0)
    sl_w = round(env_w * float(blend.get("face_scene_ratio", 0.22)), 3) if (c.get("scene_lora") and env_w > 0) else 0.0
    f_detail = (
        [{"name": x["name"], "weight": round(float(x.get("weight", 1.0)) * 0.85, 3)} for x in (detail_loras or []) if x]
        if want_env_gaze else list(detail_loras or [])
    )
    face_loras = parts.cap_loras(
        f_detail + ([{"name": c["scene_lora"], "weight": sl_w}] if (sl_w > 0 and c.get("scene_lora")) else []),
        1.65,
    )
    return f_dn, face_loras, blend


def run_final_pipeline(c, steps_dir, lens, plate_prompt, plate_neg, char_loras, detail_loras,
                       char_neg, suffixes, mf, mp, run_job, dedup_join, merge_neg, repaint_body_fn):
    """the_final 主线：纯环境 01_plate → 常驻 2D 轻骨含头向 + 人物画师热插拔 02_body；返回 (当前图, 骨架 JSON)。"""
    lens = lens or lens_policy.build_lens_plan({})
    plate_steps = min(50, max(12, int(c.get("env_steps") or c["steps"])))
    char_steps = min(50, max(12, int(c.get("char_steps") or c["steps"])))
    W, H = c["width"], c["height"]
    blend = ab.resolve_char_blend(c.get("char_lora") or "", c.get("char") or "")
    plate_loras = ab.build_final_plate_loras(c, parts.cap_loras)
    mf["loras"]["plate"] = plate_loras
    mf["final_blend"] = blend
    mf.setdefault("timings", {})
    mf["lens"] = {k: lens.get(k) for k in ("has_lens", "auto_ratio", "ratio_mode", "classes",
                                           "protect_fg_depth", "suppress_look", "count", "plate_cue")}
    print("[the_final] 纯环境出板(loras=%d) | 人物画师档=%s(sl_ratio=%.2f dn=%.2f)" % (
        len(plate_loras), blend["style"], float(blend["scene_ratio"]), float(blend["body_denoise"])), flush=True)

    # ---- Stage 1: 纯环境 01_plate ----
    print("[1/3] 纯环境出板", flush=True)
    t1 = time.time()
    vf0, _ = mem_plan.comfy_vram()
    if vf0 is not None and vf0 < 4500 and hasattr(mp, "free_comfy"):
        mp.free_comfy("01_plate_preclean", unload_models=True)
    mp.schedule("anima", note="01_plate")
    keep_trigs = ab.plate_scene_triggers(c.get("scene") or "")
    clean_plate_p = slim.strip_unmounted_triggers(plate_prompt, keep_triggers=keep_trigs)
    use_reg = regional_plate.should_use_regional(c.get("scene") or "", c.get("client_meta"))
    eff_plate_prompt = regional_plate.build_greybox_prompt(c.get("scene") or "", clean_plate_p) if use_reg else clean_plate_p
    rich_cue = detail_refine.scene_richness_cue(c.get("scene") or "", c.get("client_meta"), c["seed"])
    mf["lens"]["richness_cue"] = rich_cue
    plate_neg = slim.merge_neg(
        plate_neg,
        detail_refine.scene_hygiene_negatives(c.get("scene") or "", c.get("client_meta")),
        pose_anatomy.leg_topology_negatives(c.get("char") or "", clean_plate_p),
    )
    compact_in = scene_logic.is_compact_indoor(c.get("scene") or "", c.get("client_meta"))
    eff_plate_prompt = slim.dedup_join(
        eff_plate_prompt,
        rich_cue,
        detail_refine.micro_texture_cue(c.get("scene") or ""),
        pose_anatomy.kinematics_cue(c.get("char") or "", c.get("scene") or "", compact_indoor=compact_in),
    )
    mf["prompts"]["plate_positive"] = eff_plate_prompt
    cur = clf._plate(c, eff_plate_prompt, plate_neg, plate_loras, plate_steps, c["seed"], steps_dir, run_job, "01_plate.png")
    used_seed, used_loras = c["seed"], plate_loras
    pose = parts.detect_safe(cur).get("json")
    cov = clf._body_cov(pose, W, H)
    keep_toks = set(((lens.get("classes") or {}).get("keep") or ()))
    small_th = 2.0 if (keep_toks & lens_policy._PORTRAIT_CAM_TOKS) else 1.35
    too_small = bool(lens.get("enforce_subject_scale")) and cov < small_th
    stripe_info = regional_plate.check_barcode_stripes(cur, pose) if use_reg else {"ok": True, "barcode_ratio": 0.0}
    anat_info = pose_anatomy.audit_pose_anatomy(pose, c.get("char") or "", clean_plate_p) if cov >= 0.35 else {"ok": True, "issues": [], "metrics": {}}
    border_info = pose_anatomy.check_frame_border(cur)
    if not border_info["ok"]:
        anat_info = {"ok": False, "issues": list(anat_info["issues"]) + [border_info["reason"]], "metrics": anat_info.get("metrics") or {}}
    mf["lens"]["barcode_check"] = stripe_info
    mf["lens"]["anatomy_check"] = anat_info
    if not anat_info["ok"]:
        print("[the_final] 母板自检告警: %s" % anat_info["issues"], flush=True)
    if cov < 0.35 or too_small or (use_reg and not stripe_info["ok"]) or (not anat_info["ok"]):
        has_bdr = any("border" in x for x in anat_info["issues"])
        retry_seed = c["seed"] + (101 if (use_reg and not stripe_info["ok"]) else 313)
        retry_loras = clf._retry_loras(c, plate_loras) if (cov < 0.35 or too_small or has_bdr) else plate_loras
        retry_prompt = eff_plate_prompt
        if too_small:
            retry_prompt = "(three-quarter close portrait framing, large prominent character in foreground:1.15), " + retry_prompt
        elif not anat_info["ok"]:
            retry_prompt = pose_anatomy.retry_anatomy_prefix(anat_info["issues"], c.get("char") or "") + retry_prompt
        print("[1/3] 重抽母板(cov=%.2f%% seed=%d)" % (cov, retry_seed), flush=True)
        alt = clf._plate(c, retry_prompt, plate_neg, retry_loras, plate_steps, retry_seed, steps_dir, run_job, "01_plate_retry.png")
        alt_pose = parts.detect_safe(alt).get("json")
        alt_cov = clf._body_cov(alt_pose, W, H)
        alt_stripe = regional_plate.check_barcode_stripes(alt, alt_pose) if use_reg else {"ok": True, "barcode_ratio": 0.0}
        alt_anat = pose_anatomy.audit_pose_anatomy(alt_pose, c.get("char") or "", clean_plate_p) if alt_cov >= 0.35 else {"ok": True, "issues": [], "metrics": {}}
        if not pose_anatomy.check_frame_border(alt)["ok"]:
            alt_anat = {"ok": False, "issues": list(alt_anat["issues"]) + [pose_anatomy.check_frame_border(alt)["reason"]], "metrics": alt_anat.get("metrics") or {}}
        better_stripe = (not stripe_info["ok"]) and (alt_stripe["barcode_ratio"] < stripe_info["barcode_ratio"]) and alt_cov >= 0.35
        better_anat = (not anat_info["ok"]) and alt_cov >= 0.35 and (len(alt_anat["issues"]) < len(anat_info["issues"]))
        if better_stripe or better_anat or (stripe_info["ok"] and anat_info["ok"] and alt_cov >= cov):
            cur, pose, cov, used_seed, used_loras = alt, alt_pose, alt_cov, retry_seed, retry_loras
            mf["lens"]["barcode_check"] = alt_stripe
            mf["lens"]["anatomy_check"] = alt_anat
    if not pose_anatomy.check_frame_border(cur)["ok"]:
        if pose_anatomy.trim_frame_border(cur):
            pose = parts.detect_safe(cur).get("json") or pose
            cov = clf._body_cov(pose, W, H)
            mf["lens"]["border_trimmed"] = True
        else:
            b_seed = used_seed + 619
            b_prompt = pose_anatomy.retry_anatomy_prefix(["black_border"], c.get("char") or "") + eff_plate_prompt
            alt2 = clf._plate(c, b_prompt, plate_neg, clf._retry_loras(c, plate_loras), plate_steps, b_seed, steps_dir, run_job, "01_plate_full.png")
            pose_anatomy.trim_frame_border(alt2)
            p2 = parts.detect_safe(alt2).get("json")
            c2 = clf._body_cov(p2, W, H)
            if c2 >= 0.35 or pose_anatomy.check_frame_border(alt2)["ok"]:
                cur, pose, cov, used_seed = alt2, p2, c2, b_seed
                mf["lens"]["border_retried"] = True
    mf["timings"]["01_plate"] = round(time.time() - t1, 2)
    rp.record_step(mf, "01_plate", status="ok", prompt=eff_plate_prompt, negative=plate_neg,
                   steps=plate_steps, cfg=c["cfg"], seed=used_seed, loras=used_loras,
                   size=[W, H], output=cur, body_cov=round(cov, 2))
    mp.trim_py("01_plate_done")

    # ---- Stage 2: 头部放权 + 常驻 2D 彩骨含头向 + 热插拔人物画师 02_body ----
    print("[2/3] 人物重绘（2D锁骨+画师融合）", flush=True)
    t2 = time.time()
    mp.schedule("anima", note="02_body")
    up_mode = str(c.get("upscale_mode") or "1.5x").lower()
    up_scale = 2.0 if (up_mode in ("2x", "2.0x") or (up_mode == "auto" and cov < 1.5)) else 1.5
    up_max = 3072 if up_scale > 1.6 else 2560
    cur_up, W2, H2 = parts.upscale_plate_safe(cur, steps_dir, scale=up_scale, max_side=up_max, bg_detail=c.get("bg_detail") or "sr_blend")
    pose_up = parts.detect_safe(cur_up).get("json") or pose
    facing = scale_probe.infer_head_facing(pose_up, W2, H2) or ""
    mf["lens"]["facing_step2"] = facing
    mask, strat, mcov = parts.build_body_mask(cur_up, pose_up, W2, H2, c["x"], c["ground_y"], c["ratio"])
    mf["mask"] = {"strategy": "the_final_%s" % strat, "cov_pct": mcov, "pose_json": pose_up or ""}
    if strat == "geometric_fallback" or mask is None or not mask.getbbox():
        rp.record_step(mf, "02_body", status="skipped", note="no_valid_body_mask", output=cur_up)
        return cur_up, pose_up
    print("PROGRESS 0.14", flush=True)
    cur_up, mask, bp_info = mask_refine.prune_hidden_hand_protrusions(cur_up, mask, pose_up, c.get("char") or "", steps_dir)
    mf["mask"]["behind_prune"] = bp_info
    if lens.get("protect_fg_depth") or strat in ("birefnet", "birefnet+sdpose"):
        try:
            pm, note = clf._fg_protect(cur_up, mask, steps_dir, c["ground_y"])
        except Exception as e:  # noqa: BLE001
            pm, note = None, "da3_skip:%s" % str(e)[:60]
        if pm is not None:
            mask = pm
        mf["lens"]["fg_protect"] = note
    mask, pm_info = mask_refine.attach_held_prop_mask(cur_up, mask, pose_up, c.get("char") or "", steps_dir)
    mf["mask"]["prop_mask"] = pm_info
    cls_now = lens.get("classes") or {}
    bokeh_r = 6.0 if cls_now.get("bokeh") else (3.4 if (set(cls_now.get("keep") or ()) & {"@CAM_TELE", "@CAM_FOCAL_85MM", "@CAM_FOCAL_135MM"}) else 0.0)
    if bokeh_r > 0:
        try:
            cur_up, bnote = depth_occlude.apply_depth_bokeh(cur_up, mask, steps_dir, max_radius=bokeh_r)
        except Exception as e:  # noqa: BLE001
            bnote = "bokeh_skip:%s" % str(e)[:50]
        mf["lens"]["depth_bokeh"] = bnote

    # 头部轻外扩且满权(255)定型脸型与辨识度；若无 2D 骨或纯背影才回退温和头部保护
    can_pose2d = bool(pose_up and facing != "back" and pose2d.pose2d_lllite_name())
    if can_pose2d:
        mask, head_exp = ab.expand_head_mask_margin(mask, pose_up, W2, H2)
        mf["lens"]["head_mode"] = "full_255_pose2d_head_lock" if head_exp else "full_255_pose2d"
    elif not cls_now.get("look"):
        mask, cap_v = pose_anatomy.apply_head_lock_mask(mask, pose_up, W2, H2, facing)
        mf["lens"]["head_mode"] = "fallback_cap_%.0f" % cap_v

    body_txt = lens_policy.body_prompt(c["char"], lens)
    body_txt = slim.reconcile_mouth_clauses(body_txt)
    body_txt = lens_policy.adapt_face_prompt(body_txt, facing)
    plate_zone = scene_logic.zone_anchor(c.get("scene") or "", c.get("char") or "", c.get("client_meta"))
    body_txt = scene_logic.harmonize_body_pose(body_txt, plate_zone)
    cue = lens_policy.facing_cue(facing)
    if cue:
        body_txt = dedup_join(body_txt, cue)
    eff_scene = scene_logic.adapt_plate_scene(c.get("scene") or "", c.get("char") or "", c.get("client_meta"))
    light_hint = scene_logic.body_light_cues(eff_scene, 5)
    style_hint = ab.body_style_cue(eff_scene, blend)
    hand_pos, hand_neg = hand_context.body_hand_hygiene(body_txt)
    env_gaze = "natural environmental orientation, absorbed in the scene, gaze directed into surroundings away from camera" if (not cls_now.get("look") and facing != "back") else ""
    body_txt = dedup_join(
        body_txt, hand_pos, env_gaze, light_hint, style_hint, detail_refine.BODY_DRAPE_CUE,
        "fine individual hair strands, intricate fabric weave and natural clothing folds, tailored trim and accessories, integrated into scene lighting",
    )
    b_neg = merge_neg(
        char_neg, hand_neg,
        scene_logic.body_light_negatives(eff_scene, body_txt),
        pose_anatomy.leg_topology_negatives(c.get("char") or "", plate_zone),
    )
    has_held = pose_anatomy.has_real_held_object(c.get("char") or "")
    if has_held:
        body_txt = dedup_join(body_txt, "continuous unbroken held object and natural seamless hand grip")

    dn = float(blend.get("body_denoise", 0.52))
    if has_held:
        dn = min(dn, 0.46)
    elif lens.get("protect_fg_depth") and not (mcov < 3.0):
        dn = min(dn, 0.46)
    elif mcov < 2.8 or strat == "sdpose_small":
        dn = min(0.56, dn + 0.02)

    env_w = float(c.get("env_weight") or 0.0)
    sl_w = round(env_w * float(blend.get("scene_ratio", 0.25)), 3) if (c.get("scene_lora") and env_w > 0) else 0.0
    body_loras = list(detail_loras or char_loras or [])
    if not body_loras and c.get("scene_lora") and env_w > 0:
        body_loras = [{"name": c["scene_lora"], "weight": round(min(0.85, env_w), 3)}]
    elif sl_w > 0 and not any((x or {}).get("name") == c.get("scene_lora") for x in body_loras):
        body_loras.append({"name": c["scene_lora"], "weight": sl_w})
    body_loras = parts.cap_loras(body_loras, 1.65)

    rb_kw = {"pose_json": pose_up, "pose2d_lock": True, "pose2d_face_dots": True, "pose2d_strength": 0.68, "pose2d_end": 0.38} if can_pose2d else {}
    print("[the_final] 02_body style=%s sl_w=%.2f dn=%.2f head=%s pose2d=%s" % (
        blend["style"], sl_w, dn, mf["lens"].get("head_mode"), can_pose2d), flush=True)
    res = repaint_body_fn(cur_up, mask, steps_dir, body_txt, b_neg, body_loras,
                          char_steps, c["cfg"], used_seed, style_suffix=suffixes["style"],
                          mf=mf, model=c["model"], denoise_override=dn, **rb_kw)
    mf["timings"]["02_body"] = round(time.time() - t2, 2)
    if not c.get("keep_intermediates"):
        sr4x = os.path.join(steps_dir, "01b_sr4x.png")
        if os.path.isfile(sr4x):
            try:
                os.remove(sr4x)
            except OSError:
                pass
    mp.trim_py("02_body_done")
    pose_final = parts.detect_safe(res).get("json") or pose_up
    return res, pose_final
