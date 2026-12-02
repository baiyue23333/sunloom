// 服装结构元数据（从 rand_rules.js 拆出以保持单文件 <20KB）

const RAND_FRONT_LIGHT = new Set(['@LIGHT_WIN', '@LIGHT_SOFT', '@LIGHT_GOLDEN', '@LIGHT_SOFT_WARM', '@LIGHT_BOUNCE_COOL']);
const RAND_BACK_CAM = new Set(['@CAM_BACKSIDE', '@CAM_BACK_FAR']);
const RAND_BACK_POSE = new Set(['@POSE_F_BACK', '@POSE_M_WALK_AWAY']);
const RAND_HOSE_POOL = ['@HOSE_KNEE_WHITE', '@HOSE_THIGH_BLACK', '@HOSE_LACE_TOP', '@HOSE_ANKLE_WHITE', '@HOSE_SLOUCH', '@HOSE_FISHNET', '@HOSE_STRIPED', '@HOSE_ARGYLE', '@HOSE_MESH_BLACK', '@HOSE_RIBBED_CREAM', '@HOSE_OVERKNEE_BLACK', '@HOSE_CREW_STRIPE_COLOR', '@HOSE_LACE_ANKLE'];
const RAND_HOSE_M_POOL = ['@HOSE_M_SOCKS', '@HOSE_M_ANKLE', '@HOSE_M_KNEE', '@HOSE_M_STRIPED', '@HOSE_M_DRESS_NAVY', '@HOSE_M_CREW_WHITE', '@HOSE_M_WOOL_HEATHER'];
const RAND_SOCKED_OUTFITS = new Set(['school', 'sailor_winter', 'maid', 'santa', 'hakama_m']);
const RAND_PRIVATE_OUTFITS = new Set(['slip', 'pajama', 'loungewear', 'silk_nightgown']);
const RAND_PRIVATE_SCENES = new Set(['@SET_BEDROOM', '@SET_BATHROOM', '@SET_BALCONY', '@SET_ONSEN']);
const RAND_HAT_OUTFITS = new Set(['witch_atelier', 'flight_attendant', 'nun_classic', 'nun_modern', 'santa', 'nurse_classic_adult']);
const RAND_HEADWEAR_ACCS = new Set(['@BERET', '@FLOWER_CROWN', '@MINI_TOPHAT', '@HEADBAND_PEARL', '@ACC_M_CAP', '@ACC_M_BEANIE']);
const RAND_IR_NEAR_CAMS = new Set(['@CAM_CLOSEUP', '@CAM_BUST', '@CAM_PROFILE', '@CAM_HIP', '@CAM_EXTREME_CU']);
const RAND_IR_WIDE_CAMS = new Set(['@CAM_FULL', '@CAM_FULL_WIDE', '@CAM_ESTABLISH', '@CAM_MEDIUM', '@CAM_BACKSIDE', '@CAM_BACK_FAR']);
const RAND_DAY_ONLY_LIGHTS = new Set(['@LIGHT_WIN', '@LIGHT_GOLDEN', '@LIGHT_RAY', '@LIGHT_LEAF_SHADOW']);
const RAND_NIGHT_ONLY_LIGHTS = new Set(['@LIGHT_NIGHT']);

