// 时段→默认光影、景别→机位/构图、场景服装组与构造函数（供 rand_scenes / random / rand_mutate 复用）

const _F_CAS = ['cardigan_set', 'casual_knit', 'denim_set', 'hoodie_casual', 'sundress', 'sundress_floral'];
const _M_CAS = ['casual_m', 'hoodie_m', 'vest_m', 'uniform_m', 'leather_m'];
const _F_SCH = ['school', 'sailor_winter', 'cardigan_set', 'sunbloom'];
const _M_SCH = ['school_m', 'vest_m', 'casual_m'];
const _F_FOR = ['gala', 'cheongsam', 'suit', 'initial_fine_gala', 'initial_fine'];
const _M_FOR = ['suit_m', 'tuxedo_m', 'coat_m', 'uniform_m'];
const _F_HOM = ['loungewear', 'pajama', 'slip', 'casual_knit', 'cardigan_set'];
const _M_HOM = ['casual_m', 'hoodie_m', 'jinbei_m', 'uniform_m'];
const _F_TRD = ['yukata', 'hanfu', 'cheongsam'];
const _M_TRD = ['yukata_m', 'jinbei_m', 'hakama_m'];
const _F_WRK = ['suit', 'lab_coat', 'cardigan_set'];
const _M_WRK = ['suit_m', 'uniform_m', 'labcoat_m', 'casual_m'];

const _px = (s, pre) => s ? s.split(',').filter(Boolean).map(x => pre + x) : [];
const _sc = (t, l, a, m, o, tags, p, bg, sea) => ({
  time: _px(t, '@TIME_'),
  light: _px(l, '@LIGHT_'),
  atmo: _px(a, '@ATMO_'),
  mood: _px(m, '@MOOD_'),
  outfits: o || [],
  tags: tags || 'in walk',
  props: p ? p.split(',').filter(Boolean).map(x => '@' + x) : [],
  bg: _px(bg, '@BG_'),
  sea: _px(sea, '@SEASON_')
});

const RAND_TIME_LIGHT = {
  '@TIME_MORNING':   ['@LIGHT_WIN', '@LIGHT_SIDE', '@LIGHT_TOP', '@LIGHT_SOFT'],
  '@TIME_AFTERNOON': ['@LIGHT_WIN', '@LIGHT_GOLDEN', '@LIGHT_SIDE', '@LIGHT_SOFT_WARM'],
  '@TIME_DUSK':      ['@LIGHT_GOLDEN', '@LIGHT_RIM', '@LIGHT_BACK', '@LIGHT_SOFT_WARM'],
  '@TIME_TWILIGHT':  ['@LIGHT_GOLDEN', '@LIGHT_RIM', '@LIGHT_BACK', '@LIGHT_NEON', '@LIGHT_NIGHT'],
  '@TIME_BLUE':      ['@LIGHT_RIM', '@LIGHT_BACK', '@LIGHT_NEON', '@LIGHT_NIGHT'],
  '@TIME_NIGHT':     ['@LIGHT_NEON', '@LIGHT_CANDLE', '@LIGHT_TOP', '@LIGHT_STUDIO', '@LIGHT_NIGHT', '@LIGHT_RIM'],
  '@TIME_NOON':      ['@LIGHT_WIN', '@LIGHT_TOP', '@LIGHT_SIDE'],
  '@TIME_DAWN':      ['@LIGHT_RAY', '@LIGHT_BACK', '@LIGHT_SOFT']
};

