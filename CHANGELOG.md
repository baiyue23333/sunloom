# Changelog

## 3.0.0 (2026-12-03) - Final Release

**版本冻结（最终版）**：功能集合已定稿，后续仅做维护性修复与新模型适配。

### 收尾内容
- b_lens 镜头优先流水线的伪影收尾：散景渗色、超分振铃、嘴型 / 光斑冲突。
- 遮罩与持物边界打磨：GrabCut 持物并入、背手外凸剥除的面积 / 边界熔断阈值。
- 随机组合、LoRA 选择、提示词瘦身与界面文案的最终统一。
- 积木库 **933** 条；README「工作站介绍」更新为最终版（版本状态、能力表、目录与数据流）。

### 版本说明
- 2.0.0：Anima 重映工作站公开化
- 2.1.x：光影引导流水线 / 自动手部精修 / 长卷发空气刘海积木
- 2.2.0：B 线镜头优先（b_lens）与 2D / 3D 姿态编辑器
- 2.3.0：持物分割与背手外凸清理
- **3.0.0：最终版（本版）**
## 2.3.0 (2026-12-03) - Mask Refinement & Prop Segmentation

### New
- **Held-prop segmentation (`tools/mask_refine.py`)**: GrabCut over a tight ROI around the holding
  hand (guided by Canny-closed edges and cached DA3 depth) attaches rigid props such as umbrellas,
  swords, canes and instruments to the body mask, so `02_body` repaints hand + prop as one piece
  and the wrist seam no longer tears.
- **Back-hand protrusion pruning**: stray fingertips drawn outside the silhouette in
  `hands behind back` shots are removed from the mask and lightly inpainted, with area/border
  circuit breakers that fall back to the original mask when the envelope is exceeded.
- New tools: `detail_refine.py`, `hand_context.py`, `pose_anatomy.py`, `coop_final.py`,
  `regional_plate.py`, `scene_logic.py`; new `rand_meta.js` and `ref/scene_knowledge.json`.

### Fixes
- b_lens artifact pass: bokeh bleed, sharpen ringing and mouth/light-spot conflicts.
- Prompt trimming / coop lane and launch-flow refinements accumulated since 2.2.0.

### Data
- Library grows to **933 blocks** (new pose, accessory, weather and scene-knowledge entries).
## 2.2.0 (2026-11-21) - B-line Lens-first Pipeline

### New
- **B-line lens-first pipeline (`b_lens`, new default)**: camera / composition / bokeh tokens are
  lifted ahead of long scene blocks on the plate, then carried into `02_body` with depth protection;
  when no lens tokens exist, the plate runs `ratio_mode=auto` and lets the model decide framing.
- `tools/lens_policy.py` + `tools/coop_lens_first.py`: five-class lens planner and the 3-step
  lens-first executor (plate → 1.5× AnimeSharp + orientation-aware in-place body → adaptive face/hands).
- `tools/scale_probe.py`: SDPose head-orientation estimation (6 directions) with eye-word adaptation.
- `tools/depth_occlude.py`: removes pixels nearer than the figure's ground plane from the body mask.
- `tools/pose2d.py` / `pose3d.py` / `pose_fit.py` and `station/routes_pose.py`: 2D/3D pose editor.
- `station/static/js/coop_launch.js`: coop launch guard (dedupe, epoch, concrete 422 errors).
- `station/svc_batch.py` / `svc_tasks.py` / `svc_paths.py` / `svc_validation.py`, `station/job_models.py`.
- New blocks: body / pose presets, scene rules, 20+ male poses, accessory & weather tokens (901 total).

### Fixes
- Coop launch: no stale-poll overwrite, full submit Promise, errors preserved in the status bar.
- Reprojection: orientation-aware face prompt, foreground depth protection, multi-LoRA cap on plate.
- Prompt trimming stage 2 + auto-clear lanes before coop runs.

### Docs
- README: pipeline selector, lens-first behaviour, new tools and pose editor.
## 2.1.1 (2026-11-17) - Wavy Bangs Hairstyle Block

