# -*- coding: utf-8 -*-
"""B 线 · 镜头优先（b_lens）三步主线。

Step1 01_plate  镜头一体母板：提权镜头短语 + 稳态封顶的 scene_lora，一次性确立
                物品位置 / 前后景虚化 / 人物站位与自然朝向；SDPose 空板兜底重出一次。
Step2 02_body   1.5× AnimeSharp 扩幅 → SDPose+BiRefNet 紧贴焦内遮罩 → 命中前景遮挡时用
                DA3 扣掉明显近于落脚平面且非天空的像素（锁回虚化前景）→ 第 2/3/4 类
                镜头词剥离 + 朝向感知 → 0.44~0.50 低噪 + 高权 char_lora 原位精修。
Step3 03_face   由 coop_reproject 接管：按实测朝向门控修脸（back 跳过 / 侧脸禁对称双瞳）。
"""
import os
import shutil

import numpy as np
from PIL import Image, ImageFilter

import depth_occlude
import detail_refine
import hand_context
import lens_policy
import mask_refine
import mem_plan
import pose_anatomy
import prompt_slim as slim
import regional_plate
import reproj_parts as parts
import reproj_provenance as rp
import sdp_body_mask as sbm
import scale_probe
import scene_logic


def _plate(c, prompt, neg, loras, steps, seed, steps_dir, run_job, tag):
    job = {"prompt": prompt, "negative": neg, "width": c["width"], "height": c["height"],
           "steps": steps, "cfg": c["cfg"], "seed": int(seed), "loras": loras,
           "prefix": "LENS_plate", "mode": "t2i", "save_to": "paper"}
    if c["model"]:
        job["model"] = c["model"]
    dst = os.path.join(steps_dir, tag)
    shutil.copy2(run_job(job, "镜头母板"), dst)
    return dst


def _body_cov(pose_json, W, H):
    """SDPose 连基本人体轮廓都检不出 → 强场景吃人兜底判据（返回覆盖率%）。"""
    if not pose_json or not os.path.isfile(pose_json):
        return 0.0
    try:
        m, cov = sbm.body_mask(pose_json, W, H, grow=1.22)
        return float(cov or 0.0) if m is not None else 0.0
    except Exception:
        return 0.0


def _retry_loras(c, plate_loras):
    """重出时适度护住人物占比与景别，但保住 scene_lora 下限、不让角色 LoRA 反超压塌背景。"""
    out = []
    for it in (plate_loras or []):
        name = str((it or {}).get("name") or "")
        if not name:
            continue
        w = float((it or {}).get("weight", 1.0))
        if name == c.get("scene_lora"):
            w = min(0.60, max(0.50, round(w * 0.85, 3)))
        elif name == c.get("char_lora"):
            w = min(0.58, round(float(c.get("char_weight") or 0.85) * 0.68, 3))
        else:
            w = min(0.68, w)
        out.append({"name": name, "weight": round(w, 3)})
    return parts.cap_loras(out, 1.45)


def _fg_protect(plate, body_mask, steps_dir, ground_y):
    """DA3 景深：把明显近于落脚平面且非天空的像素从人体遮罩里扣掉，锁回原图虚化前景。"""
    depth_p, sky_p = depth_occlude.estimate_depth_and_sky(plate, steps_dir)
    W, H = Image.open(plate).size
    d = np.asarray(Image.open(depth_p).convert("L").resize((W, H), Image.BILINEAR), dtype=np.float32)
    s = np.asarray(Image.open(sky_p).convert("L").resize((W, H), Image.BILINEAR), dtype=np.float32) / 255.0
    a = np.asarray(body_mask.convert("L"), dtype=np.float32)
    bb = body_mask.getbbox()
    if not bb:
        return None, "empty_mask"
    bx0, by0, bx1, by1 = bb
    bw, bh = max(1, bx1 - bx0), max(1, by1 - by0)
    cx = (bx0 + bx1) // 2
    fy = min(H - 1, max(0, by1 - max(4, int(bh * 0.03)))) if by1 < H - 4 else min(H - 1, max(0, int(round(H * float(ground_y or 0.88)))))
    ay0, ay1 = max(0, fy - 14), min(H, fy + 18)
    ax0, ax1 = max(0, cx - int(bw * 0.45)), min(W, cx + int(bw * 0.45))
    band_d, band_s = d[ay0:ay1, ax0:ax1], s[ay0:ay1, ax0:ax1]
    if not band_d.size:
        return None, "no_band"
    valid = band_d[band_s < 0.35]
    d_ground = float(np.median(valid)) if valid.size else float(np.median(band_d))
    near = (d > d_ground + max(14.0, 0.08 * 255.0)) & (s < 0.35) & (a > 8)
    frac = float(near.mean())
    if frac < 0.004:
        return None, "no_fg"
    solid = float((a > 96).sum()) or 1.0
    if float((near & (a > 96)).sum()) / solid > 0.35:
        return None, "fg_too_big"
    out = np.where(near, 0.0, a)
    mask = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "L")
    mask = mask.filter(ImageFilter.GaussianBlur(1.2))
    mask.save(os.path.join(steps_dir, "01d_fg_protect_mask.png"))
    return mask, "fg_lock:%.3f" % frac