const RAND_CAM_BY_FRAME = {
  near: ['@CAM_BUST', '@CAM_CLOSEUP', '@CAM_EXTREME_CU', '@CAM_PROFILE', '@CAM_HIP', '@CAM_EYE', '@CAM_SHOULDER', '@CAM_DUTCH_CLOSE', '@CAM_LENS_SWIRL_BOKEH', '@CAM_LENS_SOFT_DIFFUSION', '@CAM_FOCAL_85MM'],
  mid:  ['@CAM_MEDIUM', '@CAM_COWBOY', '@CAM_THREEQ', '@CAM_HIGH', '@CAM_LOW_THREEQ', '@CAM_KNEE', '@CAM_CORNER', '@CAM_WINDOW', '@CAM_DOORWAY', '@CAM_TELE', '@CAM_WAIST_SIDE', '@CAM_REFLECTION_LOW', '@CAM_PEEP_FOLIAGE', '@CAM_LENS_ANAMORPHIC', '@CAM_FOCAL_35MM', '@CAM_FOCAL_50MM', '@CAM_FOCAL_135MM', '@CAM_SIDE_TRACKING'],
  far:  ['@CAM_FULL', '@CAM_FULL_WIDE', '@CAM_ESTABLISH', '@CAM_HIGH_WIDE', '@CAM_LOW_WIDE', '@CAM_SIDE_FAR', '@CAM_BACKSIDE', '@CAM_BACK_FAR', '@CAM_WIDE', '@CAM_GROUND', '@CAM_WORM', '@CAM_THREEQ_WIDE', '@CAM_LENS_FISHEYE', '@CAM_LENS_TILTSHIFT', '@CAM_FOCAL_14MM', '@CAM_FOCAL_24MM', '@CAM_ISOMETRIC', '@CAM_LOW_FLOOR_TILT']
};

const RAND_COMP_BY_FRAME = {
  near: ['@COMP_CENTER', '@COMP_THIRDS', '@COMP_GOLDEN', '@COMP_FRAME', '@COMP_FRAMEINFRAME', '@COMP_GLASS_LAYER', '@COMP_EDGE_ANCHOR', '@COMP_LOOKROOM', '@COMP_DIAGONAL', '@COMP_DEPTH_SANDWICH', '@COMP_TIGHT_OVERLAP'],
  mid:  ['@COMP_THIRDS', '@COMP_GOLDEN', '@COMP_LEADING', '@COMP_LAYERS', '@COMP_FRAME', '@COMP_FRAMEINFRAME', '@COMP_GLASS_LAYER', '@COMP_EDGE_ANCHOR', '@COMP_HEADROOM', '@COMP_CURVE', '@COMP_DIAGONAL', '@COMP_TRIANGLE', '@COMP_NEGATIVE', '@COMP_FOREGROUND', '@COMP_GOLDEN_SPIRAL', '@COMP_DEPTH_SANDWICH', '@COMP_DIAGONAL_SHADOW', '@COMP_V_FRAME', '@COMP_RADIAL_BURST', '@COMP_LAYERED_PORTAL', '@COMP_TIGHT_OVERLAP'],
  far:  ['@COMP_WIDE', '@COMP_VAST', '@COMP_HEADROOM', '@COMP_LEADING', '@COMP_SYMMETRY', '@COMP_HORIZON_HIGH', '@COMP_HORIZON_LOW', '@COMP_LAYERS', '@COMP_SILHOUETTE', '@COMP_MINIMAL', '@COMP_REFLECTION', '@COMP_FIGURE_1_3', '@COMP_FIGURE_1_4', '@COMP_FIGURE_SMALL', '@COMP_FIGURE_BOTTOM', '@COMP_FIGURE_EDGE', '@COMP_GOLDEN_SPIRAL', '@COMP_DIAGONAL_SHADOW', '@COMP_V_FRAME', '@COMP_RADIAL_BURST', '@COMP_OFF_BALANCE', '@COMP_LAYERED_PORTAL', '@COMP_LOW_CLEAR_SKY']
};