- Add `@HAIR_F_WAVY_BANGS` (female): long wavy hair, wispy see-through bangs, face-framing strands,
  sidelocks, fluffy volume, and hair covering one eye. Shape-only block — no hair ornaments
  (sunflower/ribbon/hairband) and no fixed hair color, so it composes with any identity block.
- Library is now **670** blocks, matching the count stated in the README.

## 2.1.0 (2026-11-17) - Light-Guided Pipelines & Reproduction Quality

### New
- **Light-guided pipelines (A / L / M1 / B)** selectable from the reprojection panel:
  - `A` mature mixed plate (default, unified lighting);
  - `L` light-and-composition plate (fast, single pass);
  - `M1` dual-underpainting plate (2×2 background slices + clean character implant);
  - `B` dual-paint prototype (empty plate + independent figure).
  New `tools/light_draft.py` procedurally paints a light/value underlayer (window light shaft,
  figure receiving light, directional cast shadow) for the L/M1 stages.
- **Automatic hand refinement** (params → `自动手部精修`): SDPose detects the hands, then a local
  crop is enlarged and repainted; enabled by default and can be switched off per run.
- **Prompt quality baseline**: scene prompts get `masterpiece, best quality, highres` and a
  `detailed background / atmospheric depth / unified environmental lighting` suffix when a
  `@SET_*` block is present; non-closeup shots relax the rigid symmetric face lock while keeping
  the distinctive two-tone eyes.
- **Parameter data modal** in the params card: shows the local Anima LoRA recommendation table and
  the environment/character ratio reference.

### Fixes
- **Reprojection masks**: widen narrow body crops (`>=0.62`), union BiRefNet + SDPose masks instead
  of picking one, and cap multi-LoRA stacking on the plate stage.
- **Prompt conflicts**: strip studio white-background words when a real scene is present, remove
  numeric people-count prefixes in scene shots, block half-body/closeup + seated/lying poses,
  and prevent multi-ID leakage.
- **Workflow wizard**: dual mode (direct / reprojection), Anima-only LoRA filter with separate
  environment and character picks, conditional gender re-render, ratio and character-card integration.
- **Identity safety**: never inject owned `@ID_*`/`@BODY_*` blocks or a leaked role LoRA when no
  character card is selected.
- **Anima reprojection defaults**: ratio `0.34`, environment weight `0.70`, character weight `0.85`.

### Docs
- README: document the pipeline selector, automatic hand refinement, and new `light_draft.py`.

## 2.0.0 (2026-11-16) - Open Anima Workstation Release

### Architecture & Features
- Modular FastAPI backend (`station/server.py`, `svc_state.py`, `svc_recipes.py`, `svc_jobs.py`, `svc_mem.py`, `routes_*.py`).
- **Anima (`anima-base` / Qwen-Image)** unified inference workflows (`anima_t2i.json`, `anima_i2i.json`, `anima_inpaint.json`, `anima_zimage_relight.json`) using `UNETLoader + CLIPLoader + VAELoader`.
- 660+ modular `@宏` prompt blocks with gender split (`f`/`m`), outfit garments (`casual_knit`, `slip`, `school`, `gala`, etc.), and runtime character cards (`cards.json`, imported cleanly without bundled private characters).
- Three-tab Reprojection (`coop_reproject`) + silhouette/matting (`cutout`, `standee_template`, `layers`) + automated prompt rule audit (`ir.py`, `prompt_fix.py`, `light_guide.py`).
- SQLite WAL storage (`core/store.py`) + dynamic ComfyUI path resolution (`tools/comfy_paths.py`).
- Cleaned repository: removed all private LoRA filenames/recipes, painting/ONNX weights, and private character cards.

## 1.0.0 - Initial Public Scaffolding
- Installer scripts (`install/install.ps1`, `install/bind_pipeline.ps1`), ComfyUI node checks, and privacy pre-publish scanner (`tools/check_clean.py`).