const RAND_GARMENT_META = {
  cardigan_set:     { skirt:1, hasSocks:1, pockets:1, collar:1, drapes:['@DRAPE_OFF','@DRAPE_ELBOW','@DRAPE_WORN'], fab:['@FAB_KNIT','@FAB_WOOL'] },
  casual_knit:      { skirt:1, hasSocks:1, drapes:['@DRAPE_OFF','@DRAPE_WORN'], fab:['@FAB_KNIT','@FAB_WOOL'] },
  cheongsam:        { collar:1, fab:['@FAB_SATIN'] },
  denim_set:        { pants:1, hasSocks:1, bareLegs:1, pockets:1, jacket:1, drapes:['@DRAPE_OPEN_FRONT','@DRAPE_WORN','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_DENIM','@FAB_CORDUROY'] },
  gala:             { skirt:1, formal:1, drapes:['@DRAPE_OFF'], fab:['@FAB_VELVET','@FAB_SATIN'] },
  gym:              { pants:1, hasSocks:1, pockets:1, fab:['@FAB_FOLDS'] },
  hanfu:            { skirt:1, drapes:['@DRAPE_OFF','@DRAPE_WORN'], fab:['@FAB_CHIFFON','@FAB_SATIN'] },
  hoodie_casual:    { pants:1, hasSocks:1, bareLegs:1, pockets:1, drapes:['@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_FOLDS'] },
  idol:             { skirt:1, hasSocks:1, bareLegs:1, fab:['@FAB_SATIN','@FAB_LACE'] },
  initial:          { pants:1, hasSocks:1, jacket:1, drapes:['@DRAPE_WORN'], fab:['@FAB_FOLDS'] },
  initial_fine:     { skirt:1, hasSocks:1, jacket:1, drapes:['@DRAPE_OFF','@DRAPE_ELBOW','@DRAPE_WORN'], fab:['@FAB_FOLDS'] },
  initial_fine_gala:{ skirt:1, formal:1, fab:['@FAB_SATIN','@FAB_VELVET'] },
  initial_fine_lite:{ skirt:1, hasSocks:1, fab:['@FAB_FOLDS'] },
  lab_coat:         { skirt:1, hasSocks:1, pockets:1, collar:1, jacket:1, drapes:['@DRAPE_OPEN_FRONT','@DRAPE_WORN','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_WOOL','@FAB_LINEN'] },
  loungewear:       { pants:1, bareLegs:1, hasSocks:1, bareOk:1, fab:['@FAB_FOLDS'] },
  maid:             { skirt:1, hasSocks:1, collar:1, fab:['@FAB_LACE','@FAB_FOLDS'] },
  overalls:         { pants:1, pockets:1, drapes:['@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_DENIM','@FAB_CORDUROY'] },
  pajama:           { pants:1, bareOk:1, collar:1, fab:['@FAB_FOLDS','@FAB_LINEN'] },
  raincoat:         { pants:1, pockets:1, jacket:1, drapes:['@DRAPE_CAPE','@DRAPE_WORN'], fab:['@FAB_FOLDS'] },
  sailor_winter:    { skirt:1, hasSocks:1, pockets:1, collar:1, jacket:1, drapes:['@DRAPE_OPEN_FRONT','@DRAPE_WORN'], fab:['@FAB_WOOL','@FAB_CORDUROY'] },
  santa:            { skirt:1, hasSocks:1, temp:'cold', fab:['@FAB_FUR','@FAB_VELVET'] },
  school:           { skirt:1, hasSocks:1, collar:1, drapes:['@DRAPE_CARDIGAN_TIED'], fab:['@FAB_FOLDS'] },
  school_bare:      { skirt:1, bareOk:1, collar:1, drapes:['@DRAPE_CARDIGAN_TIED'], fab:['@FAB_FOLDS'] },
  slip:             { skirt:1, bareOk:1, drapes:['@DRAPE_OFF','@DRAPE_ELBOW'], fab:['@FAB_SATIN'] },
  smock:            { pants:1, drapes:['@DRAPE_OFF','@DRAPE_WORN','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_FOLDS','@FAB_LINEN'] },
  suit:             { skirt:1, formal:1, pockets:1, collar:1, jacket:1, drapes:['@DRAPE_WORN'], fab:['@FAB_WOOL'] },
  sunbloom:         { skirt:1, hasSocks:1, jacket:1, drapes:['@DRAPE_OPEN_FRONT','@DRAPE_WORN'], fab:['@FAB_FOLDS'] },
  sundress:         { skirt:1, bareOk:1, temp:'warm', drapes:['@DRAPE_OFF','@DRAPE_WORN','@DRAPE_CARDIGAN_TIED'], fab:['@FAB_CHIFFON','@FAB_LACE','@FAB_LINEN'] },
  sundress_floral:  { skirt:1, bareOk:1, temp:'warm', drapes:['@DRAPE_CARDIGAN_TIED'], fab:['@FAB_CHIFFON','@FAB_LINEN'] },
  swimsuit:         { bareLegs:1, bareOk:1, temp:'warm', fab:[] },
  winter:           { pants:1, pockets:1, scarf:1, jacket:1, temp:'cold', drapes:['@DRAPE_CAPE','@DRAPE_WORN'], fab:['@FAB_WOOL','@FAB_CORDUROY'] },
  yukata:           { bareOk:1, drapes:['@DRAPE_OFF','@DRAPE_WORN'], fab:['@FAB_FOLDS','@FAB_LINEN'] },
  yukata_bare:      { bareOk:1, drapes:['@DRAPE_OFF','@DRAPE_WORN'], fab:['@FAB_FOLDS','@FAB_LINEN'] },
  gothic_lolita:    { skirt:1, hasSocks:1, drapes:['@DRAPE_WORN'], fab:['@FAB_VELVET','@FAB_LACE'] },
  sweet_lolita:     { skirt:1, hasSocks:1, drapes:['@DRAPE_WORN'], fab:['@FAB_LACE','@FAB_CHIFFON'] },
  magical_girl:     { skirt:1, hasSocks:1, drapes:['@DRAPE_WORN'], fab:['@FAB_SATIN','@FAB_FOLDS'] },
  miko:             { skirt:1, hasSocks:1, drapes:['@DRAPE_WORN'], fab:['@FAB_FOLDS','@FAB_LINEN'] },
  taisho_hakama:    { skirt:1, hasSocks:1, drapes:['@DRAPE_WORN'], fab:['@FAB_FOLDS','@FAB_WOOL'] },
  cyber_techwear:   { pants:1, hasSocks:1, pockets:1, collar:1, jacket:1, drapes:['@DRAPE_OPEN_FRONT','@DRAPE_WORN'], fab:['@FAB_FOLDS'] },
  academy_knight:   { skirt:1, hasSocks:1, formal:1, collar:1, jacket:1, drapes:['@DRAPE_WORN','@DRAPE_CAPE'], fab:['@FAB_WOOL','@FAB_FOLDS'] },
  witch_atelier:    { skirt:1, hasSocks:1, drapes:['@DRAPE_WORN','@DRAPE_CAPE'], fab:['@FAB_VELVET','@FAB_CHIFFON'] },
  steampunk:        { skirt:1, hasSocks:1, collar:1, drapes:['@DRAPE_WORN','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_FOLDS','@FAB_LINEN'] },
  jirai_kei:        { skirt:1, hasSocks:1, collar:1, drapes:['@DRAPE_WORN'], fab:['@FAB_LACE','@FAB_FOLDS'] },
  nun_classic:      { skirt:1, formal:1, collar:1, drapes:['@DRAPE_WORN'], fab:['@FAB_WOOL','@FAB_FOLDS'] },
  nun_modern:       { skirt:1, formal:1, hasSocks:1, collar:1, jacket:1, drapes:['@DRAPE_WORN','@DRAPE_OPEN_FRONT'], fab:['@FAB_FOLDS','@FAB_CHIFFON'] },
  ol_pencil_skirt:  { skirt:1, formal:1, hasSocks:1, collar:1, drapes:['@DRAPE_WORN','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_SATIN','@FAB_FOLDS'] },
  trench_office:    { pants:1, formal:1, pockets:1, jacket:1, drapes:['@DRAPE_WORN','@DRAPE_OPEN_FRONT','@DRAPE_BELT'], fab:['@FAB_SATIN','@FAB_WOOL'] },
  flight_attendant: { skirt:1, formal:1, hasSocks:1, collar:1, jacket:1, drapes:['@DRAPE_WORN'], fab:['@FAB_WOOL','@FAB_SATIN'] },
  mechanic_coveralls: { pants:1, pockets:1, drapes:['@DRAPE_WORN'], fab:['@FAB_DENIM','@FAB_FOLDS'] },
  cargo_workwear:   { pants:1, pockets:1, jacket:1, drapes:['@DRAPE_WORN','@DRAPE_OPEN_FRONT'], fab:['@FAB_FOLDS'] },
  barista_apron:    { pants:1, pockets:1, collar:1, drapes:['@DRAPE_WORN','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_LINEN','@FAB_FOLDS'] },
  noir_cocktail:    { skirt:1, formal:1, hasSocks:1, bareOk:1, drapes:['@DRAPE_WORN'], fab:['@FAB_SATIN','@FAB_SHEER'] },
  nurse_classic_adult: { skirt:1, formal:1, hasSocks:1, collar:1, pockets:1, drapes:['@DRAPE_WORN'], fab:['@FAB_FOLDS'] },
  police_tactical:  { skirt:1, formal:1, hasSocks:1, collar:1, tie:1, drapes:['@DRAPE_WORN'], fab:['@FAB_WOOL','@FAB_FOLDS'] },
  silk_nightgown:   { skirt:1, bareOk:1, drapes:['@DRAPE_WORN','@DRAPE_OFF'], fab:['@FAB_SATIN','@FAB_CHIFFON'] },
  apron_m:          { pockets:1, collar:1, drapes:['@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_M_LINEN','@FAB_LINEN'] },
  casual_m:         { pants:1, pockets:1, drapes:['@DRAPE_M_OVERSIZE','@DRAPE_M_HALF','@DRAPE_CARDIGAN_TIED'], fab:['@FAB_M_CASHMERE','@FAB_M_DENIM','@FAB_CORDUROY'] },
  coat_m:           { pants:1, pockets:1, scarf:1, jacket:1, temp:'cold', drapes:['@DRAPE_M_OPEN_COAT','@DRAPE_M_BELTED','@DRAPE_M_COLLAR_UP','@DRAPE_M_SCARF_WRAP'], fab:['@FAB_M_WOOL','@FAB_M_CASHMERE','@FAB_CORDUROY'] },
  gym_m:            { pants:1, hasSocks:1, bareLegs:1, temp:'warm', fab:['@FAB_M_NYLON'] },
  hakama_m:         { pants:1, hasSocks:1, fab:['@FAB_M_LINEN','@FAB_M_WOOL'] },
  hoodie_m:         { pants:1, hasSocks:1, pockets:1, drapes:['@DRAPE_M_OVERSIZE','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_M_NYLON'] },
  jersey_m:         { pants:1, hasSocks:1, bareLegs:1, temp:'warm', fab:['@FAB_M_NYLON'] },
  jinbei_m:         { bareOk:1, temp:'warm', fab:['@FAB_M_LINEN','@FAB_LINEN'] },
  labcoat_m:        { pants:1, pockets:1, collar:1, jacket:1, drapes:['@DRAPE_M_OPEN','@DRAPE_M_CUFF','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_M_LINEN','@FAB_LINEN'] },
  leather_m:        { pants:1, pockets:1, jacket:1, drapes:['@DRAPE_M_OPEN','@DRAPE_M_COLLAR_UP'], fab:['@FAB_M_LEATHER'] },
  raincoat_m:       { pants:1, pockets:1, jacket:1, drapes:['@DRAPE_M_OPEN_COAT'], fab:['@FAB_M_NYLON'] },
  school_m:         { pants:1, pockets:1, collar:1, tie:1, jacket:1, drapes:['@DRAPE_M_OPEN','@DRAPE_M_UNBUTTONED','@DRAPE_M_COLLAR_POPPED'], fab:['@FAB_M_WOOL','@FAB_SILK_M'] },
  suit_m:           { pants:1, pockets:1, collar:1, tie:1, jacket:1, formal:1, drapes:['@DRAPE_M_OPEN','@DRAPE_M_UNBUTTONED'], fab:['@FAB_M_TWEED','@FAB_M_WOOL','@FAB_SILK_M'] },
  swim_m:           { bareOk:1, temp:'warm', fab:[] },
  tracksuit_m:      { pants:1, hasSocks:1, pockets:1, jacket:1, drapes:['@DRAPE_M_CUFF','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_M_NYLON'] },
  tuxedo_m:         { pants:1, pockets:1, collar:1, tie:1, jacket:1, formal:1, drapes:['@DRAPE_M_OPEN'], fab:['@FAB_M_WOOL','@FAB_SILK_M'] },
  uniform_m:        { pants:1, pockets:1, collar:1, drapes:['@DRAPE_M_CUFF','@DRAPE_M_TUCKED','@DRAPE_M_HALF','@DRAPE_M_UNBUTTONED','@DRAPE_M_COLLAR_POPPED','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_M_LINEN','@FAB_LINEN','@FAB_SILK_M'] },
  vest_m:           { pants:1, pockets:1, collar:1, drapes:['@DRAPE_M_TUCKED','@DRAPE_SLEEVES_ROLLED'], fab:['@FAB_M_CORDUROY','@FAB_M_CASHMERE','@FAB_CORDUROY'] },
  winter_m:         { pants:1, pockets:1, scarf:1, jacket:1, temp:'cold', drapes:['@DRAPE_M_OPEN_COAT','@DRAPE_M_SCARF_WRAP'], fab:['@FAB_M_NYLON','@FAB_M_WOOL'] },
  yukata_m:         { bareOk:1, fab:['@FAB_M_LINEN','@FAB_LINEN'] }
};