function _sceneTags(scene) {
  return new Set(String((RAND_SCENE[scene] && RAND_SCENE[scene].tags) || 'in walk').split(/\s+/).filter(Boolean));
}
function _randPick(arr) { return arr[Math.floor(Math.random() * arr.length)]; }
function _randReplaceOrAdd(prefix, newTok) {
  let replaced = false;
  const out = [];
  for (const b of (S.pos || [])) {
    if ((b.token || '').startsWith(prefix)) {
      if (!replaced) { out.push(Object.assign({}, b, { token: newTok, enabled: true })); replaced = true; }
      continue;
    }
    out.push(b);
  }
  if (!replaced) out.push({ id: uid(), token: newTok, text: '', weight: 1, enabled: true });
  S.pos = out;
}
function _poseLogicOk(tok, scene, propTok) {
  const cs = (S.sceneKnowledge || {}).commonsense || {};
  const scMeta = ((S.sceneKnowledge || {}).scenes || {})[scene] || {};
  const bans = cs.pose_bans_by_safety || {};
  for (const tag of (scMeta.safety || [])) {
    if ((bans[tag] || []).includes(tok)) return false;
  }
  if ((cs.strict_transit_scenes || []).includes(scene) && (bans.strict_transit || []).includes(tok)) return false;
  if (propTok && (cs.focus_no_blink || []).includes(propTok) && (cs.blink_gaze || []).includes(tok)) return false;
  return true;
}
function _gazeOk(g, { tags, cam, pose, propTok }) {
  if (g === '@GAZE_WINDOW' && !tags.has('win')) return false;
  if (cam === '@CAM_PROFILE' && (g === '@GAZE_CAMERA' || g === '@GAZE_UP')) return false;
  const cs = (S.sceneKnowledge || {}).commonsense || {};
  const needOpen = (cs.focus_no_blink || []).some(t => t === pose || t === propTok);
  if (needOpen && (cs.blink_gaze || []).includes(g)) return false;
  if ((cs.down_gaze_poses || []).includes(pose) && (cs.camera_gaze_conflict || []).includes(g)) return false;
  return true;
}
function _poseOk(tok, { framing, tags, om, isBack, hasBackId, hasProp, propTok, scene }) {
  const pm = RAND_POSE_META[tok];
  if (!pm || !(pm.fr || []).includes(framing)) return false;
  if (pm.req && !pm.req.some(r => tags.has(r))) return false;
  if (pm.out && !om[pm.out]) return false;
  if (isBack && pm.face === 'front') return false;
  if (hasBackId && pm.face === 'back') return false;
  if (hasProp && (pm.hands !== 'free' || pm.baked || pm.face === 'back')) return false;
  if (propTok === '@INSTR_PIANO' && !['@POSE_F_SIT', '@POSE_F_CROSS_LEGS', '@POSE_F_BENCH_KNEES', '@POSE_F_LAP_HANDS', '@POSE_M_SIT_BENCH', '@POSE_M_CROSS_LEGS_SIT'].includes(tok)) return false;
  if (scene && !_poseLogicOk(tok, scene, propTok)) return false;
  return true;
}
function _handOk(tok, { tags, om, framing }) {
  if (tok.includes('_POCKET') && !om.pockets) return false;
  if (tok === '@HAND_F_COLLAR' && !om.collar) return false;
  if (tok === '@HAND_F_CUFF' && !om.jacket && !om.collar) return false;
  if (tok === '@HAND_M_ADJUST_CUFF' && !om.collar && !om.jacket) return false;
  if (tok === '@HAND_M_TIE' && !om.tie) return false;
  if (tok === '@HAND_F_SCARF_TOUCH' && !om.scarf) return false;
  if (tok === '@HAND_M_LAPEL' && !om.jacket && !om.collar) return false;
  if (tok === '@HAND_F_GLASSES' || tok === '@HAND_M_GLASSES') return false;
  if (tok === '@HAND_F_KNEES' && framing === 'near') return false;
  if ((tok === '@HAND_F_CHIN' || tok === '@HAND_M_HOLD_CUP') && !tags.has('chair') && !tags.has('desk')) return false;
  return true;
}
const RAND_FRAME_COMPS = new Set(['@COMP_FRAME', '@COMP_FRAMEINFRAME', '@COMP_V_FRAME', '@COMP_LAYERED_PORTAL']);

