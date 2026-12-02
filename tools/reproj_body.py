# -*- coding: utf-8 -*-
"""02_body 局部原位精修（从 reproj_parts 拆出，保持单文件 <20KB）。"""
import os
import time

from PIL import Image, ImageFilter

import fusion
import hand_precise as hp
import reproj_provenance as rp
from reproj_parts import align8


def repaint_body(plate_path, mask, steps_dir, char_prompt, neg_char, char_loras, steps, cfg, seed,
                 style_suffix="", mf=None, model="", denoise_override=0.0, run_job=None,
                 pose_json="", pose2d_lock=False, pose2d_face_dots=False,
                 pose2d_strength=0.65, pose2d_end=0.32):
    """局部原位精修（02_body）：蒙版外扩裁切 → 对齐采样 → inpaint → 低频配色融合 → 软边贴回。"""
    im = Image.open(plate_path).convert("RGB")
    W, H = im.size
    if mask.size != (W, H):
        mask = mask.resize((W, H), Image.LANCZOS)
    bbox = mask.getbbox()
    if not bbox:
        if mf is not None:
            rp.record_step(mf, "02_body", status="skipped", note="empty_mask_bbox")
        return plate_path
    bx0, by0, bx1, by1 = bbox
    bw, bh = bx1 - bx0, by1 - by0
    pad_x, pad_y = max(24, int(bw * 0.22)), max(24, int(bh * 0.18))
    x0, y0 = max(0, bx0 - pad_x), max(0, by0 - pad_y)
    x1, y1 = min(W, bx1 + pad_x), min(H, by1 + pad_y)
    cw, ch = x1 - x0, y1 - y0
    # 防止裁成极端窄条（如 416x1016）：横向补足背景视域到健康比例（>= 0.62），背景侧 mask 保持为 0 不改背景
    if cw < int(ch * 0.62) and W > cw:
        want_w = min(W, int(ch * 0.62))
        cx_mid = (x0 + x1) // 2
        x0 = max(0, min(W - want_w, cx_mid - want_w // 2))
        x1 = x0 + want_w
        cw = x1 - x0
    area_frac = (cw * ch) / float(W * H)
    long_side = max(cw, ch)
    if denoise_override > 0:
        target_long = min(1280, max(1024, long_side))
    elif area_frac < 0.45:
        target_long = 1024
    else:
        target_long = min(1024, max(768, long_side))
    scale = target_long / float(max(long_side, 1))
    if cw < ch and W >= 512 and cw * scale < 512:
        want_w = min(W, int(round(512.0 / max(scale, 1e-6))))
        if want_w > cw:
            cx_mid = (x0 + x1) // 2
            x0 = max(0, min(W - want_w, cx_mid - want_w // 2))
            x1 = x0 + want_w
            cw = x1 - x0
            long_side = max(cw, ch)
            scale = target_long / float(max(long_side, 1))
    area_frac = (cw * ch) / float(W * H)

    crop_img = im.crop((x0, y0, x1, y1))
    crop_mask = mask.crop((x0, y0, x1, y1))
    lim_max = 1280 if denoise_override > 0 else 1024
    tw = align8(cw * scale, 256, lim_max)
    th = align8(ch * scale, 256, lim_max)
    sr4x_p = os.path.join(steps_dir, "01b_sr4x.png") if steps_dir else ""
    if sr4x_p and os.path.isfile(sr4x_p):
        sr_im = Image.open(sr4x_p).convert("RGB")
        sw, sh = sr_im.size
        sbox = (int(round(x0 * sw / float(W))), int(round(y0 * sh / float(H))),
                int(round(x1 * sw / float(W))), int(round(y1 * sh / float(H))))
        crop_big = sr_im.crop(sbox).resize((tw, th), Image.LANCZOS)
    elif max(tw / float(max(1, cw)), th / float(max(1, ch))) > 1.25:
        sr_crop = hp.sr_upscale(crop_img)
        crop_big = (sr_crop if sr_crop is not None else crop_img).resize((tw, th), Image.LANCZOS)
    elif tw != cw or th != ch:
        crop_big = crop_img.resize((tw, th), Image.LANCZOS)
    else:
        crop_big = crop_img
    mask_big = crop_mask.resize((tw, th), Image.LANCZOS) if (tw != cw or th != ch) else crop_mask

    denoise = float(denoise_override) if denoise_override > 0 else (0.50 if area_frac < 0.30 else (0.42 if area_frac < 0.55 else 0.36))
    tag = "%s_%03d" % (time.strftime("%H%M%S"), int(time.time() * 1000) % 1000)
    big_path = os.path.join(steps_dir, "_body_crop_%s.png" % tag)
    crop_big.save(big_path)
    mask_name = "reproj_body_%s.png" % tag
    mask_in_path = os.path.join(hp.CI, mask_name)
    Image.merge("RGB", (mask_big, mask_big, mask_big)).save(mask_in_path)
    mask.save(os.path.join(steps_dir, "mask_body.png"))

    body_prompt = rp.append_suffix(char_prompt, style_suffix)
    body_steps = min(32, max(22, int(steps)))
    pose_crop_p = None
    if pose2d_lock and pose_json:
        try:
            import pose_anatomy as _pa
            pose_crop_p = _pa.render_crop_pose2d(
                pose_json, W, H, (x0, y0, x1, y1), (tw, th),
                os.path.join(steps_dir, "02_body_pose2d.png"),
                draw_face_dots=bool(pose2d_face_dots),
            )
        except Exception as _pe:  # noqa: BLE001
            print("[body] 2D轻骨渲染跳过:", str(_pe)[:70], flush=True)
    print("[body] 占比=%.1f%% 裁切=%dx%d -> 采样=%dx%d denoise=%.2f%s" %
          (area_frac * 100, cw, ch, tw, th, denoise,
           (" (2D轻骨锁位%s)" % ("+头向" if pose2d_face_dots else "")) if pose_crop_p else ""), flush=True)
    job_body = {
        "prompt": body_prompt, "negative": neg_char, "mode": "inpaint",
        "reference": big_path, "mask": mask_name, "denoise": denoise,
        "steps": body_steps, "cfg": cfg, "seed": seed + 1, "loras": char_loras,
        "prefix": "REPROJ_body", "save_to": "paper", "width": tw, "height": th,
    }
    if model:
        job_body["model"] = model
    used_pose2d = False
    try:
        if pose_crop_p:
            try:
                import pose2d as _p2d
                res_path = _p2d.run_job_with_pose2d(
                    pose_crop_p, body_prompt, neg_char, tw, th, body_steps, cfg, seed + 1,
                    char_loras, "REPROJ_body2d", ref_img_path=big_path, denoise=denoise,
                    model=model, strength=float(pose2d_strength), end_percent=float(pose2d_end),
                    noise_mask_path=mask_in_path,
                )
                used_pose2d = True
            except Exception as _p2e:  # noqa: BLE001
                print("[body] 2D轻骨回退常规重绘:", str(_p2e)[:80], flush=True)
                res_path = run_job(job_body, "人物重绘")
        else:
            res_path = run_job(job_body, "人物重绘")
    finally:
        try:
            os.remove(mask_in_path)
        except OSError:
            pass

    back = Image.open(res_path).convert("RGB").resize((cw, ch), Image.LANCZOS)
    soft = crop_mask.filter(ImageFilter.GaussianBlur(max(1, min(3, int(min(bw, bh) * 0.003)))))
    try:
        back = fusion.adapt_body_tone(back, crop_img, crop_mask, im, (x0, y0, x1, y1))
    except Exception as e:  # noqa: BLE001
        print("[fusion] 跳过:", str(e)[:70], flush=True)
    out = im.copy()
    out.paste(back, (x0, y0), soft)
    dst = os.path.join(steps_dir, "02_body.png")
    out.save(dst)
    if mf is not None:
        rp.record_step(mf, "02_body", status="ok", prompt=body_prompt, negative=neg_char,
                       denoise=denoise, steps=body_steps, cfg=cfg, seed=seed + 1, loras=char_loras,
                       crop_box=[x0, y0, x1, y1], sample_size=[tw, th], output=dst, sub_output=res_path,
                       pose2d_lock=used_pose2d)
    return dst