def run_lens_first_pipeline(c, steps_dir, lens, plate_prompt, plate_neg, plate_loras,
                            char_loras, detail_loras, char_neg, suffixes, mf, mp,
                            run_job, dedup_join, merge_neg, repaint_body_fn):
    """b_lens 主线：镜头一体母板 → 扩幅景深保护 + 朝向感知原位精修；返回 (当前图, 骨架 JSON)。"""
    lens = lens or lens_policy.build_lens_plan({})
    plate_steps = min(50, max(12, int(c.get("env_steps") or c["steps"])))
    char_steps = min(50, max(12, int(c.get("char_steps") or c["steps"])))
    W, H = c["width"], c["height"]
    mf["lens"] = {k: lens.get(k) for k in ("has_lens", "auto_ratio", "ratio_mode", "classes",
                                           "protect_fg_depth", "suppress_look", "count", "plate_cue")}
    print("[b_lens] 镜头积木=%d auto_ratio=%s protect_fg=%s" % (
        lens.get("count") or 0, lens.get("auto_ratio"), lens.get("protect_fg_depth")), flush=True)

    print("[1/3] 镜头优先出板", flush=True)
    vf0, _ = mem_plan.comfy_vram()
    if vf0 is not None and vf0 < 4500 and hasattr(mp, "free_comfy"):
        mp.free_comfy("01_plate_preclean", unload_models=True)
    mp.schedule("anima", note="01_plate")
    use_reg = regional_plate.should_use_regional(c.get("scene") or "", c.get("client_meta"))
    eff_plate_prompt = regional_plate.build_greybox_prompt(c.get("scene") or "", plate_prompt) if use_reg else plate_prompt
    rich_cue = detail_refine.scene_richness_cue(c.get("scene") or "", c.get("client_meta"), c["seed"])
    mf["lens"]["richness_cue"] = rich_cue
    plate_neg = slim.merge_neg(
        plate_neg,
        detail_refine.scene_hygiene_negatives(c.get("scene") or "", c.get("client_meta")),
        pose_anatomy.leg_topology_negatives(c.get("char") or "", plate_prompt),
    )
    compact_in = scene_logic.is_compact_indoor(c.get("scene") or "", c.get("client_meta"))
    eff_plate_prompt = slim.dedup_join(
        eff_plate_prompt,
        rich_cue,
        detail_refine.micro_texture_cue(c.get("scene") or ""),
        pose_anatomy.kinematics_cue(c.get("char") or "", c.get("scene") or "", compact_indoor=compact_in),
    )
    if use_reg:
        mf["lens"]["greybox_mode"] = True
        print("[b_lens] 高重复场景启用真·两步灰模底图", flush=True)

    cur = _plate(c, eff_plate_prompt, plate_neg, plate_loras, plate_steps, c["seed"], steps_dir, run_job, "01_plate.png")
    used_seed = c["seed"]
    used_loras = plate_loras
    pose = parts.detect_safe(cur).get("json")
    cov = _body_cov(pose, W, H)
    keep_toks = set(((lens.get("classes") or {}).get("keep") or ()))
    small_th = 2.0 if (keep_toks & lens_policy._PORTRAIT_CAM_TOKS) else 1.35
    too_small = bool(lens.get("enforce_subject_scale")) and cov < small_th
    stripe_info = regional_plate.check_barcode_stripes(cur, pose) if use_reg else {"ok": True, "barcode_ratio": 0.0}
    anat_info = pose_anatomy.audit_pose_anatomy(pose, c.get("char") or "", plate_prompt) if cov >= 0.35 else {"ok": True, "issues": [], "metrics": {}}
    border_info = pose_anatomy.check_frame_border(cur)
    if not border_info["ok"]:
        anat_info = {"ok": False, "issues": list(anat_info["issues"]) + [border_info["reason"]], "metrics": anat_info.get("metrics") or {}}
    mf["lens"]["barcode_check"] = stripe_info
    mf["lens"]["anatomy_check"] = anat_info
    if use_reg:
        print("[b_lens] 条纹自检: ok=%s ratio=%.3f (%d/%d)" % (
            stripe_info["ok"], stripe_info["barcode_ratio"], stripe_info.get("barcode_cells", 0), stripe_info.get("checked_cells", 0)), flush=True)
    if not anat_info["ok"]:
        print("[b_lens] 人体解剖/姿态自检告警: %s" % anat_info["issues"], flush=True)
    if cov < 0.35 or too_small or (use_reg and not stripe_info["ok"]) or (not anat_info["ok"]):
        has_bdr = any("border" in x for x in anat_info["issues"])
        retry_seed = c["seed"] + (101 if (use_reg and not stripe_info["ok"]) else 313)
        retry_loras = _retry_loras(c, plate_loras) if (cov < 0.35 or too_small or has_bdr) else plate_loras
        retry_prompt = eff_plate_prompt
        if too_small:
            retry_prompt = "(three-quarter close portrait framing, large prominent character in foreground:1.15), " + retry_prompt
        elif not anat_info["ok"]:
            retry_prompt = pose_anatomy.retry_anatomy_prefix(anat_info["issues"], c.get("char") or "") + retry_prompt
        reason = "背景高频条纹过密" if (use_reg and not stripe_info["ok"]) else ("人体比例/姿态/画框异常" if not anat_info["ok"] else ("人物过小" if too_small else "母板未检出人体"))
        print("[1/3] 重抽母板：%s(cov=%.2f%%)，换种重出" % (reason, cov), flush=True)
        alt = _plate(c, retry_prompt, plate_neg, retry_loras, plate_steps, retry_seed, steps_dir, run_job, "01_plate_retry.png")
        alt_pose = parts.detect_safe(alt).get("json")
        alt_cov = _body_cov(alt_pose, W, H)
        alt_stripe = regional_plate.check_barcode_stripes(alt, alt_pose) if use_reg else {"ok": True, "barcode_ratio": 0.0}
        alt_anat = pose_anatomy.audit_pose_anatomy(alt_pose, c.get("char") or "", plate_prompt) if alt_cov >= 0.35 else {"ok": True, "issues": [], "metrics": {}}
        alt_border = pose_anatomy.check_frame_border(alt)
        if not alt_border["ok"]:
            alt_anat = {"ok": False, "issues": list(alt_anat["issues"]) + [alt_border["reason"]], "metrics": alt_anat.get("metrics") or {}}
        better_stripe = (not stripe_info["ok"]) and (alt_stripe["barcode_ratio"] < stripe_info["barcode_ratio"]) and alt_cov >= 0.35
        better_anat = (not anat_info["ok"]) and alt_cov >= 0.35 and (len(alt_anat["issues"]) < len(anat_info["issues"]))
        if better_stripe or better_anat or (stripe_info["ok"] and anat_info["ok"] and alt_cov >= cov):
            cur, pose, cov = alt, alt_pose, alt_cov
            used_seed, used_loras = retry_seed, retry_loras
            mf["lens"]["barcode_check"] = alt_stripe
            mf["lens"]["anatomy_check"] = alt_anat
    # 兜底：若重试后底图仍偶发纯黑/纯白画框或单边黑条，先内扫裁净；若有效画面过扁(<45%)无法裁净则再用不同种子补抽一次
    if not pose_anatomy.check_frame_border(cur)["ok"]:
        if pose_anatomy.trim_frame_border(cur):
            pose = parts.detect_safe(cur).get("json") or pose
            cov = _body_cov(pose, W, H)
            mf["lens"]["border_trimmed"] = True
            print("[b_lens] 检测到残余画框/单边黑条，已自动内扫裁净满幅(cov=%.2f%%)" % cov, flush=True)
        else:
            b_seed = used_seed + 619
            b_prompt = pose_anatomy.retry_anatomy_prefix(["black_border"], c.get("char") or "") + eff_plate_prompt
            print("[b_lens] 宽银幕黑边占比过大无法裁剪，补抽满幅底图(seed=%d)" % b_seed, flush=True)
            alt2 = _plate(c, b_prompt, plate_neg, _retry_loras(c, plate_loras), plate_steps, b_seed, steps_dir, run_job, "01_plate_full.png")
            pose_anatomy.trim_frame_border(alt2)
            p2 = parts.detect_safe(alt2).get("json")
            c2 = _body_cov(p2, W, H)
            if c2 >= 0.35 or pose_anatomy.check_frame_border(alt2)["ok"]:
                cur, pose, cov, used_seed = alt2, p2, c2, b_seed
                mf["lens"]["border_retried"] = True
    rp.record_step(mf, "01_plate", status="ok", prompt=plate_prompt, negative=plate_neg,
                   steps=plate_steps, cfg=c["cfg"], seed=used_seed, loras=used_loras,
                   size=[W, H], output=cur, body_cov=round(cov, 2))
    mp.trim_py("01_plate_done")

    print("[2/3] 人物重绘", flush=True)
    mp.schedule("anima", note="02_body")
    up_mode = str(c.get("upscale_mode") or "1.5x").lower()
    up_scale = 2.0 if (up_mode in ("2x", "2.0x") or (up_mode == "auto" and cov < 1.5)) else 1.5
    up_max = 3072 if up_scale > 1.6 else 2560
    cur_up, W2, H2 = parts.upscale_plate_safe(cur, steps_dir, scale=up_scale, max_side=up_max, bg_detail=c.get("bg_detail") or "sr_blend")
    pose_up = parts.detect_safe(cur_up).get("json") or pose
    facing = scale_probe.infer_head_facing(pose_up, W2, H2) or ""
    mf["lens"]["facing_step2"] = facing
    mask, strat, mcov = parts.build_body_mask(cur_up, pose_up, W2, H2, c["x"], c["ground_y"], c["ratio"])
    mf["mask"] = {"strategy": "b_lens_%s" % strat, "cov_pct": mcov, "pose_json": pose_up or ""}
    if strat == "geometric_fallback" or mask is None or not mask.getbbox():
        rp.record_step(mf, "02_body", status="skipped", note="no_valid_body_mask", output=cur_up)
        print("[gate] B线未取得有效人体蒙版，保留原板并跳过盲画", flush=True)
        return cur_up, pose_up
    if use_reg and c.get("fill_empty_furniture"):
        try:
            cur_up, f_info = regional_plate.fill_furniture_on_greybox(
                cur_up, mask, c, c.get("scene") or "", plate_neg, used_loras, steps_dir, used_seed
            )
            mf["lens"]["furniture_fill"] = f_info
            print("[b_lens] 灰模局部家具填物: %s" % f_info, flush=True)
        except Exception as _fe:  # noqa: BLE001
            mf["lens"]["furniture_fill"] = {"status": "error", "note": str(_fe)[:80]}
            print("[b_lens] 灰模局部家具填物跳过:", str(_fe)[:80], flush=True)
    cur_up, mask, bp_info = mask_refine.prune_hidden_hand_protrusions(cur_up, mask, pose_up, c.get("char") or "", steps_dir)
    mf["mask"]["behind_prune"] = bp_info
    if bp_info.get("status") == "applied":
        print("[mask] 背手外凸清理: -%.2f%%" % float(bp_info.get("pruned_pct") or 0.0), flush=True)
    if lens.get("protect_fg_depth") or strat in ("birefnet", "birefnet+sdpose"):
        try:
            pm, note = _fg_protect(cur_up, mask, steps_dir, c["ground_y"])
        except Exception as e:  # noqa: BLE001
            pm, note = None, "da3_skip:%s" % str(e)[:60]
        if pm is not None:
            mask = pm
        mf["lens"]["fg_protect"] = note
        print("[b_lens] 前景深度锁回: %s" % note, flush=True)
    mask, pm_info = mask_refine.attach_held_prop_mask(cur_up, mask, pose_up, c.get("char") or "", steps_dir)
    mf["mask"]["prop_mask"] = pm_info
    if pm_info.get("status") == "applied":
        mcov = round(float(np.asarray(mask).mean()) / 255.0 * 100.0, 2)
        mf["mask"]["cov_pct"] = mcov
        print("[mask] 持物并入: +%.2f%% (cov=%.2f%%)" % (float(pm_info.get("added_pct") or 0.0), mcov), flush=True)
    cls_now = lens.get("classes") or {}
    bokeh_r = 6.0 if cls_now.get("bokeh") else (3.4 if (set(cls_now.get("keep") or ()) & {"@CAM_TELE", "@CAM_FOCAL_85MM", "@CAM_FOCAL_135MM"}) else 0.0)
    if str(c.get("bg_detail") or "sr_blend").lower() == "tile_hd":
        try:
            cur_up, hd_info = detail_refine.refine_bg_tiled_hd(
                cur_up, mask, c, c.get("scene") or "", plate_neg, steps_dir, used_seed, run_job, has_bokeh=(bokeh_r > 0),
            )
            mf["lens"]["bg_tile_hd"] = hd_info
            print("[b_lens] 2x2背景超清精绘: %s" % hd_info, flush=True)
        except Exception as _he:  # noqa: BLE001
            mf["lens"]["bg_tile_hd"] = {"status": "error", "note": str(_he)[:80]}
            print("[b_lens] 2x2背景超清精绘跳过:", str(_he)[:80], flush=True)
    if bokeh_r > 0:
        try:
            cur_up, bnote = depth_occlude.apply_depth_bokeh(cur_up, mask, steps_dir, max_radius=bokeh_r)
        except Exception as e:  # noqa: BLE001
            bnote = "bokeh_skip:%s" % str(e)[:50]
        mf["lens"]["depth_bokeh"] = bnote
        print("[b_lens] 景深散景: %s" % bnote, flush=True)

    body_txt = lens_policy.body_prompt(c["char"], lens)
    body_txt = slim.reconcile_mouth_clauses(body_txt)
    body_txt = lens_policy.adapt_face_prompt(body_txt, facing)
    plate_zone = scene_logic.zone_anchor(c.get("scene") or "", c.get("char") or "", c.get("client_meta"))
    body_txt = scene_logic.harmonize_body_pose(body_txt, plate_zone)
    cue = lens_policy.facing_cue(facing)
    if cue:
        body_txt = dedup_join(body_txt, cue)
    import re as _re
    eff_scene = scene_logic.adapt_plate_scene(c.get("scene") or "", c.get("char") or "", c.get("client_meta"))
    light_hint = scene_logic.body_light_cues(eff_scene, 5)
    ambient_hint = detail_refine.scene_ambient_bounce_cue(eff_scene)
    hand_pos, hand_neg = hand_context.body_hand_hygiene(body_txt)
    env_gaze = "natural environmental orientation, absorbed in the scene, gaze directed into surroundings away from camera" if (not cls_now.get("look") and facing != "back") else ""
    body_txt = dedup_join(
        body_txt,
        hand_pos,
        env_gaze,
        light_hint,
        ambient_hint,
        detail_refine.BODY_DRAPE_CUE,
        "fine individual hair strands, intricate fabric weave and natural clothing folds, tailored trim and accessories, integrated into scene lighting, natural matte shading",
    )
    b_neg = merge_neg(
        char_neg, hand_neg,
        scene_logic.body_light_negatives(eff_scene, body_txt),
        pose_anatomy.leg_topology_negatives(c.get("char") or "", plate_zone),
    )
    has_held = pose_anatomy.has_real_held_object(c.get("char") or "")
    if has_held:
        body_txt = dedup_join(body_txt, "continuous unbroken held object and natural seamless hand grip")
    if str(facing).startswith("profile"):
        dn = 0.50 if not has_held else 0.44
    elif has_held:
        dn = 0.43
    elif lens.get("protect_fg_depth") and not (mcov < 3.0):
        dn = 0.42
    elif mcov < 2.8 or strat == "sdpose_small":
        dn = 0.49
    else:
        dn = 0.45
    sl_w = round(float(c.get("env_weight") or 0.70) * 0.40, 3) if c.get("scene_lora") else 0.0
    body_loras = list(detail_loras or char_loras or [])
    if sl_w > 0 and not any((x or {}).get("name") == c.get("scene_lora") for x in body_loras):
        body_loras.append({"name": c.get("scene_lora"), "weight": sl_w})
    body_loras = parts.cap_loras(body_loras, 1.65)
    # 未选看镜头时将头部+发饰遮罩压低，防 02_body 拧回头姿/拉回视线或改坏头饰
    if not cls_now.get("look"):
        mask, cap_v = pose_anatomy.apply_head_lock_mask(mask, pose_up, W2, H2, facing)
        if cap_v > 0:
            mf["lens"]["head_lock"] = facing or "natural"
            print("[b_lens] 保护底图头部与发饰(%s): 头部遮罩压降 cap=%.0f" % (facing or "natural", cap_v), flush=True)
    close_legs, close_reason = pose_anatomy.legs_close_risk(pose_up)
    mf["lens"]["legs_close_lock"] = close_reason if close_legs else "clear"
    rb_kw = {"pose_json": pose_up, "pose2d_lock": True} if close_legs else {}
    print("[b_lens] 02_body mask=%s 朝向=%s denoise=%.2f legs=%s" % (strat, facing, dn, mf["lens"]["legs_close_lock"]), flush=True)
    res = repaint_body_fn(cur_up, mask, steps_dir, body_txt, b_neg, body_loras,
                          char_steps, c["cfg"], used_seed, style_suffix=suffixes["style"],
                          mf=mf, model=c["model"], denoise_override=dn, **rb_kw)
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