function _hasFrameScene(scene) {
  const prof = RAND_SCENE[scene] || {};
  return _sceneTags(scene).has('frame') || (prof.bg || []).includes('@BG_FRAME');
}

function _camOk(cam, scene, scale, allowBack) {
  const tags = _sceneTags(scene);
  if ((cam === '@CAM_WINDOW' || cam === '@CAM_DOORWAY') && !_hasFrameScene(scene)) return false;
  if (cam === '@CAM_CORNER' && !tags.has('in')) return false;
  if (cam === '@CAM_LOW_FLOOR_TILT' && !tags.has('in')) return false;
  if (cam === '@CAM_REFLECTION_LOW' && !tags.has('out') && !tags.has('water')) return false;
  if (cam === '@CAM_PEEP_FOLIAGE' && !tags.has('out') && !/GREENHOUSE|GARDEN|FLOWER|PARK|FOREST|BAMBOO|BOTANICAL/.test(scene || '')) return false;
  if (scale === 'small' && (RAND_IR_WIDE_CAMS.has(cam) || ['@CAM_HIGH_WIDE','@CAM_LOW_WIDE','@CAM_GROUND','@CAM_WORM'].includes(cam))) return false;
  const scLen = scene ? String((S.tokens || {})[scene] || '').length : 0;
  if ((scale === 'large' || scLen > 380) && RAND_IR_NEAR_CAMS.has(cam)) return false;
  if (!tags.has('out') && ['@CAM_GROUND','@CAM_WORM'].includes(cam) && scale !== 'large') return false;
  return allowBack || !RAND_BACK_CAM.has(cam);
}
function _compOk(t, { scene, tags, scale, light, useSingle, hasGaze }) {
  if (RAND_FRAME_COMPS.has(t) && !_hasFrameScene(scene)) return false;
  if (useSingle && /^@COMP_FIGURE_/.test(t)) return false;
  if (t === '@COMP_SILHOUETTE' && !['@LIGHT_BACK', '@LIGHT_RIM', '@LIGHT_WIN_BACK'].includes(light)) return false;
  if (t === '@COMP_REFLECTION' && !tags.has('water')) return false;
  if ((t === '@COMP_HORIZON_LOW' || t === '@COMP_LOW_CLEAR_SKY') && !tags.has('out')) return false;
  if (t === '@COMP_VAST' && scale !== 'large') return false;
  if (t === '@COMP_LOOKROOM' && hasGaze === false) return false;
  return true;
}
function _lightPoolFor(scene, time, isBack) {
  const prof = RAND_SCENE[scene] || {};
  const has = t => !!(t && (S.tokens || {})[t]);
  const scLights = (prof.light || []).filter(has);
  const tmLights = (RAND_TIME_LIGHT[time] || []).filter(has);
  let pool = (scLights.length && tmLights.length) ? scLights.filter(l => tmLights.includes(l)) : [];
  if (!pool.length) pool = scLights.length ? scLights.slice() : (tmLights.length ? tmLights.slice() : Object.keys(S.tokens || {}).filter(t => t.startsWith('@LIGHT_')));
  if (time === '@TIME_NIGHT' || time === '@TIME_BLUE') pool = pool.filter(l => !RAND_DAY_ONLY_LIGHTS.has(l));
  if (['@TIME_MORNING', '@TIME_NOON', '@TIME_AFTERNOON'].includes(time)) pool = pool.filter(l => !RAND_NIGHT_ONLY_LIGHTS.has(l));
  if (isBack) pool = pool.filter(l => !RAND_FRONT_LIGHT.has(l));
  if ((S.loras || []).some(l => /local_char_lora_(h1|h3|h4|v[2-6])\.safetensors$/i.test(l.name || ''))) {
    pool = pool.filter(l => l !== '@LIGHT_BACK');
  }
  if (!pool.length) {
    pool = (isBack ? ['@LIGHT_RIM', '@LIGHT_SIDE', '@LIGHT_BACK', '@LIGHT_NEON', '@LIGHT_CANDLE'] : ['@LIGHT_SIDE', '@LIGHT_SOFT', '@LIGHT_RIM', '@LIGHT_TOP']).filter(has);
    if (time === '@TIME_NIGHT' || time === '@TIME_BLUE') pool = pool.filter(l => !RAND_DAY_ONLY_LIGHTS.has(l));
  }
  return pool;
}
function _reconcileAll() {
  const toks = S.tokens || {};
  const has = t => !!(t && toks[t]);
  // 1. 移除无效 token 并对单选分类去重
  const singlePrefs = ['@SET_', '@OUT_', '@CAM_', '@LIGHT_', '@TIME_', '@POSE_', '@MOOD_', '@COMP_', '@STYLE_', '@BODY_'];
  const seenPref = new Set();
  const seenTok = new Set();
  S.pos = (S.pos || []).filter(b => {
    const t = (b && b.token) || '';
    if (!t) return true;
    if (!has(t)) return false;
    if (seenTok.has(t)) return false;
    seenTok.add(t);
    for (const p of singlePrefs) {
      if (t.startsWith(p)) {
        if (seenPref.has(p)) return false;
        seenPref.add(p);
        break;
      }
    }
    return true;
  });
  const scene = (S.pos.find(b => (b.token || '').startsWith('@SET_')) || {}).token || '';
  if (scene) S.pos = S.pos.filter(b => !(b.token || '').startsWith('@STYLE_'));
  if (S.pos.some(b => /^@ID_.*_ADULT$/.test(b.token || ''))) {
    S.pos = S.pos.filter(b => !/^@BODY_.*_PETITE$/.test(b.token || ''));
  }
  const tags = _sceneTags(scene);
  const scale = scene && typeof sceneScaleKey === 'function' ? sceneScaleKey(scene) : 'medium';
  const outKey = ((S.pos.find(b => (b.token || '').startsWith('@OUT_')) || {}).token || '').replace(/^@OUT_/, '').toLowerCase();
  const om = RAND_GARMENT_META[outKey] || {};
  const hasId = S.pos.some(b => /^@ID_/.test(b.token || ''));

  // 2. 机位与场景尺度对齐
  let cam = (S.pos.find(b => (b.token || '').startsWith('@CAM_')) || {}).token || '';
  if (cam && !_camOk(cam, scene, scale, !hasId)) {
    const prefFr = typeof camFraming === 'function' ? camFraming(cam) : 'mid';
    const order = prefFr === 'near' ? ['near', 'mid', 'far'] : prefFr === 'far' ? ['far', 'mid', 'near'] : ['mid', 'near', 'far'];
    let rep = '';
    for (const fr of order) {
      const cands = (RAND_CAM_BY_FRAME[fr] || []).filter(c => has(c) && _camOk(c, scene, scale, !hasId));
      if (cands.length) { rep = _randPick(cands); break; }
    }
    if (rep) { _randReplaceOrAdd('@CAM_', rep); cam = rep; }
  }
  const framing = cam && typeof camFraming === 'function' ? camFraming(cam) : 'mid';

  // 3. 景别 × @SINGLE × 近景文本 × 袜饰/赤足 × 近景坐卧
  if (framing !== 'near') {
    S.pos = S.pos.filter(b => {
      const t = b.token || '';
      if (/^@SINGLE(_[FM])?$/.test(t)) return false;
      if (!t && /standing close to the camera/i.test(b.text || '')) return false;
      return true;
    });
  } else {
    S.pos = S.pos.filter(b => {
      const t = b.token || '';
      if (t === '@BARE_FEET' || t.startsWith('@HOSE_')) return false;
      if (t.startsWith('@POSE_') && /_(SIT|CROUCH|KNEEL|LIE)\b/.test(t)) return false;
      return true;
    });
  }

  // 4. 背影与姿势/道具/视线/情绪/光影对齐
  let pose = (S.pos.find(b => (b.token || '').startsWith('@POSE_')) || {}).token || '';
  const isBack = RAND_BACK_CAM.has(cam) || RAND_BACK_POSE.has(pose);
  const cs = (S.sceneKnowledge || {}).commonsense || {};
  if (isBack) {
    S.pos = S.pos.filter(b => {
      const t = b.token || '';
      if (t && (/^@(GAZE|MOOD|FACE|HAND)_/.test(t) || _propIsHandheld(t) || t === '@WEAPON_GRIP')) return false;
      if (t && /^@ID_/.test(t) && /\beye\b|\beyes\b|two-tone eyes|\bface\b|\bsmile\b|\bblush\b/i.test(String(toks[t] || ''))) return false;
      return true;
    });
    S.pos = S.pos.map(b => {
      if (!b.token && /\beye\b|\beyes\b|two-tone eyes|\bface\b|\bsmile\b|\bblush\b/i.test(b.text || '')) {
        return Object.assign({}, b, { text: S.gender === 'm' ? '1boy, solo' : '1girl, solo' });
      }
      return b;
    });
  } else {
    // 非背影确保至少有身份锁（防 NO_IDENTITY）
    const hasIdentity = S.pos.some(b => /^@(ID|SINGLE)/.test(b.token || '')) ||
      S.pos.some(b => !b.token && /(white hair|silver hair|two-tone eyes|long hair ornament)/i.test(b.text || ''));
    if (!hasIdentity) {
      const rc = (typeof selectedCharCard === 'function') ? selectedCharCard() : null;
      const cardIds = ((rc && rc.tokens) || []).filter(t => /^@ID_/.test(t) && has(t));
      const pubIds = Object.keys(toks).filter(t => /^@ID_/.test(t) && (typeof tokenVisible !== 'function' || tokenVisible(t)) && (typeof tokenOwner !== 'function' || !tokenOwner(t)));
      const pickId = cardIds.length ? _randPick(cardIds) : (pubIds.length ? _randPick(pubIds) : (S.gender === 'm' ? '@ID_M' : ''));
      if (pickId && has(pickId)) S.pos.unshift({ id: uid(), token: pickId, text: '', weight: 1, enabled: true });
    }
  }

  // 5. 时间 × 光源对齐
  const time = (S.pos.find(b => (b.token || '').startsWith('@TIME_')) || {}).token || '';
  const light = (S.pos.find(b => (b.token || '').startsWith('@LIGHT_')) || {}).token || '';
  const validLights = _lightPoolFor(scene, time, isBack);
  if (validLights.length && light && !validLights.includes(light)) {
    _randReplaceOrAdd('@LIGHT_', _randPick(validLights));
  }

  // 6. 视线 / 情绪 / 手部 / 头饰 / 构图常识对齐
  const propTok = ((S.pos.find(b => _propIsHandheld(b.token || '')) || {}).token) || '';
  const focusList = cs.focus_no_blink || [];
  const blinkList = cs.blink_gaze || [];
  const downList = cs.down_gaze_poses || [];
  const camGazeBad = cs.camera_gaze_conflict || [];
  const perfProps = cs.perform_props || [];
  if (scene === '@SET_THEATER' && perfProps.includes(propTok) && ['@POSE_F_BACK', '@POSE_F_QUIET_TURN', '@POSE_F_LOOK_BACK'].includes(pose)) {
    if (has('@POSE_F_STAND')) { _randReplaceOrAdd('@POSE_', '@POSE_F_STAND'); pose = '@POSE_F_STAND'; }
    else { S.pos = S.pos.filter(b => b.token !== pose); pose = ''; }
  }
  const pm = RAND_POSE_META[pose] || {};
  const needOpen = focusList.includes(pose) || focusList.includes(propTok);
  const isDownPose = downList.includes(pose);
  const handBusy = !!propTok || (pose && (pm.hands !== 'free' || pm.baked));
  const curLight = (S.pos.find(b => (b.token || '').startsWith('@LIGHT_')) || {}).token || '';
  const curUseSingle = S.pos.some(b => /^@SINGLE(_[FM])?$/.test(b.token || ''));

  S.pos = S.pos.filter(b => {
    const t = b.token || '';
    if (!t) return true;
    if (needOpen && (blinkList.includes(t) || t === '@MOOD_SLEEPY')) return false;
    if (isDownPose && camGazeBad.includes(t)) return false;
    if (pose === '@POSE_M_LEAN_RAILING' && t === '@GAZE_OVER_SHOULDER' && (cam === '@CAM_DUTCH_CLOSE' || cam === '@CAM_CLOSEUP')) return false;
    if (cam === '@CAM_PROFILE' && (t === '@GAZE_CAMERA' || t === '@GAZE_UP')) return false;
    if (t === '@GAZE_WINDOW' && !tags.has('win')) return false;
    if (t.startsWith('@HAND_') && (handBusy || !_handOk(t, { tags, om, framing }))) return false;
    if (t.startsWith('@DRAPE_') && !(om.drapes || []).includes(t)) return false;
    if (t.startsWith('@FAB_') && !(om.fab || []).includes(t)) return false;
    if (RAND_HAT_OUTFITS.has(outKey) && RAND_HEADWEAR_ACCS.has(t)) return false;
    if (t === '@FLOWER_CROWN' && !['@SET_GARDEN_PEONY','@SET_FOREST','@SET_FLOWER_SHOP','@SET_PARK','@SET_BOTANICAL_BRIDGE'].includes(scene)) return false;
    if (t === '@ACC_M_SUNGLASSES' && (tags.has('dark') || S.pos.some(x => x.token === '@GAZE_CAMERA'))) return false;
    return true;
  });
  const hasGazeNow = S.pos.some(b => (b.token || '').startsWith('@GAZE_'));
  S.pos = S.pos.filter(b => {
    const t = b.token || '';
    if (!t.startsWith('@COMP_')) return true;
    const okList = RAND_COMP_BY_FRAME[framing] || [];
    return okList.includes(t) && _compOk(t, { scene, tags, scale, light: curLight, useSingle: curUseSingle, hasGaze: hasGazeNow });
  });
}
function _propIsHandheld(tok) {
  return tok.startsWith('@HOLD_') || tok.startsWith('@WEAPON_') || tok.startsWith('@INSTR_') ||
    ['@PROP_BRUSH','@PROP_PALETTE','@PROP_CANVAS','@PROP_BOOK','@PROP_SKETCHBOOK','@PROP_LETTER','@PROP_POSTCARD',
     '@PROP_PLANT','@PROP_UMBRELLA','@PROP_VINYL','@PROP_VIOLIN','@PROP_LANTERN','@PROP_CAMERA',
     '@PROP_INSTANT_CAMERA','@PROP_HEADPHONES','@PROP_BALLOON','@PROP_PAPER_BAG_FLOWER','@OBJ_UMBRELLA_OPEN','@OBJ_CAT'].includes(tok);
}
function _sceneCompatibleOutfits(scene, allGarments) {
  const prof = RAND_SCENE[scene] || {};
  let list = (prof.outfits || []).filter(k => allGarments.includes(k));
  if (!list.length) {
    const tags = _sceneTags(scene);
    list = allGarments.filter(k => {
      const m = RAND_GARMENT_META[k] || {};
      if (k === 'swimsuit' || k === 'swim_m') return tags.has('water') && tags.has('warm');
      if (RAND_PRIVATE_OUTFITS.has(k)) return tags.has('priv');
      if (m.temp === 'cold' && tags.has('warm')) return false;
      return !['school_bare', 'yukata_bare'].includes(k);
    });
  }
  return list;
}
